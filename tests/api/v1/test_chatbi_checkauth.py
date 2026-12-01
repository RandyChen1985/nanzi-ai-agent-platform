"""
ChatBI sql/checkauth：默认要求 API Key；拒绝无凭据与用户名枚举。
"""
import json
from unittest.mock import patch

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_chatbi_sql_checkauth_without_credentials_returns_401(client: AsyncClient):
    response = await client.post(
        "/api/v1/chatbi/sql/checkauth",
        json={
            "username": "test_user",
            "sql": "SELECT 1",
            "data_source": "default_clickhouse",
        },
    )
    assert response.status_code == 401, response.text


@pytest.mark.asyncio
async def test_chatbi_sql_checkauth_route_post_ok(client: AsyncClient, valid_api_key: str):
    async def fake_execute_sql_query_core(*args, **kwargs):
        assert kwargs.get("auth_check_only") is True
        assert kwargs.get("dry_run") is False
        return json.dumps({"allowed": True})

    with patch(
        "app.api.v1.endpoints.chatbi.execute_sql_query_core",
        side_effect=fake_execute_sql_query_core,
    ):
        response = await client.post(
            "/api/v1/chatbi/sql/checkauth",
            headers={"X-API-Key": valid_api_key},
            json={
                "username": "test_user",
                "sql": "SELECT 1",
                "data_source": "default_clickhouse",
            },
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body.get("code") == 200
    assert body.get("message") == "success"
    assert body.get("data") == {"allowed": True}


@pytest.mark.asyncio
async def test_chatbi_sql_checkauth_unknown_user_returns_uniform_403(
    client: AsyncClient,
    valid_api_key: str,
):
    """不存在/禁用用户与无权限统一 403，避免用状态码差异枚举账号。"""
    response = await client.post(
        "/api/v1/chatbi/sql/checkauth",
        headers={"X-API-Key": valid_api_key},
        json={
            "username": "__no_such_user_chatbi_checkauth__",
            "sql": "SELECT 1",
            "data_source": "default_clickhouse",
        },
    )
    assert response.status_code == 403, response.text
    body = response.json()
    assert "用户不存在" not in str(body.get("message", ""))
    assert "已禁用" not in str(body.get("message", ""))


@pytest.mark.asyncio
async def test_chatbi_sql_checkauth_cross_user_username_rejected(
    client: AsyncClient,
    valid_api_key: str,
):
    """非管理员不可凭自己的 Key 校验他人 username。"""
    response = await client.post(
        "/api/v1/chatbi/sql/checkauth",
        headers={"X-API-Key": valid_api_key},
        json={
            "username": "test_admin",
            "sql": "SELECT 1",
            "data_source": "default_clickhouse",
        },
    )
    assert response.status_code == 403, response.text


@pytest.mark.asyncio
async def test_chatbi_sql_execute_still_requires_api_key(client: AsyncClient):
    """对照：同前缀下的 execute 仍在 secured 树上，无 Key 应 401。"""
    response = await client.post(
        "/api/v1/chatbi/sql/execute",
        json={
            "sql": "SELECT 1",
            "data_source": "default_clickhouse",
        },
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_chatbi_sql_checkauth_legacy_mode_without_key_when_config_off(
    client: AsyncClient,
    monkeypatch,
):
    """兼容开关关闭时保留 username 调用，但仍须统一拒绝形态。"""
    monkeypatch.setenv("CHATBI_CHECKAUTH_REQUIRE_AUTH", "false")
    from app.core import config as config_module

    config_module.get_settings.cache_clear()
    config_module.settings = config_module.get_settings()

    response = await client.post(
        "/api/v1/chatbi/sql/checkauth",
        json={
            "username": "__no_such_user_chatbi_checkauth__",
            "sql": "SELECT 1",
            "data_source": "default_clickhouse",
        },
    )
    assert response.status_code == 403, response.text

    config_module.get_settings.cache_clear()
    config_module.settings = config_module.get_settings()