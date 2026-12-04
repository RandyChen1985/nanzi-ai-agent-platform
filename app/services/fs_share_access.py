"""团队空间授权快照：把「这个用户能读/能写哪些前缀」算一次，塞进 user_info。

为什么必须快照化：`fs_access.is_path_allowed()` / `is_path_writable()` 是同步纯函数，
`/fs/list` 对每个 entry 都要调一次。逐条查库就是 N+1，列表接口会直接塌。

缓存：Redis `fs:acl:{user_id}`，TTL 60s；授权增删改时**主动失效**，不靠过期。
多实例部署下未命中的实例最迟 60s 收敛，文案里不要写「立即生效」。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Iterable

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import AsyncSessionLocal
from app.core.redis import get_redis
from app.models.department import Department, UserDepartment
from app.models.fs_share import (
    PERMISSION_WRITE,
    SPACE_STATUS_ENABLED,
    TARGET_DEPT,
    TARGET_ROLE,
    TARGET_USER,
    FsShareGrant,
    FsShareSpace,
)
from app.models.permission import UserRoleRelation
from app.services.fs_share_policy import expand_grants

logger = logging.getLogger(__name__)

FS_ACL_CACHE_PREFIX = "fs:acl:"
FS_ACL_CACHE_TTL_SECONDS = 60
#: 全局快照版本号：任何授权/停用/删除都 `INCR` 它，缓存 key 因此整体换代。
#:
#: 为什么需要它：`invalidate_acl_snapshot()` 只拿得到「本次提交涉及的个人用户」，
#: 但一条授权可能命中整个部门 / 角色——那些人是谁要递归部门树、扫角色关系才能算出来。
#: 版本号让一次 INCR 就作废所有用户（含部门/角色成员、其他实例上的缓存），
#: 把「撤权后最迟 60s 才能收敛」压到「下一次请求就重算」。
FS_ACL_CACHE_VERSION_KEY = "fs:acl:gen"


async def current_acl_version(redis=None) -> int:
    """当前快照版本；Redis 不可用时返回 0（此时也没有缓存可言）。"""
    if redis is None:
        try:
            redis = await get_redis()
        except Exception:
            return 0
    if redis is None:
        return 0
    try:
        raw = await redis.get(FS_ACL_CACHE_VERSION_KEY)
    except Exception:
        return 0
    try:
        return int(raw or 0)
    except (TypeError, ValueError):
        return 0


def acl_cache_key(user_id: int | str, version: int = 0) -> str:
    return f"{FS_ACL_CACHE_PREFIX}{int(version)}:{user_id}"


def _user_id_of(user_info: dict[str, Any] | None) -> int | None:
    """认证层下发的身份字典用 `user_id`（字符串），部分内部路径用 `id`。

    两者都要认：只认 `id` 会让快照恒为空集——团队空间对所有人不可见，
    连自己建的空间都进不去（真实请求字典里没有 `id` 键）。
    """
    if not user_info:
        return None
    raw = user_info.get("user_id")
    if raw in (None, ""):
        raw = user_info.get("id")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


async def _load_identity(db: AsyncSession, user_id: int) -> tuple[list[str], dict[int, str], set[int]]:
    """返回 (用户所属部门的物化路径, 部门 id→path, 角色 id 集合)。"""
    rows = (
        await db.execute(
            select(Department.id, Department.path)
            .join(UserDepartment, UserDepartment.dept_id == Department.id)
            .where(UserDepartment.user_id == user_id)
        )
    ).all()
    dept_path_by_id = {int(dept_id): str(path or "") for dept_id, path in rows}
    dept_paths = [path for path in dept_path_by_id.values() if path]

    # 组织树脏数据可观测性：两个部门共用同一条物化路径时，按 path 前缀匹配的部门授权
    # 会在它们之间**互相命中**（授权给人事部等于同时授权给财务部）。判定层无法区分
    # 「谁是谁」（它只看 path），只能靠数据修复；但绝不能静默越权——这里明确告警，
    # 让运维能在日志里发现，并用 `scripts/repair_fs_share_data.py` 体检。
    _warn_on_duplicate_dept_paths(dept_path_by_id)

    role_rows = (
        await db.execute(select(UserRoleRelation.role_id).where(UserRoleRelation.user_id == user_id))
    ).all()
    role_ids = {int(role_id) for (role_id,) in role_rows}
    return dept_paths, dept_path_by_id, role_ids


#: 已告警过的重复路径集合：快照每个用户都要构建，不去重会按用户数刷日志。
_WARNED_DUPLICATE_DEPT_PATHS: set[str] = set()


def _warn_on_duplicate_dept_paths(dept_path_by_id: dict[int, str]) -> None:
    """部门物化路径重复时告警（每次进程生命周期内每条路径只报一次）。"""
    from app.services.fs_share_policy import normalize_dept_path

    seen: dict[str, list[int]] = {}
    for dept_id, path in dept_path_by_id.items():
        seen.setdefault(normalize_dept_path(path), []).append(dept_id)
    for path, ids in seen.items():
        if len(ids) < 2 or path == "/" or path in _WARNED_DUPLICATE_DEPT_PATHS:
            continue
        _WARNED_DUPLICATE_DEPT_PATHS.add(path)
        logger.warning(
            "[fs_acl] 部门物化路径重复 path=%s 被部门 %s 共用：按 path 前缀匹配的"
            "团队空间授权会在这些部门之间互相命中，请执行 scripts/repair_fs_share_data.py 体检",
            path,
            sorted(ids),
        )


async def build_acl_snapshot(db: AsyncSession, user_info: dict[str, Any] | None) -> dict[str, Any]:
    """按当前库里的空间与授权，算出该用户的快照。"""
    user_id = _user_id_of(user_info)
    if user_id is None:
        return {"spaces": {}}

    spaces = (
        await db.execute(select(FsShareSpace).where(FsShareSpace.status == SPACE_STATUS_ENABLED))
    ).scalars().all()
    if not spaces:
        return {"spaces": {}}

    space_by_id = {space.id: space for space in spaces}
    grants = (
        await db.execute(select(FsShareGrant).where(FsShareGrant.space_id.in_(list(space_by_id))))
    ).scalars().all()

    dept_paths, dept_path_by_id, role_ids = await _load_identity(db, user_id)

    snapshot: dict[str, Any] = {"spaces": {}}
    for space in spaces:
        own = int(space.owner_user_id or 0) == user_id
        space_grants = [
            {
                "rel_path": grant.rel_path,
                "target_type": grant.target_type,
                "target_id": grant.target_id,
                "include_children": bool(grant.include_children),
                "permission": grant.permission,
            }
            for grant in grants
            if grant.space_id == space.id
        ]
        try:
            expanded = expand_grants(
                space_grants,
                user_id=user_id,
                dept_paths=dept_paths,
                dept_path_by_id=dept_path_by_id,
                role_ids=role_ids,
            )
        except ValueError:
            # 库里被人手工写入非法 rel_path（含 `..` 或超长）时，`normalize_rel_path` 会抛
            # ValueError。不能让一行坏数据把这名用户的**整份快照**算崩（那等于他的工作空间
            # 全打不开），也不能把 owner 一起丢掉：owner 若没有条目，`split_team_path()`
            # 恒返回 None，他会锁在自己的空间外，而修授权又得先知道那条坏 rel_path。
            # 所以这里只丢掉「成员授权」，所有者条目照常在下面补上。
            logger.warning(
                "[fs_acl] 空间 %s 的授权行非法，已跳过该空间的成员授权", space.id, exc_info=True
            )
            expanded = {}
        if own:
            # 所有者恒可读写整空间：否则一次误授权就能把空间锁死，只能进数据库救
            expanded[""] = PERMISSION_WRITE
        if not expanded:
            continue
        snapshot["spaces"][space.id] = {
            "slug": space.slug,
            "name": space.name,
            "owner": own,
            # 只存「前缀 → 权限」一份，**不拆 read/write 两份**：
            # 深层 read 要能收窄根上的 write；拆成两份后判定只剩「任一 write 覆盖」，
            # 收窄语义直接丢失（见 fs_share_policy.effective_permission 的说明）。
            "prefixes": expanded,
        }
    return snapshot


async def load_acl_snapshot(db: AsyncSession, user_info: dict[str, Any] | None) -> dict[str, Any]:
    """Redis 优先，未命中回源并写缓存。Redis 不可用时直接查库（fail-open 到 DB）。"""
    user_id = _user_id_of(user_info)
    if user_id is None:
        return {"spaces": {}}

    try:
        redis = await get_redis()
    except Exception:
        redis = None

    key = acl_cache_key(user_id, await current_acl_version(redis))

    if redis is not None:
        try:
            cached = await redis.get(key)
            if cached:
                return json.loads(cached)
        except Exception:
            logger.debug("[fs_acl] redis get failed, fallback to db", exc_info=True)

    snapshot = await build_acl_snapshot(db, user_info)

    if redis is not None:
        try:
            await redis.set(key, json.dumps(snapshot, ensure_ascii=False), ex=FS_ACL_CACHE_TTL_SECONDS)
        except Exception:
            logger.debug("[fs_acl] redis set failed", exc_info=True)
    return snapshot


async def invalidate_acl_snapshot(user_ids: Iterable[int | None] | None = None) -> None:
    """授权变更后主动失效。

    两步一起做，缺一不可：

    1. 删掉传入用户**当前版本**的缓存 key（快路径，立刻让这些人重算）；
    2. `INCR` 全局版本号——部门 / 角色成员的 id 这里算不出来，版本一变他们的 key
       也整体失配；多实例部署下其余实例同样在下一次请求时收敛，不再等 60s TTL。
    """
    try:
        redis = await get_redis()
    except Exception:
        return
    if redis is None:
        return
    try:
        version = await current_acl_version(redis)
        keys = [
            acl_cache_key(uid, version)
            for uid in (user_ids or [])
            if uid not in (None, "")
        ]
        if keys:
            await redis.delete(*keys)
        await redis.incr(FS_ACL_CACHE_VERSION_KEY)
    except Exception:
        logger.warning("[fs_acl] invalidate failed", exc_info=True)


async def prime_acl_snapshot(user_info: dict[str, Any] | None) -> dict[str, Any]:
    """无请求上下文时（AI 工具调用）用：自己开一个 session 算快照。"""
    user_id = _user_id_of(user_info)
    if user_id is None:
        return {"spaces": {}}
    async with AsyncSessionLocal() as session:
        snapshot = await load_acl_snapshot(session, user_info)
    if user_info is not None:
        user_info["fs_acl"] = snapshot
    return snapshot


async def hydrate_acl_snapshot(db: AsyncSession, user_info: dict[str, Any] | None) -> dict[str, Any]:
    """请求内用：已有就复用，没有就算一次并**原地写回** user_info。

    原地写回是关键——FastAPI 会把同一个 `user_info` dict 传给路由级依赖和端点，
    `fs_access` 的同步判定读的就是这份 dict。
    """
    if user_info is None:
        return {"spaces": {}}
    existing = user_info.get("fs_acl")
    if isinstance(existing, dict) and "spaces" in existing:
        return existing
    snapshot = await load_acl_snapshot(db, user_info)
    user_info["fs_acl"] = snapshot
    return snapshot


# --------------------------------------------------------------------------- #
# 生命周期解绑：删用户 / 删部门时的悬挂数据处置
#
# `ai_fs_share_spaces` / `ai_fs_share_grants` 与 `ai_agent_departments` 一样**不建物理
# 外键**（见 `app/models/fs_share.py` 文件头）。判定侧按 `target_id` 匹配，悬挂行永远
# 不会命中任何人，**安全上不影响**；但两类风险必须在这里处置掉：
#
# 1. **id 复用会让旧授权复活**：MySQL 自增 id 在表重建 / TRUNCATE 后可能被复用，
#    新部门拿到旧 id 就继承了旧授权（对团队文件是读写权限，后果很重）。
# 2. **空间失去负责人**：所有者被删后空间仍在，但没有任何人能改授权、还原回收站。
#
# 处置口径与项目其它模块一致（见 `management.delete_user` 的技能发布谱系）：
# 有审计价值的**只解绑**（`created_by` 置 NULL，保留授权本身），其余**物理删**。
# --------------------------------------------------------------------------- #


def _affected_rows(result: Any) -> int:
    """`UPDATE/DELETE` 的影响行数；拿不到时返回 0。

    不是为了迁就 mock：部分 driver（如 asyncpg 的某些执行路径）与只读结果对象压根
    没有 `rowcount`，直接取属性会抛 `AttributeError` 把整个删除流程打断——而这里
    的返回值只用于日志与统计，绝不该因为「数不出来」而让删用户失败。
    """
    return int(getattr(result, "rowcount", 0) or 0)


async def detach_user_from_fs_shares(db: AsyncSession, user_id: int) -> dict[str, int]:
    """删除用户时处置团队空间：删他作为授权对象的行、把他是所有者的空间改为「无主」。

    - **作为授权对象**（`target_type=user, target_id=他`）：物理删。人没了，这条授权
      不会再命中任何人，留着只会在 id 复用时复活。
    - **作为授权人**（`created_by`）：只置 NULL。授权是空间所有者的决策，不该因为
      「当初点保存的那个管理员离职」而整条失效（同技能发布谱系只解绑作者的做法）。
    - **作为所有者**（`owner_user_id`）：置 0 表示无主，**保持 status 不变**。
      停用会让整个团队立刻失去资料（成员权限还在、却谁都进不去），删除更会丢数据；
      置无主之后平台管理员仍可通过 `GET /team-spaces` 看到它，并用
      `PATCH owner_user_id` 指派新负责人。所有者 id 不保留是因为 id 复用会让后来者
      凭空成为空间所有者。

    调用方负责 commit；本函数只执行语句（与 `delete_user` 里其它清理保持同一事务）。
    """
    uid = int(user_id)
    removed = _affected_rows(
        await db.execute(
            delete(FsShareGrant).where(
                FsShareGrant.target_type == TARGET_USER,
                FsShareGrant.target_id == uid,
            )
        )
    )
    detached_author = _affected_rows(
        await db.execute(
            update(FsShareGrant)
            .where(FsShareGrant.created_by == uid)
            .values(created_by=None)
        )
    )
    orphaned_spaces = _affected_rows(
        await db.execute(
            update(FsShareSpace)
            .where(FsShareSpace.owner_user_id == uid)
            .values(owner_user_id=0)
        )
    )
    if removed or detached_author or orphaned_spaces:
        logger.info(
            "[fs_acl] 删除用户 %s：清授权 %s 条、解绑授权人 %s 条、置无主空间 %s 个",
            uid,
            removed,
            detached_author,
            orphaned_spaces,
        )
        # 授权与所有者都变了：必须让所有快照换代（部门/角色成员算不出 id，靠版本号）。
        #
        # **不在这里 INCR**：本函数只执行语句，提交由调用方负责。在未提交时就把缓存版本号
        # 换代，会让别的请求在「INCR 之后、commit 之前」的窗口里回源读到**尚未提交**的旧授权，
        # 并以新版本号写进缓存——撤权反而多锁 60 秒（READ COMMITTED 下读不到未提交删除）。
        # 调用方必须在 `await db.commit()` **之后**调 `invalidate_acl_snapshot()`。
    changed = bool(removed or detached_author or orphaned_spaces)
    return {
        "removed_user_grants": removed,
        "detached_grant_authors": detached_author,
        "orphaned_spaces": orphaned_spaces,
        #: True 表示调用方**必须在 commit 之后**调用 `invalidate_acl_snapshot()`。
        "acl_changed": changed,
    }


async def detach_dept_from_fs_shares(db: AsyncSession, dept_id: int) -> dict[str, int]:
    """删除部门时清掉指向它的团队空间授权。

    部门删除接口只允许删**空部门**（无子部门、无成员），所以这里不需要额外递归；
    但 `include_children=1` 的授权仍要删——它现在只命中该部门自己的成员，部门没了
    就该跟着消失，否则 id 复用时会把空间开给一个新建的同 id 部门。
    """
    did = int(dept_id)
    removed = _affected_rows(
        await db.execute(
            delete(FsShareGrant).where(
                FsShareGrant.target_type == TARGET_DEPT,
                FsShareGrant.target_id == did,
            )
        )
    )
    if removed:
        # 提交后由调用方 `invalidate_acl_snapshot()`（原因见 `detach_user_from_fs_shares`）
        logger.info("[fs_acl] 删除部门 %s：清团队空间授权 %s 条", did, removed)
    return {"removed_dept_grants": removed, "acl_changed": bool(removed)}


async def detach_role_from_fs_shares(db: AsyncSession, role_id: int) -> dict[str, int]:
    """删除角色时清掉指向它的团队空间授权（与部门同一语义）。"""
    rid = int(role_id)
    removed = _affected_rows(
        await db.execute(
            delete(FsShareGrant).where(
                FsShareGrant.target_type == TARGET_ROLE,
                FsShareGrant.target_id == rid,
            )
        )
    )
    if removed:
        # 提交后由调用方 `invalidate_acl_snapshot()`（原因见 `detach_user_from_fs_shares`）
        logger.info("[fs_acl] 删除角色 %s：清团队空间授权 %s 条", rid, removed)
    return {"removed_role_grants": removed, "acl_changed": bool(removed)}
