"""对 ``app.services.approval.weaver`` 的薄封装。

另一 agent 负责实现 weaver HTTP 客户端；本模块只 import 与调用。
import / 配置失败 → ``WeaverUnavailableError``（领域 API 映射 503）。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Mapping, Optional, Protocol

from app.services.approval.domain.errors import WeaverUnavailableError

logger = logging.getLogger(__name__)


class WeaverClientProtocol(Protocol):
    async def query_pending(self, **kwargs: Any) -> Any: ...

    async def fetch_detail(self, **kwargs: Any) -> Any: ...

    async def approve(self, **kwargs: Any) -> Any: ...

    async def reject(self, **kwargs: Any) -> Any: ...


def _import_weaver() -> Any:
    try:
        import app.services.approval.weaver as weaver_mod

        return weaver_mod
    except Exception as exc:  # noqa: BLE001 — import 链任一层失败均视为不可用
        raise WeaverUnavailableError(
            f"weaver 适配层不可 import: {exc}"
        ) from exc


def build_weaver_client(overrides: dict[str, Any] | None = None) -> WeaverClientProtocol:
    """构造 ``WeaverPortalClient``；缺模块或缺配置 → 503。"""
    weaver = _import_weaver()
    client_cls = getattr(weaver, "WeaverPortalClient", None)
    if client_cls is None:
        raise WeaverUnavailableError("weaver 模块缺少 WeaverPortalClient")

    cfg_err = getattr(weaver, "WeaverConfigError", RuntimeError)
    try:
        if hasattr(client_cls, "from_settings"):
            return client_cls.from_settings(overrides=overrides)
        config_cls = getattr(weaver, "WeaverPortalConfig", None)
        if config_cls is not None:
            cfg = config_cls.from_settings(overrides)
            return client_cls(config=cfg)
        return client_cls()
    except cfg_err as exc:
        raise WeaverUnavailableError(str(exc) or "流程中心未配置") from exc
    except Exception as exc:  # noqa: BLE001
        # 常见：client.py 尚未落地导致 AttributeError / ImportError
        raise WeaverUnavailableError(
            f"无法创建 weaver 客户端: {exc}"
        ) from exc


def resolve_portal_oidc(
    user: Mapping[str, Any] | None = None,
    *,
    authorization: str | None = None,
    authorization_mode: str | None = None,
) -> Any:
    """解析用户级 Portal OIDC。

    优先级：
    1. 请求显式传入的 authorization（如 Header ``OidcAuthorization``）
    2. user 上的 ``portal_oidc`` / ``oidc_authorization``
    3. 环境变量 ``KSYUN_OA_PORTAL_OIDC_AUTH``（联调兜底）

    均无 → ``WeaverUnavailableError``（不静默伪造成功）。
    """
    weaver = _import_weaver()
    headers_cls = getattr(weaver, "PortalOidcHeaders", None)
    if headers_cls is None:
        raise WeaverUnavailableError("weaver 缺少 PortalOidcHeaders")

    auth = (authorization or "").strip()
    mode = (authorization_mode or "public").strip() or "public"

    if not auth and user:
        block = user.get("portal_oidc")
        if isinstance(block, dict):
            auth = str(
                block.get("authorization")
                or block.get("OidcAuthorization")
                or ""
            ).strip()
            mode = str(
                block.get("authorization_mode")
                or block.get("OidcAuthorizationMode")
                or mode
            ).strip() or mode
        if not auth:
            auth = str(
                user.get("oidc_authorization")
                or user.get("OidcAuthorization")
                or ""
            ).strip()

    if not auth:
        auth = str(os.environ.get("KSYUN_OA_PORTAL_OIDC_AUTH") or "").strip()
    if not auth:
        try:
            from app.core.config import settings

            auth = str(getattr(settings, "KSYUN_OA_PORTAL_OIDC_AUTH", "") or "").strip()
            if not (authorization_mode or "").strip():
                mode = str(
                    getattr(settings, "KSYUN_OA_PORTAL_OIDC_MODE", "") or mode
                ).strip() or mode
        except Exception:  # noqa: BLE001
            pass

    if not auth:
        raise WeaverUnavailableError(
            "缺少流程中心个人 OIDC；请配置用户 Portal 凭据或请求头 OidcAuthorization"
        )

    return headers_cls(authorization=auth, authorization_mode=mode)


def user_identifier_from(user: Mapping[str, Any] | None) -> str:
    if not user:
        return ""
    for key in ("user_name", "username", "login_name", "email", "user_id", "id"):
        raw = user.get(key)
        if raw is not None and str(raw).strip():
            return str(raw).strip()
    return ""


async def query_pending(
    client: WeaverClientProtocol,
    *,
    oidc: Any,
    user_identifier: str,
    limit: int = 20,
    offset: int = 0,
    search_key: str | None = None,
    portal_module: int = 1,
) -> Any:
    weaver = _import_weaver()
    query_cls = getattr(weaver, "PendingQuery", None)
    if query_cls is None:
        raise WeaverUnavailableError("weaver 缺少 PendingQuery")
    query = query_cls(
        user_identifier=user_identifier or "unknown",
        limit=max(1, min(limit, 200)),
        offset=max(0, offset),
        search_key=search_key,
        portal_module=portal_module,
    )
    try:
        return await client.query_pending(oidc=oidc, query=query)
    except WeaverUnavailableError:
        raise
    except Exception as exc:  # noqa: BLE001
        cfg_err = getattr(weaver, "WeaverConfigError", type(None))
        oidc_err = getattr(weaver, "PortalOidcMissingError", type(None))
        if cfg_err and isinstance(exc, cfg_err):
            raise WeaverUnavailableError(str(exc)) from exc
        if oidc_err and isinstance(exc, oidc_err):
            raise WeaverUnavailableError(str(exc)) from exc
        logger.warning("weaver query_pending failed: %s", exc)
        raise WeaverUnavailableError(f"流程中心待办查询失败: {exc}") from exc


async def fetch_detail(
    client: WeaverClientProtocol,
    *,
    oidc: Any,
    request_id: str,
    category: str = "pulsar",
) -> Any:
    weaver = _import_weaver()
    try:
        return await client.fetch_detail(
            oidc=oidc,
            request_id=request_id,
            category=category,
        )
    except Exception as exc:  # noqa: BLE001
        cfg_err = getattr(weaver, "WeaverConfigError", type(None))
        if cfg_err and isinstance(exc, cfg_err):
            raise WeaverUnavailableError(str(exc)) from exc
        # 业务 404 由上层根据 errno / 文案判断
        raise


async def submit_action(
    client: WeaverClientProtocol,
    *,
    oidc: Any,
    action: str,
    request_id: str,
    user_identifier: str,
    comment: str = "",
    business_key: str = "",
    sys_code: str = "",
    workflow_name: str = "",
    mobile_wflow_url: str = "",
    reject_node_id: str = "",
    main_data: list[dict[str, Any]] | None = None,
) -> Any:
    weaver = _import_weaver()
    action_norm = (action or "").strip().lower()
    try:
        if action_norm == "approve":
            if not hasattr(client, "approve"):
                raise WeaverUnavailableError("weaver 客户端无 approve 能力")
            req_cls = getattr(weaver, "ApproveRequest", None)
            if req_cls is None:
                raise WeaverUnavailableError("weaver 缺少 ApproveRequest")
            req_kwargs: dict[str, Any] = {
                "request_id": request_id,
                "user_identifier": user_identifier,
                "comment": comment or "同意",
                "business_key": business_key or request_id,
                "sys_code": sys_code,
                "workflow_name": workflow_name,
                "mobile_wflow_url": mobile_wflow_url,
            }
            if main_data:
                req_kwargs["main_data"] = list(main_data)
            req = req_cls(**req_kwargs)
            return await client.approve(oidc=oidc, request=req)

        if action_norm in {"reject", "return"}:
            if not hasattr(client, "reject"):
                raise WeaverUnavailableError("weaver 客户端无 reject 能力")
            req_cls = getattr(weaver, "RejectRequest", None)
            if req_cls is None:
                raise WeaverUnavailableError("weaver 缺少 RejectRequest")
            req = req_cls(
                request_id=request_id,
                user_identifier=user_identifier,
                reason=comment or ("退回" if action_norm == "return" else "驳回"),
                business_key=business_key or request_id,
                sys_code=sys_code,
                workflow_name=workflow_name,
                mobile_wflow_url=mobile_wflow_url,
                reject_node_id=reject_node_id,
            )
            return await client.reject(oidc=oidc, request=req)

        raise WeaverUnavailableError(f"不支持的 submit action: {action}")
    except WeaverUnavailableError:
        raise
    except Exception as exc:  # noqa: BLE001
        cfg_err = getattr(weaver, "WeaverConfigError", type(None))
        if cfg_err and isinstance(exc, cfg_err):
            raise WeaverUnavailableError(str(exc)) from exc
        raise WeaverUnavailableError(f"流程中心提交失败: {exc}") from exc
