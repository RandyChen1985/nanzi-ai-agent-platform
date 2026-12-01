"""分享解锁限流：Redis 不可用时不得静默放行密码爆破。"""

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.core.rate_limit import RateLimitUnavailableError
from app.services import conversation_share_service as conv_share

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_assert_unlock_missing_redis_raises():
    with patch("app.core.redis.get_redis", AsyncMock(return_value=None)):
        with pytest.raises(RateLimitUnavailableError):
            await conv_share.assert_unlock_allowed("share1", "1.2.3.4")


@pytest.mark.asyncio
async def test_assert_unlock_redis_get_error_raises():
    broken = AsyncMock()
    broken.get = AsyncMock(side_effect=RuntimeError("redis down"))
    with patch("app.core.redis.get_redis", AsyncMock(return_value=broken)):
        with pytest.raises(RateLimitUnavailableError):
            await conv_share.assert_unlock_allowed("share1", "1.2.3.4")


@pytest.mark.asyncio
async def test_register_unlock_failure_missing_redis_raises():
    with patch("app.core.redis.get_redis", AsyncMock(return_value=None)):
        with pytest.raises(RateLimitUnavailableError):
            await conv_share.register_unlock_failure("share1", "1.2.3.4")


def test_public_unlock_endpoints_map_guard_unavailable_to_503():
    """公开解锁接口必须把防护不可用映射为 503，不能落到 500。"""
    share_src = Path("app/api/v1/endpoints/share.py").read_text(encoding="utf-8")
    file_src = Path("app/api/v1/endpoints/file_share.py").read_text(encoding="utf-8")
    assert "RateLimitUnavailableError" in share_src
    assert "RateLimitUnavailableError" in file_src
    assert "503" in share_src
    assert "503" in file_src