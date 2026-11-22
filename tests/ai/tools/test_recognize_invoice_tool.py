"""Tests for recognize_invoice tool."""
from __future__ import annotations

import json

import pytest

from app.services.ai.tools.invoice_recognition_tool import build_invoice_metadata, recognize_invoice
from app.services.ai.tools.registry import ToolRegistry

pytestmark = pytest.mark.no_infrastructure


def test_recognize_invoice_tool_registered_and_read_only():
    from app.services.ai.grounding.models import EvidenceType
    from app.services.ai.runtime.agentscope.tools import (
        READ_ONLY_TOOL_NAMES,
        infer_runtime_permission_scope,
    )
    from app.services.ai.tools.registry import TOOL_EVIDENCE_TYPES

    assert "recognize_invoice" in ToolRegistry._registry
    assert "recognize_invoice" in READ_ONLY_TOOL_NAMES
    assert infer_runtime_permission_scope("recognize_invoice", "static") == "read"
    assert TOOL_EVIDENCE_TYPES.get("recognize_invoice") == frozenset({EvidenceType.USER_FILE})
    assert "recognize_invoice" in ToolRegistry.TOOLS_WITH_INTERNAL_LLM
    assert getattr(recognize_invoice, "name", "") == "recognize_invoice"


def test_build_invoice_metadata_strips_sensitive_noise():
    meta = build_invoice_metadata(
        {
            "ok": True,
            "verify_mode_applied": "auto",
            "models_used": ["a", "b"],
            "candidates": {"amount_total": [1, 2]},
            "timing_ms": 12,
            "secondary_triggered": True,
            "fields": {"amount_total": None},
        }
    )
    assert meta["conflict_fields"] == ["amount_total"]
    assert meta["secondary_triggered"] is True
    assert "fields" not in meta


@pytest.mark.asyncio
async def test_recognize_invoice_returns_json_string(monkeypatch, tmp_path):
    data_root = tmp_path / "data"
    data_root.mkdir()
    img = data_root / "i.png"
    img.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
        b"\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    monkeypatch.setattr(
        "app.services.ai.tools.invoice_recognition_tool.validate_safe_path",
        lambda p: str(img),
    )

    async def fake_run(**kwargs):
        return {
            "ok": True,
            "fields": {"amount_total": 1.0},
            "needs_user_confirm": [],
            "models_used": ["m"],
            "verify_mode_applied": "off",
            "_secondary_triggered": False,
        }

    async def fake_chain():
        return ["m"]

    async def fake_mode():
        return "off"

    monkeypatch.setattr(
        "app.services.ai.tools.invoice_recognition_tool.run_invoice_recognition",
        fake_run,
    )
    monkeypatch.setattr(
        "app.services.ai.tools.invoice_recognition_tool.resolve_invoice_vision_chain",
        fake_chain,
    )
    monkeypatch.setattr(
        "app.services.ai.tools.invoice_recognition_tool.resolve_default_verify_mode",
        fake_mode,
    )
    monkeypatch.setattr(
        "app.services.ai.tools.invoice_recognition_tool.image_path_to_data_url",
        lambda _p: "data:image/png;base64,xx",
    )

    raw = await recognize_invoice.ainvoke(
        {"path": str(img), "region": "cn", "verify_mode": "off"}
    )
    data = json.loads(raw)
    assert data["ok"] is True
    assert data["fields"]["amount_total"] == 1.0
