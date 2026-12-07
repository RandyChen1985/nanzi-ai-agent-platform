"""访客端点契约：元信息不含内容、密钥解锁、计数时机、限流、失效统一 404。"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete, select, update

from app.core.orm import AsyncSessionLocal
from app.models.audit import AgentExecutionHistory
from app.services import conversation_share_service as svc
from app.services.auth_service import AuthService

pytestmark = pytest.mark.asyncio

CONV_ID = "conv-share-public-0001"


async def _clear_unlock_failures(share_id: str) -> None:
    """清掉本用例在 Redis 里留下的解锁失败计数，避免影响后续重复运行。"""
    from app.core.redis import get_redis

    redis = await get_redis()
    if redis is None:
        return
    keys = [key async for key in redis.scan_iter(match=f"share:unlock:fail:{share_id}:*")]
    if keys:
        await redis.delete(*keys)


@pytest.fixture
async def seeded(valid_api_key):
    async with AsyncSessionLocal() as session:
        info = await AuthService.verify_api_key(valid_api_key, session)
        user_id = str(info["user_id"])
        await session.execute(delete(AgentExecutionHistory).where(
            AgentExecutionHistory.conversation_id == CONV_ID
        ))
        for index in range(2):
            session.add(AgentExecutionHistory(
                agent_id="agent-public-test", trace_id=f"trace-public-{index}",
                conversation_id=CONV_ID, user_id=user_id, username="tester",
                query=f"问{index}", summary=f"答{index}", status="success",
                created_at=datetime.now() - timedelta(minutes=10 - index),
            ))
        await session.commit()
        row = await svc.create_share(
            session, owner_user_id=user_id, owner_username="tester",
            conversation_id=CONV_ID, access_mode="secret", secret="abcd1234",
            expires_at=datetime.now() + timedelta(days=1),
        )
    yield row.share_id
    await _clear_unlock_failures(row.share_id)
    async with AsyncSessionLocal() as session:
        await session.execute(delete(AgentExecutionHistory).where(
            AgentExecutionHistory.conversation_id == CONV_ID
        ))
        await session.execute(delete(svc.ConversationShare).where(
            svc.ConversationShare.conversation_id == CONV_ID
        ))
        await session.commit()


async def test_meta_never_leaks_messages(client, seeded):
    resp = await client.get(f"/api/v1/share/{seeded}")
    assert resp.status_code == 200, resp.text
    # 访客页面不允许被搜索引擎收录
    assert resp.headers.get("x-robots-tag") == "noindex, nofollow"
    data = resp.json()["data"]
    assert data["access_mode"] == "secret"
    assert "messages" not in data and "content_json" not in data
    assert data["owner_display"] == "tester"


async def test_content_requires_token_for_secret_share(client, seeded):
    assert (await client.get(f"/api/v1/share/{seeded}/content")).status_code == 401

    bad = await client.post(f"/api/v1/share/{seeded}/unlock", json={"secret": "wrongpass"})
    assert bad.status_code == 401

    ok = await client.post(f"/api/v1/share/{seeded}/unlock", json={"secret": "abcd1234"})
    assert ok.status_code == 200, ok.text
    token = ok.json()["data"]["token"]

    content = await client.get(f"/api/v1/share/{seeded}/content", params={"token": token})
    assert content.status_code == 200, content.text
    assert content.headers.get("cache-control") == "no-store"
    messages = content.json()["data"]["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]


async def test_view_count_only_increases_on_content(client, seeded):
    async with AsyncSessionLocal() as session:
        before = await svc.get_share(session, seeded)
        assert before.view_count == 0

    await client.get(f"/api/v1/share/{seeded}")                       # 元信息不计数
    await client.post(f"/api/v1/share/{seeded}/unlock", json={"secret": "wrongpass"})  # 失败不计数
    async with AsyncSessionLocal() as session:
        mid = await svc.get_share(session, seeded)
        assert mid.view_count == 0

    token = (await client.post(
        f"/api/v1/share/{seeded}/unlock", json={"secret": "abcd1234"}
    )).json()["data"]["token"]
    await client.get(f"/api/v1/share/{seeded}/content", params={"token": token})
    await client.get(f"/api/v1/share/{seeded}/content", params={"token": token})
    async with AsyncSessionLocal() as session:
        after = await svc.get_share(session, seeded)
    assert after.view_count == 2
    assert after.last_viewed_at is not None


async def test_revoked_and_expired_share_return_404(client, seeded):
    async with AsyncSessionLocal() as session:
        await session.execute(update(svc.ConversationShare).where(
            svc.ConversationShare.share_id == seeded
        ).values(status="revoked"))
        await session.commit()
    gone = await client.get(f"/api/v1/share/{seeded}")
    assert gone.status_code == 404
    # 失效响应同样带 noindex，避免被搜索引擎留下快照
    assert gone.headers.get("x-robots-tag") == "noindex, nofollow"
    assert "链接不存在或已失效" in gone.text
    assert (await client.get(f"/api/v1/share/{seeded}/content")).status_code == 404

    async with AsyncSessionLocal() as session:
        await session.execute(update(svc.ConversationShare).where(
            svc.ConversationShare.share_id == seeded
        ).values(status="active", expires_at=datetime.now() - timedelta(minutes=1)))
        await session.commit()
    assert (await client.get(f"/api/v1/share/{seeded}")).status_code == 404


async def test_unlock_is_rate_limited(client, seeded):
    for _ in range(svc.UNLOCK_FAIL_LIMIT):
        await client.post(f"/api/v1/share/{seeded}/unlock", json={"secret": "wrongpass"})
    blocked = await client.post(f"/api/v1/share/{seeded}/unlock", json={"secret": "abcd1234"})
    assert blocked.status_code == 429


async def test_owner_with_login_can_read_secret_share_without_token(client, seeded, valid_api_key):
    resp = await client.get(
        f"/api/v1/share/{seeded}/content",
        headers={"X-API-Key": valid_api_key},
    )
    assert resp.status_code == 200, resp.text


async def test_share_id_is_case_sensitive(client, seeded):
    """错误大小写必须 404。

    MySQL 默认 collation 大小写不敏感，`WHERE share_id = 'AbC'` 会命中 `abc` 那一行。
    不拦住的话：① 错误大小写也能打开别人的分享；② 解锁限流 key 按请求串计数，
    攻击者轮换大小写即可把每次失败都记进不同的桶，密码防爆破被 100% 绕过（review C7）。
    数据库侧由 V229 迁移对齐，应用层在 `get_share` 里逐字符复核。
    """
    flipped = seeded.swapcase()
    if flipped == seeded:
        pytest.skip("share_id 不含字母，无法构造大小写变体")
    assert (await client.get(f"/api/v1/share/{flipped}")).status_code == 404
    assert (
        await client.post(f"/api/v1/share/{flipped}/unlock", json={"secret": "abcd1234"})
    ).status_code == 404


async def test_disabled_owner_share_returns_404(client):
    """分享人被停用后，未作废的外链必须对外失效（review H9）。

    否则「停用一个违规/离职账号」只是让他登不进来，他分享出去的会话正文仍然永久可读，
    管理员在账号管理界面完全看不到这条后门。

    这里**自建专用 owner 用户**再删掉，不动 `valid_api_key` 对应的共享测试账号：
    过去直接改 test_user 的 status，一旦进程被杀/超时（try/finally 没跑完），
    整个开发库的测试账号会被永久置停用，污染后面所有用例。
    """
    import uuid

    from app.models.user import USER_STATUS_DISABLED, USER_STATUS_ENABLED, User
    from app.utils.encryption import get_api_key_manager

    owner_name = f"pytest-share-owner-{uuid.uuid4().hex[:8]}"
    manager = get_api_key_manager()
    owner_id: int | None = None
    share_id: str | None = None
    try:
        async with AsyncSessionLocal() as session:
            owner = User(
                user_name=owner_name,
                real_name="pytest 分享人",
                role="user",
                status=USER_STATUS_ENABLED,
                # `api_key_hash` 是 NOT NULL：给一条本用例专用的随机 key 哈希，
                # 不与任何真实凭据相关（用例结束即删除该用户）。
                api_key_hash=manager.hash_api_key(f"pytest-share-{uuid.uuid4().hex}"),
            )
            session.add(owner)
            await session.commit()
            await session.refresh(owner)
            owner_id = int(owner.id)
            # `create_share` 要求会话存在（历史行），与 `seeded` fixture 同口径建两条。
            for index in range(1):
                session.add(AgentExecutionHistory(
                    agent_id="agent-public-test", trace_id=f"trace-public-{owner_name}-{index}",
                    conversation_id=CONV_ID, user_id=str(owner_id), username=owner_name,
                    query="问", summary="答", status="success",
                    created_at=datetime.now() - timedelta(minutes=10 - index),
                ))
            await session.commit()
            row = await svc.create_share(
                session,
                owner_user_id=str(owner_id),
                owner_username=owner_name,
                conversation_id=CONV_ID,
                access_mode="secret",
                secret="abcd1234",
                expires_at=datetime.now() + timedelta(days=1),
            )
            share_id = row.share_id

        async with AsyncSessionLocal() as session:
            await session.execute(
                update(User)
                .where(User.id == owner_id)
                .values(status=USER_STATUS_DISABLED)
            )
            await session.commit()

        assert (await client.get(f"/api/v1/share/{share_id}")).status_code == 404
        assert (await client.get(f"/api/v1/share/{share_id}/content")).status_code == 404
        assert (
            await client.post(
                f"/api/v1/share/{share_id}/unlock", json={"secret": "abcd1234"}
            )
        ).status_code == 404
    finally:
        if share_id:
            await _clear_unlock_failures(share_id)
        async with AsyncSessionLocal() as session:
            if share_id:
                await session.execute(
                    delete(svc.ConversationShare).where(
                        svc.ConversationShare.share_id == share_id
                    )
                )
            if owner_id is not None:
                await session.execute(
                    delete(AgentExecutionHistory).where(
                        AgentExecutionHistory.conversation_id == CONV_ID,
                        AgentExecutionHistory.user_id == str(owner_id),
                    )
                )
                await session.execute(delete(User).where(User.id == owner_id))
            await session.commit()
