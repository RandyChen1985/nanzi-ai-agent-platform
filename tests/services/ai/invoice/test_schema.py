import pytest

pytestmark = pytest.mark.no_infrastructure

from app.services.ai.invoice.schema import empty_fields, normalize_fields, parse_model_json


def test_empty_fields_has_cn_and_overseas_keys():
    f = empty_fields()
    assert f["invoice_code"] is None
    assert f["invoice_no"] is None
    assert f["amount_total"] is None
    assert f["currency"] is None


def test_normalize_amount_and_blank_string():
    out = normalize_fields(
        {"amount_total": "113.00", "buyer_name": "  ", "invoice_date": "2026/11/01"}
    )
    assert out["amount_total"] == 113.0
    assert out["buyer_name"] is None
    assert out["invoice_date"] == "2026-11-01"


def test_parse_model_json_fenced_and_plain():
    assert parse_model_json('{"amount_total": 1}')["amount_total"] == 1
    assert parse_model_json("```json\n{\"amount_total\": 2}\n```")["amount_total"] == 2
    assert parse_model_json("not json") is None
