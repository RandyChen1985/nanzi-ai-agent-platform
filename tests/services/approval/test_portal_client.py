"""Weaver portal_client 单测：MockTransport，禁止真实网络。"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import httpx
import pytest

from app.services.approval.weaver.config import WeaverPortalConfig
from app.services.approval.weaver.oidc import PortalOidcHeaders
from app.services.approval.weaver.portal_client import (
    API_KEY_APPROVE,
    approve,
    query_pending,
    write_todo_host_mismatch,
)
from app.services.approval.weaver.types import ApproveRequest, PendingQuery

pytestmark = pytest.mark.no_infrastructure

_BASE = "https://oa.example/api/ksyun/workflow/portal"
_CFG = WeaverPortalConfig(
    auth_token="dcd03ef5-4aea-11f1-adaf-3cfdfeeaa560",
    company_code="test",
    pcc_app_id="APP_TEST",
    pcc_app_secret="SECRET_TEST",
    todo_url=f"{_BASE}/pulsarWorkflowTodoList",
    approve_url=f"{_BASE}/pulsarWorkflowSubmit",
    reject_url=f"{_BASE}/pulsarWorkflowReject",
    detail_url=f"{_BASE}/pulsarWorkflowDetails",
    timeout=5.0,
)
_OIDC = PortalOidcHeaders(
    authorization="Bearer eyJhbGciOiJIUzI1NiJ9.abc.def",
    authorization_mode="public",
)


def _json_response(payload: dict[str, Any], *, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


def test_write_todo_host_mismatch():
    assert write_todo_host_mismatch(
        f"{_BASE}/pulsarWorkflowTodoList",
        "https://oa-test.example/portal/pulsarWorkflowSubmit",
    ) == ("oa.example", "oa-test.example")
    assert (
        write_todo_host_mismatch(
            f"{_BASE}/pulsarWorkflowTodoList",
            f"{_BASE}/pulsarWorkflowSubmit",
        )
        is None
    )


def test_load_config_from_env_and_base_url():
    from app.services.approval.weaver.config import load_config

    cfg = load_config(
        environ={
            "KSYUN_OA_AUTH_TOKEN": "tok-uuid",
            "KSYUN_OA_PORTAL_BASE_URL": _BASE,
            "KSYUN_OA_PCC_APP_ID": "a",
            "KSYUN_OA_PCC_APP_SECRET": "b",
        }
    )
    assert cfg.todo_url.endswith("/pulsarWorkflowTodoList")
    assert cfg.approve_url.endswith("/pulsarWorkflowSubmit")
    assert cfg.url_for(API_KEY_APPROVE).endswith("/pulsarWorkflowSubmit")


@pytest.mark.asyncio
async def test_query_pending_mocked():
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode())
        return _json_response(
            {
                "errno": 10000,
                "errmsg": "OK",
                "data": {
                    "total_size": 1,
                    "records": [
                        {
                            "request_id": "1911962",
                            "request_name": "行业云账单-测试",
                            "workflow_name": "行业云账单审批",
                            "sys_code": "pulsar",
                            "creator_name": "田金秀",
                            "receive_time": "2025-11-10 17:41:30",
                        }
                    ],
                },
            }
        )

    transport = httpx.MockTransport(handler)
    result = await query_pending(
        oidc=_OIDC,
        query=PendingQuery(user_identifier="alice", limit=20, offset=0),
        config=_CFG,
        transport=transport,
    )
    assert result.total == 1
    assert result.system == "oa_weaver"
    assert len(result.items) == 1
    assert result.items[0].request_id == "1911962"
    assert result.items[0].title == "行业云账单-测试"
    assert captured["url"].endswith("/pulsarWorkflowTodoList")
    assert captured["body"]["pageNo"] == 1
    assert captured["body"]["pageSize"] == 20
    assert captured["body"]["showAiSummary"] == 1
    assert "Bearer dcd03ef5" in captured["headers"].get("authorization", "")
    assert captured["headers"].get("oidcauthorization") == _OIDC.authorization


@pytest.mark.asyncio
async def test_approve_mocked_success():
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode())
        return _json_response({"errno": 10000, "errmsg": "提交成功", "data": {}})

    transport = httpx.MockTransport(handler)
    result = await approve(
        oidc=_OIDC,
        request=ApproveRequest(
            request_id="1911962",
            user_identifier="alice",
            comment="同意",
            sys_code="pulsar",
            workflow_name="行业云账单审批",
        ),
        config=_CFG,
        transport=transport,
    )
    assert result.success is True
    assert "成功" in result.message or result.message == "提交成功"
    assert captured["url"].endswith("/pulsarWorkflowSubmit")
    assert captured["body"]["business_key"] == "1911962"
    assert captured["body"]["content"] == "同意"


@pytest.mark.asyncio
async def test_approve_form_required_returns_success_false():
    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response(
            {
                "errno": 66668,
                "errmsg": "提交失败:记账日期 必填不能为空",
                "data": {},
            }
        )

    result = await approve(
        oidc=_OIDC,
        request=ApproveRequest(request_id="1", user_identifier="alice"),
        config=_CFG,
        transport=httpx.MockTransport(handler),
    )
    assert result.success is False
    assert result.form_required is True
    assert "记账日期" in result.form_required_fields


@pytest.mark.asyncio
async def test_approve_rejects_cross_host_without_http():
    from app.services.approval.weaver.errors import PortalWorkflowError

    bad = WeaverPortalConfig(
        auth_token=_CFG.auth_token,
        todo_url=_CFG.todo_url,
        approve_url="https://oa-test.example/portal/pulsarWorkflowSubmit",
        reject_url=_CFG.reject_url,
        detail_url=_CFG.detail_url,
        pcc_app_id=_CFG.pcc_app_id,
        pcc_app_secret=_CFG.pcc_app_secret,
    )
    called = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        called["n"] += 1
        return _json_response({"errno": 10000, "errmsg": "OK", "data": {}})

    with pytest.raises(PortalWorkflowError, match="不在同一环境"):
        await approve(
            oidc=_OIDC,
            request=ApproveRequest(request_id="1", user_identifier="alice"),
            config=bad,
            transport=httpx.MockTransport(handler),
        )
    assert called["n"] == 0


def test_pcc_signature_stable():
    from app.services.approval.weaver.client import portal_pcc_signature_headers

    headers = portal_pcc_signature_headers(
        app_id="APP_TEST",
        app_secret="SECRET_TEST",
        timestamp="1716000000000",
    )
    assert headers["AppId"] == "APP_TEST"
    assert headers["Sign"] == hashlib.md5(b"SECRET_TEST1716000000000").hexdigest()
