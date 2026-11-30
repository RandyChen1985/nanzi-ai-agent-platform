"""OA 打开原单 SSO（自 Mozi ``portal_sso`` 精简移植）。

``POST https://{host}/ssologin/getToken?appid=&loginid=`` → 64 位 hex
→ ``ViewRequestForwardSPA.jsp?requestid=&ssoToken=``。

受信主机：环境 ``KSYUN_OA_SSO_TRUSTED_HOSTS``（逗号分隔），缺省
``oa.ksyun.com,oa-test.ksyun.com``；也可从 ``KSYUN_OA_DETAIL_URL`` 主机派生放行。
"""

from __future__ import annotations

import logging
import os
import re
from typing import Iterable
from urllib.parse import urlencode, urlparse

import httpx

from app.services.approval.weaver.errors import WeaverConfigError

logger = logging.getLogger(__name__)

_OA_GET_TOKEN_PATH = "/ssologin/getToken"
_OA_SSO_FORM_PATH = "/workflow/request/ViewRequestForwardSPA.jsp"
_OA_SSO_TOKEN_RE = re.compile(r"^[0-9A-Fa-f]{64}$")
_OA_SSO_TOKEN_TIMEOUT_SECONDS = 15.0
_DEFAULT_TRUSTED = ("oa.ksyun.com", "oa-test.ksyun.com")


class PortalSsoError(WeaverConfigError):
    """SSO 打开链接不可用（配置/受信主机/Token）。"""


def trusted_oa_hosts(*, environ: dict[str, str] | None = None) -> frozenset[str]:
    env = environ if environ is not None else os.environ
    raw = str(env.get("KSYUN_OA_SSO_TRUSTED_HOSTS") or "").strip()
    hosts: list[str] = []
    if raw:
        hosts.extend(h.strip().lower() for h in raw.split(",") if h.strip())
    else:
        hosts.extend(_DEFAULT_TRUSTED)
    for key in ("KSYUN_OA_DETAIL_URL", "KSYUN_OA_TODO_URL", "KSYUN_OA_PORTAL_BASE_URL"):
        url = str(env.get(key) or "").strip()
        if not url:
            continue
        host = (urlparse(url).hostname or "").lower()
        if host:
            hosts.append(host)
    return frozenset(hosts)


def host_from_url(url: str, *, trusted: Iterable[str] | None = None) -> str:
    target = (url or "").strip()
    if not target:
        raise PortalSsoError("缺少目标地址")
    parsed = urlparse(target)
    host = (parsed.hostname or "").lower()
    allow = frozenset(h.lower() for h in (trusted or trusted_oa_hosts()))
    try:
        port = parsed.port
    except ValueError as exc:
        raise PortalSsoError("仅支持受信 OA HTTPS 地址") from exc
    if (
        parsed.scheme != "https"
        or host not in allow
        or port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise PortalSsoError(f"仅支持受信 OA HTTPS 地址（host={host or '-'}）")
    return host


def parse_oa_sso_token(body: str) -> str:
    text = (body or "").strip()
    if _OA_SSO_TOKEN_RE.fullmatch(text):
        return text
    raise PortalSsoError("OA SSO Token 获取失败")


def login_id_from_user(user: dict | None) -> str:
    if not user:
        raise PortalSsoError("当前账号没有可用于 OA SSO 的邮箱")
    for key in ("email", "user_email", "mail", "login_email"):
        raw = str(user.get(key) or "").strip()
        if raw and "@" in raw:
            return raw
    # 部分环境用 user_name 存邮箱
    name = str(user.get("user_name") or user.get("username") or "").strip()
    if name and "@" in name:
        return name
    raise PortalSsoError("当前账号没有可用于 OA SSO 的邮箱")


def build_oa_sso_document_url(*, host: str, sso_token: str, request_id: str) -> str:
    rid = str(request_id or "").strip()
    if not rid.isascii() or not rid.isdigit() or not 1 <= len(rid) <= 64:
        raise PortalSsoError("无效的流程 request_id")
    token = parse_oa_sso_token(sso_token)
    query = urlencode({"requestid": rid, "ssoToken": token})
    return f"https://{host}{_OA_SSO_FORM_PATH}?{query}"


async def fetch_oa_sso_token(*, host: str, app_id: str, login_id: str) -> str:
    """POST ``/ssologin/getToken``；成功体为 64 位 hex。"""
    allow = trusted_oa_hosts()
    if host.lower() not in allow:
        raise PortalSsoError(f"仅支持受信 OA HTTPS 地址（host={host}）")
    app = (app_id or "").strip()
    if not app.isascii() or not app.isalnum() or not 1 <= len(app) <= 64:
        raise PortalSsoError("未配置有效的 OA SSO 认证应用（KSYUN_OA_SSO_APP_ID）")
    login = (login_id or "").strip()
    if not login or "@" not in login:
        raise PortalSsoError("当前账号没有可用于 OA SSO 的邮箱")
    url = f"https://{host}{_OA_GET_TOKEN_PATH}"
    try:
        async with httpx.AsyncClient(timeout=_OA_SSO_TOKEN_TIMEOUT_SECONDS) as client:
            response = await client.post(url, params={"appid": app, "loginid": login})
    except httpx.HTTPError as exc:
        logger.warning("oa_sso_get_token_http_error host=%s err=%s", host, type(exc).__name__)
        raise PortalSsoError("OA SSO Token 获取失败") from exc
    if response.status_code != 200:
        logger.warning(
            "oa_sso_get_token_status host=%s status=%s", host, response.status_code
        )
        raise PortalSsoError("OA SSO Token 获取失败")
    return parse_oa_sso_token(response.text or "")


async def build_authorized_open_url(
    *,
    target_url: str,
    request_id: str,
    login_id: str,
    app_id: str,
) -> str:
    host = host_from_url(target_url)
    token = await fetch_oa_sso_token(host=host, app_id=app_id, login_id=login_id)
    return build_oa_sso_document_url(host=host, sso_token=token, request_id=request_id)
