"""登录入口写登录日志的接口级验证。

只覆盖「日志确实被写下来」这条链路；各方式的认证细节由各自的测试负责。
"""

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.login_log import LoginLog

PREFIX = "ldaptest_lg_"


async def _cleanup():
    async with AsyncSessionLocal() as s:
        await s.execute(delete(LoginLog).where(LoginLog.user_name.like(f"{PREFIX}%")))
        await s.commit()


@pytest.mark.asyncio
async def test_local_login_failure_is_logged(client: AsyncClient):
    await _cleanup()
    resp = await client.post(
        "/api/portal/auth/login",
        json={"username": f"{PREFIX}nobody", "password": "wrong-pass-123"},
    )
    assert resp.status_code in (401, 403, 429)

    async with AsyncSessionLocal() as s:
        rows = (
            await s.execute(
                select(LoginLog).where(LoginLog.user_name == f"{PREFIX}nobody")
            )
        ).scalars().all()

    assert len(rows) == 1
    assert rows[0].auth_method == "local"
    assert rows[0].success == 0
    assert rows[0].reason                      # 失败必须带原因码
    await _cleanup()


@pytest.mark.asyncio
async def test_api_key_failure_is_logged(client: AsyncClient):
    await _cleanup()
    marker = f"{PREFIX}invalidkey"
    resp = await client.post("/api/portal/auth/login", json={"api_key": marker})
    assert resp.status_code == 401

    async with AsyncSessionLocal() as s:
        rows = (
            await s.execute(
                select(LoginLog)
                .where(LoginLog.auth_method == "apikey")
                .order_by(LoginLog.id.desc())
                .limit(1)
            )
        ).scalars().all()

    assert rows and rows[0].success == 0
    assert rows[0].reason == "invalid_api_key"
    # 日志里只保留 Key 前 16 位，绝不留完整 Key
    assert len(rows[0].user_name) <= 16
    await _cleanup()


@pytest.mark.asyncio
async def test_api_key_success_is_logged(client: AsyncClient, valid_api_key: str):
    await _cleanup()
    resp = await client.post("/api/portal/auth/login", json={"api_key": valid_api_key})
    assert resp.status_code == 200

    async with AsyncSessionLocal() as s:
        rows = (
            await s.execute(
                select(LoginLog)
                .where(LoginLog.auth_method == "apikey", LoginLog.success == 1)
                .order_by(LoginLog.id.desc())
                .limit(1)
            )
        ).scalars().all()

    assert rows and rows[0].reason is None
    assert rows[0].user_name                      # 成功时能记到真实用户名
