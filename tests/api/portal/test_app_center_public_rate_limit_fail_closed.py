"""应用中心外链换票 / 升会话：公开限流 Redis 不可用时 fail-closed。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException, Request, Response

from app.api.portal.endpoints.app_center import ExternalTokenRequest
from app.core.rate_limit import RateLimitUnavailableError

pytestmark = pytest.mark.no_infrastructure


def _request(host: str = "203.0.113.10") -> Request:
    scope = {
        "type": "http",
        "headers": [],
        "client": (host, 443),
    }
    return Request(scope)


@pytest.mark.asyncio
async def test_external_token_rate_limit_unavailable_returns_503():
    from app.api.portal.endpoints import app_center

    mock_hit = AsyncMock(side_effect=RateLimitUnavailableError("redis down"))
    body = ExternalTokenRequest(ticket="tkt_test")
    with patch.object(app_center, "hit_rate_limit", mock_hit):
        with pytest.raises(HTTPException) as exc_info:
            await app_center.exchange_external_token(_request(), body)
    assert exc_info.value.status_code == 503
    _, kwargs = mock_hit.await_args
    assert kwargs.get("fail_closed") is True


@pytest.mark.asyncio
async def test_external_session_rate_limit_unavailable_returns_503():
    from app.api.portal.endpoints import app_center

    mock_hit = AsyncMock(side_effect=RateLimitUnavailableError("redis down"))
    fake_db = SimpleNamespace()
    with patch.object(app_center, "hit_rate_limit", mock_hit):
        with pytest.raises(HTTPException) as exc_info:
            await app_center.bootstrap_external_session(
                _request(),
                Response(),
                authorization="Bearer act_test",
                db=fake_db,  # type: ignore[arg-type]
            )
    assert exc_info.value.status_code == 503
    _, kwargs = mock_hit.await_args
    assert kwargs.get("fail_closed") is True


def test_app_center_public_rate_limit_fail_closed_contract():
    from pathlib import Path

    src = Path("app/api/portal/endpoints/app_center.py").read_text(encoding="utf-8")
    token_block = src.split('async def exchange_external_token', 1)[1].split(
        "async def bootstrap_external_session", 1
    )[0]
    session_block = src.split("async def bootstrap_external_session", 1)[1].split(
        "@", 1
    )[0]
    for block in (token_block, session_block):
        assert "fail_closed=True" in block
        assert "RateLimitUnavailableError" in block