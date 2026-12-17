"""团队空间授权快照：把「这个用户能读/能写哪些前缀」算一次，塞进 user_info。

为什么必须快照化：`fs_access.is_path_allowed()` / `is_path_writable()` 是同步纯函数，
`/fs/list` 对每个 entry 都要调一次。逐条查库就是 N+1，列表接口会直接塌。

缓存：Redis `fs:acl:{user_id}`，TTL 60s；授权增删改时**主动失效**，不靠过期。
多实例部署下未命中的实例最迟 60s 收敛，文案里不要写「立即生效」。
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Iterable

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import AsyncSessionLocal
from app.core.redis import get_redis
from app.models.department import DEPARTMENT_STATUS_ENABLED, Department, UserDepartment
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
#: **单用户**版本号键：`fs:acl:ugen:{user_id}`。
#:
#: 为什么全局版本号不够：用户 ↔ 部门 / 用户 ↔ 角色归属调整只影响已知的那几个 uid，
#: 用全局 `INCR` 会让全平台所有用户的快照一起失效（缓存雪崩）；而只 `DELETE` 当前 key
#: 又挡不住并发回填——先读到库的旧快照、后写回，撤权窗口仍是 60s（review H8）。
#: 折中做法：给每个用户一个独立小版本号，失效时 `INCR` 它（成本一次 Redis 写），
#: 缓存 key 里带这个版本，旧快照立刻不可达，且不影响任何无关用户。
FS_ACL_USER_VERSION_KEY_PREFIX = "fs:acl:ugen:"


def user_acl_version_key(user_id: int | str) -> str:
    return f"{FS_ACL_USER_VERSION_KEY_PREFIX}{int(user_id)}"


async def current_user_acl_version(user_id: int | str, redis=None) -> int:
    """该用户 ACL 快照的局部版本；Redis 不可用时返回 0（此时也没有缓存可言）。"""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return 0
    if redis is None:
        try:
            redis = await get_redis()
        except Exception:
            return 0
    if redis is None:
        return 0
    try:
        raw = await redis.get(user_acl_version_key(uid))
    except Exception:
        return 0
    try:
        return int(raw or 0)
    except (TypeError, ValueError):
        return 0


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


def acl_cache_key(user_id: int | str, version: int = 0, user_version: int = 0) -> str:
    """快照缓存 key：`fs:acl:{全局版本}:{用户局部版本}:{user_id}`。

    两个版本缺一不可——全局版本处理「部门/角色成员算不出来」的批量失效，
    用户局部版本处理「只影响这几个人」的精准失效（review H8）。
    """
    return f"{FS_ACL_CACHE_PREFIX}{int(version)}:{int(user_version)}:{user_id}"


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
        uid = int(raw)
    except (TypeError, ValueError):
        return None
    # user_id <= 0 绝不合法（且 0 被用作无主空间 owner_user_id=0 占位符，必须拒绝防碰撞）
    return uid if uid > 0 else None


async def _load_identity(db: AsyncSession, user_id: int) -> tuple[list[str], dict[int, str], set[int]]:
    """返回 (用户所属启用部门的物化路径, 用户直属启用部门 id→path, 角色 id 集合)。"""
    rows = (
        await db.execute(
            select(Department.id, Department.path)
            .join(UserDepartment, UserDepartment.dept_id == Department.id)
            .where(
                UserDepartment.user_id == user_id,
                Department.status == DEPARTMENT_STATUS_ENABLED,
            )
        )
    ).all()
    user_dept_path_by_id = {int(dept_id): str(path or "") for dept_id, path in rows}
    dept_paths = [path for path in user_dept_path_by_id.values() if path]

    role_rows = (
        await db.execute(select(UserRoleRelation.role_id).where(UserRoleRelation.user_id == user_id))
    ).all()
    role_ids = {int(role_id) for (role_id,) in role_rows}
    return dept_paths, user_dept_path_by_id, role_ids


async def _load_granted_dept_paths(
    db: AsyncSession,
    grants: Iterable[FsShareGrant],
) -> dict[int, str]:
    """批量加载授权规则涉及的启用部门 `id → path` 映射（供含下级部门匹配）。

    此前 `_load_identity` 仅返回当前用户直属部门的 id→path，导致授权给父部门且
    `include_children=True` 时，子部门成员查不到父部门 path 而 100% 匹配失败。
    """
    dept_ids = {
        int(grant.target_id)
        for grant in grants
        if grant.target_type == TARGET_DEPT and int(grant.target_id or 0) > 0
    }
    if not dept_ids:
        return {}
    rows = (
        await db.execute(
            select(Department.id, Department.path).where(
                Department.id.in_(list(dept_ids)),
                Department.status == DEPARTMENT_STATUS_ENABLED,
            )
        )
    ).all()
    dept_path_by_id = {int(dept_id): str(path or "") for dept_id, path in rows}
    # 组织树脏数据可观测性：对全量授权目标部门检测重复物化路径
    _warn_on_duplicate_dept_paths(dept_path_by_id)
    return dept_path_by_id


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
        await db.execute(
            select(FsShareSpace).where(
                FsShareSpace.status == SPACE_STATUS_ENABLED,
                FsShareSpace.slug.not_like("%~d%"),
            )
        )
    ).scalars().all()
    if not spaces:
        return {"spaces": {}}

    space_by_id = {space.id: space for space in spaces}
    grants = (
        await db.execute(select(FsShareGrant).where(FsShareGrant.space_id.in_(list(space_by_id))))
    ).scalars().all()

    dept_paths, user_dept_path_by_id, role_ids = await _load_identity(db, user_id)
    user_dept_ids = set(user_dept_path_by_id.keys())
    granted_dept_path_by_id = await _load_granted_dept_paths(db, grants)
    dept_path_by_id = {**user_dept_path_by_id, **granted_dept_path_by_id}
    _warn_on_duplicate_dept_paths(dept_path_by_id)

    snapshot: dict[str, Any] = {"spaces": {}}
    for space in spaces:
        owner_id = int(space.owner_user_id or 0)
        own = owner_id > 0 and owner_id == user_id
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
                user_dept_ids=user_dept_ids,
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

    global_version = await current_acl_version(redis)
    user_version = await current_user_acl_version(user_id, redis)
    key = acl_cache_key(user_id, global_version, user_version)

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
    # 先清空本进程沙箱团队挂载计划缓存（不受 Redis 不可用提前 return 影响），
    # 避免无 Redis 或 Redis 抖动时 600s 进程内缓存仍继续挂载已撤权团队目录。
    try:
        from app.services.ai.runtime.agentscope.team_mounts import reset_team_mount_plan_cache

        reset_team_mount_plan_cache()
    except Exception:
        logger.debug("[fs_acl] reset team mount plan cache failed", exc_info=True)
    try:
        redis = await get_redis()
    except Exception:
        return
    if redis is None:
        return
    # 第一步：已知受影响用户立刻收敛（删当前 key + 该用户版本号换代）。
    # 传参却完全不用，会让每一次授权变更都变成全平台快照重算——调用方明明知道
    # 是谁受了影响（review P1 复核）。
    uids = [uid for uid in (user_ids or []) if uid not in (None, "")]
    if uids:
        await invalidate_user_acl_snapshots(uids)
    try:
        # 第二步：仍然 `INCR` 全局版本。部门/角色成员的 user_id 集合在这里算不出来，
        # 只做精准失效会让「移出部门」的成员继续持有旧快照直到 60s TTL 到期。
        # 安全兜底优先于缓存收益，因此两步都做。
        await redis.incr(FS_ACL_CACHE_VERSION_KEY)
    except Exception:
        logger.warning("[fs_acl] invalidate failed", exc_info=True)


async def invalidate_user_acl_snapshots(user_ids: Iterable[int | None] | None) -> None:
    """精确作废指定用户当前版本的团队空间 ACL 缓存（不触发全局 INCR）。

    用于用户 ↔ 部门、用户 ↔ 角色归属调整等仅影响已知 user_id 集合的变更，
    既消除 60 秒撤权窗口，又不至于让全平台无关用户的快照一起雪崩。
    """
    uids = [uid for uid in (user_ids or []) if uid not in (None, "")]
    if not uids:
        return
    # 无论 Redis 是否可用，先同步精准清理本进程受影响用户的沙箱挂载计划缓存
    try:
        from app.services.ai.runtime.agentscope.team_mounts import evict_team_mount_plan_cache

        evict_team_mount_plan_cache(uids)
    except Exception:
        logger.debug("[fs_acl] evict team mount plan cache failed", exc_info=True)
    try:
        redis = await get_redis()
    except Exception:
        return
    if redis is None:
        return
    try:
        global_version = await current_acl_version(redis)
        for uid in uids:
            # 先删当前 key（立刻释放内存、也让「缓存是否存在」这类检查立刻成立），
            # 再 `INCR` 用户局部版本——单删挡不住并发回填：先读到旧快照的请求还会把
            # 旧值 `SET` 回同一个 key，撤权窗口依旧是 TTL 的 60s（review H8）。
            user_version = await current_user_acl_version(uid, redis)
            await redis.delete(acl_cache_key(uid, global_version, user_version))
            await redis.incr(user_acl_version_key(uid))
    except Exception:
        logger.warning("[fs_acl] invalidate_user_acl_snapshots failed", exc_info=True)


async def prime_acl_snapshot(user_info: dict[str, Any] | None) -> dict[str, Any]:
    """无请求上下文时（AI 工具调用）用：自己开一个 session 算快照。"""
    user_id = _user_id_of(user_info)
    if user_id is None:
        return {"spaces": {}}
    version = await current_acl_version()
    user_version = await current_user_acl_version(user_id)
    async with AsyncSessionLocal() as session:
        snapshot = await load_acl_snapshot(session, user_info)
    if user_info is not None:
        user_info["fs_acl"] = snapshot
        user_info["_fs_acl_version"] = version
        user_info["_fs_acl_user_version"] = user_version
        user_info["_fs_acl_loaded_at"] = time.monotonic()
    return snapshot


async def refresh_acl_snapshot_if_stale(
    user_info: dict[str, Any] | None,
    *,
    max_age_seconds: float = 15.0,
) -> dict[str, Any]:
    """长会话 AI 工具判定前刷新快照：若版本号变更、尚未加载或超过本地短 TTL 则重拉。"""
    if user_info is None:
        return {"spaces": {}}
    user_id = _user_id_of(user_info)
    if user_id is None:
        return {"spaces": {}}
    existing = user_info.get("fs_acl")
    has_snapshot = isinstance(existing, dict) and "spaces" in existing
    # 外部注入的快照（既没有版本号、也没有加载时间戳）：无法判定新鲜度，
    # 贸然回源重算会把调用方刻意注入的授权视图覆盖成 DB 现状（离线评估、单测、
    # 以及上层已经判定过权限的调用链）。真实链路里 `prime_acl_snapshot` 一定会写
    # 三者中的至少一个，因此不会落进这个分支。
    if (
        has_snapshot
        and user_info.get("_fs_acl_version") is None
        and user_info.get("_fs_acl_user_version") is None
        and not isinstance(user_info.get("_fs_acl_loaded_at"), (int, float))
    ):
        return existing
    try:
        latest_version = await current_acl_version()
    except Exception:
        latest_version = None
    try:
        latest_user_version = await current_user_acl_version(user_id)
    except Exception:
        latest_user_version = None
    loaded_version = user_info.get("_fs_acl_version")
    loaded_user_version = user_info.get("_fs_acl_user_version")
    loaded_at = user_info.get("_fs_acl_loaded_at")
    age_expired = (
        not isinstance(loaded_at, (int, float))
        or (time.monotonic() - float(loaded_at)) >= max_age_seconds
    )
    version_changed = (
        latest_version is not None
        and loaded_version is not None
        and int(latest_version) != int(loaded_version)
    ) or (
        latest_user_version is not None
        and loaded_user_version is not None
        and int(latest_user_version) != int(loaded_user_version)
    )
    if has_snapshot and not version_changed and not age_expired:
        return existing
    return await prime_acl_snapshot(user_info)


async def hydrate_acl_snapshot(db: AsyncSession, user_info: dict[str, Any] | None) -> dict[str, Any]:
    """请求内用：已有就复用，没有就算一次并**原地写回** user_info。

    原地写回是关键——FastAPI 会把同一个 `user_info` dict 传给路由级依赖和端点，
    `fs_access` 的同步判定读的就是这份 dict。同步写入版本号与加载时间戳，
    确保后续长会话中 `refresh_acl_snapshot_if_stale` 能够感知撤权而不误判为外部注入。
    """
    if user_info is None:
        return {"spaces": {}}
    existing = user_info.get("fs_acl")
    if isinstance(existing, dict) and "spaces" in existing:
        return existing
    user_id = _user_id_of(user_info)
    version = None
    user_version = None
    if user_id is not None:
        try:
            version = await current_acl_version()
        except Exception:
            version = None
        try:
            user_version = await current_user_acl_version(user_id)
        except Exception:
            user_version = None
    snapshot = await load_acl_snapshot(db, user_info)
    user_info["fs_acl"] = snapshot
    user_info["_fs_acl_version"] = version
    user_info["_fs_acl_user_version"] = user_version
    user_info["_fs_acl_loaded_at"] = time.monotonic()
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
