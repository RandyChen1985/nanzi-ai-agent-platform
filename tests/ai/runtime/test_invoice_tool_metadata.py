import json

import pytest

pytestmark = pytest.mark.no_infrastructure

from app.services.ai.runners.assistant_agent_runner import _build_invoice_tool_metadata


def test_build_invoice_tool_metadata_from_json_string():
    payload = {
        "ok": True,
        "verify_mode_applied": "auto",
        "models_used": ["vl-a", "vl-b"],
        "candidates": {"amount_total": [1, 2]},
        "timing_ms": 100,
        "secondary_triggered": True,
    }
    meta = _build_invoice_tool_metadata("recognize_invoice", json.dumps(payload))
    assert meta is not None
    assert meta["verify_mode_applied"] == "auto"
    assert meta["conflict_fields"] == ["amount_total"]
    assert meta["secondary_triggered"] is True


def test_build_invoice_tool_metadata_ignores_other_tools():
    assert _build_invoice_tool_metadata("read_image", '{"ok": true}') is None
