"""§10: stop new plaintext: secret_ref writes; support enc:v1: at rest."""

from __future__ import annotations

import pytest

from app.services.events import ingest_service as ing

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_get_secret_plaintext_legacy_still_reads():
    assert await ing.get_secret("plaintext:hello") == "hello"


@pytest.mark.asyncio
async def test_get_secret_enc_v1_roundtrip(monkeypatch):
    # Use real encrypt/decrypt via api key manager when available; else stub.
    from app.utils.encryption import get_api_key_manager

    manager = get_api_key_manager()
    cipher = manager.encrypt_api_key("hmac-secret-value")
    ref = f"{ing.ENCRYPTED_SECRET_PREFIX}{cipher}"
    assert not ref.startswith(ing.PLAINTEXT_SECRET_PREFIX)
    assert await ing.get_secret(ref) == "hmac-secret-value"


def test_build_encrypted_secret_ref_never_plaintext():
    ref = ing.build_encrypted_secret_ref("tok-123")
    assert ref.startswith(ing.ENCRYPTED_SECRET_PREFIX)
    assert "plaintext:" not in ref
    assert "tok-123" not in ref
