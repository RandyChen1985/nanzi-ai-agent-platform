"""Schemas for enterprise event ingress."""

import pytest

pytestmark = pytest.mark.no_infrastructure


def test_ingest_result_includes_event_alias():
    from app.schemas.event_ingress import IngestResult

    r = IngestResult(
        event_id="e1",
        duplicate=False,
        routed=["r1"],
        queued=True,
    )
    data = r.model_dump(mode="json")
    assert data["event_id"] == "e1"
    assert data["event"] == "e1"
    assert data["duplicate"] is False
    assert data["routed"] == ["r1"]
    assert data["queued"] is True


def test_ingest_result_event_alias_null_when_ignored():
    from app.schemas.event_ingress import IngestResult

    r = IngestResult(event_id=None, ignored=True)
    data = r.model_dump(mode="json")
    assert data["event_id"] is None
    assert data["event"] is None