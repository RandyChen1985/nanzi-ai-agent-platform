"""厂商许可证：本地验签。生产环境没有有效许可证时，页面和接口说明原因，进程不退出。"""
from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

logger = logging.getLogger(__name__)

_SHANGHAI = ZoneInfo("Asia/Shanghai")
_PUBLIC_KEY_PATH = Path(__file__).with_name("vendor_license_public.pem")
_WARN_DAYS = 14

MSG_MISSING = "未配置厂商许可证。请向厂商索取 MOZI_LICENSE，写入环境变量后重启服务。"
MSG_INVALID = "厂商许可证签名无效。请向厂商核对这一行是否完整。"
MSG_UNREADABLE = "厂商许可证无法识别。请向厂商索取新的许可证，写入环境变量后重启服务。"


@dataclass(frozen=True)
class LicenseDecision:
    """allowed 为真时页面和接口照常。warn 只记日志。"""

    allowed: bool
    warn: bool
    message: str


def load_public_key(path: Path | None = None) -> Ed25519PublicKey:
    raw = (path or _PUBLIC_KEY_PATH).read_bytes()
    key = load_pem_public_key(raw)
    if not isinstance(key, Ed25519PublicKey):
        raise TypeError("厂商许可证公钥必须是 Ed25519")
    return key


def evaluate_license(
    token: str | None,
    *,
    production: bool,
    now: datetime | None = None,
    public_key: Ed25519PublicKey | None = None,
) -> LicenseDecision:
    text = (token or "").strip()
    if not text:
        if production:
            return LicenseDecision(False, False, MSG_MISSING)
        return LicenseDecision(True, True, "开发环境未配置厂商许可证")

    key = public_key or load_public_key()
    moment = now or datetime.now(_SHANGHAI)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=_SHANGHAI)
    else:
        moment = moment.astimezone(_SHANGHAI)

    try:
        payload = _read_payload(text, key)
        exp = date.fromisoformat(str(payload["exp"]))
    except (ValueError, KeyError, InvalidSignature):
        return LicenseDecision(False, False, MSG_INVALID if _looks_signed(text) else MSG_UNREADABLE)

    end = datetime.combine(exp, time(23, 59, 59), tzinfo=_SHANGHAI)
    if moment > end:
        return LicenseDecision(False, False, f"厂商许可证已于 {exp.isoformat()} 到期。请向厂商索取新的许可证，写入环境变量后重启服务。")

    days_left = (exp - moment.date()).days
    if days_left <= _WARN_DAYS:
        customer = str(payload.get("customer") or "")
        lid = str(payload.get("lid") or "")
        return LicenseDecision(
            True,
            True,
            f"厂商许可证将于 {exp.isoformat()} 到期，还剩 {days_left} 天（{customer} {lid}）",
        )
    return LicenseDecision(True, False, "")


def current_decision() -> LicenseDecision:
    from app.core.config import settings

    return evaluate_license(
        settings.MOZI_LICENSE,
        production=settings.is_production,
    )


_BRAND_FILES = {
    "/favicon.ico",
    "/favicon.png",
    "/favicon.svg",
    "/logo.png",
    "/icon-192.png",
    "/apple-touch-icon.png",
}


def block_page(message: str) -> str:
    safe = (
        message.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("。", "。<br>", 1)
        .replace("，", "，<br>", 1)
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta name="color-scheme" content="dark" />
<title>服务尚未获得许可</title>
<link rel="icon" href="/favicon.png" />
<style>
  html, body {{ height: 100%; }}
  body {{
    margin: 0;
    display: grid;
    place-items: center;
    background:
      radial-gradient(ellipse 520px 280px at 50% 38%, rgba(72, 128, 220, 0.18), transparent 70%),
      #0b1020;
    color: #f4f7fb;
    font: 17px/1.7 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Noto Sans SC", sans-serif;
  }}
  ::selection {{ background: #243456; color: #f4f7fb; }}
  main {{
    width: min(32rem, calc(100% - 48px));
    text-align: center;
  }}
  img {{
    width: 72px;
    height: 72px;
    border-radius: 18px;
    display: block;
    margin: 0 auto 28px;
  }}
  h1 {{
    margin: 0 0 14px;
    font-size: 1.85rem;
    font-weight: 600;
    letter-spacing: -0.03em;
    line-height: 1.25;
    text-wrap: balance;
  }}
  p {{
    margin: 0 auto;
    color: #d5deee;
    text-wrap: balance;
  }}
  @media (prefers-reduced-motion: no-preference) {{
    main {{ animation: rise 200ms cubic-bezier(0.2, 0.8, 0.2, 1) both; }}
  }}
  @keyframes rise {{
    from {{ opacity: 0; transform: translateY(8px); }}
    to {{ opacity: 1; transform: none; }}
  }}
</style>
</head>
<body>
<main>
  <img src="/favicon.png" alt="" width="72" height="72" />
  <h1>服务尚未获得许可</h1>
  <p>{safe}</p>
</main>
</body>
</html>
"""


class VendorLicenseMiddleware:
    """没许可时直接回页面或接口说明，不包住后面的流式响应。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        decision = current_decision()
        path = scope.get("path") or "/"
        if decision.allowed or path == "/health" or path in _BRAND_FILES:
            await self.app(scope, receive, send)
            return
        if path.startswith("/api") or path.startswith("/mcp") or path.startswith("/internal"):
            body = json.dumps(
                {"code": 403, "message": decision.message},
                ensure_ascii=False,
            ).encode("utf-8")
            content_type = b"application/json; charset=utf-8"
        else:
            body = block_page(decision.message).encode("utf-8")
            content_type = b"text/html; charset=utf-8"
        await send({
            "type": "http.response.start",
            "status": 403,
            "headers": [
                (b"content-type", content_type),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        })
        await send({"type": "http.response.body", "body": body})


def _looks_signed(text: str) -> bool:
    left, dot, right = text.partition(".")
    return bool(dot and left and right)


def _read_payload(text: str, key: Ed25519PublicKey) -> dict:
    left, dot, right = text.partition(".")
    if not dot or not left or not right:
        raise ValueError("shape")
    try:
        signature = _b64url(right)
        key.verify(signature, left.encode("ascii"))
        payload = json.loads(_b64url(left))
    except (InvalidSignature, json.JSONDecodeError, UnicodeError, ValueError) as exc:
        if isinstance(exc, InvalidSignature):
            raise
        raise ValueError("unreadable") from exc
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise ValueError("version")
    for field in ("lid", "customer", "iat", "exp"):
        if not str(payload.get(field) or "").strip():
            raise ValueError("field")
    return payload


def _b64url(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))
