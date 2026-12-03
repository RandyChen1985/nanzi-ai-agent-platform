"""厂商许可证：验签、到期，以及没许可时页面和接口的提示。"""
from __future__ import annotations

import base64
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.vendor_license import (
    LicenseDecision,
    block_page,
    evaluate_license,
    load_public_key,
)

pytestmark = pytest.mark.no_infrastructure

_SH = ZoneInfo("Asia/Shanghai")


def _token(private: Ed25519PrivateKey, payload: dict, *, tamper: bool = False) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    left = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    signed = left + "x" if tamper else left
    sig = private.sign(signed.encode("ascii"))
    right = base64.urlsafe_b64encode(sig).decode().rstrip("=")
    return f"{left}.{right}"


def _pair():
    private = Ed25519PrivateKey.generate()
    return private, private.public_key()


def _payload(**over):
    body = {
        "v": 1,
        "lid": "lic_test",
        "customer": "示例客户",
        "iat": "2026-12-03",
        "exp": "2027-12-03",
    }
    body.update(over)
    return body


def test_public_key_file_is_ed25519():
    key = load_public_key()
    assert key.public_bytes_raw()


def test_production_without_license_is_blocked():
    decision = evaluate_license("", production=True, now=datetime(2026, 12, 3, tzinfo=_SH))
    assert decision.allowed is False
    assert "MOZI_LICENSE" in decision.message


def test_dev_without_license_is_allowed():
    decision = evaluate_license(None, production=False, now=datetime(2026, 12, 3, tzinfo=_SH))
    assert decision.allowed is True
    assert decision.warn is True


def test_valid_license_allows_twice():
    private, public = _pair()
    token = _token(private, _payload())
    now = datetime(2026, 12, 3, 8, tzinfo=_SH)
    first = evaluate_license(token, production=True, now=now, public_key=public)
    second = evaluate_license(token, production=True, now=now, public_key=public)
    assert first.allowed and second.allowed
    assert first.warn is False


def test_warns_within_14_days():
    private, public = _pair()
    token = _token(private, _payload(exp="2026-12-10"))
    decision = evaluate_license(
        token, production=True, now=datetime(2026, 12, 3, tzinfo=_SH), public_key=public
    )
    assert decision.allowed is True
    assert decision.warn is True
    assert "2026-12-10" in decision.message


def test_expired_next_day():
    private, public = _pair()
    token = _token(private, _payload(exp="2026-12-03"))
    decision = evaluate_license(
        token, production=True, now=datetime(2026, 12, 4, 0, 0, 1, tzinfo=_SH), public_key=public
    )
    assert decision.allowed is False
    assert "2026-12-03" in decision.message


def test_still_valid_on_expiry_evening():
    private, public = _pair()
    token = _token(private, _payload(exp="2026-12-03"))
    decision = evaluate_license(
        token, production=True, now=datetime(2026, 12, 3, 23, 30, tzinfo=_SH), public_key=public
    )
    assert decision.allowed is True


def test_bad_signature():
    private, public = _pair()
    token = _token(private, _payload(), tamper=True)
    decision = evaluate_license(token, production=True, now=datetime(2026, 12, 3, tzinfo=_SH), public_key=public)
    assert decision.allowed is False
    assert "签名无效" in decision.message


def test_dev_with_expired_license_is_blocked():
    private, public = _pair()
    token = _token(private, _payload(exp="2026-01-01"))
    decision = evaluate_license(
        token, production=False, now=datetime(2026, 12, 3, tzinfo=_SH), public_key=public
    )
    assert decision.allowed is False


def test_bad_version():
    private, public = _pair()
    token = _token(private, _payload(v=2))
    decision = evaluate_license(token, production=True, now=datetime(2026, 12, 3, tzinfo=_SH), public_key=public)
    assert decision.allowed is False


def test_block_page_contains_message_and_escapes():
    html = block_page("请配置 <MOZI_LICENSE>")
    assert "服务尚未获得许可" in html
    assert "place-items: center" in html
    assert "/favicon.png" in html
    assert "&lt;MOZI_LICENSE&gt;" in html
    assert "<MOZI_LICENSE>" not in html


def test_http_gate_shows_page_and_json(monkeypatch):
    from app.core import vendor_license as mod

    monkeypatch.setattr(
        mod,
        "current_decision",
        lambda: LicenseDecision(False, False, "未配置厂商许可证。请向厂商索取 MOZI_LICENSE，写入环境变量后重启服务。"),
    )
    app = FastAPI()
    app.add_middleware(mod.VendorLicenseMiddleware)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/portal/auth/me")
    def me():
        return {"ok": True}

    @app.get("/")
    def home():
        return {"app": True}

    @app.get("/favicon.png")
    def icon():
        return {"icon": True}

    client = TestClient(app)
    page = client.get("/", headers={"accept": "text/html"})
    assert page.status_code == 403
    assert "服务尚未获得许可" in page.text
    assert "MOZI_LICENSE" in page.text
    api = client.get("/api/portal/auth/me")
    assert api.status_code == 403
    assert api.json()["message"].startswith("未配置厂商许可证")
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/favicon.png").json()["icon"] is True
