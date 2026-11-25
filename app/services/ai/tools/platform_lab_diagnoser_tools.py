"""Platform Lab 专用诊断 tools：只读，供 platform-lab-diagnoser 按需调用。"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Optional

import httpx
from pydantic import BaseModel, Field

from app.core.context import get_current_agent_context
from app.services.ai.tools.tool_compat import BaseTool
from app.services.app_center.audit_service import AppCenterAuditService
from app.services.app_center.catalog_store import list_executions_for_user
from app.services.app_center.invoke import get_invoke_outcome

logger = logging.getLogger(__name__)

_CLIP = 1800
_LIST_CAP = 20


def _clip(value: Any, max_len: int = _CLIP) -> Any:
    try:
        if isinstance(value, str):
            return value if len(value) <= max_len else value[:max_len] + "…(truncated)"
        text = json.dumps(value, ensure_ascii=False, default=str)
        if len(text) <= max_len:
            return value
        return text[:max_len] + "…(truncated)"
    except Exception:
        return str(value)[:max_len]


def _ok_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


# ---------- lab_call_logs_search ----------


class LabCallLogsArgs(BaseModel):
    cell_id: Optional[str] = Field(default=None, description="能力格 ID，如 ev.ingest")
    only_failed: bool = Field(default=True, description="是否只看失败记录")
    limit: int = Field(default=10, ge=1, le=50, description="返回条数上限")
    user_id: Optional[str] = Field(
        default=None,
        description="仅内部场景；默认用当前会话用户，勿填他人",
    )


class LabCallLogsSearchTool(BaseTool):
    name = "lab_call_logs_search"
    description = (
        "查询 Platform Lab 调用日志（入参/出参/HTTP）。"
        "默认只读当前用户最近失败；用于核对真实试跑记录，不要编造日志。"
    )
    args_schema = LabCallLogsArgs

    async def ainvoke(self, arguments: dict[str, Any] | None = None) -> str:
        args = LabCallLogsArgs.model_validate(arguments or {})
        ctx = get_current_agent_context()
        ctx_uid = getattr(ctx, "user_id", None) if ctx else None
        user_id = str(args.user_id or ctx_uid or "").strip()
        if not user_id:
            return _ok_json({"ok": False, "error": "no_user", "message": "无法识别当前用户"})

        base = (os.getenv("PLATFORM_LAB_API_BASE") or "http://127.0.0.1:5175").rstrip("/")
        token = (
            os.getenv("PLATFORM_LAB_INTERNAL_TOKEN")
            or os.getenv("LAB_INTERNAL_TOKEN")
            or ""
        ).strip()
        if not token:
            return _ok_json(
                {
                    "ok": False,
                    "error": "lab_api_unconfigured",
                    "message": "未配置 PLATFORM_LAB_INTERNAL_TOKEN，无法读 Lab 日志；请仅凭本次失败响应与契约诊断",
                }
            )

        params: dict[str, Any] = {
            "limit": min(int(args.limit), _LIST_CAP),
            "user_id": user_id,
        }
        if args.cell_id:
            params["cell_id"] = args.cell_id.strip()
        if args.only_failed:
            params["only_failed"] = "1"

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    f"{base}/lab-api/call-logs",
                    params=params,
                    headers={
                        "X-Lab-Internal-Token": token,
                        "Accept": "application/json",
                    },
                )
        except Exception as exc:
            logger.warning("lab_call_logs_search request failed: %s", exc)
            return _ok_json(
                {
                    "ok": False,
                    "error": "lab_api_unreachable",
                    "message": f"Lab API 不可达: {exc}",
                }
            )

        if resp.status_code >= 400:
            return _ok_json(
                {
                    "ok": False,
                    "error": f"http_{resp.status_code}",
                    "message": _clip(resp.text, 400),
                }
            )

        data = resp.json() if resp.content else {}
        items = data.get("items") if isinstance(data, dict) else data
        if not isinstance(items, list):
            items = []
        slim = []
        for row in items[:_LIST_CAP]:
            if not isinstance(row, dict):
                continue
            slim.append(
                {
                    "id": row.get("id"),
                    "cellId": row.get("cellId") or row.get("cell_id"),
                    "method": row.get("method"),
                    "path": row.get("path"),
                    "ok": row.get("ok"),
                    "statusCode": row.get("statusCode") or row.get("status_code"),
                    "error": _clip(row.get("error"), 300),
                    "request": _clip(row.get("request"), 800),
                    "body": _clip(row.get("body") or row.get("response"), 800),
                    "startedAt": row.get("startedAt") or row.get("started_at"),
                }
            )
        return _ok_json({"ok": True, "total": len(slim), "items": slim})


# ---------- platform_audit_search ----------


class PlatformAuditArgs(BaseModel):
    app_id: Optional[str] = Field(default=None, description="应用 ID，如 expense")
    limit: int = Field(default=20, ge=1, le=50)


class PlatformAuditSearchTool(BaseTool):
    name = "platform_audit_search"
    description = (
        "查询应用中心审计记录（gate/invoke 等）。只读；用于对照平台侧是否留下痕迹。"
    )
    args_schema = PlatformAuditArgs

    async def ainvoke(self, arguments: dict[str, Any] | None = None) -> str:
        args = PlatformAuditArgs.model_validate(arguments or {})
        try:
            rows = await AppCenterAuditService.list_recent(
                app_id=args.app_id,
                limit=min(int(args.limit), _LIST_CAP),
            )
        except Exception as exc:
            logger.warning("platform_audit_search failed: %s", exc)
            return _ok_json({"ok": False, "error": "audit_failed", "message": str(exc)})
        slim = [
            {
                "id": r.get("id"),
                "app_id": r.get("app_id"),
                "action": r.get("action"),
                "status_code": r.get("status_code"),
                "detail": _clip(r.get("detail"), 600),
                "created_at": r.get("created_at"),
                "user_name": r.get("user_name"),
            }
            for r in (rows or [])[:_LIST_CAP]
        ]
        return _ok_json({"ok": True, "total": len(slim), "items": slim})


# ---------- app_executions_lookup ----------


class AppExecutionsArgs(BaseModel):
    app_id: str = Field(..., description="应用 ID")
    execution_id: Optional[str] = Field(default=None, description="若已知则查单条结局")
    limit: int = Field(default=10, ge=1, le=50)


class AppExecutionsLookupTool(BaseTool):
    name = "app_executions_lookup"
    description = (
        "查询应用 invoke 执行痕迹或单条 outcome。需要 app_id；有 execution_id 时查结局。"
    )
    args_schema = AppExecutionsArgs

    async def ainvoke(self, arguments: dict[str, Any] | None = None) -> str:
        args = AppExecutionsArgs.model_validate(arguments or {})
        app_id = args.app_id.strip()
        if not app_id:
            return _ok_json({"ok": False, "error": "missing_app_id"})

        ctx = get_current_agent_context()
        user_id = getattr(ctx, "user_id", None) if ctx else None
        user = {"id": user_id, "user_id": user_id, "role": getattr(ctx, "user_role", None)} if ctx else None

        if args.execution_id and args.execution_id.strip():
            try:
                outcome = await get_invoke_outcome(
                    user,
                    args.execution_id.strip(),
                    app_id=app_id,
                )
            except Exception as exc:
                return _ok_json({"ok": False, "error": "outcome_failed", "message": str(exc)})
            return _ok_json({"ok": True, "kind": "outcome", "data": _clip(outcome, 2000)})

        try:
            only = int(user_id) if user_id not in (None, "") else None
            items = await list_executions_for_user(
                app_id=app_id,
                only_user_id=only,
                limit=min(int(args.limit), _LIST_CAP),
            )
        except Exception as exc:
            return _ok_json({"ok": False, "error": "executions_failed", "message": str(exc)})

        rows = items or []
        slim = [_clip(r, 600) for r in list(rows)[:_LIST_CAP]]
        return _ok_json({"ok": True, "kind": "list", "total": len(slim), "items": slim})


# ---------- lab_contract_lookup ----------

# 精简契约：与 Lab IO 对齐的静态摘要（避免主平台依赖前端包）
_CONTRACTS: dict[str, dict[str, Any]] = {
    "ev.ingest": {
        "method": "POST",
        "path": "/api/v1/events/in/{source_key}",
        "auth": "HMAC x-signature；禁止 X-API-Key",
        "pathParams": {"source_key": "demo-oa-approval"},
        "notes": "应答记下 event；缺来源密钥时本地失败 missing_source_secret",
    },
    "ev.outcome": {
        "method": "GET",
        "path": "/api/v1/events/{event_id}",
        "auth": "Bearer <来源密钥>",
        "pathParams": {"event_id": "<from ingest event>"},
    },
    "ev.dryrun": {
        "method": "POST",
        "path": "/api/portal/event-sources/{source_id}/dry-run",
        "auth": "管理员会话",
        "pathParams": {"source_id": "<from ev.sources>"},
    },
    "app.gate": {
        "method": "POST",
        "path": "/api/portal/app-center/apps/{app_id}/gate",
        "auth": "会话或 X-App-* + 能力包 app.gate",
        "pathParams": {"app_id": "expense"},
    },
    "app.invoke": {
        "method": "POST",
        "path": "/api/portal/app-center/apps/{app_id}/invoke",
        "auth": "能力包 app.invoke",
        "pathParams": {"app_id": "expense"},
    },
    "app.outcome": {
        "method": "GET",
        "path": "/api/portal/app-center/apps/{app_id}/invoke/{execution_id}",
        "auth": "能力包 app.invoke",
        "pathParams": {"app_id": "expense", "execution_id": "<from invoke>"},
    },
    "app.openSecGet": {
        "method": "GET",
        "path": "/api/portal/app-center/admin/apps/{app_id}/open-security",
        "auth": "管理员会话",
        "pathParams": {"app_id": "expense"},
    },
}


class LabContractArgs(BaseModel):
    cell_id: str = Field(..., description="能力格 ID，如 ev.ingest / app.gate")


class LabContractLookupTool(BaseTool):
    name = "lab_contract_lookup"
    description = (
        "查询 Platform Lab 能力格的路径/鉴权/示例摘要（对齐接口调试台）。"
        "先查契约再决定是否需要查日志。"
    )
    args_schema = LabContractArgs

    async def ainvoke(self, arguments: dict[str, Any] | None = None) -> str:
        args = LabContractArgs.model_validate(arguments or {})
        cell_id = args.cell_id.strip()
        hit = _CONTRACTS.get(cell_id)
        if not hit:
            return _ok_json(
                {
                    "ok": True,
                    "cell_id": cell_id,
                    "found": False,
                    "message": "无内置摘要；请依据用户消息里的契约与错误响应诊断",
                }
            )
        return _ok_json({"ok": True, "cell_id": cell_id, "found": True, "contract": hit})


lab_call_logs_search = LabCallLogsSearchTool()
platform_audit_search = PlatformAuditSearchTool()
app_executions_lookup = AppExecutionsLookupTool()
lab_contract_lookup = LabContractLookupTool()
