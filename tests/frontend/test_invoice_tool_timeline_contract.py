from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend" / "src"


def test_invoice_metadata_wired_through_timeline_and_sse():
    process = (FRONTEND / "utils" / "processTimeline.ts").read_text(encoding="utf-8")
    assert "export type InvoiceToolMetadata" in process
    assert "invoice_metadata?: InvoiceToolMetadata" in process
    assert "invoice_metadata" in process

    handlers = (FRONTEND / "utils" / "agentscopeSseHandlers.ts").read_text(encoding="utf-8")
    assert "invoice_metadata" in handlers

    timeline = (FRONTEND / "components" / "chat" / "ChatExecutionTimeline.vue").read_text(
        encoding="utf-8"
    )
    assert "invoiceMetadataSummary" in timeline
    assert "invoice_metadata" in timeline

    embed = (FRONTEND / "views" / "EmbedChat.vue").read_text(encoding="utf-8")
    assert "invoice_metadata" in embed

    config = (FRONTEND / "views" / "SystemConfig.vue").read_text(encoding="utf-8")
    assert "invoice_vision_primary" in config
    assert "invoice_verify_mode_default" in config
