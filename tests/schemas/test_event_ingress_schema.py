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


def test_event_source_update_accepts_ip_policy():
    from app.schemas.event_ingress import EventSourceUpdate

    u = EventSourceUpdate(ip_policy=[{"pattern": "10.10.*.*", "action": "allow"}])
    assert u.ip_policy is not None
    assert u.ip_policy[0].pattern == "10.10.*.*"
    assert u.ip_policy[0].action == "allow"


def test_event_source_out_ip_policy_roundtrip_dict():
    from app.schemas.event_ingress import EventSourceOut, IpPolicyRule

    out = EventSourceOut(
        id="s1",
        source_key="k",
        name="n",
        enabled=True,
        verify_header="x-signature",
        ip_policy=[IpPolicyRule(pattern="0.0.0.0", action="allow")],
    )
    dumped = out.model_dump(mode="json")
    assert dumped["ip_policy"] == [{"pattern": "0.0.0.0", "action": "allow"}]