"""流程中心 Pulsar Portal HTTP 客户端（自 Mozi portal_workflow 移植）。

成功：errno === 10000；表单必填未填：errno === 66668。
鉴权：Header Authorization(ESB) + OidcAuthorization + OidcAuthorizationMode；
详情另加 AppId / Sign / Timestamp。

禁止在生产路径伪造成功 Weaver 响应；上游失败如实抛错或返回 success=False。
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

from app.services.approval.weaver.config import WeaverPortalConfig
from app.services.approval.weaver.constants import (
    API_KEY_APPROVE,
    API_KEY_DETAIL,
    API_KEY_REJECT,
    API_KEY_TODO_LIST,
    PORTAL_API_KEYS_ESB_AUTHORIZATION,
    PORTAL_ERRNO_CLIENT,
    PORTAL_ERRNO_FORM_REQUIRED,
    PORTAL_ERRNO_SUCCESS,
    PORTAL_ERRNO_TRANSPORT,
    PORTAL_ERRNO_UNAUTHORIZED,
)
from app.services.approval.weaver.errors import (
    PortalFormRequiredError,
    PortalFormWriteError,
    PortalWorkflowError,
    WeaverConfigError,
)
from app.services.approval.weaver.form_write import (
    normalize_detail_data,
    normalize_is_submit_direct,
    normalize_main_data,
    normalize_reject_node_id,
    parse_form_required_fields,
)
from app.services.approval.weaver.mapping import (
    detail_payload_is_empty,
    pick,
    portal_detail_to_record_detail,
    record_to_pending_item,
)
from app.services.approval.weaver.oidc import PortalOidcHeaders
from app.services.approval.weaver.types import (
    ApproveRequest,
    ApproveResult,
    PendingQuery,
    PendingResult,
    RecordDetail,
    RejectRequest,
    RejectResult,
)

logger = logging.getLogger(__name__)

__all__ = [
    "API_KEY_APPROVE",
    "API_KEY_DETAIL",
    "API_KEY_REJECT",
    "API_KEY_TODO_LIST",
    "WeaverPortalClient",
    "assert_portal_success",
    "write_todo_host_mismatch",
]


_TOKEN_RE = re.compile(
    r"(token|access[_ -]?token|auth[_ -]?token|令牌|授权码|Token)"
    r"\s*[：:=]\s*['\"]?([a-zA-Z0-9_\-\.]{8,})",
    re.IGNORECASE,
)
_JWT_RE = re.compile(r"eyJ[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}\.[a-zA-Z0-9_-]{10,}")
_BEARER_RE = re.compile(r"\bbearer\s+([a-zA-Z0-9_\-\.~+/=]{8,})", re.IGNORECASE)


def redact(text: str) -> str:
    """日志 / 异常文案脱敏（轻量本地实现，避免依赖 Mozi）。"""
    if not text:
        return text
    out = _BEARER_RE.sub("Bearer ***REDACTED***", text)
    out = _TOKEN_RE.sub(r"\1：***REDACTED***", out)
    out = _JWT_RE.sub("***JWT***", out)
    return out


def _parse_portal_errno(resp: dict[str, Any]) -> tuple[int, str]:
    errno_raw = resp.get("errno")
    try:
        errno = int(errno_raw)
    except (TypeError, ValueError):
        errno = -1
    errmsg = str(redact(str(resp.get("errmsg") or resp.get("message") or "")))
    return errno, errmsg


def assert_portal_success(resp: dict[str, Any]) -> dict[str, Any]:
    """解析 Portal 响应；成功返回 data 字典（非 dict 时返回 {}）。"""
    errno, errmsg = _parse_portal_errno(resp)
    if errno == PORTAL_ERRNO_SUCCESS:
        data = resp.get("data")
        return data if isinstance(data, dict) else {}
    if errno == PORTAL_ERRNO_FORM_REQUIRED:
        raise PortalFormRequiredError(errno, errmsg or "表单有必填项，无法审批")
    raise PortalWorkflowError(errno, errmsg or "portal request failed")


def _redact_bearer(value: str) -> str:
    text = value.strip()
    if not text:
        return ""
    scheme = "Bearer " if text.lower().startswith("bearer ") else ""
    raw_length = len(text[7:].strip()) if scheme else len(text)
    return f"{scheme}***REDACTED***(len={raw_length})"


def _headers_for_log(headers: dict[str, str]) -> dict[str, str]:
    out = dict(headers)
    for key in ("Authorization", "OidcAuthorization", "AppId", "Sign"):
        if key in out:
            out[key] = _redact_bearer(out[key])
    return out


def looks_like_jwt(authorization: str) -> bool:
    raw = authorization.strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    return len(raw) > 20 and raw.count(".") >= 2


def _esb_bearer(auth_token: str) -> str:
    return auth_token if auth_token.lower().startswith("bearer ") else f"Bearer {auth_token}"


def resolve_portal_authorization(
    *,
    mode: str,
    oidc: PortalOidcHeaders,
    auth_token: str,
) -> tuple[str, str]:
    """返回 (Authorization 头值, 实际使用的 mode: esb | oidc)。"""
    mode_l = (mode or "esb").strip().lower()
    tok = auth_token.strip()

    if mode_l in ("esb", "esb_dual", "esb_only"):
        if not tok:
            raise PortalWorkflowError(
                PORTAL_ERRNO_UNAUTHORIZED,
                "流程中心 ESB auth_token 未配置；Authorization 不能使用 OIDC id_token（长度超限）",
            )
        if looks_like_jwt(_esb_bearer(tok)):
            raise PortalWorkflowError(
                PORTAL_ERRNO_UNAUTHORIZED,
                "auth_token 疑似填入了 OIDC id_token，请改为 KSYUN_OA_AUTH_TOKEN（ESB 短授权码）",
            )
        return _esb_bearer(tok), "esb"

    if mode_l in ("oidc", "oidc_primary", "oidc_sync") and looks_like_jwt(oidc.authorization):
        return oidc.authorization, "oidc"
    if tok:
        return _esb_bearer(tok), "esb"
    return oidc.authorization, "oidc"


def _portal_url_host(url: str) -> str:
    return urlparse((url or "").strip()).netloc.lower()


def write_todo_host_mismatch(todo_url: str, write_url: str) -> tuple[str, str] | None:
    """待办与同意/驳回必须落在同一 Portal 主机。"""
    todo_host = _portal_url_host(todo_url)
    write_host = _portal_url_host(write_url)
    if todo_host and write_host and todo_host != write_host:
        return todo_host, write_host
    return None


def portal_pcc_signature_headers(
    *,
    app_id: str,
    app_secret: str,
    timestamp: str | None = None,
) -> dict[str, str]:
    ts = timestamp or str(int(time.time() * 1000))
    sign = hashlib.md5(f"{app_secret}{ts}".encode()).hexdigest()
    return {
        "Content-Type": "application/json",
        "AppId": app_id,
        "Sign": sign,
        "Timestamp": ts,
    }


def _humanize_portal_program_exception(errmsg: str) -> str:
    if "不在同一环境" in errmsg:
        return errmsg
    if "未授权访问" in errmsg:
        return (
            "流程中心拒绝该应用授权访问同意/驳回接口。"
            "常见原因：写接口仍指向测试环境、或 ESB 授权码未开通 pulsarWorkflowSubmit/Reject。"
            f"（原文：{errmsg}）"
        )
    if "程序异常" in errmsg:
        return (
            "流程中心拒绝该笔操作（程序异常）。常见原因：当前用户不是该单的实际审批人、"
            "节点已被他人处理、或该单在源系统中需要先填表单。请到「详情」中确认。"
            f"（原文：{errmsg}）"
        )
    return errmsg


def _form_required_result_fields(errmsg: str) -> tuple[bool, tuple[str, ...]]:
    fields = parse_form_required_fields(errmsg)
    return True, fields


class WeaverPortalClient:
    """泛微流程中心 Portal 读写客户端。"""

    def __init__(
        self,
        config: WeaverPortalConfig | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config or WeaverPortalConfig.from_settings()
        self._transport = transport

    @classmethod
    def from_settings(
        cls,
        overrides: dict[str, Any] | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> WeaverPortalClient:
        return cls(WeaverPortalConfig.from_settings(overrides), transport=transport)

    def _client(self, timeout: float) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {"timeout": timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    def _assert_write_same_host(self, *, write_url: str, write_api_key: str) -> None:
        if write_api_key not in {API_KEY_APPROVE, API_KEY_REJECT}:
            return
        try:
            todo_url = self.config.url_for(API_KEY_TODO_LIST)
        except WeaverConfigError:
            return
        mismatch = write_todo_host_mismatch(todo_url, write_url)
        if not mismatch:
            return
        todo_host, write_host = mismatch
        raise PortalWorkflowError(
            PORTAL_ERRNO_CLIENT,
            "同意/驳回接口与待办列表不在同一环境"
            f"（待办 {todo_host}，{write_api_key} {write_host}）。"
            "请把 KSYUN_OA_APPROVE_URL / KSYUN_OA_REJECT_URL "
            "切到与待办相同的环境，禁止把正式待办提交到测试写接口。",
        )

    async def call_portal_api(
        self,
        api_key: str,
        body: dict[str, Any],
        oidc: PortalOidcHeaders,
        *,
        method: str = "POST",
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """调用 Portal endpoint；返回原始 JSON。"""
        url = self.config.url_for(api_key)
        self._assert_write_same_host(write_url=url, write_api_key=api_key)
        method_u = method.upper()
        auth_mode = "esb" if api_key in PORTAL_API_KEYS_ESB_AUTHORIZATION else "esb"
        auth_tok = self.config.require_auth_token()
        authorization, auth_used = resolve_portal_authorization(
            mode=auth_mode,
            oidc=oidc,
            auth_token=auth_tok,
        )
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            **oidc.as_headers(),
            "Authorization": authorization,
        }
        timeout_val = float(timeout if timeout is not None else self.config.timeout)

        logger.info(
            "portal_approval_http_request api_key=%s method=%s url=%s "
            "authorization_mode=%s headers=%s body=%s",
            api_key,
            method_u,
            url,
            auth_used,
            _headers_for_log(headers),
            body or {},
        )
        started = time.perf_counter()
        try:
            async with self._client(timeout_val) as client:
                if method_u == "GET":
                    resp = await client.get(url, headers=headers, params=body or None)
                else:
                    resp = await client.post(url, json=body or {}, headers=headers)
            resp.raise_for_status()
            payload = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise PortalWorkflowError(PORTAL_ERRNO_TRANSPORT, "流程中心请求失败") from exc
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if not isinstance(payload, dict):
            raise PortalWorkflowError(PORTAL_ERRNO_CLIENT, "invalid portal response")
        logger.info(
            "portal_approval_http_response api_key=%s http_status=%s errno=%s "
            "errmsg=%s authorization_mode=%s elapsed_ms=%s",
            api_key,
            resp.status_code,
            payload.get("errno"),
            redact(str(payload.get("errmsg") or payload.get("message") or "")),
            auth_used,
            elapsed_ms,
        )
        return payload

    async def call_detail_api(
        self,
        *,
        business_key: str,
        oidc: PortalOidcHeaders,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """pulsarWorkflowDetails：AppId 签名 + ESB + 用户 OIDC。"""
        url = self.config.url_for(API_KEY_DETAIL)
        app_id, app_secret = self.config.require_pcc_credentials()
        auth_tok = self.config.require_auth_token()
        timeout_val = float(timeout if timeout is not None else max(self.config.timeout, 60.0))
        body = {"business_key": business_key, "htmlFormat": "html"}
        headers = portal_pcc_signature_headers(app_id=app_id, app_secret=app_secret)
        headers["Authorization"] = _esb_bearer(auth_tok)
        headers.update(oidc.as_headers())

        logger.info(
            "portal_pcc_detail_http_request url=%s headers=%s body=%s",
            url,
            _headers_for_log(headers),
            body,
        )
        started = time.perf_counter()
        try:
            async with self._client(timeout_val) as client:
                resp = await client.post(url, json=body, headers=headers)
            resp.raise_for_status()
            payload = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise PortalWorkflowError(PORTAL_ERRNO_TRANSPORT, "流程详情请求失败") from exc
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if not isinstance(payload, dict):
            raise PortalWorkflowError(PORTAL_ERRNO_CLIENT, "invalid portal response")
        logger.info(
            "portal_pcc_detail_http_response http_status=%s errno=%s errmsg=%s elapsed_ms=%s",
            resp.status_code,
            payload.get("errno"),
            redact(str(payload.get("errmsg") or payload.get("message") or "")),
            elapsed_ms,
        )
        return payload

    async def query_pending(
        self,
        *,
        oidc: PortalOidcHeaders,
        query: PendingQuery,
    ) -> PendingResult:
        page_size = min(max(query.limit, 1), 200)
        page_no = (query.offset // page_size) + 1 if page_size else 1
        body: dict[str, Any] = {
            "pageNo": page_no,
            "pageSize": page_size,
            "searchKey": query.search_key,
            "requestid": query.request_id,
            "module": query.portal_module,
            "workflowid": query.workflow_id,
        }
        if query.category:
            body["sysCode"] = query.category
        if query.show_ai_summary:
            body["showAiSummary"] = 1

        logger.info(
            "portal_pending_query user=%s module=%s page_no=%s page_size=%s",
            query.user_identifier,
            query.portal_module,
            page_no,
            page_size,
        )
        raw = await self.call_portal_api(API_KEY_TODO_LIST, body, oidc)
        payload = assert_portal_success(raw)
        records = payload.get("records") or []
        if not isinstance(records, list):
            records = []
        items = [record_to_pending_item(r) for r in records if isinstance(r, dict)]
        total_raw = payload.get("total_size") or payload.get("totalSize") or len(items)
        try:
            total = int(total_raw)
        except (TypeError, ValueError):
            total = len(items)
        return PendingResult(
            items=items,
            total=total,
            system="oa_weaver",
            queried_at=datetime.now(tz=UTC),
        )

    async def fetch_detail(
        self,
        *,
        oidc: PortalOidcHeaders,
        request_id: str,
        category: str = "pulsar",
    ) -> RecordDetail:
        raw = await self.call_detail_api(business_key=request_id, oidc=oidc)
        data = assert_portal_success(raw)
        if detail_payload_is_empty(data):
            raise PortalWorkflowError(
                PORTAL_ERRNO_UNAUTHORIZED,
                "未找到该流程编号对应的单据；请从审批待办列表复制「工单号」（requestId），"
                "不要使用流程目录里的流程 ID 或展示用长编号。",
            )
        return portal_detail_to_record_detail(data, request_id, category)

    async def approve(
        self,
        *,
        oidc: PortalOidcHeaders,
        request: ApproveRequest,
    ) -> ApproveResult:
        business_key = (request.business_key or request.request_id).strip()
        try:
            main_data = normalize_main_data(request.main_data)
            detail_data = normalize_detail_data(request.detail_data)
        except PortalFormWriteError as exc:
            return ApproveResult(
                request_id=request.request_id,
                success=False,
                message=exc.message,
                acted_at=datetime.now(tz=UTC),
            )
        body: dict[str, Any] = {
            "business_key": business_key,
            "content": request.comment or "同意",
            "mobile_wflow_url": (request.mobile_wflow_url or "").strip(),
            "request_id": request.request_id,
            "sys_code": (request.sys_code or "").strip(),
            "workflow_name": (request.workflow_name or "").strip(),
        }
        if main_data:
            body["mainData"] = main_data
        if detail_data:
            body["detailData"] = detail_data
        try:
            raw = await self.call_portal_api(API_KEY_APPROVE, body, oidc)
            assert_portal_success(raw)
            return ApproveResult(
                request_id=request.request_id,
                success=True,
                message=str(raw.get("errmsg") or "OK"),
                acted_at=datetime.now(tz=UTC),
            )
        except PortalFormRequiredError as exc:
            _, fields = _form_required_result_fields(exc.errmsg)
            return ApproveResult(
                request_id=request.request_id,
                success=False,
                message=exc.errmsg,
                acted_at=datetime.now(tz=UTC),
                form_required=True,
                form_required_fields=fields,
            )
        except PortalWorkflowError as exc:
            raise PortalWorkflowError(
                exc.errno,
                _humanize_portal_program_exception(exc.errmsg),
            ) from exc

    async def reject(
        self,
        *,
        oidc: PortalOidcHeaders,
        request: RejectRequest,
    ) -> RejectResult:
        business_key = (request.business_key or request.request_id).strip()
        try:
            reject_node_id = normalize_reject_node_id(request.reject_node_id)
            is_submit_direct = normalize_is_submit_direct(request.is_submit_direct)
        except PortalFormWriteError as exc:
            return RejectResult(
                request_id=request.request_id,
                success=False,
                message=exc.message,
                acted_at=datetime.now(tz=UTC),
            )
        body: dict[str, Any] = {
            "business_key": business_key,
            "content": request.reason or "驳回",
            "mobile_wflow_url": (request.mobile_wflow_url or "").strip(),
            "request_id": request.request_id,
            "sys_code": (request.sys_code or "").strip(),
            "workflow_name": (request.workflow_name or "").strip(),
            "isSubmitDirect": is_submit_direct,
        }
        if reject_node_id:
            body["rejectNodeId"] = reject_node_id
        try:
            raw = await self.call_portal_api(API_KEY_REJECT, body, oidc)
            assert_portal_success(raw)
            return RejectResult(
                request_id=request.request_id,
                success=True,
                message=str(raw.get("errmsg") or "OK"),
                acted_at=datetime.now(tz=UTC),
            )
        except PortalFormRequiredError as exc:
            _, fields = _form_required_result_fields(exc.errmsg)
            return RejectResult(
                request_id=request.request_id,
                success=False,
                message=exc.errmsg,
                acted_at=datetime.now(tz=UTC),
                form_required=True,
                form_required_fields=fields,
            )
        except PortalWorkflowError as exc:
            raise PortalWorkflowError(
                exc.errno,
                _humanize_portal_program_exception(exc.errmsg),
            ) from exc


# 兼容映射层 / 测试直接引用 pick
_pick = pick
