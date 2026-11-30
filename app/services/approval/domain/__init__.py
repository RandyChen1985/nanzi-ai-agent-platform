"""智能审批领域编排。

环境变量 ``SMART_APPROVAL_BACKEND``：

- **auto**（默认）：优先 ``SmartApprovalDomainService`` + 泛微 Portal；
  ``WeaverUnavailableError`` 时回退内存 fixture（``source: fixture``，并带
  ``backend_fallback: stub``）
- **weaver**：只走泛微；缺配置/OIDC → 503 ``weaver_unavailable``
- **stub**：只走内存 fixture（picc 无 OA 即可联调）

HTTP 层见 ``app.api.portal.endpoints.smart_approval``；直连内存 stub 用
``get_approval_domain()``。
"""

from __future__ import annotations

from app.services.approval.domain.errors import (
    ApprovalDomainError as PackageApprovalDomainError,
    CaseNotFoundError,
    NotImplementedDomainError,
    UncsUnconfirmedError,
    WeaverUnavailableError,
    WritebackNotFoundError,
    WritebackRunningError,
)
from app.services.approval.domain.service import (
    SmartApprovalDomainService,
    default_service,
)
from app.services.approval.domain.factory import (
    approval_backend,
    get_approval_domain,
    get_smart_approval_service,
    reset_approval_domain_for_tests,
    set_smart_approval_service_for_tests,
    uses_weaver_backend,
)
from app.services.approval.domain.writeback import (
    reset_writebacks_for_tests,
)
from app.services.approval.domain.stub import INBOX_ROLES, ApprovalDomainService
from app.services.approval.errors import ApprovalDomainError

__all__ = [
    "INBOX_ROLES",
    "ApprovalDomainError",
    "ApprovalDomainService",
    "CaseNotFoundError",
    "NotImplementedDomainError",
    "PackageApprovalDomainError",
    "SmartApprovalDomainService",
    "UncsUnconfirmedError",
    "WeaverUnavailableError",
    "WritebackNotFoundError",
    "WritebackRunningError",
    "approval_backend",
    "default_service",
    "get_approval_domain",
    "get_smart_approval_service",
    "reset_approval_domain_for_tests",
    "reset_writebacks_for_tests",
    "set_smart_approval_service_for_tests",
    "uses_weaver_backend",
]
