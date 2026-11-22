import pytest

pytestmark = pytest.mark.no_infrastructure

from app.services.ai.invoice.rules import validate_invoice_fields


def test_amount_mismatch_fails():
    r = validate_invoice_fields(
        {
            "amount_net": 100.0,
            "tax_amount": 13.0,
            "amount_total": 120.0,
            "invoice_date": "2026-11-01",
            "invoice_number": "123",
            "seller_tax_id": "91110000MA01234567",
        },
        "cn",
    )
    assert r.ok is False
    assert any("amount" in f.lower() or "价税" in f for f in r.failures)


def test_consistent_amounts_pass():
    r = validate_invoice_fields(
        {
            "amount_net": 100.0,
            "tax_amount": 13.0,
            "amount_total": 113.0,
            "invoice_date": "2026-11-01",
            "invoice_number": "123",
            "seller_tax_id": "91110000MA01234567",
        },
        "cn",
    )
    assert r.ok is True
