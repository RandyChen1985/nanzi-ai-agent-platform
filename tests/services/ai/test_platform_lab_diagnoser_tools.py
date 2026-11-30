"""Unit smoke for Platform Lab diagnoser tools (no live Lab/DB required)."""

from __future__ import annotations

import json

import pytest

from app.services.ai.tools.platform_lab_diagnoser_tools import (
    LabContractLookupTool,
    lab_contract_lookup,
)
from app.services.ai.tools.registry import ToolRegistry


@pytest.mark.asyncio
async def test_lab_contract_lookup_known_cell():
    raw = await lab_contract_lookup.ainvoke({"cell_id": "ev.ingest"})
    data = json.loads(raw)
    assert data["ok"] is True
    assert data["found"] is True
    assert "HMAC" in data["contract"]["auth"]


@pytest.mark.asyncio
async def test_lab_contract_lookup_unknown_cell():
    tool = LabContractLookupTool()
    raw = await tool.ainvoke({"cell_id": "no.such.cell"})
    data = json.loads(raw)
    assert data["ok"] is True
    assert data["found"] is False


def test_diagnoser_tools_in_static_registry():
    known = ToolRegistry.known_static_tool_names()
    for name in (
        "lab_call_logs_search",
        "platform_audit_search",
        "app_executions_lookup",
        "lab_contract_lookup",
    ):
        assert name in known
