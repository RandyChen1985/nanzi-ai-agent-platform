"""§10: duplicate path re-enqueues when event is still queued (queue breakpoint heal)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.schemas.event_ingress import IngestResult
from app.services.events import ingest_service as ing

pytestmark = pytest.mark.no_infrastructure

_ALLOW_ALL_IP_POLICY = [{"pattern": "0.0.0.0", "action": "allow"}]
_CLIENT_IP = "127.0.0.1"


@pytest.mark.asyncio
async def test_duplicate_still_queued_reenqueues(monkeypatch):
    existing = SimpleNamespace(
        id="evt-dup",
        source_key="erp",
        external_id="ord-1",
        status="queued",
        route_hits=["route-a"],
    )
    source = SimpleNamespace(
        source_key="erp",
        enabled=True,
        secret_ref="plaintext:secret",
        verify_header="x-signature",
        verify_prefix="",
        mapping_spec={
            "external_id": "data.id",
            "type_template": "order.{data.kind}",
        },
        ip_policy_json=_ALLOW_ALL_IP_POLICY,
    )

    session = MagicMock()
    enqueue = AsyncMock()
    monkeypatch.setattr(ing, "enqueue_event_dispatch", enqueue)
    monkeypatch.setattr(ing, "_load_enabled_source", AsyncMock(return_value=source))
    monkeypatch.setattr(ing, "get_secret", AsyncMock(return_value="secret"))
    monkeypatch.setattr(
        ing,
        "verify_hmac_sha256",
        MagicMock(),  # skip real verify
    )
    monkeypatch.setattr(
        ing,
        "_load_existing_event",
        AsyncMock(return_value=existing),
    )

    body = b'{"data":{"id":"ord-1","kind":"paid"}}'
    result = await ing.ingest_webhook(
        session,
        "erp",
        body,
        {"x-signature": "unused"},
        client_ip=_CLIENT_IP,
    )

    assert isinstance(result, IngestResult)
    assert result.duplicate is True
    assert result.queued is True
    assert result.event_id == "evt-dup"
    enqueue.assert_awaited_once_with("evt-dup")


@pytest.mark.asyncio
async def test_duplicate_already_dispatched_does_not_reenqueue(monkeypatch):
    existing = SimpleNamespace(
        id="evt-done",
        source_key="erp",
        external_id="ord-2",
        status="dispatched",
        route_hits=["route-a"],
    )
    source = SimpleNamespace(
        source_key="erp",
        enabled=True,
        secret_ref="plaintext:secret",
        verify_header="x-signature",
        verify_prefix="",
        mapping_spec={
            "external_id": "data.id",
            "type_template": "order.{data.kind}",
        },
        ip_policy_json=_ALLOW_ALL_IP_POLICY,
    )

    session = MagicMock()
    enqueue = AsyncMock()
    monkeypatch.setattr(ing, "enqueue_event_dispatch", enqueue)
    monkeypatch.setattr(ing, "_load_enabled_source", AsyncMock(return_value=source))
    monkeypatch.setattr(ing, "get_secret", AsyncMock(return_value="secret"))
    monkeypatch.setattr(ing, "verify_hmac_sha256", MagicMock())
    monkeypatch.setattr(
        ing, "_load_existing_event", AsyncMock(return_value=existing)
    )

    body = b'{"data":{"id":"ord-2","kind":"paid"}}'
    result = await ing.ingest_webhook(
        session,
        "erp",
        body,
        {"x-signature": "unused"},
        client_ip=_CLIENT_IP,
    )
    assert result.duplicate is True
    assert result.queued is False
    enqueue.assert_not_awaited()


@pytest.mark.asyncio
async def test_enqueue_failure_after_commit_leaves_queued(monkeypatch):
    """If Redis enqueue fails after DB commit, status stays queued for later heal."""
    source = SimpleNamespace(
        source_key="erp",
        enabled=True,
        secret_ref="plaintext:secret",
        verify_header="x-signature",
        verify_prefix="",
        mapping_spec={
            "external_id": "data.id",
            "type_template": "order.{data.kind}",
        },
        ip_policy_json=_ALLOW_ALL_IP_POLICY,
    )
    route = SimpleNamespace(id="route-a")

    inbound_holder: dict = {}

    class FakeInbound:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            inbound_holder["row"] = self

    session = MagicMock()
    session.add = MagicMock()
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    monkeypatch.setattr(ing, "InboundEvent", FakeInbound)
    monkeypatch.setattr(ing, "_load_enabled_source", AsyncMock(return_value=source))
    monkeypatch.setattr(ing, "get_secret", AsyncMock(return_value="secret"))
    monkeypatch.setattr(ing, "verify_hmac_sha256", MagicMock())
    monkeypatch.setattr(ing, "_load_existing_event", AsyncMock(return_value=None))
    monkeypatch.setattr(ing, "_match_routes", AsyncMock(return_value=[route]))
    monkeypatch.setattr(
        ing,
        "enqueue_event_dispatch",
        AsyncMock(side_effect=RuntimeError("redis down")),
    )

    body = b'{"data":{"id":"ord-new","kind":"paid"}}'
    result = await ing.ingest_webhook(
        session,
        "erp",
        body,
        {"x-signature": "unused"},
        client_ip=_CLIENT_IP,
    )

    assert result.queued is False  # enqueue failed
    assert result.duplicate is False
    assert result.event_id
    assert inbound_holder["row"].status == "queued"
    session.commit.assert_awaited()
