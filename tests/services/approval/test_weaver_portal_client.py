"""Weaver Portal 客户端单测：Mock HTTP，不连真实 OA。"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

import httpx
import pytest

from app.services.approval.weaver import (
    ApproveRequest,
    PendingQuery,
    PortalOidcHeaders,
    RejectRequest,
    WeaverConfigError,
    WeaverPortalClient,
    WeaverPortalConfig,
)
from app.services.approval.weaver.client import (
    assert_portal_success,
    looks_like_jwt,
    portal_pcc_signature_headers,
    redact,
    resolve_portal_authorization,
    write_todo_host_mismatch,
)
from app.services.approval.weaver.constants import (
    PORTAL_ERRNO_CLIENT,
    PORTAL_ERRNO_FORM_REQUIRED,
    PORTAL_ERRNO_SUCCESS,
)
from app.services.approval.weaver.errors import PortalFormRequiredError, PortalWorkflowError
from app.services.approval.weaver.form_write import normalize_main_data, parse_form_required_fields
from app.services.approval.weaver.mapping import (
    portal_detail_to_record_detail,
    record_to_pending_item,
    resolve_start_reject_node,
)

pytestmark = pytest.mark.no_infrastructure

_BASE = "https://oa.example/api/ksyun/workflow/portal"
_OIDC = PortalOidcHeaders(
    authorization="Bearer eyJhbGciOiJIUzI1NiJ9.abc.def",
    authorization_mode="public",
)

_SAMPLE_RECORD = {
    "request_id": "1911962",
    "request_name": "行业云账单-测试",
    "request_level": "正常",
    "workflow_name": "行业云账单审批",
    "creator_id": "5901",
    "creator_name": "田金秀",
    "creator_email": "tianjinxiu",
    "create_time": "2025-11-10 17:41:30",
    "receive_time": "2025-11-10 17:41:30",
    "sys_code": "pulsar",
    "mobile_wflow_url": "https://oa.example/mobile#/req?requestid=1911962",
    "current_node_id": "100",
}

_SAMPLE_DETAIL = {
    "requestid": "-12345",
    "flow_name": "行业云合同申请",
    "flow_node_name": "事业部VP",
    "field_values": {"合同名称": "智能云项目", "合同编号": "KSC001"},
    "approval_values": [
        {
            "节点名称": "提出申请",
            "操作人员": "辛盼盼",
            "email": "xinpapan",
            "操作类型": "提交",
            "操作时间": "2025-11-20 10:47:49",
            "签字意见": "请审批",
        }
    ],
}


def _cfg(**overrides: Any) -> WeaverPortalConfig:
    base = {
        "auth_token": "dcd03ef5-4aea-11f1-adaf-3cfdfeeaa560",
        "pcc_app_id": "APP_TEST",
        "pcc_app_secret": "SECRET_TEST",
        "todo_url": f"{_BASE}/pulsarWorkflowTodoList",
        "approve_url": f"{_BASE}/pulsarWorkflowSubmit",
        "reject_url": f"{_BASE}/pulsarWorkflowReject",
        "detail_url": f"{_BASE}/pulsarWorkflowDetails",
        "timeout": 5.0,
    }
    base.update(overrides)
    return WeaverPortalConfig(**base)


def _json_response(payload: dict[str, Any], status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


def _mock_transport(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


# ── 纯函数 ──────────────────────────────────────────────────────────────


def test_module_importable_without_oa_env() -> None:
    """缺 OA 配置时包仍可 import；空 config 不抛，真正 require 才报错。"""
    cfg = WeaverPortalConfig.from_settings(
        {
            "auth_token": "",
            "pcc_app_id": "",
            "pcc_app_secret": "",
            "todo_url": "",
            "approve_url": "",
            "reject_url": "",
            "detail_url": "",
        },
        environ={},
    )
    assert cfg.auth_token == ""
    with pytest.raises(WeaverConfigError):
        cfg.require_auth_token()


def test_looks_like_jwt() -> None:
    assert looks_like_jwt("Bearer eyJhbGciOiJIUzI1NiJ9.abc.def") is True
    assert looks_like_jwt("Bearer dcd03ef5-4aea-11f1-adaf-3cfdfeeaa560") is False


def test_resolve_portal_authorization_esb() -> None:
    auth, mode = resolve_portal_authorization(
        mode="esb",
        oidc=_OIDC,
        auth_token="dcd03ef5-4aea-11f1-adaf-3cfdfeeaa560",
    )
    assert mode == "esb"
    assert "dcd03ef5" in auth


def test_resolve_portal_authorization_rejects_jwt_as_esb() -> None:
    with pytest.raises(PortalWorkflowError):
        resolve_portal_authorization(
            mode="esb",
            oidc=_OIDC,
            auth_token="Bearer eyJhbGciOiJIUzI1NiJ9.x.y",
        )


def test_write_todo_host_mismatch() -> None:
    mismatch = write_todo_host_mismatch(
        "https://oa.example/portal/pulsarWorkflowTodoList",
        "https://oa-test.example/portal/pulsarWorkflowSubmit",
    )
    assert mismatch == ("oa.example", "oa-test.example")
    assert (
        write_todo_host_mismatch(
            "https://oa.example/a",
            "https://oa.example/b",
        )
        is None
    )


def test_pcc_signature_headers() -> None:
    headers = portal_pcc_signature_headers(
        app_id="APP_TEST",
        app_secret="SECRET_TEST",
        timestamp="1716000000000",
    )
    assert headers["AppId"] == "APP_TEST"
    assert headers["Timestamp"] == "1716000000000"
    assert headers["Sign"] == hashlib.md5(b"SECRET_TEST1716000000000").hexdigest()


def test_assert_portal_success_ok_and_form_required() -> None:
    assert assert_portal_success({"errno": PORTAL_ERRNO_SUCCESS, "data": {"x": 1}}) == {"x": 1}
    with pytest.raises(PortalFormRequiredError):
        assert_portal_success({"errno": PORTAL_ERRNO_FORM_REQUIRED, "errmsg": "金额必填不能为空"})
    with pytest.raises(PortalWorkflowError):
        assert_portal_success({"errno": 20000, "errmsg": "fail"})


def test_redact_masks_token_in_errmsg() -> None:
    raw = "Token：26630e42-64c5-11f1-8d0a-3cfdfee8f370 访问地址不在授权范围内"
    assert "26630e42" not in redact(raw)
    assert "***REDACTED***" in redact(raw)


def test_record_to_pending_item() -> None:
    item = record_to_pending_item(_SAMPLE_RECORD)
    assert item.request_id == "1911962"
    assert item.title == "行业云账单-测试"
    assert item.applicant_name == "田金秀"
    assert item.summary.get("node_id") == "100"
    assert item.external_url is not None


def test_record_to_pending_item_camel_case() -> None:
    rec = {
        "requestId": "1911962",
        "requestName": "差旅费用报销",
        "workflowName": "费用报销",
        "sysCode": "pulsar",
        "creatorName": "Alice",
        "creatorId": "oa-1001",
        "currentNodeId": "node-9",
        "receiveTime": "2026-05-29 10:00:00",
        "aiSummary": "摘要正文",
        "mobileWflowUrl": "https://example.test/mobile/1911962",
    }
    item = record_to_pending_item(rec)
    assert item.request_id == "1911962"
    assert item.summary["ai_summary"] == "摘要正文"
    assert item.summary["currentNodeId"] == "node-9"


def test_portal_detail_to_record_detail() -> None:
    detail = portal_detail_to_record_detail(_SAMPLE_DETAIL, "1911962", "pulsar")
    assert detail.request_id == "-12345"
    assert detail.fields["合同名称"] == "智能云项目"
    assert detail.applicant_name == "辛盼盼"
    assert len(detail.approval_trail) == 1


def test_resolve_start_reject_node() -> None:
    rows = [
        {"节点ID": "4825", "节点名称": "自动处理", "操作时间": "2026-05-27 11:41:40"},
        {"节点ID": "4289", "节点名称": "开始", "操作时间": "2026-05-27 11:41:39"},
    ]
    node_id, err = resolve_start_reject_node(rows, current_node_id="9001")
    assert err == ""
    assert node_id == "4289"


def test_normalize_main_data_and_form_required_parse() -> None:
    rows = normalize_main_data([{"fieldName": "amount", "fieldValue": 100}])
    assert rows == [{"fieldName": "amount", "fieldValue": "100"}]
    fields = parse_form_required_fields("提交失败:金额必填不能为空,备注必填不能为空")
    assert "金额" in fields[0] or fields[0].endswith("金额") or "金额" in "".join(fields)


def test_config_derives_urls_from_portal_base() -> None:
    cfg = WeaverPortalConfig.from_settings(
        environ={
            "KSYUN_OA_PORTAL_BASE_URL": _BASE,
            "KSYUN_OA_AUTH_TOKEN": "tok",
        }
    )
    assert cfg.todo_url.endswith("pulsarWorkflowTodoList")
    assert cfg.approve_url.endswith("pulsarWorkflowSubmit")
    assert cfg.reject_url.endswith("pulsarWorkflowReject")
    assert cfg.detail_url.endswith("pulsarWorkflowDetails")
    assert cfg.auth_token == "tok"


# ── HTTP mock ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_query_pending_success() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode())
        return _json_response(
            {
                "errno": PORTAL_ERRNO_SUCCESS,
                "errmsg": "OK",
                "data": {"records": [_SAMPLE_RECORD], "total_size": 1},
            }
        )

    client = WeaverPortalClient(config=_cfg(), transport=_mock_transport(handler))
    result = await client.query_pending(
        oidc=_OIDC,
        query=PendingQuery(user_identifier="alice", limit=20),
    )
    assert result.total == 1
    assert result.items[0].request_id == "1911962"
    assert result.system == "oa_weaver"
    assert "TodoList" in captured["url"]
    assert captured["headers"].get("authorization", "").startswith("Bearer dcd03ef5")
    assert captured["headers"].get("oidcauthorization")
    assert captured["body"]["showAiSummary"] == 1
    assert captured["body"]["pageNo"] == 1


@pytest.mark.asyncio
async def test_fetch_detail_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        assert body["business_key"] == "1911962"
        assert body["htmlFormat"] == "html"
        assert request.headers.get("appid") == "APP_TEST"
        assert request.headers.get("sign")
        assert request.headers.get("authorization")
        assert request.headers.get("oidcauthorization")
        return _json_response(
            {"errno": PORTAL_ERRNO_SUCCESS, "errmsg": "OK", "data": _SAMPLE_DETAIL}
        )

    client = WeaverPortalClient(config=_cfg(), transport=_mock_transport(handler))
    detail = await client.fetch_detail(oidc=_OIDC, request_id="1911962", category="pulsar")
    assert detail.fields["合同编号"] == "KSC001"
    assert detail.title == "行业云合同申请"


@pytest.mark.asyncio
async def test_fetch_detail_empty_payload_raises() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response({"errno": PORTAL_ERRNO_SUCCESS, "data": {}})

    client = WeaverPortalClient(config=_cfg(), transport=_mock_transport(handler))
    with pytest.raises(PortalWorkflowError) as exc:
        await client.fetch_detail(oidc=_OIDC, request_id="bad-id")
    assert "未找到" in exc.value.errmsg


@pytest.mark.asyncio
async def test_approve_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        assert body["business_key"] == "1911962"
        assert body["content"] == "同意"
        return _json_response({"errno": PORTAL_ERRNO_SUCCESS, "errmsg": "处理成功"})

    client = WeaverPortalClient(config=_cfg(), transport=_mock_transport(handler))
    result = await client.approve(
        oidc=_OIDC,
        request=ApproveRequest(
            request_id="1911962",
            user_identifier="alice",
            comment="同意",
        ),
    )
    assert result.success is True
    assert "成功" in result.message or result.message == "处理成功"


@pytest.mark.asyncio
async def test_approve_form_required_returns_false() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return _json_response(
            {
                "errno": PORTAL_ERRNO_FORM_REQUIRED,
                "errmsg": "金额必填不能为空",
            }
        )

    client = WeaverPortalClient(config=_cfg(), transport=_mock_transport(handler))
    result = await client.approve(
        oidc=_OIDC,
        request=ApproveRequest(request_id="1911962", user_identifier="alice"),
    )
    assert result.success is False
    assert result.form_required is True
    assert result.form_required_fields


@pytest.mark.asyncio
async def test_reject_success_with_node() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        assert body["rejectNodeId"] == "4289"
        assert body["isSubmitDirect"] == "0"
        return _json_response({"errno": PORTAL_ERRNO_SUCCESS, "errmsg": "OK"})

    client = WeaverPortalClient(config=_cfg(), transport=_mock_transport(handler))
    result = await client.reject(
        oidc=_OIDC,
        request=RejectRequest(
            request_id="1911962",
            user_identifier="alice",
            reason="退回补充",
            reject_node_id="4289",
        ),
    )
    assert result.success is True


@pytest.mark.asyncio
async def test_approve_rejects_cross_env_host() -> None:
    cfg = _cfg(approve_url="https://oa-test.example/portal/pulsarWorkflowSubmit")
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _json_response({"errno": PORTAL_ERRNO_SUCCESS})

    client = WeaverPortalClient(config=cfg, transport=_mock_transport(handler))
    with pytest.raises(PortalWorkflowError) as exc:
        await client.approve(
            oidc=_OIDC,
            request=ApproveRequest(request_id="1", user_identifier="a"),
        )
    assert exc.value.errno == PORTAL_ERRNO_CLIENT
    assert "不在同一环境" in exc.value.errmsg
    assert calls["n"] == 0


@pytest.mark.asyncio
async def test_missing_auth_token_raises_before_http() -> None:
    cfg = _cfg(auth_token="")
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _json_response({"errno": PORTAL_ERRNO_SUCCESS, "data": {"records": []}})

    client = WeaverPortalClient(config=cfg, transport=_mock_transport(handler))
    with pytest.raises(WeaverConfigError):
        await client.query_pending(
            oidc=_OIDC,
            query=PendingQuery(user_identifier="alice"),
        )
    assert calls["n"] == 0


@pytest.mark.asyncio
async def test_transport_error_does_not_fake_success() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="bad gateway")

    client = WeaverPortalClient(config=_cfg(), transport=_mock_transport(handler))
    with pytest.raises(PortalWorkflowError):
        await client.query_pending(
            oidc=_OIDC,
            query=PendingQuery(user_identifier="alice"),
        )
