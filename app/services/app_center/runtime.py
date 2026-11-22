"""应用运行门禁：可信 app_id + 登录用户 + 运行停用 + 可开权限。

Phase 0/A：登录 + 登记表 + runtime；非 admin 在带 permissions（或 API 侧 enrich）时
须具备 ``element:app_center:open`` / ``…:open:{app_id}``。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Set

from app.services.app_center.catalog import (
    APP_CENTER_OPEN_PERM,
    AppRecord,
    ensure_runtime_overrides_loaded,
    get_app_record,
    get_app_record_from_db,
    open_permission_code,
)
from app.services.app_center.status_badge import compute_status_badge

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AppCenterGateError(Exception):
    """门禁失败；code 供 API 与前端区分。"""

    code: str
    message: str
    http_status: int = 403

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.code}: {self.message}"


def _user_id(user: Optional[Mapping[str, Any]]) -> Optional[str]:
    if not user:
        return None
    for key in ("user_id", "id", "u_id"):
        value = user.get(key)
        if value is None or value == "":
            continue
        if value == 0 or value == "0":
            continue
        return str(value)
    return None


def _is_admin(user: Mapping[str, Any]) -> bool:
    return str(user.get("role") or "").lower() == "admin"


def _perm_set(user: Mapping[str, Any]) -> Optional[Set[str]]:
    perms = user.get("permissions")
    if isinstance(perms, Mapping):
        # auth/me 形状：{ menus: [], elements: [] }
        collected: Set[str] = set()
        for key in ("elements", "menus"):
            raw = perms.get(key)
            if isinstance(raw, (list, set, tuple, frozenset)):
                collected.update(str(p) for p in raw)
        return collected
    if isinstance(perms, (list, set, tuple, frozenset)):
        return {str(p) for p in perms}
    return None


def user_can_open_app(user: Optional[Mapping[str, Any]], app_id: str) -> bool:
    """目录「可开」判定：admin 恒真；无 permissions 字段时不拦（兼容）；有则须 open 码。"""
    if not user:
        return False
    if _is_admin(user):
        return True
    perm_set = _perm_set(user)
    if perm_set is None:
        return True
    needed = {APP_CENTER_OPEN_PERM, open_permission_code(app_id)}
    return bool(perm_set & needed)


def assert_app_callable(
    user: Optional[Mapping[str, Any]],
    app_id: str,
    *,
    require_agent_binding: bool = False,
    record: Optional[AppRecord] = None,
) -> AppRecord:
    """校验「该用户可否对该 app_id 发起新执行」。

    Raises:
        AppCenterGateError: unknown_app / unauthenticated / runtime_disabled /
            open_denied / agent_unbound
    """
    resolved = record if record is not None else get_app_record(app_id)
    if resolved is None:
        raise AppCenterGateError(
            code="unknown_app",
            message="应用不存在或未登记",
            http_status=404,
        )

    if _user_id(user) is None:
        raise AppCenterGateError(
            code="unauthenticated",
            message="需要登录后才能调用应用",
            http_status=401,
        )
    assert user is not None

    if not resolved.runtime_enabled:
        raise AppCenterGateError(
            code="runtime_disabled",
            message="应用已运行停用，拒绝新执行",
            http_status=403,
        )

    if not _is_admin(user):
        perm_set = _perm_set(user)
        # permissions 缺省（单测 / 未 enrich）→ 不拦；API 路径会 enrich 成 list
        if perm_set is not None:
            needed = {APP_CENTER_OPEN_PERM, open_permission_code(app_id)}
            if not (perm_set & needed):
                raise AppCenterGateError(
                    code="open_denied",
                    message="缺少应用打开权限",
                    http_status=403,
                )

    if require_agent_binding and not (resolved.bound_agent_id or "").strip():
        raise AppCenterGateError(
            code="agent_unbound",
            message="应用未绑定已发布 Agent，无法走通道②",
            http_status=409,
        )

    return resolved


async def enrich_user_app_permissions(
    user: Optional[Mapping[str, Any]],
) -> Optional[Dict[str, Any]]:
    """为门禁补全 permissions（elements+menus）；admin 不查库。"""
    if not user:
        return None
    out = dict(user)
    if _is_admin(out):
        return out
    if "permissions" in out and out["permissions"] is not None:
        return out
    uid = _user_id(out)
    if uid is None:
        return out
    try:
        from app.core.orm import AsyncSessionLocal
        from app.services.permission_service import PermissionService

        async with AsyncSessionLocal() as db:
            svc = PermissionService(db)
            resp = await svc.get_user_permissions(int(uid))
            elements = list(resp.permissions.elements or [])
            menus = list(resp.permissions.menus or [])
            out["permissions"] = elements + menus
    except Exception as exc:  # noqa: BLE001
        # I5：基础设施抖动不得放大为全站 open_denied；缺省 permissions → 门禁不拦
        logger.warning("app_center enrich permissions failed, falling back to no-block: %s", exc)
    return out


async def assert_app_callable_async(
    user: Optional[Mapping[str, Any]],
    app_id: str,
    *,
    require_agent_binding: bool = False,
) -> AppRecord:
    """API 入口：enrich 权限 + 每次读库门禁（多实例一致）。"""
    await ensure_runtime_overrides_loaded()
    enriched = await enrich_user_app_permissions(user)
    record = await get_app_record_from_db(app_id)
    return assert_app_callable(
        enriched,
        app_id,
        require_agent_binding=require_agent_binding,
        record=record,
    )


def describe_app_for_user(
    user: Optional[Mapping[str, Any]],
    app_id: str,
    *,
    record: Optional[AppRecord] = None,
) -> Dict[str, Any]:
    """返回应用描述 + 当前用户是否可调用（不抛；供 GET 详情）。"""
    resolved = record if record is not None else get_app_record(app_id)
    if resolved is None:
        raise AppCenterGateError(
            code="unknown_app",
            message="应用不存在或未登记",
            http_status=404,
        )
    callable_ok = True
    gate_code: Optional[str] = None
    try:
        assert_app_callable(user, app_id, require_agent_binding=False, record=resolved)
    except AppCenterGateError as err:
        callable_ok = False
        gate_code = err.code
    badge = compute_status_badge(resolved)
    return {
        "app_id": resolved.app_id,
        "name": resolved.name,
        "path": resolved.path,
        "runtime_enabled": resolved.runtime_enabled,
        "bound_agent_id": resolved.bound_agent_id,
        "callable": callable_ok,
        "gate_code": gate_code,
        "open_permission": open_permission_code(app_id),
        "status_badge": badge,
        "listing_status": resolved.listing_status,
    }


async def describe_app_for_user_async(
    user: Optional[Mapping[str, Any]],
    app_id: str,
) -> Dict[str, Any]:
    await ensure_runtime_overrides_loaded()
    enriched = await enrich_user_app_permissions(user)
    record = await get_app_record_from_db(app_id)
    return describe_app_for_user(enriched, app_id, record=record)
