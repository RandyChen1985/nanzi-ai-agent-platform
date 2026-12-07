"""http_transport 调用流水埋点。"""

from __future__ import annotations

import httpx
import pytest

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_request_json_logs_success():
    from app.plugins.ecology10.http_transport import request_json

    captured = []

    async def sink(**kwargs):
        captured.append(kwargs)

    transport = httpx.MockTransport(
        lambda _r: httpx.Response(200, json={"ok": True})
    )
    payload = await request_json(
        method="POST",
        url="http://example.test/api",
        json_body={"a": 1},
        transport=transport,
        sys_module="flow.submit",
        log_sink=sink,
    )
    assert payload == {"ok": True}
    assert len(captured) == 1
    assert captured[0]["status"] == "success"
    assert captured[0]["sys_module"] == "flow.submit"
    assert captured[0]["request_body"]["a"] == 1


@pytest.mark.asyncio
async def test_request_json_logs_error_on_http_400():
    from app.plugins.ecology10.http_transport import request_json

    captured = []

    async def sink(**kwargs):
        captured.append(kwargs)

    transport = httpx.MockTransport(
        lambda _r: httpx.Response(400, text="bad request")
    )
    with pytest.raises(httpx.HTTPStatusError):
        await request_json(
            method="GET",
            url="http://example.test/api",
            params={"x": 1},
            transport=transport,
            sys_module="flow.get_request",
            log_sink=sink,
        )
    assert captured[0]["status"] == "error"
    assert "bad request" in str(captured[0]["response_body"])


@pytest.mark.asyncio
async def test_skip_call_log_context_suppresses_sink():
    from app.plugins.ecology10.call_log_context import skip_call_log
    from app.plugins.ecology10.http_transport import request_json

    captured = []

    async def sink(**kwargs):
        captured.append(kwargs)

    transport = httpx.MockTransport(
        lambda _r: httpx.Response(200, json={"ok": True})
    )
    with skip_call_log():
        await request_json(
            method="GET",
            url="http://example.test/api",
            transport=transport,
            sys_module="auth.access_token",
            log_sink=sink,
        )
    assert captured == []
