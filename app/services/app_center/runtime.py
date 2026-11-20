"""应用运行门禁：可信 app_id + 登录用户 + 运行停用（ADR §8.3 P0-0b）。

Phase 0 最小实现：登录即可调清单内且 runtime_enabled 的 App。
完整可见/可开权限码与运营后台属 Phase 1。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

from app.services.app_center.catalog import (
    APP_CENTER_OPEN_PERM,
    AppRecord,
    get_app_record,
    open_permission_code,
)


@dataclass(frozen=True)
class AppCenterGateError(Exception):
    """门禁失败；code 供 API 与前端区分。"""

    code: str
    message: str
    http_status: int = 403

    def __str__(self) -> str:  # pragma: no cover - 调试用
        return f"{self.code}: {self.message}"


def _user_id(user: Optional[Mapping[str, Any]]) -> Optional[str]:
    if not user:
        return None
    for key in ("user_id", "id", "u_id"):
        value = user.get(key)
        if value is None or value == "":
            continue
        # 事件路径曾用 0 蒙混；人用身份也不接受 0
        if value == 0 or value == "0":
            continue
        return str(value)
    return None


def assert_app_callable(
    user: Optional[Mapping[str, Any]],
    app_id: str,
    *,
    require_agent_binding: bool = False,
) -> AppRecord:
    """校验「该用户可否对该 app_id 发起新执行」。

    Raises:
        AppCenterGateError: unknown_app / unauthenticated / runtime_disabled / agent_unbound
    """
    record = get_app_record(app_id)
    if record is None:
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

    if not record.runtime_enabled:
        raise AppCenterGateError(
            code="runtime_disabled",
            message="应用已运行停用，拒绝新执行",
            http_status=403,
        )

    # D5 最小：若用户上下文带了 permissions，则要求 open 权限码之一；
    # 未带 permissions（旧调用方）保持「登录即可」以免打断现有联调。
    perms = user.get("permissions") if isinstance(user, Mapping) else None
    if isinstance(perms, (list, set, tuple, frozenset)):
        perm_set = {str(p) for p in perms}
        needed = {APP_CENTER_OPEN_PERM, open_permission_code(app_id)}
        if perm_set and not (perm_set & needed) and "admin" not in {
            str(user.get("role") or "").lower()
        }:
            raise AppCenterGateError(
                code="open_denied",
                message="缺少应用打开权限",
                http_status=403,
            )

    if require_agent_binding and not (record.bound_agent_id or "").strip():
        raise AppCenterGateError(
            code="agent_unbound",
            message="应用未绑定已发布 Agent，无法走通道②",
            http_status=409,
        )

    return record


def describe_app_for_user(
    user: Optional[Mapping[str, Any]],
    app_id: str,
) -> Dict[str, Any]:
    """返回应用描述 + 当前用户是否可调用（不抛；供 GET 详情）。"""
    record = get_app_record(app_id)
    if record is None:
        raise AppCenterGateError(
            code="unknown_app",
            message="应用不存在或未登记",
            http_status=404,
        )
    callable_ok = True
    gate_code: Optional[str] = None
    try:
        assert_app_callable(user, app_id, require_agent_binding=False)
    except AppCenterGateError as err:
        callable_ok = False
        gate_code = err.code
    return {
        "app_id": record.app_id,
        "name": record.name,
        "path": record.path,
        "runtime_enabled": record.runtime_enabled,
        "bound_agent_id": record.bound_agent_id,
        "callable": callable_ok,
        "gate_code": gate_code,
    }
