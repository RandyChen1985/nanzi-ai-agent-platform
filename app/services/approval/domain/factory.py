"""智能审批领域单例工厂（``SMART_APPROVAL_BACKEND`` 开关）。"""

from __future__ import annotations

import os
from typing import Optional

from app.services.approval.domain.service import SmartApprovalDomainService
from app.services.approval.domain.stub import ApprovalDomainService

_ENV = "SMART_APPROVAL_BACKEND"
_BACKENDS = frozenset({"auto", "weaver", "stub"})
_DEFAULT = "auto"


def approval_backend() -> str:
    """``auto``（默认）| ``weaver`` | ``stub``。

    - ``auto``：优先 weaver；``WeaverUnavailableError`` 时回退 stub（``source: fixture`` +
      ``backend_fallback: stub``）
    - ``weaver``：只走 ``SmartApprovalDomainService``；缺配置/OIDC → 503
    - ``stub``：只走内存 fixture（picc 无 OA 联调）
    """
    raw = (os.environ.get(_ENV) or _DEFAULT).strip().lower()
    if raw not in _BACKENDS:
        return _DEFAULT
    return raw


def uses_weaver_backend() -> bool:
    """``auto`` / ``weaver`` 走 Portal 路径（``auto`` 失败可回退 stub）。"""
    return approval_backend() in {"auto", "weaver"}


_STUB: Optional[ApprovalDomainService] = None
_WEAVER: Optional[SmartApprovalDomainService] = None
_WEAVER_TEST_OVERRIDE: Optional[SmartApprovalDomainService] = None


def get_approval_domain() -> ApprovalDomainService:
    """内存 fixture stub（与 ``SMART_APPROVAL_BACKEND`` 无关，供直连单测）。"""
    global _STUB
    if _STUB is None:
        _STUB = ApprovalDomainService()
    return _STUB


def get_smart_approval_service() -> SmartApprovalDomainService:
    """泛微编排服务；测试可用 ``set_smart_approval_service_for_tests`` 注入 mock。"""
    global _WEAVER
    if _WEAVER_TEST_OVERRIDE is not None:
        return _WEAVER_TEST_OVERRIDE
    if _WEAVER is None:
        _WEAVER = SmartApprovalDomainService()
    return _WEAVER


def set_smart_approval_service_for_tests(
    service: Optional[SmartApprovalDomainService],
) -> None:
    global _WEAVER_TEST_OVERRIDE, _WEAVER
    _WEAVER_TEST_OVERRIDE = service
    _WEAVER = None


def reset_approval_domain_for_tests() -> None:
    global _STUB, _WEAVER, _WEAVER_TEST_OVERRIDE
    _STUB = ApprovalDomainService()
    _WEAVER = None
    _WEAVER_TEST_OVERRIDE = None
    try:
        from app.services.approval.domain.writeback import reset_writebacks_for_tests

        reset_writebacks_for_tests()
    except Exception:  # noqa: BLE001 — 测试清理尽力而为
        pass
