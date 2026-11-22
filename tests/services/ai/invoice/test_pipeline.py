import json

import pytest

pytestmark = pytest.mark.no_infrastructure

from app.services.ai.invoice.pipeline import run_invoice_recognition


@pytest.mark.asyncio
async def test_auto_triggers_secondary_on_amount_mismatch(monkeypatch):
    calls = []

    async def vision(model, data_url, prompt):
        calls.append(model)
        if model == "m1":
            return json.dumps(
                {
                    "region": "cn",
                    "amount_net": 100,
                    "tax_amount": 13,
                    "amount_total": 120,
                    "invoice_number": "1",
                    "invoice_date": "2026-11-01",
                    "seller_tax_id": "91110000MA01234567",
                }
            )
        return json.dumps({"amount_total": 113})

    monkeypatch.setattr(
        "app.services.ai.invoice.pipeline.image_path_to_data_url",
        lambda _p: "data:image/png;base64,xx",
    )
    out = await run_invoice_recognition(
        image_path="/tmp/x.png",
        region="cn",
        verify_mode="auto",
        vision_invoke=vision,
        chain=["m1", "m2"],
    )
    assert "m2" in calls
    assert out["verify_mode_applied"] == "auto"
    assert out["ok"] is True


@pytest.mark.asyncio
async def test_always_conflict_nulls_amount(monkeypatch):
    async def vision(model, data_url, prompt):
        if model == "m1":
            return json.dumps(
                {
                    "region": "cn",
                    "amount_total": 100,
                    "invoice_number": "1",
                    "invoice_date": "2026-11-01",
                }
            )
        return json.dumps(
            {
                "region": "cn",
                "amount_total": 200,
                "invoice_number": "1",
                "invoice_date": "2026-11-01",
            }
        )

    monkeypatch.setattr(
        "app.services.ai.invoice.pipeline.image_path_to_data_url",
        lambda _p: "data:image/png;base64,xx",
    )
    out = await run_invoice_recognition(
        image_path="/tmp/x.png",
        region="cn",
        verify_mode="always",
        vision_invoke=vision,
        chain=["m1", "m2"],
    )
    assert out["fields"]["amount_total"] is None
    assert "amount_total" in out["needs_user_confirm"]
    assert out["candidates"]["amount_total"] == [100.0, 200.0]
