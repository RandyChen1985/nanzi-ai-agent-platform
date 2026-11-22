import pytest

pytestmark = pytest.mark.no_infrastructure

from app.services.ai.invoice.merge import merge_field_maps


def test_conflict_nulls_field_and_lists_confirm():
    out = merge_field_maps(
        {"amount_total": 113.0, "invoice_number": "A"},
        {"amount_total": 112.0, "invoice_number": "A"},
        contested={"amount_total", "invoice_number"},
    )
    assert out.fields["amount_total"] is None
    assert out.candidates["amount_total"] == [113.0, 112.0]
    assert "amount_total" in out.needs_user_confirm
    assert out.fields["invoice_number"] == "A"
    assert out.field_status["invoice_number"]["source"] == "agreed"


def test_single_source_keeps_value_with_warning_on_critical():
    out = merge_field_maps({"amount_total": 10.0}, None)
    assert out.fields["amount_total"] == 10.0
    assert out.field_status["amount_total"]["source"] == "single_source"
