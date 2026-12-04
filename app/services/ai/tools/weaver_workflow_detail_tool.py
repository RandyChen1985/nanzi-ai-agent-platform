"""泛微流程详情取数工具：按 requestId 拉任意流程单据（出差/报销/… 同一入口）。"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from app.services.ai.tools.tool_compat import tool

logger = logging.getLogger(__name__)

#: 凭据中心约定 key（结构化 JSON，含 OidcAuthorization）
DEFAULT_PORTAL_OIDC_SECRET_KEY = "oa-portal-oidc"


def _result_shell(
    *,
    ok: bool,
    detail: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": ok}
    if detail is not None:
        out["detail"] = detail
    if error:
        out["error"] = error
    return out


def _record_detail_to_dict(record: Any) -> dict[str, Any]:
    submitted = getattr(record, "submitted_at", None)
    fields = dict(getattr(record, "fields", None) or {})
    # 门户偶发带 workflowId；有则透出，无则不强行写死业务线
    workflow_id = (
        fields.get("workflowId")
        or fields.get("workflow_id")
        or getattr(record, "workflow_id", None)
    )
    out: dict[str, Any] = {
        "request_id": str(getattr(record, "request_id", "") or ""),
        "title": str(getattr(record, "title", "") or ""),
        "category": str(getattr(record, "category", "") or ""),
        "category_label": str(getattr(record, "category_label", "") or ""),
        "status": str(getattr(record, "status", "") or ""),
        "status_label": str(getattr(record, "status_label", "") or ""),
        "applicant_name": str(getattr(record, "applicant_name", "") or ""),
        "applicant_id": str(getattr(record, "applicant_id", "") or ""),
        "submitted_at": (
            submitted.isoformat()
            if isinstance(submitted, datetime)
            else str(submitted or "")
        ),
        "fields": fields,
        "approval_trail": list(getattr(record, "approval_trail", None) or []),
        "attachments": list(getattr(record, "attachments", None) or []),
        "external_url": getattr(record, "external_url", None),
    }
    if workflow_id is not None and str(workflow_id).strip():
        out["workflow_id"] = str(workflow_id).strip()
    return out


def _pick_oidc_from_plain(plain: str) -> tuple[str, str]:
    text = (plain or "").strip()
    if not text:
        return "", "public"
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return text, "public"
        if isinstance(data, dict):
            auth = str(
                data.get("OidcAuthorization")
                or data.get("authorization")
                or data.get("oidc_authorization")
                or data.get("token")
                or ""
            ).strip()
            mode = str(
                data.get("OidcAuthorizationMode")
                or data.get("authorization_mode")
                or data.get("mode")
                or "public"
            ).strip() or "public"
            return auth, mode
    return text, "public"


async def _resolve_oidc_via_credentials(
    *,
    user_id: str,
    agent_id: str,
    secret_key: str,
) -> tuple[str, str] | None:
    """从凭据中心取 Portal OIDC：先 Agent 绑定槽位，再按约定 secret_key。"""
    from app.services.secrets.policy import (
        CONSUMER_AGENT,
        SCENE_AGENT,
        SCENE_API_TOOL,
    )
    from app.services.secrets.resolver import secret_resolver

    for slot in ("OidcAuthorization", "header:OidcAuthorization", "oidc_authorization"):
        try:
            result = await secret_resolver.resolve(
                user_id=str(user_id),
                scene=SCENE_AGENT,
                consumer_type=CONSUMER_AGENT,
                consumer_id=str(agent_id),
                slot=slot,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("resolve agent oidc slot=%s failed: %s", slot, exc)
            continue
        if result.ok and result.value is not None:
            plain = result.value.reveal()
            if getattr(result, "value_path", None):
                from app.services.secrets.injection import _apply_value_path

                picked = _apply_value_path(
                    plain,
                    result.value_path,
                    slot=slot,
                    denials={},
                    value_format=getattr(result, "value_format", "") or "",
                )
                if picked is not None:
                    plain = str(picked)
            auth, mode = _pick_oidc_from_plain(str(plain))
            if auth:
                return auth, mode

    for scene in (SCENE_AGENT, SCENE_API_TOOL):
        try:
            result = await secret_resolver.resolve_by_key(
                user_id=str(user_id),
                secret_key=secret_key,
                scene=scene,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("resolve_by_key %s scene=%s failed: %s", secret_key, scene, exc)
            continue
        if result.ok and result.value is not None:
            auth, mode = _pick_oidc_from_plain(result.value.reveal())
            if auth:
                return auth, mode
    return None


async def _resolve_portal_oidc_for_tool(*, secret_key: str) -> Any:
    from app.core.context import get_current_agent_context
    from app.services.approval.domain import weaver_gateway as gateway
    from app.utils.context import current_user_info

    ctx = get_current_agent_context()
    user_info = current_user_info.get() or {}
    user_id = None
    if ctx and ctx.user_id is not None:
        user_id = str(ctx.user_id)
    if not user_id:
        user_id = str(user_info.get("user_id") or user_info.get("id") or "").strip() or None
    agent_id = str((ctx.agent_id if ctx else None) or "").strip() or "unknown-agent"

    if user_id:
        cred = await _resolve_oidc_via_credentials(
            user_id=user_id,
            agent_id=agent_id,
            secret_key=secret_key,
        )
        if cred:
            auth, mode = cred
            return gateway.resolve_portal_oidc(
                user_info,
                authorization=auth,
                authorization_mode=mode,
            )

    if user_info.get("internal_precheck"):
        from app.services.approval.domain.errors import WeaverUnavailableError

        raise WeaverUnavailableError(
            "内部预审只使用执行人已绑定的流程中心身份"
        )

    return gateway.resolve_portal_oidc(user_info)


@tool
async def get_weaver_workflow_detail(
    request_id: str,
    secret_key: str = DEFAULT_PORTAL_OIDC_SECRET_KEY,
) -> str:
    """
    按 requestId（business_key）拉取泛微/流程中心任意流程单据详情。

    出差、报销等业务线共用本工具：换不同 request_id 即拿到对应单据的 fields /
    approval_trail。身份鉴权走平台身份凭据（凭据中心绑到当前智能体，或约定 key
    ``oa-portal-oidc``）。

    Args:
        request_id: 流程工单号 / business_key，须从待办或详情复制，不要用流程目录 ID。
        secret_key: 可选，覆盖默认 Portal OIDC 凭据 key。
    """
    rid = str(request_id or "").strip()
    if not rid:
        return json.dumps(
            _result_shell(ok=False, error="request_id 不能为空"),
            ensure_ascii=False,
        )
    key = str(secret_key or DEFAULT_PORTAL_OIDC_SECRET_KEY).strip() or DEFAULT_PORTAL_OIDC_SECRET_KEY

    try:
        from app.services.approval.domain import weaver_gateway as gateway

        oidc = await _resolve_portal_oidc_for_tool(secret_key=key)
        client = gateway.build_weaver_client()
        record = await gateway.fetch_detail(client, oidc=oidc, request_id=rid)
        detail = _record_detail_to_dict(record)
        return json.dumps(_result_shell(ok=True, detail=detail), ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "get_weaver_workflow_detail failed request_id=%s: %s", rid, exc, exc_info=True
        )
        return json.dumps(
            _result_shell(ok=False, error=str(exc)),
            ensure_ascii=False,
        )
