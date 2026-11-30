"""已开通能力包后的 App 侧调用实现（event.publish / notify.test）。"""

from __future__ import annotations

import json
from typing import Any, Dict, Mapping, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.event_ingress import EventSource
from app.services.app_center.catalog import get_app_record_from_db
from app.services.app_center.open_security import AppOpenSecurityError
from app.services.events.ingest_service import mapping_spec_from_dict
from app.services.events.mapping_engine import apply_mapping


async def run_event_publish_dry_run(
    db: AsyncSession,
    *,
    app_id: str,
    source_id: str,
    body: Mapping[str, Any],
    headers: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """试跑事件映射：不落库、不入队。须调用方已通过 ``event.publish`` 能力校验。"""
    del headers  # 预留验签试跑；App 路径默认不验 HMAC（身份已由开放安全闸门证明）
    record = await get_app_record_from_db(app_id)
    if record is None:
        raise AppOpenSecurityError("unknown_app", "应用不存在或未登记", http_status=404)

    result = await db.execute(select(EventSource).where(EventSource.id == source_id))
    source = result.scalar_one_or_none()
    if source is None or not bool(getattr(source, "enabled", True)):
        raise AppOpenSecurityError("event_source_not_found", "事件来源不存在或已停用", http_status=404)

    bound = tuple(record.bound_event_topics or ())
    if bound:
        key = str(getattr(source, "source_key", "") or "").strip()
        if key not in bound:
            raise AppOpenSecurityError(
                "event_source_not_bound",
                "该事件来源未绑定到此应用",
                http_status=403,
            )

    mapping_data = source.mapping_spec or source.mapping_draft
    if not mapping_data:
        raise AppOpenSecurityError("event_mapping_missing", "来源未配置映射", http_status=400)

    try:
        spec = mapping_spec_from_dict(mapping_data)
    except (KeyError, TypeError, ValueError) as exc:
        raise AppOpenSecurityError(
            "event_mapping_invalid",
            f"映射无效: {exc}",
            http_status=400,
        ) from exc

    mapped = apply_mapping(dict(body or {}), spec)
    events = [
        {
            "external_id": ev.external_id,
            "type": ev.type,
            "subject": ev.subject,
            "summary": ev.summary,
        }
        for ev in mapped
    ]
    return {
        "ok": True,
        "app_id": app_id,
        "source_id": source_id,
        "source_key": getattr(source, "source_key", None),
        "ignored": not bool(events),
        "events": events,
        "persisted": False,
        "queued": False,
    }


async def run_notify_test(
    *,
    app_id: str,
    user: Mapping[str, Any],
    channel_type: str,
    config_data: Mapping[str, Any],
    channel_id: Optional[str] = None,
    db: AsyncSession,
) -> Dict[str, Any]:
    """通知通道试投。机器凭证（无真实 user_id）不允许试投。"""
    del app_id  # 能力闸门已按 app_id 校验；试投落到用户通知配置
    if str(user.get("auth_mode") or "") == "app_secret":
        raise AppOpenSecurityError(
            "notify_test_session_required",
            "通知试投需要用户会话，不支持纯 App 机器凭证",
            http_status=403,
        )
    try:
        user_id = int(user["user_id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AppOpenSecurityError(
            "notify_test_session_required",
            "通知试投需要有效用户会话",
            http_status=403,
        ) from exc
    if user_id <= 0:
        raise AppOpenSecurityError(
            "notify_test_session_required",
            "通知试投需要有效用户会话",
            http_status=403,
        )

    from app.services.notification_service import NotificationService

    resolved = await NotificationService.resolve_masked_config(
        db,
        user_id,
        channel_type,
        dict(config_data or {}),
        channel_id=channel_id,
    )
    actor = {
        "user_name": user.get("user_name", ""),
        "real_name": user.get("real_name", ""),
    }
    success, err_msg = await NotificationService.test_connection(
        channel_type,
        resolved,
        actor,
        user_id=user_id,
        db=db,
    )
    if not success:
        raise AppOpenSecurityError(
            "notify_test_failed",
            f"连通测试失败: {err_msg}",
            http_status=400,
        )
    return {"ok": True, "message": "测试连通成功"}


def dump_json_preview(payload: Mapping[str, Any]) -> str:
    """调试用；避免日志打密钥。"""
    try:
        return json.dumps(payload, ensure_ascii=False)[:200]
    except Exception:  # noqa: BLE001
        return "<unserializable>"
