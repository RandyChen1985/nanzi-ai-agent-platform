"""Portal management APIs for event ingress (sources / routes / dry-run / replay)."""

from __future__ import annotations

from datetime import datetime

import hashlib
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventRoute, EventSource, InboundEvent

PREFIX_SOURCES = "/api/portal/event-sources"
PREFIX_ROUTES = "/api/portal/event-routes"
PREFIX_EVENTS = "/api/portal/inbound-events"

_TAG = f"evt_portal_{uuid.uuid4().hex[:8]}"


def _admin(admin_api_key: str) -> dict:
    return {"X-API-Key": admin_api_key}


def _user(valid_api_key: str) -> dict:
    return {"X-API-Key": valid_api_key}


def _mapping() -> dict:
    return {
        "external_id": "$.data.id",
        "type_template": "order.{$.data.kind}",
        "subject": "$.data.id",
        "summary": "$.data.note",
        "ping_when": {"path": "$.data.kind", "equals": "ping"},
    }


@pytest.fixture
async def cleanup_event_ingress():
    """Snapshot ids created under our tag prefix; purge only those rows."""
    keep_source_keys: set[str] = set()
    keep_route_ids: set[str] = set()
    keep_event_ids: set[str] = set()
    async with AsyncSessionLocal() as session:
        for row in (
            await session.execute(select(EventSource.source_key))
        ).scalars().all():
            keep_source_keys.add(row)
        for row in (await session.execute(select(EventRoute.id))).scalars().all():
            keep_route_ids.add(row)
        for row in (await session.execute(select(InboundEvent.id))).scalars().all():
            keep_event_ids.add(row)
    try:
        yield
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(InboundEvent).where(InboundEvent.source_key.like(f"{_TAG}%"))
            )
            await session.execute(
                delete(EventRoute).where(
                    (EventRoute.source_key.like(f"{_TAG}%"))
                    | (EventRoute.id.like(f"{_TAG}%"))
                )
            )
            await session.execute(
                delete(EventSource).where(EventSource.source_key.like(f"{_TAG}%"))
            )
            new_route_ids = (
                await session.execute(select(EventRoute.id))
            ).scalars().all()
            for rid in new_route_ids:
                if rid not in keep_route_ids:
                    await session.execute(delete(EventRoute).where(EventRoute.id == rid))
            new_event_ids = (
                await session.execute(select(InboundEvent.id))
            ).scalars().all()
            for eid in new_event_ids:
                if eid not in keep_event_ids:
                    await session.execute(
                        delete(InboundEvent).where(InboundEvent.id == eid)
                    )
            new_keys = (
                await session.execute(select(EventSource.source_key))
            ).scalars().all()
            for sk in new_keys:
                if sk not in keep_source_keys:
                    await session.execute(
                        delete(EventSource).where(EventSource.source_key == sk)
                    )
            await session.commit()


@pytest.mark.asyncio
async def test_non_admin_forbidden(
    client: AsyncClient, valid_api_key: str, cleanup_event_ingress
):
    resp = await client.get(PREFIX_SOURCES, headers=_user(valid_api_key))
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_event_source_crud(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    source_key = f"{_TAG}_src_crud"
    create = await client.post(
        PREFIX_SOURCES,
        headers=_admin(admin_api_key),
        json={
            "source_key": source_key,
            "name": "Portal CRUD Source",
            "description": "desc",
            "verify_header": "x-signature",
            "enabled": True,
        },
    )
    assert create.status_code == 200, create.text
    created = create.json()["data"]
    assert created["source_key"] == source_key
    assert created["id"]
    assert created.get("secret_ref") in (None, "")
    assert "plaintext:" not in json.dumps(created)

    listed = await client.get(PREFIX_SOURCES, headers=_admin(admin_api_key))
    assert listed.status_code == 200
    items = listed.json()["data"]["items"]
    assert any(i["source_key"] == source_key for i in items)

    got = await client.get(
        f"{PREFIX_SOURCES}/{created['id']}", headers=_admin(admin_api_key)
    )
    assert got.status_code == 200
    assert got.json()["data"]["name"] == "Portal CRUD Source"

    updated = await client.patch(
        f"{PREFIX_SOURCES}/{created['id']}",
        headers=_admin(admin_api_key),
        json={"name": "Renamed", "enabled": False},
    )
    assert updated.status_code == 200
    assert updated.json()["data"]["name"] == "Renamed"
    assert updated.json()["data"]["enabled"] is False

    deleted = await client.delete(
        f"{PREFIX_SOURCES}/{created['id']}", headers=_admin(admin_api_key)
    )
    assert deleted.status_code == 200
    # soft-disable still returns 200; subsequent get may show enabled=False
    after = await client.get(
        f"{PREFIX_SOURCES}/{created['id']}", headers=_admin(admin_api_key)
    )
    assert after.status_code == 200
    assert after.json()["data"]["enabled"] is False


@pytest.mark.asyncio
async def test_event_source_ip_policy_patch_and_get(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    source_key = f"{_TAG}_src_ip_policy"
    created = (
        await client.post(
            PREFIX_SOURCES,
            headers=_admin(admin_api_key),
            json={"source_key": source_key, "name": "IP Policy Source"},
        )
    )
    assert created.status_code == 200, created.text
    body = created.json()["data"]
    assert body.get("ip_policy") is None

    source_id = body["id"]
    patch_ok = await client.patch(
        f"{PREFIX_SOURCES}/{source_id}",
        headers=_admin(admin_api_key),
        json={
            "ip_policy": [
                {"pattern": "10.10.*.*", "action": "allow"},
                {"pattern": "1.2.3.4", "action": "deny"},
            ],
        },
    )
    assert patch_ok.status_code == 200, patch_ok.text
    patched = patch_ok.json()["data"]
    assert patched["ip_policy"] == [
        {"pattern": "10.10.*.*", "action": "allow"},
        {"pattern": "1.2.3.4", "action": "deny"},
    ]

    got = await client.get(
        f"{PREFIX_SOURCES}/{source_id}", headers=_admin(admin_api_key)
    )
    assert got.status_code == 200
    assert got.json()["data"]["ip_policy"] == patched["ip_policy"]

    bad = await client.patch(
        f"{PREFIX_SOURCES}/{source_id}",
        headers=_admin(admin_api_key),
        json={"ip_policy": [{"pattern": "10.*.1.1", "action": "allow"}]},
    )
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_secret_rotate_returns_plaintext_once(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    source_key = f"{_TAG}_src_secret"
    created = (
        await client.post(
            PREFIX_SOURCES,
            headers=_admin(admin_api_key),
            json={"source_key": source_key, "name": "Secret Source"},
        )
    ).json()["data"]

    rotate = await client.post(
        f"{PREFIX_SOURCES}/{created['id']}/secret/rotate",
        headers=_admin(admin_api_key),
    )
    assert rotate.status_code == 200, rotate.text
    body = rotate.json()["data"]
    assert body["secret"]
    # §10: new rotates must not write plaintext: into secret_ref.
    assert not str(body.get("secret_ref") or "").startswith("plaintext:")
    assert "enc:v1:" in str(body.get("secret_ref") or "") or "********" in str(
        body.get("secret_ref") or ""
    )
    assert "credentials" in (body.get("note") or "").lower() or body.get(
        "follow_up"
    )
    assert body["secret"] not in str(body.get("secret_ref") or "")

    detail = (
        await client.get(
            f"{PREFIX_SOURCES}/{created['id']}", headers=_admin(admin_api_key)
        )
    ).json()["data"]
    # GET must mask secret_ref — never echo the raw secret after rotate.
    assert "********" in (detail.get("secret_ref") or "")
    assert body["secret"] not in json.dumps(detail)
    assert body["secret"] not in (detail.get("secret_ref") or "")
    assert not str(detail.get("secret_ref") or "").startswith("plaintext:")
    # list/detail must not echo the raw secret field again
    assert "secret" not in detail or detail.get("secret") is None

    listed = (
        await client.get(PREFIX_SOURCES, headers=_admin(admin_api_key))
    ).json()["data"]["items"]
    listed_row = next(i for i in listed if i["id"] == created["id"])
    assert "********" in (listed_row.get("secret_ref") or "")
    assert body["secret"] not in json.dumps(listed_row)
    assert not str(listed_row.get("secret_ref") or "").startswith("plaintext:")


@pytest.mark.asyncio
async def test_mapping_draft_save_and_publish(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    source_key = f"{_TAG}_src_map"
    created = (
        await client.post(
            PREFIX_SOURCES,
            headers=_admin(admin_api_key),
            json={"source_key": source_key, "name": "Map Source"},
        )
    ).json()["data"]
    draft = _mapping()

    save = await client.put(
        f"{PREFIX_SOURCES}/{created['id']}/mapping/draft",
        headers=_admin(admin_api_key),
        json={"mapping_draft": draft},
    )
    assert save.status_code == 200, save.text
    assert save.json()["data"]["mapping_draft"]["external_id"] == "$.data.id"
    assert save.json()["data"]["mapping_spec"] is None

    publish = await client.post(
        f"{PREFIX_SOURCES}/{created['id']}/mapping/publish",
        headers=_admin(admin_api_key),
    )
    assert publish.status_code == 200, publish.text
    data = publish.json()["data"]
    assert data["mapping_spec"]["type_template"] == draft["type_template"]
    assert data["mapping_draft"] == draft or data["mapping_draft"] is not None


@pytest.mark.asyncio
async def test_mapping_assist_writes_draft_not_publish(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    source_key = f"{_TAG}_src_assist"
    created = (
        await client.post(
            PREFIX_SOURCES,
            headers=_admin(admin_api_key),
            json={"source_key": source_key, "name": "Assist Source"},
        )
    ).json()["data"]

    model_json = json.dumps(
        {
            "mapping": {
                "external_id": "$.data.id",
                "type_template": "order.{$.data.kind}",
                "subject": "$.data.id",
                "summary": "$.data.note",
                "link": "$.items[0].url",
            },
            "verify_header": "x-hub-signature-256",
            "verify_prefix": "sha256=",
            "notes": "根据样例填写",
        }
    )
    mock_chat = MagicMock()
    mock_chat.generate_text = AsyncMock(return_value=model_json)

    with patch(
        "app.services.events.mapping_assist.get_llm_async",
        new_callable=AsyncMock,
        return_value=object(),
    ), patch(
        "app.services.events.mapping_assist.chat_client_from_handle",
        return_value=mock_chat,
    ):
        resp = await client.post(
            f"{PREFIX_SOURCES}/{created['id']}/mapping/assist",
            headers=_admin(admin_api_key),
            json={
                "sample_headers": {
                    "Authorization": "Bearer secret-token-value-xxxxxxxx",
                    "x-signature": "sha256=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                },
                "sample_body": {
                    "data": {"id": "9", "kind": "paid", "note": "hi"},
                },
                "user_hint": "订单事件",
            },
        )

    assert resp.status_code == 200, resp.text
    body = resp.json()["data"]
    assert body["mapping_draft"]["external_id"] == "$.data.id"
    assert "link" not in body["mapping_draft"]  # illegal path discarded
    assert body["verify_header"] == "x-hub-signature-256"
    assert body["verify_prefix"] == "sha256="
    assert body["source"]["mapping_draft"]["type_template"] == "order.{$.data.kind}"
    # Assist persists verify_* onto the source (not only in the assist response).
    assert body["source"]["verify_header"] == "x-hub-signature-256"
    assert body["source"]["verify_prefix"] == "sha256="
    # Must not auto-publish.
    assert body["source"]["mapping_spec"] is None

    detail = (
        await client.get(
            f"{PREFIX_SOURCES}/{created['id']}", headers=_admin(admin_api_key)
        )
    ).json()["data"]
    assert detail["mapping_draft"]["external_id"] == "$.data.id"
    assert detail["mapping_spec"] is None
    assert detail["verify_header"] == "x-hub-signature-256"
    assert detail["verify_prefix"] == "sha256="


@pytest.mark.asyncio
async def test_dry_run_shows_routes_without_enqueue(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    source_key = f"{_TAG}_src_dry"
    created = (
        await client.post(
            PREFIX_SOURCES,
            headers=_admin(admin_api_key),
            json={"source_key": source_key, "name": "Dry Source"},
        )
    ).json()["data"]
    await client.put(
        f"{PREFIX_SOURCES}/{created['id']}/mapping/draft",
        headers=_admin(admin_api_key),
        json={"mapping_draft": _mapping()},
    )
    await client.post(
        f"{PREFIX_SOURCES}/{created['id']}/mapping/publish",
        headers=_admin(admin_api_key),
    )
    route = (
        await client.post(
            PREFIX_ROUTES,
            headers=_admin(admin_api_key),
            json={
                "source_key": source_key,
                "type_pattern": "order.*",
                "dispatch_mode": "direct",
                "target_agent_id": "agent-dry",
                "priority": 10,
                "enabled": True,
            },
        )
    ).json()["data"]

    enqueue = AsyncMock()
    with patch(
        "app.api.portal.endpoints.event_ingress.enqueue_event_dispatch",
        enqueue,
    ):
        resp = await client.post(
            f"{PREFIX_SOURCES}/{created['id']}/dry-run",
            headers=_admin(admin_api_key),
            json={
                "body": {"data": {"id": "ord-dry-1", "kind": "paid", "note": "n"}},
                "persist": False,
                "enqueue": False,
            },
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["ignored"] is False
    assert data["events"][0]["external_id"] == "ord-dry-1"
    assert data["events"][0]["type"] == "order.paid"
    assert route["id"] in data["routed"]
    assert data.get("persisted_event_id") in (None, "")
    assert data.get("queued") is False
    enqueue.assert_not_awaited()

    async with AsyncSessionLocal() as session:
        rows = (
            await session.execute(
                select(InboundEvent).where(InboundEvent.source_key == source_key)
            )
        ).scalars().all()
        assert rows == []


@pytest.mark.asyncio
async def test_dry_run_persist_delegates_to_ingest_event(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress, monkeypatch
):
    """persist=true 的建行收敛到 ingest_event（进站唯一写入器），字段按映射透传。"""
    source_key = f"{_TAG}_src_ingest"
    created = (
        await client.post(
            PREFIX_SOURCES,
            headers=_admin(admin_api_key),
            json={"source_key": source_key, "name": "Ingest Source"},
        )
    ).json()["data"]
    await client.put(
        f"{PREFIX_SOURCES}/{created['id']}/mapping/draft",
        headers=_admin(admin_api_key),
        json={"mapping_draft": _mapping()},
    )
    await client.post(
        f"{PREFIX_SOURCES}/{created['id']}/mapping/publish",
        headers=_admin(admin_api_key),
    )
    route = (
        await client.post(
            PREFIX_ROUTES,
            headers=_admin(admin_api_key),
            json={
                "source_key": source_key,
                "type_pattern": "order.*",
                "dispatch_mode": "direct",
                "target_agent_id": "agent-ingest",
                "priority": 10,
                "enabled": True,
            },
        )
    ).json()["data"]

    body = {"data": {"id": "ord-ingest-1", "kind": "paid", "note": "hello"}}
    body_bytes = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    fake_event = SimpleNamespace(id="evt-ingest-1", status="queued")
    fake_ingest = AsyncMock(return_value=(fake_event, True))
    monkeypatch.setattr(
        "app.services.events.ingest_service.ingest_event", fake_ingest, raising=False
    )

    resp = await client.post(
        f"{PREFIX_SOURCES}/{created['id']}/dry-run",
        headers=_admin(admin_api_key),
        json={"body": body, "persist": True, "enqueue": False},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["ignored"] is False
    assert data["persisted_event_id"] == "evt-ingest-1"
    assert data["queued"] is True
    assert route["id"] in data["routed"]

    fake_ingest.assert_awaited_once()
    args = fake_ingest.await_args.args
    assert args[0] is not None  # session
    kwargs = fake_ingest.await_args.kwargs
    assert kwargs["source_key"] == source_key
    assert kwargs["external_id"] == "ord-ingest-1"
    assert kwargs["event_type"] == "order.paid"
    assert kwargs["subject"] == "ord-ingest-1"
    assert kwargs["summary"] == "hello"
    assert kwargs["detail"] is None
    assert kwargs["link"] is None
    assert kwargs["raw_hash"] == hashlib.sha256(body_bytes).hexdigest()
    assert kwargs["raw_preview"] == body_bytes.decode("utf-8")

    # ingest 落成非 queued 时，响应如实反映未入队
    fake_event_unmatched = SimpleNamespace(id="evt-ingest-2", status="unmatched")
    fake_ingest_unmatched = AsyncMock(return_value=(fake_event_unmatched, True))
    monkeypatch.setattr(
        "app.services.events.ingest_service.ingest_event",
        fake_ingest_unmatched,
        raising=False,
    )
    resp2 = await client.post(
        f"{PREFIX_SOURCES}/{created['id']}/dry-run",
        headers=_admin(admin_api_key),
        json={"body": body, "persist": True, "enqueue": False},
    )
    assert resp2.status_code == 200, resp2.text
    data2 = resp2.json()["data"]
    assert data2["persisted_event_id"] == "evt-ingest-2"
    assert data2["queued"] is False


@pytest.mark.asyncio
async def test_event_route_crud_dispatch_modes(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    source_key = f"{_TAG}_src_route"
    await client.post(
        PREFIX_SOURCES,
        headers=_admin(admin_api_key),
        json={"source_key": source_key, "name": "Route Source"},
    )

    create = await client.post(
        PREFIX_ROUTES,
        headers=_admin(admin_api_key),
        json={
            "source_key": source_key,
            "type_pattern": "order.paid",
            "target_agent_id": "agent-a",
        },
    )
    assert create.status_code == 200, create.text
    route = create.json()["data"]
    assert route["dispatch_mode"] == "direct"

    orch = await client.post(
        PREFIX_ROUTES,
        headers=_admin(admin_api_key),
        json={
            "source_key": source_key,
            "type_pattern": "chat.*",
            "dispatch_mode": "orchestrated",
            "target_agent_id": "agent-orch",
            "priority": 50,
        },
    )
    assert orch.status_code == 200
    assert orch.json()["data"]["dispatch_mode"] == "orchestrated"

    listed = await client.get(
        f"{PREFIX_ROUTES}?source_key={source_key}",
        headers=_admin(admin_api_key),
    )
    assert listed.status_code == 200
    assert len(listed.json()["data"]["items"]) >= 2

    patched = await client.patch(
        f"{PREFIX_ROUTES}/{route['id']}",
        headers=_admin(admin_api_key),
        json={"priority": 1, "enabled": False},
    )
    assert patched.status_code == 200
    assert patched.json()["data"]["priority"] == 1
    assert patched.json()["data"]["enabled"] is False

    deleted = await client.delete(
        f"{PREFIX_ROUTES}/{route['id']}", headers=_admin(admin_api_key)
    )
    assert deleted.status_code == 200


@pytest.mark.asyncio
async def test_inbound_events_list_detail_and_replay(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    source_key = f"{_TAG}_src_replay"
    event_id = str(uuid.uuid4())
    async with AsyncSessionLocal() as session:
        session.add(
            EventSource(
                id=str(uuid.uuid4()),
                source_key=source_key,
                name="Replay Source",
                enabled=True,
                verify_header="x-signature",
                secret_ref="plaintext:unused",
                mapping_spec=_mapping(),
            )
        )
        session.add(
            InboundEvent(
                id=event_id,
                source_key=source_key,
                external_id="ext-replay-1",
                type="order.paid",
                status="failed",
                route_hits=[],
                dispatch={"output": "old", "error": "boom"},
            )
        )
        await session.commit()

    listed = await client.get(
        f"{PREFIX_EVENTS}?source_key={source_key}",
        headers=_admin(admin_api_key),
    )
    assert listed.status_code == 200, listed.text
    items = listed.json()["data"]["items"]
    assert any(i["id"] == event_id for i in items)

    detail = await client.get(
        f"{PREFIX_EVENTS}/{event_id}", headers=_admin(admin_api_key)
    )
    assert detail.status_code == 200
    assert detail.json()["data"]["status"] == "failed"

    enqueue = AsyncMock()
    with patch(
        "app.api.portal.endpoints.event_ingress.enqueue_event_dispatch",
        enqueue,
    ):
        replay = await client.post(
            f"{PREFIX_EVENTS}/{event_id}/replay",
            headers=_admin(admin_api_key),
        )
    assert replay.status_code == 200, replay.text
    assert replay.json()["data"]["status"] == "queued"
    enqueue.assert_awaited_once_with(event_id)
    # 重放就两步：status→queued + dispatch 清空，再入队
    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                select(InboundEvent).where(InboundEvent.id == event_id)
            )
        ).scalar_one()
        assert row.status == "queued"
        assert row.dispatch is None

    # dispatched cannot replay
    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(
                select(InboundEvent).where(InboundEvent.id == event_id)
            )
        ).scalar_one()
        row.status = "dispatched"
        await session.commit()

    bad = await client.post(
        f"{PREFIX_EVENTS}/{event_id}/replay",
        headers=_admin(admin_api_key),
    )
    assert bad.status_code == 400


async def test_inbound_events_list_filters(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    """入站列表查询条件：关键字（外部编号/摘要/主题）、事件类型、创建时间范围。"""
    source_key = f"{_TAG}_src_filters"
    rows = [
        ("ext-alpha-1", "费用报销审核", "费用报销审核 flow=KSCBX001 · 张三", datetime(2026, 12, 1, 10, 0, 0)),
        ("ext-beta-2", "费用报销审核", "费用报销审核 flow=KSCBX002 · 李四", datetime(2026, 12, 3, 10, 0, 0)),
        ("ext-gamma-3", "approval.travel_expense_review", "差旅报销预审 flow=KSCCL003", datetime(2026, 12, 5, 10, 0, 0)),
    ]
    async with AsyncSessionLocal() as session:
        session.add(
            EventSource(
                id=str(uuid.uuid4()),
                source_key=source_key,
                name="Filters Source",
                enabled=True,
                verify_header="x-signature",
                secret_ref="plaintext:unused",
                mapping_spec=_mapping(),
            )
        )
        for ext, etype, summary, created in rows:
            session.add(
                InboundEvent(
                    id=str(uuid.uuid4()),
                    source_key=source_key,
                    external_id=ext,
                    type=etype,
                    subject="1234567890123456789",
                    summary=summary,
                    status="dispatched",
                    created_at=created,
                )
            )
        await session.commit()

    async def _ids(params: str) -> set:
        resp = await client.get(
            f"{PREFIX_EVENTS}?source_key={source_key}{params}",
            headers=_admin(admin_api_key),
        )
        assert resp.status_code == 200, resp.text
        return {i["external_id"] for i in resp.json()["data"]["items"]}

    # 关键字：命中外部编号
    assert await _ids("&q=ext-alpha") == {"ext-alpha-1"}
    # 关键字：命中摘要里的单号
    assert await _ids("&q=KSCBX002") == {"ext-beta-2"}
    # 关键字：命中主题
    assert await _ids("&q=1234567890123456789") == {"ext-alpha-1", "ext-beta-2", "ext-gamma-3"}
    # 事件类型模糊
    assert await _ids("&type=travel_expense") == {"ext-gamma-3"}
    assert await _ids("&type=费用报销") == {"ext-alpha-1", "ext-beta-2"}
    # 创建时间范围
    assert await _ids("&created_from=2026-12-02&created_to=2026-12-31") == {
        "ext-beta-2",
        "ext-gamma-3",
    }
    assert await _ids("&created_to=2026-12-02") == {"ext-alpha-1"}
    # 非法时间 → 422
    bad = await client.get(
        f"{PREFIX_EVENTS}?source_key={source_key}&created_from=not-a-date",
        headers=_admin(admin_api_key),
    )
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_inbound_event_stop_retrigger_delete(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    """停止（queued→cancelled）/触发（复制新事件换 run_id）/删除（终态才可）。"""
    source_key = f"{_TAG}_src_ops"
    queued_id = str(uuid.uuid4())
    dispatched_id = str(uuid.uuid4())
    async with AsyncSessionLocal() as session:
        session.add(
            EventSource(
                id=str(uuid.uuid4()),
                source_key=source_key,
                name="Ops Source",
                enabled=True,
                verify_header="x-signature",
                secret_ref="plaintext:unused",
                mapping_spec=_mapping(),
            )
        )
        session.add(
            InboundEvent(
                id=queued_id,
                source_key=source_key,
                external_id="ops:a:b:r1",
                type="order.paid",
                status="queued",
                route_hits=[],
                raw_preview='{"run_id": "r1"}',
            )
        )
        session.add(
            InboundEvent(
                id=dispatched_id,
                source_key=source_key,
                external_id="ops:a:b:r2",
                type="order.paid",
                status="dispatched",
                route_hits=[],
                dispatch={"output": "{}"},
                raw_preview='{"run_id": "r2"}',
            )
        )
        await session.commit()

    # 停止 queued → cancelled
    stopped = await client.post(
        f"{PREFIX_EVENTS}/{queued_id}/stop", headers=_admin(admin_api_key)
    )
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["data"]["status"] == "cancelled"

    # dispatched 不可停止
    stop_bad = await client.post(
        f"{PREFIX_EVENTS}/{dispatched_id}/stop", headers=_admin(admin_api_key)
    )
    assert stop_bad.status_code == 400

    # 触发：产出新事件（换 run_id），原事件不动
    enqueue = AsyncMock()
    with patch(
        "app.api.portal.endpoints.event_ingress.enqueue_event_dispatch", enqueue
    ):
        trig = await client.post(
            f"{PREFIX_EVENTS}/{dispatched_id}/re-trigger",
            headers=_admin(admin_api_key),
        )
    assert trig.status_code == 200, trig.text
    new_row = trig.json()["data"]
    assert new_row["id"] != dispatched_id
    assert new_row["status"] == "queued"
    assert new_row["external_id"].startswith("ops:a:b:")
    assert not new_row["external_id"].endswith(":r2")  # 尾段 run_id 已换
    enqueue.assert_awaited_once()

    # queued（触发出来的新事件）不可删；dispatched 可删
    del_bad = await client.delete(
        f"{PREFIX_EVENTS}/{new_row['id']}", headers=_admin(admin_api_key)
    )
    assert del_bad.status_code == 400
    deleted = await client.delete(
        f"{PREFIX_EVENTS}/{dispatched_id}", headers=_admin(admin_api_key)
    )
    assert deleted.status_code == 200
    async with AsyncSessionLocal() as session:
        gone = (
            await session.execute(
                select(InboundEvent).where(InboundEvent.id == dispatched_id)
            )
        ).scalar_one_or_none()
        assert gone is None


@pytest.mark.asyncio
async def test_inbound_events_batch_action(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    """批量操作逐条执行返回明细：单条失败不拖垮整批。"""
    source_key = f"{_TAG}_src_batch"
    failed_ids = [str(uuid.uuid4()) for _ in range(2)]
    queued_id = str(uuid.uuid4())
    async with AsyncSessionLocal() as session:
        session.add(
            EventSource(
                id=str(uuid.uuid4()),
                source_key=source_key,
                name="Batch Source",
                enabled=True,
                verify_header="x-signature",
                secret_ref="plaintext:unused",
                mapping_spec=_mapping(),
            )
        )
        for eid in failed_ids:
            session.add(
                InboundEvent(
                    id=eid,
                    source_key=source_key,
                    external_id=f"batch:{eid}",
                    type="order.paid",
                    status="failed",
                    route_hits=[],
                    dispatch={"error": "boom"},
                )
            )
        session.add(
            InboundEvent(
                id=queued_id,
                source_key=source_key,
                external_id=f"batch:{queued_id}",
                type="order.paid",
                status="queued",
                route_hits=[],
            )
        )
        await session.commit()

    # 批量重放：2 条 failed 成功；夹带 1 条 queued 该条失败
    enqueue = AsyncMock()
    with patch(
        "app.api.portal.endpoints.event_ingress.enqueue_event_dispatch", enqueue
    ):
        resp = await client.post(
            f"{PREFIX_EVENTS}/batch-action",
            headers=_admin(admin_api_key),
            json={"action": "replay", "ids": [*failed_ids, queued_id]},
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert sorted(data["succeeded"]) == sorted(failed_ids)
    assert [f["id"] for f in data["failed"]] == [queued_id]
    assert enqueue.await_count == 2

    # 批量停止 queued
    resp = await client.post(
        f"{PREFIX_EVENTS}/batch-action",
        headers=_admin(admin_api_key),
        json={"action": "stop", "ids": [queued_id]},
    )
    assert resp.json()["data"]["succeeded"] == [queued_id]

    # 非法 action 拒绝
    bad = await client.post(
        f"{PREFIX_EVENTS}/batch-action",
        headers=_admin(admin_api_key),
        json={"action": "nuke", "ids": [queued_id]},
    )
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_batch_action_retrigger_and_delete(
    client: AsyncClient, admin_api_key: str, cleanup_event_ingress
):
    """批量触发与批量删除：触发出新事件、删除按状态逐条给明细。"""
    source_key = f"{_TAG}_src_batch2"
    done_ids = [str(uuid.uuid4()) for _ in range(2)]
    queued_id = str(uuid.uuid4())
    async with AsyncSessionLocal() as session:
        session.add(
            EventSource(
                id=str(uuid.uuid4()),
                source_key=source_key,
                name="Batch2 Source",
                enabled=True,
                verify_header="x-signature",
                secret_ref="plaintext:unused",
                mapping_spec=_mapping(),
            )
        )
        for eid in done_ids:
            session.add(
                InboundEvent(
                    id=eid,
                    source_key=source_key,
                    external_id=f"b2:{eid}:run1",
                    type="order.paid",
                    status="dispatched",
                    route_hits=[],
                    dispatch={"output": "{}"},
                )
            )
        session.add(
            InboundEvent(
                id=queued_id,
                source_key=source_key,
                external_id=f"b2:{queued_id}:run1",
                type="order.paid",
                status="queued",
                route_hits=[],
            )
        )
        await session.commit()

    # 批量触发：2 条 dispatched 各出 1 条新事件
    enqueue = AsyncMock()
    with patch(
        "app.api.portal.endpoints.event_ingress.enqueue_event_dispatch", enqueue
    ):
        resp = await client.post(
            f"{PREFIX_EVENTS}/batch-action",
            headers=_admin(admin_api_key),
            json={"action": "re-trigger", "ids": done_ids},
        )
    assert resp.status_code == 200, resp.text
    assert sorted(resp.json()["data"]["succeeded"]) == sorted(done_ids)
    assert enqueue.await_count == 2

    # 批量删除：dispatched 可删、queued 该条失败但不拖垮整批
    resp = await client.post(
        f"{PREFIX_EVENTS}/batch-action",
        headers=_admin(admin_api_key),
        json={"action": "delete", "ids": [*done_ids, queued_id]},
    )
    data = resp.json()["data"]
    assert sorted(data["succeeded"]) == sorted(done_ids)
    assert [f["id"] for f in data["failed"]] == [queued_id]
    async with AsyncSessionLocal() as session:
        remain = (
            await session.execute(
                select(InboundEvent.id).where(InboundEvent.id.in_(done_ids))
            )
        ).all()
        assert remain == []
        still = (
            await session.execute(
                select(InboundEvent).where(InboundEvent.id == queued_id)
            )
        ).scalar_one_or_none()
        assert still is not None  # queued 未删
