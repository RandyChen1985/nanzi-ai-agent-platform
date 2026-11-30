"""泛微流程中心 Portal 适配层（自 Mozi portal_workflow 模式移植，非运行时调 Mozi）。

用法::

    from app.services.approval.weaver import (
        ApproveRequest,
        PendingQuery,
        PortalOidcHeaders,
        query_pending,
        fetch_detail,
        approve,
        reject,
    )

    oidc = PortalOidcHeaders(authorization="Bearer <id_token>", authorization_mode="public")
    pending = await query_pending(oidc=oidc, query=PendingQuery(user_identifier="alice"))

也可使用 ``WeaverPortalClient.from_settings()``。环境变量见 ``config`` 模块 docstring。
"""

from __future__ import annotations

from app.services.approval.weaver.config import WeaverPortalConfig, load_config
from app.services.approval.weaver.constants import (
    API_KEY_APPROVE,
    API_KEY_DETAIL,
    API_KEY_REJECT,
    API_KEY_TODO_LIST,
)
from app.services.approval.weaver.errors import (
    PortalFormRequiredError,
    PortalFormWriteError,
    PortalWorkflowError,
    WeaverConfigError,
)
from app.services.approval.weaver.normalize import record_to_pending_item
from app.services.approval.weaver.oidc import (
    OIDC_KEY_AUTH,
    OIDC_KEY_MODE,
    PORTAL_OIDC_MODE_DEFAULT,
    PortalOidcHeaders,
    PortalOidcMissingError,
    require_portal_oidc,
)
from app.services.approval.weaver.portal_client import (
    WeaverPortalClient,
    approve,
    assert_portal_success,
    fetch_detail,
    query_pending,
    reject,
)
from app.services.approval.weaver.sso import (
    PortalSsoError,
    build_authorized_open_url,
    build_oa_sso_document_url,
    fetch_oa_sso_token,
)
from app.services.approval.weaver.types import (
    ApproveRequest,
    ApproveResult,
    PendingItem,
    PendingQuery,
    PendingResult,
    RecordDetail,
    RejectRequest,
    RejectResult,
)

__all__ = [
    "API_KEY_APPROVE",
    "API_KEY_DETAIL",
    "API_KEY_REJECT",
    "API_KEY_TODO_LIST",
    "ApproveRequest",
    "ApproveResult",
    "OIDC_KEY_AUTH",
    "OIDC_KEY_MODE",
    "PORTAL_OIDC_MODE_DEFAULT",
    "PendingItem",
    "PendingQuery",
    "PendingResult",
    "PortalFormRequiredError",
    "PortalFormWriteError",
    "PortalOidcHeaders",
    "PortalOidcMissingError",
    "PortalWorkflowError",
    "RecordDetail",
    "RejectRequest",
    "RejectResult",
    "WeaverConfigError",
    "WeaverPortalClient",
    "WeaverPortalConfig",
    "PortalSsoError",
    "approve",
    "assert_portal_success",
    "build_authorized_open_url",
    "build_oa_sso_document_url",
    "fetch_detail",
    "fetch_oa_sso_token",
    "load_config",
    "query_pending",
    "record_to_pending_item",
    "reject",
    "require_portal_oidc",
]
