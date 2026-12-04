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

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm import AsyncSessionLocal
from app.core.redis import get_redis
from app.models.department import Department, UserDepartment
from app.models.fs_share import (
    PERMISSION_WRITE,
    SPACE_STATUS_ENABLED,
    FsShareGrant,
    FsShareSpace,
)
from app.models.permission import UserRoleRelation
from app.services.fs_share_policy import expand_grants

logger = logging.getLogger(__name__)

FS_ACL_CACHE_PREFIX = "fs:acl:"
FS_ACL_CACHE_TTL_SECONDS = 60


def acl_cache_key(user_id: int | str) -> str:
    return f"{FS_ACL_CACHE_PREFIX}{user_id}"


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

    role_rows = (
        await db.execute(select(UserRoleRelation.role_id).where(UserRoleRelation.user_id == user_id))
    ).all()
    role_ids = {int(role_id) for (role_id,) in role_rows}
    return dept_paths, dept_path_by_id, role_ids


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
            # 全打不开），退化成「这个空间不给他任何权限」，其余空间照常。
            logger.warning(
                "[fs_acl] 空间 %s 的授权行非法，已跳过该空间", space.id, exc_info=True
            )
            continue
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

    key = acl_cache_key(user_id)
    try:
        redis = await get_redis()
    except Exception:
        redis = None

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


async def invalidate_acl_snapshot(user_ids: Iterable[int | None]) -> None:
    """授权变更后主动失效，避免「加了权限以为没生效、反复刷新」。"""
    keys = [acl_cache_key(uid) for uid in user_ids if uid not in (None, "")]
    if not keys:
        return
    try:
        redis = await get_redis()
    except Exception:
        return
    if redis is None:
        return
    try:
        await redis.delete(*keys)
    except Exception:
        logger.warning("[fs_acl] invalidate failed: %s", keys, exc_info=True)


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
