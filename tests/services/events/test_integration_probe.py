"""Unit tests for event-source integration probe (admin 一键验通)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.schemas.event_ingress import IngestResult
from app.services.events.ip_policy import IpPolicyError
from app.services.events.integration_probe import (
    PROBE_EXTERNAL_ID_PREFIX,
    bind_type_template_fields,
    build_probe_payload,
)

pytestmark = pytest.mark.no_infrastructure


def test_bind_type_template_fields_exact_and_wildcard():
    assert bind_type_template_fields("order.{$.kind}", "order.paid") == {"kind": "paid"}
    assert bind_type_template_fields(
        "oa.approval.{$.status}", "oa.approval.probe"
    ) == {"status": "probe"}
    assert bind_type_template_fields(
        "monitor.alert.{$.severity}", "monitor.alert.probe"
    ) == {"severity": "probe"}
    assert bind_type_template_fields("order.paid", "order.paid") is None


def test_build_probe_payload_fills_alert_id_and_case_id():
    probe_id = f"{PROBE_EXTERNAL_ID_PREFIX}abc"
    alert = build_probe_payload(
        mapping_spec={
            "external_id": "$.alert_id",
            "type_template": "monitor.alert.{$.severity}",
            "subject": "$.alert_id",
            "summary": "$.message",
        },
        route_type_patterns=["monitor.alert.*"],
        probe_external_id=probe_id,
        body=None,
    )
    assert alert["alert_id"] == probe_id
    assert alert["severity"] == "probe"

    contract = build_probe_payload(
        mapping_spec={
            "external_id": "$.case_id",
            "type_template": "contract.{$.action}",
            "subject": "$.case_id",
            "summary": "$.title",
        },
        route_type_patterns=["contract.*"],
        probe_external_id=probe_id,
        body=None,
    )
    assert contract["case_id"] == probe_id
    assert contract["action"] == "probe"


def test_build_probe_payload_binds_shop_kind_to_route():
    probe_id = f"{PROBE_EXTERNAL_ID_PREFIX}shop"
    body = build_probe_payload(
        mapping_spec={
            "external_id": "$.id",
            "type_template": "order.{$.kind}",
            "subject": "order-{$.order}",
            "summary": "$.note",
        },
        route_type_patterns=["order.paid"],
        probe_external_id=probe_id,
        body={"kind": "intake", "note": "x"},  # 样例错 kind 也应被路由纠正
    )
    assert body["kind"] == "paid"
    assert body["id"] == probe_id
    assert body["order"] == probe_id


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


def _inbound(**kwargs):
    defaults = {
        "id": "evt-probe-1",
        "source_key": "partner-a",
        "external_id": "nanzi-probe-abc",
        "status": "queued",
        "route_hits": ["route-1"],
        "dispatch": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


@pytest.mark.asyncio
async def test_probe_fails_when_source_disabled():
    from app.services.events import integration_probe as ip

    source = _source(enabled=False)
    result = await ip.run_integration_probe(
        MagicMock(), source, client_ip="127.0.0.1", body=None
    )
    assert result.ok is False
    assert result.steps[0].id == "prerequisites"
    assert "停用" in result.steps[0].detail


@pytest.mark.asyncio
async def test_probe_fails_without_published_mapping():
    from app.services.events import integration_probe as ip

    source = _source(mapping_spec=None, secret_ref="plaintext:x")
    result = await ip.run_integration_probe(
        MagicMock(), source, client_ip="127.0.0.1", body=None
    )
    assert result.ok is False
    assert result.steps[0].id == "prerequisites"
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
    result = await ip.run_integration_probe(
        MagicMock(), source, client_ip="127.0.0.1", body=None
    )
    assert result.ok is False
    ip_step = next(s for s in result.steps if s.id == "ip_policy")
    assert ip_step.ok is False
    assert "允许范围" in ip_step.detail
    assert next(s for s in result.steps if s.id == "ingest").skipped is True


@pytest.mark.asyncio
async def test_probe_success_uses_bearer_path(monkeypatch):
    from app.services.events import integration_probe as ip

    source = _source()
    inbound = _inbound()
    session = AsyncMock()
    session.get = AsyncMock(return_value=inbound)

    async def fake_ingest(session, source_key, body, headers, *, client_ip):
        assert any(k.lower() == "x-signature" for k in headers)
        return IngestResult(
            event_id="evt-probe-1",
            duplicate=False,
            routed=["route-1"],
            queued=True,
            ignored=False,
        )

    monkeypatch.setattr(ip, "_load_route_type_patterns", AsyncMock(return_value=[]))
    monkeypatch.setattr(ip, "ingest_webhook", fake_ingest)
    monkeypatch.setattr(ip, "get_secret", AsyncMock(return_value="test-secret"))
    monkeypatch.setattr(
        ip,
        "find_sources_for_bearer",
        AsyncMock(return_value=[source]),
    )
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
    assert result.probe_external_id.startswith(ip.PROBE_EXTERNAL_ID_PREFIX)
    outcome = next(s for s in result.steps if s.id == "outcome")
    assert outcome.ok is True
    assert "Bearer" in outcome.detail
    ip.find_sources_for_bearer.assert_awaited()


@pytest.mark.asyncio
async def test_probe_outcome_fails_when_bearer_mismatch(monkeypatch):
    from app.services.events import integration_probe as ip

    source = _source()
    inbound = _inbound()
    session = AsyncMock()
    session.get = AsyncMock(return_value=inbound)

    async def fake_ingest(*args, **kwargs):
        return IngestResult(
            event_id="evt-probe-1",
            duplicate=False,
            routed=["route-1"],
            queued=True,
            ignored=False,
        )

    monkeypatch.setattr(ip, "_load_route_type_patterns", AsyncMock(return_value=[]))
    monkeypatch.setattr(ip, "ingest_webhook", fake_ingest)
    monkeypatch.setattr(ip, "get_secret", AsyncMock(return_value="test-secret"))
    monkeypatch.setattr(ip, "find_sources_for_bearer", AsyncMock(return_value=[]))

    result = await ip.run_integration_probe(
        session, source, client_ip="127.0.0.1", body=None
    )
    assert result.ok is False
    outcome = next(s for s in result.steps if s.id == "outcome")
    assert outcome.ok is False
    assert "401" in outcome.detail or "Bearer" in outcome.detail


@pytest.mark.asyncio
async def test_probe_fails_when_stored_external_id_not_probe_prefix(monkeypatch):
    from app.services.events import integration_probe as ip

    source = _source()
    inbound = _inbound(external_id="order-999")
    session = AsyncMock()
    session.get = AsyncMock(return_value=inbound)

    async def fake_ingest(*args, **kwargs):
        return IngestResult(
            event_id="evt-probe-1",
            duplicate=False,
            routed=["route-1"],
            queued=True,
            ignored=False,
        )

    monkeypatch.setattr(ip, "_load_route_type_patterns", AsyncMock(return_value=[]))
    monkeypatch.setattr(ip, "ingest_webhook", fake_ingest)
    monkeypatch.setattr(ip, "get_secret", AsyncMock(return_value="test-secret"))

    result = await ip.run_integration_probe(
        session, source, client_ip="127.0.0.1", body=None
    )
    assert result.ok is False
    ingest_step = next(s for s in result.steps if s.id == "ingest")
    assert ingest_step.ok is False
    assert "nanzi-probe-" in ingest_step.detail


@pytest.mark.asyncio
async def test_probe_routing_empty_fails_overall(monkeypatch):
    from app.services.events import integration_probe as ip

    source = _source()
    inbound = _inbound(status="unmatched", route_hits=[])
    session = AsyncMock()
    session.get = AsyncMock(return_value=inbound)

    async def fake_ingest(*args, **kwargs):
        return IngestResult(
            event_id="evt-probe-1",
            duplicate=False,
            routed=[],
            queued=False,
            ignored=False,
        )

    monkeypatch.setattr(ip, "_load_route_type_patterns", AsyncMock(return_value=[]))
    monkeypatch.setattr(ip, "ingest_webhook", fake_ingest)
    monkeypatch.setattr(ip, "get_secret", AsyncMock(return_value="test-secret"))
    monkeypatch.setattr(ip, "find_sources_for_bearer", AsyncMock(return_value=[source]))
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
    assert "无路由" in routing.detail
    # outcome still runs Bearer path even when routing failed
    outcome = next(s for s in result.steps if s.id == "outcome")
    assert outcome.skipped is False
