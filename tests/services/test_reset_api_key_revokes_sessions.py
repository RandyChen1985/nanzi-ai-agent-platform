"""P0：reset_api_key 须吊销该用户全部门户会话。"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.auth_service import AuthService

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_reset_api_key_calls_revoke_sessions_for_user():
    db = AsyncMock()
    user = SimpleNamespace(
        id=5,
        api_key_hash="old-hash",
        api_key_encrypted="enc",
    )
    db.get = AsyncMock(return_value=user)
    db.commit = AsyncMock()

    redis = AsyncMock()
    with patch("app.services.auth_service.get_api_key_manager") as mgr_cls, patch(
        "app.services.auth_service.get_redis", new_callable=AsyncMock, return_value=redis
    ), patch.object(
        AuthService, "revoke_sessions_for_user", new_callable=AsyncMock
    ) as revoke:
        mgr = mgr_cls.return_value
        mgr.generate_api_key.return_value = ("NEW_PLAIN", "enc_new", "hash_new")

        key = await AuthService.reset_api_key(5, db=db)

    assert key == "NEW_PLAIN"
    revoke.assert_awaited_once_with(5)