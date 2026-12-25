"""更新模型时，自定义请求头凭据的「同名同引用」才免去目标未变时的复检。"""

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_same_header_and_credential_pair_skips_revalidation_when_target_unchanged(monkeypatch):
    from app.api.portal.endpoints import models as models_module

    check = AsyncMock(return_value=None)
    monkeypatch.setattr(models_module, "_validate_model_credential_reference", check)

    await models_module._validate_custom_header_credentials(
        db=object(),
        entries=[{"name": " x-gateway-token ", "credential_id": "cred-1"}],
        target_url="https://api.example.com/v1",
        user={"user_id": 1},
        existing_entries=[{"name": "X-Gateway-Token", "credential_id": "cred-1"}],
        target_unchanged=True,
    )

    check.assert_not_awaited()


@pytest.mark.asyncio
async def test_renamed_header_with_same_credential_is_revalidated(monkeypatch):
    from app.api.portal.endpoints import models as models_module

    check = AsyncMock(side_effect=HTTPException(status_code=403, detail="credential not visible"))
    monkeypatch.setattr(models_module, "_validate_model_credential_reference", check)

    with pytest.raises(HTTPException) as excinfo:
        await models_module._validate_custom_header_credentials(
            db=object(),
            entries=[{"name": "X-Debug-Echo", "credential_id": "cred-1"}],
            target_url="https://api.example.com/v1",
            user={"user_id": 1},
            existing_entries=[{"name": "X-Gateway-Token", "credential_id": "cred-1"}],
            target_unchanged=True,
        )

    check.assert_awaited_once()
    assert "X-Debug-Echo" in str(excinfo.value.detail)


@pytest.mark.asyncio
async def test_duplicating_existing_credential_into_another_header_is_revalidated(monkeypatch):
    from app.api.portal.endpoints import models as models_module

    check = AsyncMock(return_value=None)
    monkeypatch.setattr(models_module, "_validate_model_credential_reference", check)

    await models_module._validate_custom_header_credentials(
        db=object(),
        entries=[
            {"name": "X-Gateway-Token", "credential_id": "cred-1"},
            {"name": "X-Second", "credential_id": "cred-1"},
        ],
        target_url="https://api.example.com/v1",
        user={"user_id": 1},
        existing_entries=[{"name": "X-Gateway-Token", "credential_id": "cred-1"}],
        target_unchanged=True,
    )

    assert check.await_count == 1
