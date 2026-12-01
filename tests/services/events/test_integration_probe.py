"""Unit tests for event-source integration probe (admin 一键验通)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.schemas.event_ingress import IngestResult
from app.services.events.ip_policy import IpPolicyError

pytestmark = pytest.mark.no_infrastructure


def _source(**kwargs):
    defaults = {
        "id": "src-1",
        "source_key": "partner-a",
        "name": "Partner A",
        "enabled": True,
        "verify_header": "x-signature",
        "verify_prefix": "sha256=",
        "secret_ref": "plaintext:test-secret",
        "mapping_spec": {
            "external_id": "$.id",
            "type_template": "probe.ping",
            "subject": "$.id",
            "summary": "$.message",
        },
        "mapping_draft": None,
        "ip_policy_json": [{"pattern": "0.0.0.0", "action": "allow"}],
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


@pytest.mark.asyncio
async def test_probe_fails_without_published_mapping(monkeypatch):
    from app.services.events import integration_probe as ip

    source = _source(mapping_spec=None, secret_ref="plaintext:x")
    session = MagicMock()
    result = await ip.run_integration_probe(
        session, source, client_ip="127.0.0.1", body=None
    )
    assert result.ok is False
    assert result.steps[0].id == "prerequisites"
    assert result.steps[0].ok is False
    assert any(s.skipped for s in result.steps[1:])


@pytest.mark.asyncio
async def test_probe_fails_on_ip_deny_and_skips_rest(monkeypatch):
    from app.services.events import integration_probe as ip

    source = _source(ip_policy_json=[{"pattern": "10.0.0.1", "action": "allow"}])

    def boom(client_ip, policy):
        raise IpPolicyError(
            code="ip_denied",
            message="来源 IP 未在允许范围内",
            matched_rule="default_deny",
        )

    monkeypatch.setattr(ip, "assert_ip_allowed", boom)
    session = MagicMock()
    result = await ip.run_integration_probe(
        session, source, client_ip="127.0.0.1", body=None
    )
    assert result.ok is False
    ip_step = next(s for s in result.steps if s.id == "ip_policy")
    assert ip_step.ok is False
    assert "允许范围" in ip_step.detail
    ingest_step = next(s for s in result.steps if s.id == "ingest")
    assert ingest_step.skipped is True


@pytest.mark.asyncio
async def test_probe_success_path_marks_nanzi_probe_prefix(monkeypatch):
    from app.services.events import integration_probe as ip

    source = _source()
    session = AsyncMock()
    inbound = SimpleNamespace(
        id="evt-probe-1",
        source_key="partner-a",
        status="queued",
        route_hits=["route-1"],
        dispatch=None,
    )
    session.get = AsyncMock(return_value=inbound)

    async def fake_ingest(session, source_key, body, headers, *, client_ip):
        assert source_key == "partner-a"
        assert "x-signature" in {k.lower(): v for k, v in headers.items()} or any(
            k.lower() == "x-signature" for k in headers
        )
        return IngestResult(
            event_id="evt-probe-1",
            duplicate=False,
            routed=["route-1"],
            queued=True,
            ignored=False,
        )

    monkeypatch.setattr(ip, "ingest_webhook", fake_ingest)
    monkeypatch.setattr(ip, "get_secret", AsyncMock(return_value="test-secret"))
    monkeypatch.setattr(
        ip,
        "build_event_outcome",
        lambda ev: {
            "event": ev.id,
            "routed": ["route-1"],
            "paused": [],
            "runs": [
                {
                    "run": "pending",
                    "rule": "route-1",
                    "state": "queued",
                    "attempts": 0,
                    "error": None,
                    "finishedAt": None,
                    "summary": None,
                    "events": None,
                }
            ],
        },
    )

    result = await ip.run_integration_probe(
        session, source, client_ip="127.0.0.1", body=None
    )
    assert result.ok is True
    assert result.event_id == "evt-probe-1"
    assert result.probe_external_id
    assert result.probe_external_id.startswith(ip.PROBE_EXTERNAL_ID_PREFIX)
    assert all(s.ok and not s.skipped for s in result.steps)
    outcome = next(s for s in result.steps if s.id == "outcome")
    assert "queued" in outcome.detail


@pytest.mark.asyncio
async def test_probe_routing_empty_fails_overall(monkeypatch):
    from app.services.events import integration_probe as ip

    source = _source()
    session = AsyncMock()
    inbound = SimpleNamespace(
        id="evt-2",
        source_key="partner-a",
        status="unmatched",
        route_hits=[],
        dispatch=None,
    )
    session.get = AsyncMock(return_value=inbound)

    async def fake_ingest(*args, **kwargs):
        return IngestResult(
            event_id="evt-2",
            duplicate=False,
            routed=[],
            queued=False,
            ignored=False,
        )

    monkeypatch.setattr(ip, "ingest_webhook", fake_ingest)
    monkeypatch.setattr(ip, "get_secret", AsyncMock(return_value="test-secret"))
    monkeypatch.setattr(
        ip,
        "build_event_outcome",
        lambda ev: {"event": ev.id, "routed": [], "paused": [], "runs": []},
    )

    result = await ip.run_integration_probe(
        session, source, client_ip="127.0.0.1", body={"id": "x"}
    )
    assert result.ok is False
    routing = next(s for s in result.steps if s.id == "routing")
    assert routing.ok is False
    assert "无路由" in routing.detail or "路由" in routing.detail
