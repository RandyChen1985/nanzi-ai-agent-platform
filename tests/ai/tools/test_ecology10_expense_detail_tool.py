"""get_ecology10_expense_detail 工具契约与行为（差旅报销 E10 取数）。"""
from __future__ import annotations

import json

import pytest

from app.services.ai.tools.registry import ToolRegistry

pytestmark = pytest.mark.no_infrastructure


def test_ecology10_expense_detail_registered_read_only():
    from app.services.ai.grounding.models import EvidenceType
    from app.services.ai.runtime.agentscope.tools import (
        READ_ONLY_TOOL_NAMES,
        infer_runtime_permission_scope,
    )
    from app.services.ai.tools.ecology10_expense_detail_tool import (
        get_ecology10_expense_detail,
    )
    from app.services.ai.tools.registry import TOOL_EVIDENCE_TYPES

    assert "get_ecology10_expense_detail" in ToolRegistry._registry
    assert "get_ecology10_expense_detail" in READ_ONLY_TOOL_NAMES
    assert (
        infer_runtime_permission_scope("get_ecology10_expense_detail", "static")
        == "read"
    )
    assert TOOL_EVIDENCE_TYPES.get("get_ecology10_expense_detail") == frozenset(
        {EvidenceType.INTERNAL_DATA}
    )
    assert (
        getattr(get_ecology10_expense_detail, "name", "")
        == "get_ecology10_expense_detail"
    )


class _FakeSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.mark.asyncio
async def test_rejects_empty_and_non_digit_request_id():
    from app.services.ai.tools import ecology10_expense_detail_tool as mod

    raw = await mod.get_ecology10_expense_detail.ainvoke({"request_id": ""})
    out = json.loads(raw)
    assert out["ok"] is False
    assert "不能为空" in out["error"]

    raw = await mod.get_ecology10_expense_detail.ainvoke(
        {"request_id": "KSCCL26110800729"}
    )
    out = json.loads(raw)
    assert out["ok"] is False
    assert "KSC" in out["error"]
    assert out["request_id"] == "KSCCL26110800729"


@pytest.mark.asyncio
async def test_fetches_detail_via_ecology10_runtime(monkeypatch):
    from app.core import orm as core_orm
    from app.services.ai.tools import ecology10_expense_detail_tool as mod

    calls: dict = {}

    async def _fake_fetch(db, request_id, *, userid=None, transport=None):
        calls["request_id"] = request_id
        calls["userid"] = userid
        return {
            "request_id": request_id,
            "userid": userid or "1001",
            "detail": {
                "errno": 10000,
                "data": {
                    "requestid": request_id,
                    "flow_name": "金山云差旅费报销-测试",
                    "field_values": {
                        "报销单号": "KSCCL26110800729",
                        "费用明细": [{"类别": "住宿费", "金额": "440.00"}],
                    },
                    "approval_values": [{"操作类型": "提交"}],
                },
            },
        }

    monkeypatch.setattr(
        "app.services.ecology10_runtime.fetch_business_detail_for_integration",
        _fake_fetch,
    )
    monkeypatch.setattr(core_orm, "AsyncSessionLocal", lambda: _FakeSession())

    raw = await mod.get_ecology10_expense_detail.ainvoke(
        {"request_id": "1296168662722085036"}
    )
    out = json.loads(raw)
    assert out["ok"] is True
    assert out["request_id"] == "1296168662722085036"
    assert out["userid"] == "1001"
    assert out["detail"]["data"]["field_values"]["报销单号"] == "KSCCL26110800729"
    assert calls["request_id"] == "1296168662722085036"
    assert calls["userid"] is None

    raw = await mod.get_ecology10_expense_detail.ainvoke(
        {"request_id": "1296168662722085036", "userid": "2002"}
    )
    out = json.loads(raw)
    assert out["ok"] is True
    assert calls["userid"] == "2002"


@pytest.mark.asyncio
async def test_surfaces_access_error_message(monkeypatch):
    from app.core import orm as core_orm
    from app.services.ai.tools import ecology10_expense_detail_tool as mod

    async def _fake_fetch(db, request_id, *, userid=None, transport=None):
        from app.services.ecology10_runtime import Ecology10AccessError

        raise Ecology10AccessError("连接 Ecology10 失败：timeout", status_code=502)

    monkeypatch.setattr(
        "app.services.ecology10_runtime.fetch_business_detail_for_integration",
        _fake_fetch,
    )
    monkeypatch.setattr(core_orm, "AsyncSessionLocal", lambda: _FakeSession())

    raw = await mod.get_ecology10_expense_detail.ainvoke(
        {"request_id": "1296168662722085036"}
    )
    out = json.loads(raw)
    assert out["ok"] is False
    assert "连接 Ecology10 失败" in out["error"]
    assert out["request_id"] == "1296168662722085036"


@pytest.mark.asyncio
async def test_assemble_raises_on_api_error_instead_of_empty_shell(monkeypatch):
    """E10 报 errcode!=0 时必须抛错，禁止组装成空壳假成功（否则摘要会编造）。"""
    from app.plugins.ecology10 import assemble as asm
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo

    class _ErrRes:
        def __init__(self):
            self.message = type(
                "M",
                (),
                {"errcode": "1200303", "errmsg": "无权限", "code": None, "msg": None},
            )()
            self.data = None

    async def _fake_get(*args, **kwargs):
        return _ErrRes()

    monkeypatch.setattr(asm.FlowService, "getWorkflowRequestV1", _fake_get)
    with pytest.raises(ValueError, match="1200303"):
        await asm.fetch_workflow_business_detail(
            FlowVo(accessToken="t", userid="1", requestId="1296179301247025153"),
            "https://e10.example",
        )
