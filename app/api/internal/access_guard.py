"""`/internal` 请求护栏：来源 IP + 非生产门禁头。"""
from __future__ import annotations

import ipaddress
import logging

from fastapi import Request
from fastapi.responses import JSONResponse

from app.services.auth_service import AuthService

logger = logging.getLogger(__name__)


def _settings():
    from app.core.config import get_settings

    return get_settings()


def _fail(status: int, message: str, *, deny: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"code": status, "msg": message, "deny": deny},
    )


def _normalize_client_ip(request: Request) -> str | None:
    raw = AuthService.resolve_client_ip(request)
    text = (raw or "").strip()
    if not text or text == "unknown":
        return None
    if text.startswith("[") and "]" in text:
        text = text[1 : text.index("]")]
    try:
        return ipaddress.ip_address(text).compressed
    except ValueError:
        return None


def _is_allowed_internal_client_ip(ip_text: str | None) -> bool:
    if not ip_text:
        return False
    try:
        ip = ipaddress.ip_address(ip_text)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    if ip.is_private or ip.is_link_local:
        return True
    return False


def check_internal_client_ip(request: Request) -> JSONResponse | None:
    settings = _settings()
    if not settings.INTERNAL_ALLOW_PRIVATE_ONLY:
        return None
    client_ip = _normalize_client_ip(request)
    if _is_allowed_internal_client_ip(client_ip):
        return None
    logger.warning("[Internal] 拒绝公网来源客户端: client=%s", client_ip)
    return _fail(
        403,
        "该接口仅允许本机或内网来源访问",
        deny="client_not_internal",
    )


def check_internal_gate_header(request: Request) -> JSONResponse | None:
    settings = _settings()
    secret = (settings.INTERNAL_GATE_SECRET or "").strip()
    if settings.is_production or not secret:
        return None
    header = (request.headers.get("X-Nanzi-Internal-Gate") or "").strip()
    if header == secret:
        return None
    logger.warning("[Internal] 非生产环境缺少或错误的内部门禁头")
    return _fail(
        403,
        "非生产环境访问内部接口需要有效的 X-Nanzi-Internal-Gate",
        deny="internal_gate_required",
    )


def enforce_internal_request_access(request: Request) -> JSONResponse | None:
    denied = check_internal_client_ip(request)
    if denied is not None:
        return denied
    return check_internal_gate_header(request)