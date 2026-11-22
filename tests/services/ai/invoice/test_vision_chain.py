import pytest

pytestmark = pytest.mark.no_infrastructure

from app.services.ai.invoice.vision_chain import resolve_verify_mode


def test_verify_mode_priority():
    assert resolve_verify_mode("always", "off") == "always"
    assert resolve_verify_mode(None, "off") == "off"
    assert resolve_verify_mode(None, None) == "auto"
    assert resolve_verify_mode("nope", "auto") == "auto"


@pytest.mark.asyncio
async def test_chain_dedupes_and_skips_primary_dup(monkeypatch):
    async def fake_get(key):
        return {
            "invoice_vision_primary": "vl-a",
            "invoice_vision_secondary": "vl-a",
            "invoice_vision_fallbacks": "vl-b, vl-a, vl-c",
            "multimodal_model_name": "vl-default",
        }.get(key)

    monkeypatch.setattr("app.services.config_service.ConfigService.get", staticmethod(fake_get))

    async def supports(name):
        return True

    monkeypatch.setattr(
        "app.services.ai.multimodal_support.model_supports_multimodal",
        supports,
    )
    from app.services.ai.invoice.vision_chain import resolve_invoice_vision_chain

    assert await resolve_invoice_vision_chain() == ["vl-a", "vl-b", "vl-c"]
