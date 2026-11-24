"""应用中心外链：一次性 ticket 换短期 access_token（Phase 2）。"""

from __future__ import annotations

import json
import logging
import secrets
from typing import Any, Dict, Mapping, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from app.services.app_center.catalog import AppRecord
from app.services.app_center.runtime import AppCenterGateError, assert_app_callable

logger = logging.getLogger(__name__)

TICKET_TTL_SECONDS = 60
ACCESS_TOKEN_TTL_SECONDS = 300
TICKET_PREFIX = "apt_"
ACCESS_PREFIX = "act_"


def _is_admin(user: Mapping[str, Any]) -> bool:
    return str(user.get("role") or "").lower() == "admin"


def _ticket_key(ticket: str) -> str:
    return f"app_center:ticket:{ticket.strip()}"


def _access_key(token: str) -> str:
    return f"app_center:access:{token.strip()}"


def append_ticket_query(external_url: str, ticket: str) -> str:
    """在外链 URL 上附加 ``ticket`` 查询参数。"""
    raw = (external_url or "").strip()
    if not raw:
        return raw
    parts = urlparse(raw)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["ticket"] = ticket
    return urlunparse(
        (
            parts.scheme,
            parts.netloc,
            parts.path,
            parts.params,
            urlencode(query),
            parts.fragment,
        )
    )


def assert_external_app_launchable(user: Mapping[str, Any], record: AppRecord) -> None:
    """外链签发前置：目录态 + 形态 + 运行门禁（不要求 Agent 绑定）。"""
    if record.listing_status == "published":
        pass
    elif _is_admin(user) and record.listing_status == "draft":
        pass
    else:
        raise AppCenterGateError(
            code="listing_unavailable",
            message="应用未上架或不可打开",
            http_status=403,
        )

    if not ((record.external_url or "").strip() or record.app_type == "external"):
        raise AppCenterGateError(
            code="not_external",
            message="此应用未配置外链入口",
            http_status=422,
        )
    if not (record.external_url or "").strip():
        raise AppCenterGateError(
            code="external_url_missing",
            message="未配置 external_url",
            http_status=422,
        )
    assert_app_callable(user, record.app_id, require_agent_binding=False, record=record)


class AppCenterExternalTicketService:
    @staticmethod
    async def create_launch_ticket(
        user: Mapping[str, Any],
        record: AppRecord,
    ) -> Dict[str, Any]:
        from app.core.redis import get_redis

        assert_external_app_launchable(user, record)

        redis = await get_redis()
        if not redis:
            raise RuntimeError("Redis service unavailable")

        ticket = f"{TICKET_PREFIX}{secrets.token_urlsafe(24)}"
        uid = int(user.get("user_id") or user.get("id") or 0)
        payload = {
            "user_id": uid,
            "app_id": record.app_id,
            "exp": TICKET_TTL_SECONDS,
        }
        await redis.set(_ticket_key(ticket), json.dumps(payload), ex=TICKET_TTL_SECONDS)
        external_url = str(record.external_url).strip()
        launch_url = append_ticket_query(external_url, ticket)
        logger.info(
            "app_center external ticket: app_id=%s user_id=%s ttl=%ds",
            record.app_id,
            uid,
            TICKET_TTL_SECONDS,
        )
        return {
            "ticket": ticket,
            "external_url": external_url,
            "expires_in": TICKET_TTL_SECONDS,
            "launch_url": launch_url,
        }

    @staticmethod
    async def exchange_ticket(ticket: str) -> Dict[str, Any]:
        """核销 ticket，签发短期 opaque access_token（映射 user_id/app_id）。"""
        from app.core.redis import get_redis

        raw = (ticket or "").strip()
        if not raw.startswith(TICKET_PREFIX):
            raise ValueError("Invalid ticket format")

        redis = await get_redis()
        if not redis:
            raise RuntimeError("Redis service unavailable")

        key = _ticket_key(raw)
        consumed = await redis.getdel(key)
        if not consumed:
            raise ValueError("Ticket not found, expired, or already used")
        if isinstance(consumed, bytes):
            consumed = consumed.decode("utf-8")
        data = json.loads(consumed)
        uid = int(data.get("user_id") or 0)
        app_id = str(data.get("app_id") or "").strip()
        if not uid or not app_id:
            raise ValueError("Ticket payload invalid")

        access_token = f"{ACCESS_PREFIX}{secrets.token_urlsafe(32)}"
        access_payload = {"user_id": uid, "app_id": app_id, "kind": "app_center_external"}
        await redis.set(
            _access_key(access_token),
            json.dumps(access_payload),
            ex=ACCESS_TOKEN_TTL_SECONDS,
        )
        logger.info(
            "app_center ticket exchanged: app_id=%s user_id=%s token_prefix=%s",
            app_id,
            uid,
            access_token[:12],
        )
        return {
            "access_token": access_token,
            "app_id": app_id,
            "user_id": uid,
            "expires_in": ACCESS_TOKEN_TTL_SECONDS,
        }

    @staticmethod
    async def resolve_access_token(token: str) -> Optional[Dict[str, Any]]:
        """解析短期 access_token（不核销）；无效/过期返回 None。"""
        from app.core.redis import get_redis

        raw = (token or "").strip()
        if not raw.startswith(ACCESS_PREFIX):
            return None
        redis = await get_redis()
        if not redis:
            return None
        try:
            stored = await redis.get(_access_key(raw))
        except Exception as exc:
            logger.warning("app_center access resolve failed: %s", exc)
            return None
        if not stored:
            return None
        if isinstance(stored, bytes):
            stored = stored.decode("utf-8")
        try:
            data = json.loads(stored)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
        uid = int(data.get("user_id") or 0)
        app_id = str(data.get("app_id") or "").strip()
        if not uid or not app_id:
            return None
        return {
            "user_id": uid,
            "app_id": app_id,
            "kind": str(data.get("kind") or "app_center_external"),
        }

    @staticmethod
    async def revoke_access_token(token: str) -> bool:
        """吊销短期 access_token（bootstrap 升会话后必须调用，避免 Bearer 残留）。"""
        from app.core.redis import get_redis

        raw = (token or "").strip()
        if not raw.startswith(ACCESS_PREFIX):
            return False
        redis = await get_redis()
        if not redis:
            return False
        try:
            deleted = await redis.delete(_access_key(raw))
            return bool(deleted)
        except Exception as exc:
            logger.warning("app_center access revoke failed: %s", exc)
            return False