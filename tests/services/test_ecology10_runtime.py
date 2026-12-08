"""Ecology10 集成运行时（无基础设施）。"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

pytestmark = pytest.mark.no_infrastructure


def test_resolve_userid_prefers_explicit_then_default():
    from app.services.ecology10_runtime import Ecology10AccessError, resolve_userid
    from app.services.plugin_settings_service import RuntimeConfig

    cfg = RuntimeConfig(
        plugin_key="ecology10",
        base_url="https://oa/papi/openapi",
        app_key="ak",
        app_secret="sec",
        corpid="c1",
        source="db",
        default_userid="1001",
    )
    assert resolve_userid(cfg, userid="2002") == "2002"
    assert resolve_userid(cfg) == "1001"
    cfg.default_userid = None
    with pytest.raises(Ecology10AccessError, match="default_userid"):
        resolve_userid(cfg)


@pytest.mark.asyncio
async def test_integration_status_without_config():
    from app.services import ecology10_runtime as runtime

    db = AsyncMock()
    with (
        patch.object(runtime, "get_setting", AsyncMock(return_value=None)),
        patch(
            "app.services.plugin_settings_service.resolve_runtime_config",
            AsyncMock(return_value=None),
        ),
    ):
        out = await runtime.integration_status(db, probe_token=True)
    assert out["configured"] is False
    assert out["token_ok"] is False
    assert "secret" not in out
    assert out.get("app_secret") is None


@pytest.mark.asyncio
async def test_fetch_business_detail_uses_token_and_assemble():
    from app.services import ecology10_runtime as runtime
    from app.services.plugin_settings_service import RuntimeConfig

    cfg = RuntimeConfig(
        plugin_key="ecology10",
        base_url="https://oa/papi/openapi",
        app_key="ak",
        app_secret="sec",
        corpid="c1",
        source="db",
        default_userid="1001",
    )
    db = AsyncMock()
    with (
        patch.object(runtime, "require_runtime_config", AsyncMock(return_value=cfg)),
        patch.object(
            runtime, "acquire_access_token", AsyncMock(return_value="tok-1")
        ),
        patch.object(
            runtime,
            "fetch_workflow_business_detail",
            AsyncMock(return_value={"errno": 10000, "field_values": []}),
        ) as fetch,
    ):
        out = await runtime.fetch_business_detail_for_integration(
            db, "REQ-9", userid=None
        )
    assert out["request_id"] == "REQ-9"
    assert out["userid"] == "1001"
    assert out["detail"]["errno"] == 10000
    flow = fetch.await_args.args[0]
    assert flow.accessToken == "tok-1"
    assert flow.requestId == "REQ-9"
    assert flow.userid == "1001"


@pytest.mark.asyncio
async def test_fetch_rejects_empty_request_id():
    from app.services.ecology10_runtime import (
        Ecology10AccessError,
        fetch_business_detail_for_integration,
    )

    with pytest.raises(Ecology10AccessError, match="request_id"):
        await fetch_business_detail_for_integration(AsyncMock(), "  ")


@pytest.mark.asyncio
async def test_fetch_todos_paginates_and_normalizes():
    from app.services import ecology10_runtime as runtime
    from app.services.plugin_settings_service import RuntimeConfig
    from types import SimpleNamespace

    cfg = RuntimeConfig(
        plugin_key="ecology10",
        base_url="https://oa/papi/openapi",
        app_key="ak",
        app_secret="sec",
        corpid="c1",
        source="db",
        default_userid="1001",
    )
    db = AsyncMock()
    pages = [
        SimpleNamespace(
            data=[
                SimpleNamespace(
                    model_dump=lambda exclude_none=False: {
                        "requestid": "r1",
                        "requestname": "出差",
                        "workflowid": "63",
                        "workflowName": "差旅申请",
                        "receiveTime": "2026-12-07",
                    }
                ),
                SimpleNamespace(
                    model_dump=lambda exclude_none=False: {
                        "requestid": "r2",
                        "requestname": "二",
                        "workflowid": "63",
                    }
                ),
            ]
        ),
        SimpleNamespace(data=[]),
    ]

    async def fake_list(flow, host, transport=None):
        assert flow.userid == "1001"
        assert flow.accessToken == "tok-1"
        return pages.pop(0)

    with (
        patch.object(runtime, "require_runtime_config", AsyncMock(return_value=cfg)),
        patch.object(
            runtime, "acquire_access_token", AsyncMock(return_value="tok-1")
        ),
        patch(
            "app.plugins.ecology10.service.FlowService.FlowService.getToDoWorkflowRequestListV1",
            AsyncMock(side_effect=fake_list),
        ),
    ):
        out = await runtime.fetch_todos_for_integration(db, page_size=2, max_pages=5)
    assert out["userid"] == "1001"
    assert out["count"] == 2
    assert out["items"][0]["requestId"] == "r1"
    assert out["items"][0]["workflowId"] == "63"
    assert out["items"][0]["requestName"] == "出差"
