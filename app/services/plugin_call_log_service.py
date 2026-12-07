"""插件调用流水：脱敏例外、截断、落库与清理。"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any, Mapping, MutableMapping, Optional, Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.plugin_settings import AIPluginCallLog
from app.plugins.ecology10.call_log_context import get_operator_name

logger = logging.getLogger(__name__)

BODY_MAX_BYTES = 256 * 1024
_AUTH_SECRET_KEYS = frozenset(
    {
        "app_secret",
        "appSecret",
        "access_token",
        "accessToken",
        "refresh_token",
        "refreshToken",
    }
)
_AUTH_MODULES = frozenset(
    {
        "auth.authorize",
        "auth.access_token",
        "auth.refresh_token",
    }
)


def truncate_body(text: str | None, *, max_bytes: int = BODY_MAX_BYTES) -> str | None:
    if text is None:
        return None
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    cut = raw[:max_bytes].decode("utf-8", errors="ignore")
    return f"{cut}…[truncated]"


def _redact_mapping(data: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    out: dict[str, Any] = {}
    for key, value in data.items():
        if key in _AUTH_SECRET_KEYS and value not in (None, ""):
            out[key] = "***"
        elif isinstance(value, Mapping):
            out[key] = _redact_mapping(dict(value))
        elif isinstance(value, list):
            out[key] = [
                _redact_mapping(dict(item)) if isinstance(item, Mapping) else item
                for item in value
            ]
        else:
            out[key] = value
    return out


def redact_auth_payload(sys_module: str, body: Any) -> str:
    """业务原文；认证相关密钥字段替换为 ***。"""
    if body is None:
        return ""
    if isinstance(body, (bytes, bytearray)):
        return truncate_body(f'{{"bytes": {len(body)}}}') or ""
    if isinstance(body, str):
        text = body
        if sys_module in _AUTH_MODULES:
            try:
                parsed = json.loads(text)
            except Exception:
                return truncate_body(text) or ""
            if isinstance(parsed, Mapping):
                return truncate_body(
                    json.dumps(_redact_mapping(dict(parsed)), ensure_ascii=False)
                ) or ""
        return truncate_body(text) or ""
    if isinstance(body, Mapping):
        payload = dict(body)
        if sys_module in _AUTH_MODULES or any(k in _AUTH_SECRET_KEYS for k in payload):
            payload = dict(_redact_mapping(payload))
        return truncate_body(json.dumps(payload, ensure_ascii=False)) or ""
    try:
        return truncate_body(json.dumps(body, ensure_ascii=False)) or ""
    except TypeError:
        return truncate_body(str(body)) or ""


async def append_call_log(
    db: AsyncSession,
    *,
    plugin_key: str,
    sys_module: str,
    request_body: Any,
    response_body: Any,
    status: str,
    operator_name: str | None = None,
) -> None:
    row = AIPluginCallLog(
        plugin_key=plugin_key,
        sys_module=sys_module,
        request_body=redact_auth_payload(sys_module, request_body),
        response_body=redact_auth_payload(sys_module, response_body),
        operator_name=(operator_name or get_operator_name() or "系统")[:128],
        status=status if status in ("success", "error") else "error",
        created_at=datetime.utcnow(),
    )
    db.add(row)
    await db.commit()


async def list_call_logs(
    db: AsyncSession,
    *,
    plugin_key: str,
    page: int = 1,
    page_size: int = 20,
    status: str | None = None,
    sys_module: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> dict[str, Any]:
    page = max(1, page)
    page_size = min(100, max(1, page_size))
    filters = [AIPluginCallLog.plugin_key == plugin_key]
    if status:
        filters.append(AIPluginCallLog.status == status)
    if sys_module:
        filters.append(AIPluginCallLog.sys_module == sys_module)
    if since is not None:
        filters.append(AIPluginCallLog.created_at >= since)
    if until is not None:
        filters.append(AIPluginCallLog.created_at <= until)

    total = (
        await db.execute(select(func.count()).select_from(AIPluginCallLog).where(*filters))
    ).scalar_one()
    rows: Sequence[AIPluginCallLog] = (
        await db.execute(
            select(AIPluginCallLog)
            .where(*filters)
            .order_by(AIPluginCallLog.created_at.desc(), AIPluginCallLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()
    items = [
        {
            "id": int(row.id),
            "plugin_key": row.plugin_key,
            "sys_module": row.sys_module,
            "request_body": row.request_body,
            "response_body": row.response_body,
            "operator_name": row.operator_name,
            "status": row.status,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": int(total or 0),
        "has_more": page * page_size < int(total or 0),
    }


async def prune_call_logs(db: AsyncSession, *, retention_days: int = 30) -> int:
    if retention_days <= 0:
        return 0
    threshold = datetime.utcnow() - timedelta(days=retention_days)
    result = await db.execute(
        delete(AIPluginCallLog).where(AIPluginCallLog.created_at < threshold)
    )
    await db.commit()
    return int(result.rowcount or 0)
