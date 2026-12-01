"""嵌入公开入口限流在 Redis 不可用时必须 fail-closed（503）。"""

from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.core.rate_limit import RateLimitUnavailableError

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_enforce_rate_limit_maps_unavailable_to_503():
    from app.api.v1.endpoints import embed

    mock_hit = AsyncMock(side_effect=RateLimitUnavailableError("redis down"))
    with patch.object(embed, "hit_rate_limit", mock_hit):
        with pytest.raises(HTTPException) as exc_info:
            await embed._enforce_rate_limit("embed:ticket:1", 300)
    assert exc_info.value.status_code == 503
    mock_hit.assert_awaited_once()
    _, kwargs = mock_hit.await_args
    assert kwargs.get("fail_closed") is True


def test_embed_enforce_rate_limit_wiring_contract():
    from pathlib import Path

    src = Path("app/api/v1/endpoints/embed.py").read_text(encoding="utf-8")
    assert "fail_closed=True" in src
    assert "RateLimitUnavailableError" in src