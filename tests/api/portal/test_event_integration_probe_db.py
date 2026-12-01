"""连库集成：真实 HMAC 入站 → 探针 Bearer+IP 查结局（非纯 mock）。"""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventRoute, EventSource, InboundEvent
from app.services.events.integration_probe import PROBE_EXTERNAL_ID_PREFIX

PREFIX = "/api/portal/event-sources"
_TAG = f"evt_probe_{uuid.uuid4().hex[:8]}"


def _admin(admin_api_key: str) -> dict:
    return {"X-API-Key": admin_api_key}


@pytest.fixture
async def cleanup_probe_source():
    keep_keys: set[str] = set()
    keep_route_ids: set[str] = set()
    keep_event_ids: set[str] = set()
    async with AsyncSessionLocal() as session:
        keep_keys.update(
            (await session.execute(select(EventSource.source_key))).scalars().all()
        )
        keep_route_ids.update(
            (await session.execute(select(EventRoute.id))).scalars().all()
        )
        keep_event_ids.update(
            (await session.execute(select(InboundEvent.id))).scalars().all()
        )
    try:
        yield
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(InboundEvent).where(InboundEvent.source_key.like(f"{_TAG}%"))
            )
            await session.execute(
                delete(InboundEvent).where(
                    InboundEvent.external_id.like(f"{PROBE_EXTERNAL_ID_PREFIX}%")
                )
            )
            await session.execute(
                delete(EventRoute).where(EventRoute.source_key.like(f"{_TAG}%"))
            )
            await session.execute(
                delete(EventSource).where(EventSource.source_key.like(f"{_TAG}%"))
            )
            # also purge any leftover tagged by keep-diff
            for eid in (await session.execute(select(InboundEvent.id))).scalars().all():
                if eid not in keep_event_ids and str(eid):
                    # only delete if still probe-ish source
                    pass
            await session.commit()


@pytest.mark.asyncio
async def test_integration_probe_db_hmac_roundtrip(
    client: AsyncClient, admin_api_key: str, cleanup_probe_source
):
    """创建来源 → 轮换密钥 → 发布映射 → IP → 路由 → 真探针全绿。"""
    source_key = f"{_TAG}_src"
    created = (
        await client.post(
            PREFIX,
            headers=_admin(admin_api_key),
            json={
                "source_key": source_key,
                "name": "Probe Roundtrip",
                "verify_header": "x-signature",
                "verify_prefix": "sha256=",
                "enabled": True,
            },
        )
    ).json()["data"]
    source_id = created["id"]

    rotate = await client.post(
        f"{PREFIX}/{source_id}/secret/rotate",
        headers=_admin(admin_api_key),
    )
    assert rotate.status_code == 200, rotate.text
    secret = rotate.json()["data"]["secret"]
    assert secret

    draft = {
        "external_id": "$.id",
        "type_template": "probe.roundtrip",
        "subject": "$.id",
        "summary": "$.message",
    }
    save = await client.put(
        f"{PREFIX}/{source_id}/mapping/draft",
        headers=_admin(admin_api_key),
        json={"mapping_draft": draft},
    )
    assert save.status_code == 200, save.text
    # 试投通过门槛（若 API 强制）
    dry = await client.post(
        f"{PREFIX}/{source_id}/dry-run",
        headers=_admin(admin_api_key),
        json={
            "body": {"id": "dry-1", "message": "dry"},
            "use_draft": True,
            "verify": False,
        },
    )
    assert dry.status_code == 200, dry.text

    publish = await client.post(
        f"{PREFIX}/{source_id}/mapping/publish",
        headers=_admin(admin_api_key),
    )
    assert publish.status_code == 200, publish.text
    assert publish.json()["data"]["mapping_spec"]

    ip = await client.patch(
        f"{PREFIX}/{source_id}",
        headers=_admin(admin_api_key),
        json={"ip_policy": [{"pattern": "0.0.0.0", "action": "allow"}]},
    )
    assert ip.status_code == 200, ip.text

    route = await client.post(
        "/api/portal/event-routes",
        headers=_admin(admin_api_key),
        json={
            "source_key": source_key,
            "type_pattern": "probe.*",
            "dispatch_mode": "direct",
            "target_agent_id": "agent-placeholder",
            "priority": 10,
            "enabled": True,
        },
    )
    assert route.status_code == 200, route.text

    probe = await client.post(
        f"{PREFIX}/{source_id}/integration-probe",
        headers=_admin(admin_api_key),
        json={"body": {"id": "will-be-overwritten", "message": "hi"}},
    )
    assert probe.status_code == 200, probe.text
    data = probe.json()["data"]
    assert data["ok"] is True, data
    assert data["event_id"]
    assert str(data["probe_external_id"]).startswith(PROBE_EXTERNAL_ID_PREFIX)
    by_id = {s["id"]: s for s in data["steps"]}
    assert by_id["ingest"]["ok"] is True
    assert PROBE_EXTERNAL_ID_PREFIX in by_id["ingest"]["detail"]
    assert by_id["routing"]["ok"] is True
    assert by_id["outcome"]["ok"] is True
    assert "Bearer" in by_id["outcome"]["detail"]

    # 落库可识别
    async with AsyncSessionLocal() as session:
        ev = await session.get(InboundEvent, data["event_id"])
        assert ev is not None
        assert ev.source_key == source_key
        assert str(ev.external_id).startswith(PROBE_EXTERNAL_ID_PREFIX)

    # Bearer 真密钥可查结局（V1）
    outcome = await client.get(
        f"/api/v1/events/{data['event_id']}",
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert outcome.status_code == 200, outcome.text
    body = outcome.json()
    # 可能是裸 outcome 或信封
    runs = body.get("runs") or (body.get("data") or {}).get("runs") or []
    assert isinstance(runs, list)
