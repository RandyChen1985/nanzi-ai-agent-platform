"""Portal MD export / import preview / apply for event sources."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.event_ingress import EventRoute, EventSource, InboundEvent
from app.services.events.source_md import SourceMdDocument, dumps_source_md, loads_source_md

PREFIX = "/api/portal/event-sources"
_TAG = f"evt_srcmd_{uuid.uuid4().hex[:8]}"


def _admin(admin_api_key: str) -> dict:
    return {"X-API-Key": admin_api_key}


def _mapping() -> dict:
    return {
        "external_id": "$.data.id",
        "type_template": "oa.approval.{$.data.action}",
        "subject": "$.data.id",
        "summary": "$.data.note",
    }


def _sample_md(*, source_key: str, secret_plaintext: str | None = "whsec_md_test") -> str:
    secret = (
        {"mode": "plaintext", "value": secret_plaintext}
        if secret_plaintext
        else {"mode": "ref", "hint": "missing"}
    )
    doc = SourceMdDocument.from_dict(
        {
            "source_key": source_key,
            "name": "MD 导入源",
            "description": "from md",
            "enabled": True,
            "verify_header": "x-signature",
            "verify_prefix": "sha256=",
            "secret": secret,
            "mapping": _mapping(),
            "routes": [
                {
                    "type_pattern": "oa.approval.*",
                    "dispatch_mode": "direct",
                    "target_agent_id": "sys-agent-chat",
                    "priority": 100,
                    "enabled": True,
                    "prompt_template": None,
                }
            ],
            "body": "## note\n",
        }
    )
    return dumps_source_md(doc, include_secret=bool(secret_plaintext))


@pytest.fixture
async def cleanup_event_source_md():
    """Purge only rows created under this module's tag."""
    keep_source_keys: set[str] = set()
    keep_route_ids: set[str] = set()
    async with AsyncSessionLocal() as session:
        for row in (
            await session.execute(select(EventSource.source_key))
        ).scalars().all():
            keep_source_keys.add(row)
        for row in (await session.execute(select(EventRoute.id))).scalars().all():
            keep_route_ids.add(row)
    try:
        yield
    finally:
        async with AsyncSessionLocal() as session:
            await session.execute(
                delete(InboundEvent).where(InboundEvent.source_key.like(f"{_TAG}%"))
            )
            await session.execute(
                delete(EventRoute).where(EventRoute.source_key.like(f"{_TAG}%"))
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
async def test_export_redacts_secret_by_default(
    client: AsyncClient, admin_api_key: str, cleanup_event_source_md
):
    source_key = f"{_TAG}_export"
    created = (
        await client.post(
            PREFIX,
            headers=_admin(admin_api_key),
            json={"source_key": source_key, "name": "Export Src"},
        )
    ).json()["data"]
    await client.put(
        f"{PREFIX}/{created['id']}/mapping/draft",
        headers=_admin(admin_api_key),
        json={"mapping_draft": _mapping()},
    )
    # Dev path: write plaintext secret_ref directly for export redaction check.
    async with AsyncSessionLocal() as session:
        row = await session.get(EventSource, created["id"])
        assert row is not None
        row.secret_ref = "plaintext:whsec_should_not_leak"
        await session.commit()

    await client.post(
        "/api/portal/event-routes",
        headers=_admin(admin_api_key),
        json={
            "source_key": source_key,
            "type_pattern": "oa.approval.*",
            "target_agent_id": "sys-agent-chat",
            "priority": 50,
        },
    )

    resp = await client.get(
        f"{PREFIX}/{created['id']}/export.md",
        headers=_admin(admin_api_key),
        params={"include_secret": 0, "readable": 1},
    )
    assert resp.status_code == 200, resp.text
    assert "text/markdown" in (resp.headers.get("content-type") or "")
    body = resp.text
    assert "whsec_should_not_leak" not in body
    assert "nanzi.event_source/v1" in body
    assert source_key in body
    # readable=1 正文须带外部对接闭环（查结局），与前端「对接手册」口径一致
    assert "外部对接（查结局）" in body
    assert f"/api/v1/events/in/{source_key}" in body
    assert "不**主动回调" in body or "不主动回调" in body
    assert "给对方看的对接说明" in body
    parsed = loads_source_md(body)
    assert parsed.secret.get("mode") == "ref"
    assert parsed.mapping["external_id"] == "$.data.id"
    assert any(r.target_agent_id == "sys-agent-chat" for r in parsed.routes)


@pytest.mark.asyncio
async def test_import_preview_parses_without_write(
    client: AsyncClient, admin_api_key: str, cleanup_event_source_md
):
    source_key = f"{_TAG}_preview"
    md = _sample_md(source_key=source_key)
    resp = await client.post(
        f"{PREFIX}/import/preview",
        headers=_admin(admin_api_key),
        json={"markdown": md, "use_ai": False},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["exists"] is False
    assert data["document"]["source_key"] == source_key
    assert data["document"]["mapping"]["type_template"] == "oa.approval.{$.data.action}"
    assert len(data["document"]["routes"]) == 1
    assert any("草稿" in w for w in data["warnings"])
    assert "whsec_md_test" not in resp.text
    assert data["document"]["secret"] == {"mode": "ref", "hint": "configured"}
    assert "value" not in data["document"]["secret"]

    # Preview must not create the source.
    listed = await client.get(PREFIX, headers=_admin(admin_api_key))
    keys = {i["source_key"] for i in listed.json()["data"]["items"]}
    assert source_key not in keys


@pytest.mark.asyncio
async def test_import_apply_creates_draft_mapping_and_routes(
    client: AsyncClient, admin_api_key: str, cleanup_event_source_md
):
    source_key = f"{_TAG}_apply_new"
    md = _sample_md(source_key=source_key, secret_plaintext="whsec_apply_new")
    resp = await client.post(
        f"{PREFIX}/import/apply",
        headers=_admin(admin_api_key),
        json={"markdown": md, "use_ai": False},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["created"] is True
    assert data["source"]["source_key"] == source_key
    assert data["source"]["mapping_draft"]["external_id"] == "$.data.id"
    assert data["source"]["mapping_spec"] is None
    assert len(data["routes"]) == 1
    assert data["routes"][0]["type_pattern"] == "oa.approval.*"
    assert "plaintext:" not in (data["source"].get("secret_ref") or "") or "********" in (
        data["source"].get("secret_ref") or ""
    )

    detail = (
        await client.get(
            f"{PREFIX}/{data['source']['id']}", headers=_admin(admin_api_key)
        )
    ).json()["data"]
    assert detail["mapping_draft"]["type_template"] == "oa.approval.{$.data.action}"
    assert detail["mapping_spec"] is None

    async with AsyncSessionLocal() as session:
        row = await session.get(EventSource, data["source"]["id"])
        assert row is not None
        assert row.secret_ref == "plaintext:whsec_apply_new"
        assert row.owner_user_id is not None


@pytest.mark.asyncio
async def test_import_apply_updates_and_keeps_extra_routes(
    client: AsyncClient, admin_api_key: str, cleanup_event_source_md
):
    source_key = f"{_TAG}_apply_upd"
    created = (
        await client.post(
            PREFIX,
            headers=_admin(admin_api_key),
            json={
                "source_key": source_key,
                "name": "Before",
                "enabled": False,
            },
        )
    ).json()["data"]
    await client.put(
        f"{PREFIX}/{created['id']}/mapping/draft",
        headers=_admin(admin_api_key),
        json={
            "mapping_draft": {
                "external_id": "$.old.id",
                "type_template": "old.{$.x}",
            }
        },
    )
    await client.post(
        f"{PREFIX}/{created['id']}/mapping/publish",
        headers=_admin(admin_api_key),
    )
    extra = (
        await client.post(
            "/api/portal/event-routes",
            headers=_admin(admin_api_key),
            json={
                "source_key": source_key,
                "type_pattern": "legacy.*",
                "target_agent_id": "sys-agent-legacy",
                "priority": 200,
            },
        )
    ).json()["data"]

    md = _sample_md(source_key=source_key, secret_plaintext=None)
    # Force enabled=true in MD but keep_enabled should preserve False.
    apply = await client.post(
        f"{PREFIX}/import/apply",
        headers=_admin(admin_api_key),
        json={"markdown": md, "keep_enabled": True},
    )
    assert apply.status_code == 200, apply.text
    data = apply.json()["data"]
    assert data["created"] is False
    assert data["source"]["name"] == "MD 导入源"
    assert data["source"]["enabled"] is False
    assert data["source"]["mapping_draft"]["external_id"] == "$.data.id"
    # Published spec untouched.
    assert data["source"]["mapping_spec"]["external_id"] == "$.old.id"
    assert any("不会删除" in w for w in data["warnings"])

    routes = (
        await client.get(
            "/api/portal/event-routes",
            headers=_admin(admin_api_key),
            params={"source_key": source_key},
        )
    ).json()["data"]["items"]
    patterns = {r["type_pattern"] for r in routes}
    assert "oa.approval.*" in patterns
    assert "legacy.*" in patterns
    assert any(r["id"] == extra["id"] for r in routes)


@pytest.mark.asyncio
async def test_import_preview_invalid_md(
    client: AsyncClient, admin_api_key: str, cleanup_event_source_md
):
    resp = await client.post(
        f"{PREFIX}/import/preview",
        headers=_admin(admin_api_key),
        json={"markdown": "# no frontmatter\n"},
    )
    assert resp.status_code == 400
