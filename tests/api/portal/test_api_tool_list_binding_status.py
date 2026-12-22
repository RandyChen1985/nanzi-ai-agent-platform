"""API 工具列表一次性返回当前用户可见的 Header 绑定，避免前端逐个工具查询。"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, select

from app.core.orm import AsyncSessionLocal
from app.models.secret import SecretBinding
from app.models.tool import SysApiTool
from app.models.user import User


async def test_list_tools_returns_visible_bound_header_names(client, admin_api_key):
    name = f"list-bindings-{uuid.uuid4().hex[:8]}"
    headers = {"X-API-Key": admin_api_key}
    created = await client.post(
        "/api/portal/tools",
        json={
            "name": name,
            "method": "GET",
            "url_template": "https://api.example.com/x?city={city}",
            "headers": {
                "PRIVATE-TOKEN": "${CREDENTIAL:private-token}",
                "X-Tenant": "${CREDENTIAL:x-tenant}",
                "X-Other": "${CREDENTIAL:other}",
            },
            "parameter_schema": {},
            "is_active": True,
        },
        headers=headers,
    )
    assert created.status_code == 200, created.text
    tool_id = created.json()["id"]
    try:
        async with AsyncSessionLocal() as db:
            admin_id = str(
                (
                    await db.execute(select(User.id).where(User.user_name == "test_admin"))
                ).scalar_one()
            )
            db.add_all([
                SecretBinding(
                    id=str(uuid.uuid4()), secret_id="list-test-secret",
                    consumer_type="api_tool", consumer_id=tool_id,
                    slot="header:PRIVATE-TOKEN", bound_by_user_id="", strategy="fixed",
                ),
                SecretBinding(
                    id=str(uuid.uuid4()), secret_id="list-test-secret",
                    consumer_type="api_tool", consumer_id=tool_id,
                    slot="header:X-Tenant", bound_by_user_id=admin_id, strategy="fixed",
                ),
                # 别的用户的个人绑定不能算在这个管理员头上
                SecretBinding(
                    id=str(uuid.uuid4()), secret_id="list-test-secret",
                    consumer_type="api_tool", consumer_id=tool_id,
                    slot="header:X-Other", bound_by_user_id="someone-else", strategy="fixed",
                ),
                # 参数位绑定不是 Header 徽标要过滤的集合
                SecretBinding(
                    id=str(uuid.uuid4()), secret_id="list-test-secret",
                    consumer_type="api_tool", consumer_id=tool_id,
                    slot="query:city", bound_by_user_id="", strategy="fixed",
                ),
            ])
            await db.commit()

        listed = await client.get("/api/portal/tools", headers=headers)
        assert listed.status_code == 200, listed.text
        item = next(row for row in listed.json() if row["id"] == tool_id)
        assert set(item["bound_header_names"]) == {"PRIVATE-TOKEN", "X-Tenant"}
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(
                delete(SecretBinding).where(
                    SecretBinding.consumer_type == "api_tool",
                    SecretBinding.consumer_id == tool_id,
                )
            )
            await db.execute(delete(SysApiTool).where(SysApiTool.id == tool_id))
            await db.commit()
