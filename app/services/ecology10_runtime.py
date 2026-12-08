"""Ecology10 集成访问运行时：代持凭证、换 token、拉组装详情。"""

from __future__ import annotations

import logging
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_settings import AIPluginSetting
from app.plugins.ecology10.assemble import fetch_workflow_business_detail
from app.plugins.ecology10.call_log_context import set_operator_name, skip_call_log
from app.plugins.ecology10.pojo.auth.params.AccessTokenParam import AccessTokenParam
from app.plugins.ecology10.pojo.auth.params.CodeParam import CodeParam
from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
from app.plugins.ecology10.service.AuthService import AuthService
from app.services import plugin_settings_service
from app.services.plugin_settings_service import (
    RuntimeConfig,
    derive_status,
    get_setting,
    is_db_configured,
    require_runtime_config,
)

logger = logging.getLogger(__name__)

PLUGIN_KEY = "ecology10"
INTEGRATION_OPERATOR = "PICC集成"


class Ecology10AccessError(Exception):
    """集成访问失败（配置 / 鉴权 / 上游）。"""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _extract_auth_code(code_res: Any) -> str | None:
    auth_code = getattr(code_res, "code", None) or getattr(code_res, "msg", None)
    if auth_code:
        return str(auth_code)
    data = code_res.model_dump() if hasattr(code_res, "model_dump") else {}
    value = data.get("code") or data.get("data")
    return str(value) if value else None


def _extract_access_token(token_res: Any) -> str | None:
    token_val = (
        getattr(token_res, "accessToken", None)
        or getattr(token_res, "access_token", None)
        or getattr(token_res, "acessToken", None)
    )
    if token_val:
        return str(token_val)
    data = token_res.model_dump() if hasattr(token_res, "model_dump") else {}
    value = (
        data.get("accessToken")
        or data.get("access_token")
        or data.get("acessToken")
    )
    return str(value) if value else None


async def acquire_access_token(
    cfg: RuntimeConfig,
    *,
    transport: httpx.BaseTransport | None = None,
    write_call_log: bool = True,
) -> str:
    """用插件配置换取 E10 accessToken。"""
    host = cfg.base_url.rstrip("/")

    async def _run() -> str:
        code = await AuthService.getAuthCode(
            CodeParam(
                corpId=cfg.corpid,
                responseType="code",
                state="ecology10-runtime",
            ),
            host,
            transport=transport,
        )
        auth_code = _extract_auth_code(code)
        if not auth_code:
            raise Ecology10AccessError("换取授权码失败：返回中没有 code", status_code=502)
        token = await AuthService.getAuthAccessToken(
            AccessTokenParam(
                appKey=cfg.app_key,
                appSecret=cfg.app_secret,
                grantType="authorization_code",
                code=str(auth_code),
            ),
            host,
            transport=transport,
        )
        token_val = _extract_access_token(token)
        if not token_val:
            err = getattr(token, "errmsg", None) or getattr(token, "msg", None)
            raise Ecology10AccessError(
                f"换取 access_token 失败：{err or '返回中没有令牌'}",
                status_code=502,
            )
        return token_val

    try:
        if write_call_log:
            return await _run()
        with skip_call_log():
            return await _run()
    except Ecology10AccessError:
        raise
    except Exception as exc:  # noqa: BLE001
        brief = str(exc).split("\n", 1)[0].strip()
        raise Ecology10AccessError(f"连接 Ecology10 失败：{brief}", status_code=502) from exc


def resolve_userid(
    cfg: RuntimeConfig,
    *,
    userid: str | None = None,
) -> str:
    explicit = (userid or "").strip()
    if explicit:
        return explicit
    # default_userid 列尚未落库（模型待补），先按可选属性读，兼容旧配置行
    default = (getattr(cfg, "default_userid", "") or "").strip()
    if default:
        return default
    raise Ecology10AccessError(
        "未指定操作人：请在插件管理配置 default_userid，或在请求中传 userid",
        status_code=400,
    )


async def integration_status(
    db: AsyncSession,
    *,
    probe_token: bool = True,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """接入门状态：不回 secret；可选探测能否换 token。"""
    import app.plugins.ecology10.plugin as eco

    eco.ensure_registered()
    row: AIPluginSetting | None = await get_setting(db, PLUGIN_KEY)
    cfg = await plugin_settings_service.resolve_runtime_config(db, PLUGIN_KEY)
    status = derive_status(row)
    payload: dict[str, Any] = {
        "plugin_key": PLUGIN_KEY,
        "configured": bool(is_db_configured(row) or cfg is not None),
        "enabled": bool(row.enabled) if row else bool(cfg and cfg.source == "env"),
        "status": status if row else ("已启用" if cfg else "未配置"),
        "config_source": cfg.source if cfg else None,
        "default_userid_configured": bool(
            (row and (getattr(row, "default_userid", "") or "").strip())
            or (cfg and (getattr(cfg, "default_userid", "") or "").strip())
        ),
        "base_url": (cfg.base_url if cfg else (row.base_url if row else None)),
        "token_ok": None,
        "token_message": None,
    }
    if not cfg:
        payload["token_ok"] = False
        payload["token_message"] = (
            "请到「插件管理」启用并配置 Ecology10，或检查环境变量回退"
        )
        return payload
    if not probe_token:
        return payload

    set_operator_name(INTEGRATION_OPERATOR)
    try:
        await acquire_access_token(cfg, transport=transport, write_call_log=False)
        payload["token_ok"] = True
        payload["token_message"] = "已取得访问令牌"
    except Ecology10AccessError as exc:
        payload["token_ok"] = False
        payload["token_message"] = exc.message
    return payload


def _serialize_todo_row(row: Any) -> dict[str, Any]:
    """Normalize E10 todo row for picc (camel + lower aliases)."""
    if hasattr(row, "model_dump"):
        raw = row.model_dump(exclude_none=False)
    elif isinstance(row, dict):
        raw = dict(row)
    else:
        raw = {}

    def pick(*names: str) -> str:
        for name in names:
            val = raw.get(name)
            if val is not None and str(val).strip():
                return str(val).strip()
        return ""

    request_id = pick("requestId", "request_id", "requestid")
    workflow_id = pick("workflowId", "workflow_id", "workflowid")
    title = pick("requestName", "request_name", "requestname", "title")
    workflow_name = pick("workflowName", "workflow_name", "workflowname")
    receive_time = pick("receiveTime", "receive_time", "createTime", "createtime")
    out = dict(raw)
    if request_id:
        out.setdefault("requestId", request_id)
        out.setdefault("request_id", request_id)
        out.setdefault("requestid", request_id)
    if workflow_id:
        out.setdefault("workflowId", workflow_id)
        out.setdefault("workflow_id", workflow_id)
        out.setdefault("workflowid", workflow_id)
    if title:
        out.setdefault("requestName", title)
        out.setdefault("requestname", title)
        out.setdefault("title", title)
    if workflow_name:
        out.setdefault("workflowName", workflow_name)
        out.setdefault("workflow_name", workflow_name)
    if receive_time:
        out.setdefault("receiveTime", receive_time)
        out.setdefault("receive_time", receive_time)
    return out


async def fetch_todos_for_integration(
    db: AsyncSession,
    *,
    userid: str | None = None,
    page_size: int = 100,
    max_pages: int = 50,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """集成侧：换 token 后按默认操作人分页拉全量待办。"""
    from app.plugins.ecology10.service.FlowService import FlowService

    import app.plugins.ecology10.plugin as eco

    eco.ensure_registered()
    try:
        cfg = await require_runtime_config(db, PLUGIN_KEY)
    except plugin_settings_service.PluginNotEnabledError as exc:
        raise Ecology10AccessError(str(exc), status_code=503) from exc

    operator_userid = resolve_userid(cfg, userid=userid)
    set_operator_name(INTEGRATION_OPERATOR)
    token = await acquire_access_token(cfg, transport=transport, write_call_log=True)

    size = max(1, min(int(page_size or 100), 200))
    pages = max(1, min(int(max_pages or 50), 200))
    items: list[dict[str, Any]] = []
    try:
        for page_no in range(1, pages + 1):
            page = await FlowService.getToDoWorkflowRequestListV1(
                FlowVo(
                    accessToken=token,
                    userid=operator_userid,
                    pageNo=str(page_no),
                    pageSize=str(size),
                ),
                cfg.base_url,
                transport=transport,
            )
            batch_raw = list(page.data or []) if page is not None else []
            if not batch_raw:
                break
            items.extend(_serialize_todo_row(row) for row in batch_raw)
            if len(batch_raw) < size:
                break
    except Ecology10AccessError:
        raise
    except Exception as exc:  # noqa: BLE001
        brief = str(exc).split("\n", 1)[0].strip()
        raise Ecology10AccessError(f"拉取待办失败：{brief}", status_code=502) from exc

    return {
        "userid": operator_userid,
        "items": items,
        "count": len(items),
    }


async def fetch_business_detail_for_integration(
    db: AsyncSession,
    request_id: str,
    *,
    userid: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """集成侧：换 token 后拉取组装业务详情。"""
    import app.plugins.ecology10.plugin as eco

    eco.ensure_registered()
    rid = (request_id or "").strip()
    if not rid:
        raise Ecology10AccessError("request_id 不能为空", status_code=400)

    try:
        cfg = await require_runtime_config(db, PLUGIN_KEY)
    except plugin_settings_service.PluginNotEnabledError as exc:
        raise Ecology10AccessError(str(exc), status_code=503) from exc

    operator_userid = resolve_userid(cfg, userid=userid)
    set_operator_name(INTEGRATION_OPERATOR)
    token = await acquire_access_token(cfg, transport=transport, write_call_log=True)
    flow = FlowVo(
        accessToken=token,
        userid=operator_userid,
        requestId=rid,
    )
    try:
        detail = await fetch_workflow_business_detail(
            flow,
            cfg.base_url,
            transport=transport,
        )
    except Exception as exc:  # noqa: BLE001
        brief = str(exc).split("\n", 1)[0].strip()
        raise Ecology10AccessError(
            f"拉取流程详情失败：{brief}",
            status_code=502,
        ) from exc
    return {
        "request_id": rid,
        "userid": operator_userid,
        "detail": detail,
    }
