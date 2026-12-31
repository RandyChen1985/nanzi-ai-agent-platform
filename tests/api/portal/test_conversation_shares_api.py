"""所有者端点的行为契约：归属校验、回显密码、作废幂等、列表状态。"""

import asyncio
from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete, select, update

from app.core.orm import AsyncSessionLocal
from app.models.audit import AgentExecutionHistory
from app.services import conversation_share_service as svc
from app.services.auth_service import AuthService

pytestmark = pytest.mark.asyncio

CONV_ID = "conv-share-api-0001"


@pytest.fixture
async def owner(valid_api_key):
    async with AsyncSessionLocal() as session:
        info = await AuthService.verify_api_key(valid_api_key, session)
    assert info and info.get("user_id")
    yield str(info["user_id"]), str(info.get("username") or info.get("user_name") or "tester")


@pytest.fixture
async def seeded_history(owner):
    user_id, _name = owner
    async with AsyncSessionLocal() as session:
        await session.execute(delete(AgentExecutionHistory).where(
            AgentExecutionHistory.conversation_id == CONV_ID
        ))
        for index, (query, summary) in enumerate([("问一", "答一"), ("问二", "答二"), ("问三", "答三")]):
            session.add(AgentExecutionHistory(
                agent_id="agent-api-test", trace_id=f"trace-api-{index}",
                conversation_id=CONV_ID, user_id=user_id, username="tester",
                query=query, summary=summary, status="success",
                created_at=datetime.now() - timedelta(minutes=30 - index),
            ))
        await session.commit()
    yield
    async with AsyncSessionLocal() as session:
        await session.execute(delete(AgentExecutionHistory).where(
            AgentExecutionHistory.conversation_id == CONV_ID
        ))
        await session.execute(delete(svc.ConversationShare).where(
            svc.ConversationShare.conversation_id == CONV_ID
        ))
        await session.commit()


def _headers(valid_api_key: str) -> dict:
    return {"X-API-Key": valid_api_key}


async def test_create_share_returns_url_and_secret(client, valid_api_key, seeded_history):
    resp = await client.post(
        "/api/portal/chat-shares",
        headers=_headers(valid_api_key),
        json={
            "conversation_id": CONV_ID,
            "access_mode": "secret",
            "secret": "abcd1234",
            "expiry": {"mode": "preset", "preset": "7d"},
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["share_id"]
    assert f"/share/{data['share_id']}" in data["url"]
    assert data["secret"] == "abcd1234"
    assert data["expires_at"] is not None
    assert data["turn_count"] == 3


async def test_create_public_permanent_share_has_no_expiry(client, valid_api_key, seeded_history):
    resp = await client.post(
        "/api/portal/chat-shares",
        headers=_headers(valid_api_key),
        json={"conversation_id": CONV_ID, "access_mode": "public", "expiry": {"mode": "permanent"}},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["expires_at"] is None
    assert data["secret"] is None
    assert data["access_mode"] == "public"


async def test_create_rejects_missing_or_foreign_conversation(client, valid_api_key):
    resp = await client.post(
        "/api/portal/chat-shares",
        headers=_headers(valid_api_key),
        json={"conversation_id": "conv-not-mine", "access_mode": "public",
              "expiry": {"mode": "preset", "preset": "7d"}},
    )
    assert resp.status_code == 404


async def test_create_rejects_bad_secret_length(client, valid_api_key, seeded_history):
    resp = await client.post(
        "/api/portal/chat-shares",
        headers=_headers(valid_api_key),
        json={"conversation_id": CONV_ID, "access_mode": "secret", "secret": "ab",
              "expiry": {"mode": "preset", "preset": "7d"}},
    )
    assert resp.status_code == 400


async def test_list_and_revoke_flow(client, valid_api_key, seeded_history):
    created = (await client.post(
        "/api/portal/chat-shares",
        headers=_headers(valid_api_key),
        json={"conversation_id": CONV_ID, "access_mode": "secret", "secret": "abcd1234",
              "expiry": {"mode": "preset", "preset": "24h"}},
    )).json()["data"]

    listing = (await client.get("/api/portal/chat-shares", headers=_headers(valid_api_key))).json()["data"]
    item = next(row for row in listing["items"] if row["share_id"] == created["share_id"])
    assert item["status"] == "active"
    assert item["view_count"] == 0
    assert item["secret"] == "abcd1234"

    revoked = await client.post(
        f"/api/portal/chat-shares/{created['share_id']}/revoke",
        headers=_headers(valid_api_key),
    )
    assert revoked.status_code == 200
    assert revoked.json()["data"]["revoked"] is True

    again = (await client.get("/api/portal/chat-shares", headers=_headers(valid_api_key))).json()["data"]
    item = next(row for row in again["items"] if row["share_id"] == created["share_id"])
    assert item["status"] == "revoked"


async def test_revoke_foreign_share_returns_404(client, valid_api_key, seeded_history):
    created = (await client.post(
        "/api/portal/chat-shares",
        headers=_headers(valid_api_key),
        json={"conversation_id": CONV_ID, "access_mode": "public",
              "expiry": {"mode": "preset", "preset": "7d"}},
    )).json()["data"]

    async with AsyncSessionLocal() as session:
        row = await svc.get_share(session, created["share_id"])
        row.owner_user_id = "another-user"
        await session.commit()

    resp = await client.post(
        f"/api/portal/chat-shares/{created['share_id']}/revoke",
        headers=_headers(valid_api_key),
    )
    assert resp.status_code == 404


async def test_list_shares_supports_conversation_id_filter(client, valid_api_key, seeded_history):
    """弹窗打开时按 conversation_id 精确拉取当前会话已有分享。"""
    created = (
        await client.post(
            "/api/portal/chat-shares",
            headers=_headers(valid_api_key),
            json={
                "conversation_id": CONV_ID,
                "access_mode": "secret",
                "secret": "abcd1234",
                "expiry": {"mode": "preset", "preset": "7d"},
            },
        )
    ).json()["data"]

    matched = (
        await client.get(
            "/api/portal/chat-shares",
            params={"conversation_id": CONV_ID},
            headers=_headers(valid_api_key),
        )
    ).json()["data"]
    assert matched["total"] >= 1
    assert any(item["share_id"] == created["share_id"] for item in matched["items"])

    unmatched = (
        await client.get(
            "/api/portal/chat-shares",
            params={"conversation_id": "conv-nonexistent-filter"},
            headers=_headers(valid_api_key),
        )
    ).json()["data"]
    assert unmatched["total"] == 0
    assert unmatched["items"] == []


async def _create_renewable_share(client, valid_api_key: str, expiry_mode: str = "preset"):
    expiry = (
        {"mode": "permanent"}
        if expiry_mode == "permanent"
        else {"mode": "preset", "preset": "24h"}
    )
    resp = await client.post(
        "/api/portal/chat-shares",
        headers=_headers(valid_api_key),
        json={
            "conversation_id": CONV_ID,
            "access_mode": "secret",
            "secret": "abcd1234",
            "expiry": expiry,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


async def test_renew_expired_share_restores_same_link_and_secret(
    client, valid_api_key, seeded_history
):
    created = await _create_renewable_share(client, valid_api_key)
    async with AsyncSessionLocal() as session:
        before_row = await svc.get_share(session, created["share_id"])
        assert before_row is not None
        content_before = before_row.content_json
        created_before = before_row.created_at
        await session.execute(
            update(svc.ConversationShare)
            .where(svc.ConversationShare.share_id == created["share_id"])
            .values(expires_at=datetime.now() - timedelta(hours=1))
        )
        await session.commit()
    assert (await client.get(f"/api/v1/share/{created['share_id']}")).status_code == 404

    resp = await client.post(
        f"/api/portal/chat-shares/{created['share_id']}/renew",
        headers=_headers(valid_api_key),
        json={"expiry": {"mode": "preset", "preset": "7d"}},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["share_id"] == created["share_id"]
    assert data["secret"] == "abcd1234"
    assert data["url"].endswith(f"/share/{created['share_id']}")
    assert data["status"] == "active"
    assert datetime.fromisoformat(data["expires_at"]) > datetime.now() + timedelta(days=6)
    # 同一链接续期后立即恢复访客访问
    assert (await client.get(f"/api/v1/share/{created['share_id']}")).status_code == 200
    async with AsyncSessionLocal() as session:
        after_row = await svc.get_share(session, created["share_id"])
        assert after_row.content_json == content_before
        assert after_row.created_at == created_before
        assert after_row.view_count == 0
        assert after_row.last_viewed_at is None


async def test_renew_active_share_keeps_remaining_time(client, valid_api_key, seeded_history):
    created = await _create_renewable_share(client, valid_api_key)
    before = datetime.fromisoformat(created["expires_at"])
    resp = await client.post(
        f"/api/portal/chat-shares/{created['share_id']}/renew",
        headers=_headers(valid_api_key),
        json={"expiry": {"mode": "preset", "preset": "7d"}},
    )
    assert resp.status_code == 200, resp.text
    after = datetime.fromisoformat(resp.json()["data"]["expires_at"])
    assert abs((after - before - timedelta(days=7)).total_seconds()) < 2


async def test_concurrent_renewals_both_accumulate(client, valid_api_key, seeded_history):
    """两个并发续期都要生效：锁行使第二个请求基于第一个已提交的新到期时间计算。"""
    created = await _create_renewable_share(client, valid_api_key)
    before = datetime.fromisoformat(created["expires_at"])

    async def renew_once():
        return await client.post(
            f"/api/portal/chat-shares/{created['share_id']}/renew",
            headers=_headers(valid_api_key),
            json={"expiry": {"mode": "preset", "preset": "1h"}},
        )

    responses = await asyncio.gather(renew_once(), renew_once())
    assert [resp.status_code for resp in responses] == [200, 200]
    listing = (await client.get("/api/portal/chat-shares", headers=_headers(valid_api_key))).json()["data"]
    item = next(row for row in listing["items"] if row["share_id"] == created["share_id"])
    after = datetime.fromisoformat(item["expires_at"])
    assert abs((after - before - timedelta(hours=2)).total_seconds()) < 2


async def test_renew_foreign_share_returns_404(client, valid_api_key, seeded_history):
    share_id = "share-renew-foreign"
    async with AsyncSessionLocal() as session:
        session.add(
            svc.ConversationShare(
                share_id=share_id,
                conversation_id=CONV_ID,
                owner_user_id="someone-else",
                access_mode="public",
                title="别人的分享",
                content_json="[]",
                expires_at=datetime.now() + timedelta(days=1),
                status="active",
            )
        )
        await session.commit()
    resp = await client.post(
        f"/api/portal/chat-shares/{share_id}/renew",
        headers=_headers(valid_api_key),
        json={"expiry": {"mode": "preset", "preset": "7d"}},
    )
    assert resp.status_code == 404


async def test_renew_revoked_share_returns_409(client, valid_api_key, seeded_history):
    created = await _create_renewable_share(client, valid_api_key)
    revoked = await client.post(
        f"/api/portal/chat-shares/{created['share_id']}/revoke",
        headers=_headers(valid_api_key),
    )
    assert revoked.status_code == 200

    resp = await client.post(
        f"/api/portal/chat-shares/{created['share_id']}/renew",
        headers=_headers(valid_api_key),
        json={"expiry": {"mode": "preset", "preset": "7d"}},
    )
    assert resp.status_code == 409


async def test_renew_permanent_share_returns_409(client, valid_api_key, seeded_history):
    created = await _create_renewable_share(client, valid_api_key, expiry_mode="permanent")
    assert created["expires_at"] is None
    resp = await client.post(
        f"/api/portal/chat-shares/{created['share_id']}/renew",
        headers=_headers(valid_api_key),
        json={"expiry": {"mode": "preset", "preset": "7d"}},
    )
    assert resp.status_code == 409


async def test_renew_rejects_invalid_expiry_with_400(client, valid_api_key, seeded_history):
    created = await _create_renewable_share(client, valid_api_key)
    resp = await client.post(
        f"/api/portal/chat-shares/{created['share_id']}/renew",
        headers=_headers(valid_api_key),
        json={"expiry": {"mode": "custom", "value": 0, "unit": "day"}},
    )
    assert resp.status_code == 400
