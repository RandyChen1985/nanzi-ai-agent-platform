"""`/internal/script-credential` 访问护栏与限流 fail-closed。"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import Request

from app.api.internal import access_guard

pytestmark = pytest.mark.no_infrastructure


def _request(
    *,
    host: str = "127.0.0.1",
    gate: str | None = None,
) -> Request:
  headers = {}
  if gate is not None:
      headers["X-Nanzi-Internal-Gate"] = gate
  scope = {
      "type": "http",
      "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
      "client": (host, 12345),
  }
  return Request(scope)


def test_loopback_client_allowed_when_private_only(monkeypatch):
    fake = SimpleNamespace(INTERNAL_ALLOW_PRIVATE_ONLY=True)
    monkeypatch.setattr(access_guard, "_settings", lambda: fake)
    denied = access_guard.check_internal_client_ip(_request(host="127.0.0.1"))
    assert denied is None


def test_public_client_denied_when_private_only(monkeypatch):
    fake = SimpleNamespace(
        INTERNAL_ALLOW_PRIVATE_ONLY=True,
    )
    monkeypatch.setattr(access_guard, "_settings", lambda: fake)
    denied = access_guard.check_internal_client_ip(_request(host="8.8.8.8"))
    assert denied is not None
    assert denied.status_code == 403


def test_non_prod_requires_gate_when_secret_configured(monkeypatch):
    fake = SimpleNamespace(
        is_production=False,
        INTERNAL_GATE_SECRET="dev-gate",
        INTERNAL_ALLOW_PRIVATE_ONLY=True,
    )

    def _fake_settings():
        return fake

    monkeypatch.setattr(access_guard, "_settings", _fake_settings)
    denied = access_guard.check_internal_gate_header(_request(host="127.0.0.1"))
    assert denied is not None

    ok = access_guard.check_internal_gate_header(
        _request(host="127.0.0.1", gate="dev-gate")
    )
    assert ok is None


@pytest.mark.asyncio
async def test_script_credential_rate_limit_fail_closed():
    from app.api.internal import script_credential as sc
    from app.core.rate_limit import RateLimitUnavailableError

    claims = SimpleNamespace(jti="jti-1", user_id="1", conversation_id="c1", dept_code="")
    mock_hit = AsyncMock(side_effect=RateLimitUnavailableError("redis down"))
    with (
        patch.object(sc, "verify_ticket", return_value=claims),
        patch.object(sc, "hit_rate_limit", mock_hit),
    ):
        resp = await sc.get_script_credential(
            _request(),
            sc.ScriptCredentialRequest(key="k"),
            x_nanzi_ticket="ticket",
        )
    assert resp.status_code == 503
    body = resp.body.decode()
    assert "限流" in body or "rate" in body.lower()
    mock_hit.assert_awaited_once()
    _, kwargs = mock_hit.await_args
    assert kwargs.get("fail_closed") is True


@pytest.mark.asyncio
async def test_script_credential_list_rate_limit_fail_closed():
    from app.api.internal import script_credential as sc
    from app.core.rate_limit import RateLimitUnavailableError

    claims = SimpleNamespace(jti="jti-2", user_id="1", conversation_id="c1", dept_code="")
    mock_hit = AsyncMock(side_effect=RateLimitUnavailableError("redis down"))
    with (
        patch.object(sc, "verify_ticket", return_value=claims),
        patch.object(sc, "hit_rate_limit", mock_hit),
        patch.object(
            sc.secret_resolver,
            "list_keys_for_script",
            AsyncMock(return_value=[]),
        ),
        patch.object(sc.secret_resolver, "script_channel_open", AsyncMock(return_value=True)),
    ):
        resp = await sc.list_script_credentials(
            _request(),
            x_nanzi_ticket="ticket",
        )
    assert resp.status_code == 503
    _, kwargs = mock_hit.await_args
    assert kwargs.get("fail_closed") is True


def test_script_credential_hit_rate_limit_uses_fail_closed_flag():
    from pathlib import Path

    src = Path("app/api/internal/script_credential.py").read_text(encoding="utf-8")
    assert src.count("fail_closed=True") >= 2
    assert "RateLimitUnavailableError" in src