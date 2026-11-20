"""OpenAPI / 接口调试台：企业事件路径与鉴权方案可见。"""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app


@pytest.mark.asyncio
async def test_openapi_lists_event_ingest_and_outcome():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # openapi.json 需登录 cookie；ASGI 直取 schema 更稳
        schema = app.openapi() if hasattr(app, "openapi") else None
        if schema is None:
            from app.core.openapi import custom_openapi

            schema = await custom_openapi(app)

    paths = schema.get("paths") or {}
    assert "/api/v1/events/in/{source_key}" in paths
    assert "/api/v1/events/{event_id}" in paths

    post = paths["/api/v1/events/in/{source_key}"]["post"]
    get = paths["/api/v1/events/{event_id}"]["get"]
    assert "HMAC" in (post.get("description") or "") or "验签" in (post.get("description") or "")
    assert "Bearer" in (get.get("description") or "")
    assert post.get("summary")
    assert get.get("summary")

    # request body example for Scalar try-it
    body = (post.get("requestBody") or {}).get("content", {}).get("application/json", {})
    assert body.get("schema") or body.get("examples")

    schemes = (schema.get("components") or {}).get("securitySchemes") or {}
    # HTTPBearer / APIKeyHeader register under scheme_name
    assert "EventSourceBearer" in schemes or any(
        (v or {}).get("scheme") == "bearer" for v in schemes.values()
    )
    assert "EventSourceHMAC" in schemes or "x-signature" in str(schemes).lower()
