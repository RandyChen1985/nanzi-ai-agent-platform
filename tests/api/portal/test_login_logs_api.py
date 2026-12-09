"""登录日志查询接口测试。

权限边界是重点：能看用户管理的人才能看登录日志，普通用户一律拒绝。
"""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_list_login_logs_requires_permission(client: AsyncClient, valid_api_key: str):
    resp = await client.get(
        "/api/portal/management/login-logs", headers={"X-API-Key": valid_api_key}
    )
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_list_login_logs_ok(client: AsyncClient, admin_api_key: str):
    resp = await client.get(
        "/api/portal/management/login-logs?limit=10", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert "items" in data and "next_cursor" in data
    assert isinstance(data["items"], list)


@pytest.mark.asyncio
async def test_login_log_stats_ok(client: AsyncClient, admin_api_key: str):
    resp = await client.get(
        "/api/portal/management/login-logs/stats", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    for key in ("total", "success", "failure", "failure_rate", "by_method"):
        assert key in data


@pytest.mark.asyncio
async def test_export_returns_csv(client: AsyncClient, admin_api_key: str):
    resp = await client.get(
        "/api/portal/management/login-logs/export", headers={"X-API-Key": admin_api_key}
    )
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    # BOM + 表头
    assert "时间,用户,方式,结果,原因,IP,客户端" in resp.text


@pytest.mark.asyncio
async def test_2fa_failure_is_logged(client: AsyncClient):
    """2FA 失败要留痕。

    走两步验证的登录如果整段不记日志，审计里会出现
    「密码对了但没有任何登录记录」的空白段 —— 事后查不到这个人试过。
    """
    resp = await client.post(
        "/api/portal/auth/login/2fa",
        json={"two_factor_token": "invalid-token", "code": "000000"},
    )
    assert resp.status_code == 401

    from sqlalchemy import text

    from app.core.orm import AsyncSessionLocal

    async with AsyncSessionLocal() as s:
        row = (
            await s.execute(
                text(
                    "SELECT auth_method, success, reason FROM ai_agent_login_logs "
                    "WHERE auth_method='2fa' ORDER BY id DESC LIMIT 1"
                )
            )
        ).first()
    assert row is not None, "2FA 失败没有写登录日志"
    assert row[0] == "2fa"
    assert row[1] == 0
    assert row[2] == "2fa_failed"

    # 清理，避免污染其它用例的统计
    async with AsyncSessionLocal() as s:
        await s.execute(text("DELETE FROM ai_agent_login_logs WHERE auth_method='2fa'"))
        await s.commit()


@pytest.mark.asyncio
async def test_login_log_does_not_store_non_ip_values(client: AsyncClient):
    """client_ip / user_agent 只存合法形态。

    测试用的 ASGI transport 会把 request.client.host 变成 MagicMock 对象，
    直接 str() 会把 "<MagicMock name='mock.client.host' id='...'>" 写进日志表 ——
    界面上就出现这种脏数据。
    """
    from sqlalchemy import text

    from app.core.orm import AsyncSessionLocal

    await client.post("/api/portal/auth/login/2fa", json={"two_factor_token": "x", "code": "000000"})

    async with AsyncSessionLocal() as s:
        bad = (
            await s.execute(
                text(
                    "SELECT COUNT(*) FROM ai_agent_login_logs "
                    "WHERE client_ip LIKE '%MagicMock%' OR client_ip LIKE '<%' "
                    "   OR user_agent LIKE '%MagicMock%' OR user_agent LIKE '<%'"
                )
            )
        ).scalar()
        await s.execute(text("DELETE FROM ai_agent_login_logs WHERE auth_method='2fa'"))
        await s.commit()
    assert bad == 0, "日志表里出现了非 IP / 非 UA 的脏值"
