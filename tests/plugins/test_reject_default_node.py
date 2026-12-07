"""退回上一节点：getRejectNodes + lastNodeId，不用意见日志。"""

from __future__ import annotations

import json

import httpx
import pytest

pytestmark = pytest.mark.no_infrastructure


def test_resolve_reject_other_params_autofills_single_node():
    from app.plugins.ecology10.reject import resolve_reject_other_params

    out = resolve_reject_other_params(
        None,
        reject_nodes=[{"id": "n-start", "nodeName": "发起节点"}],
    )
    assert json.loads(out)["RejectToNodeid"] == "n-start"


def test_resolve_reject_other_params_keeps_explicit_node():
    from app.plugins.ecology10.reject import resolve_reject_other_params

    explicit = json.dumps({"RejectToNodeid": "n-keep"}, ensure_ascii=False)
    out = resolve_reject_other_params(
        explicit,
        reject_nodes=[
            {"id": "n-a", "nodeName": "A"},
            {"id": "n-b", "nodeName": "B"},
        ],
    )
    assert json.loads(out)["RejectToNodeid"] == "n-keep"


def test_resolve_reject_other_params_prefers_last_node_among_multiple():
    """多可选时：详情 lastNodeId 落在可选列表 → 视为上一节点。"""
    from app.plugins.ecology10.reject import resolve_reject_other_params

    out = resolve_reject_other_params(
        None,
        reject_nodes=[
            {"id": "n-start", "nodeName": "发起节点"},
            {"id": "n-fin", "nodeName": "财务专员"},
        ],
        preferred_node_id="n-start",
    )
    assert json.loads(out)["RejectToNodeid"] == "n-start"


def test_resolve_reject_other_params_requires_choice_when_multiple_without_pref():
    from app.plugins.ecology10.reject import (
        RejectNodeRequiredError,
        resolve_reject_other_params,
    )

    with pytest.raises(RejectNodeRequiredError):
        resolve_reject_other_params(
            None,
            reject_nodes=[
                {"id": "n-a", "nodeName": "A"},
                {"id": "n-b", "nodeName": "B"},
            ],
        )


@pytest.mark.asyncio
async def test_reject_workflow_request_uses_last_node_id_when_multiple():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.reject import reject_workflow_request

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "getRejectNodes" in url:
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {
                        "rejectType": "FREE",
                        "rejectNodes": [
                            {"id": "n-start", "nodeName": "发起节点"},
                            {"id": "n-bp", "nodeName": "财务BP"},
                        ],
                    },
                },
            )
        if "getWorkflowRequest" in url:
            return httpx.Response(
                200,
                json={
                    "message": {"errcode": 0},
                    "data": {
                        "workflowBaseInfo": {
                            "requestId": "req-1",
                            "lastNodeId": "n-start",
                            "currentNodeList": [
                                {"id": "n-mgr", "nodeName": "二级部门负责人"}
                            ],
                        }
                    },
                },
            )
        if "rejectRequest" in url:
            body = json.loads(request.content.decode() or "{}")
            other = body.get("otherParams")
            if isinstance(other, str):
                other = json.loads(other)
            assert other["RejectToNodeid"] == "n-start"
            return httpx.Response(
                200, json={"message": {"errcode": 0, "errmsg": "success"}}
            )
        return httpx.Response(404, json={"errmsg": url})

    transport = httpx.MockTransport(handler)
    res = await reject_workflow_request(
        FlowVo(accessToken="tok", userid="u1", requestId="req-1", remark="退回"),
        "https://api.eteams.cn",
        {},
        transport=transport,
    )
    assert res.message is not None
    assert res.message.errcode == 0


@pytest.mark.asyncio
async def test_reject_workflow_request_autofills_from_get_reject_nodes():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.reject import reject_workflow_request

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "getRejectNodes" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "code": 200,
                    "status": True,
                    "data": {
                        "rejectType": "FREE",
                        "rejectNodes": [
                            {
                                "id": "1294602502806020116",
                                "nodeName": "发起节点",
                            }
                        ],
                    },
                },
            )
        if "rejectRequest" in str(request.url):
            body = json.loads(request.content.decode() or "{}")
            other = body.get("otherParams")
            if isinstance(other, str):
                other = json.loads(other)
            assert other["RejectToNodeid"] == "1294602502806020116"
            assert body["remark"] == "退回修改"
            return httpx.Response(
                200, json={"message": {"errcode": 0, "errmsg": "success"}}
            )
        return httpx.Response(404, json={"errmsg": "unexpected"})

    transport = httpx.MockTransport(handler)
    res = await reject_workflow_request(
        FlowVo(
            accessToken="tok",
            userid="u1",
            requestId="req-1",
            remark="退回修改",
        ),
        "https://api.eteams.cn",
        {},
        transport=transport,
    )
    assert res.message is not None
    assert res.message.errcode == 0
    assert any("getRejectNodes" in u for u in calls)
    assert any("rejectRequest" in u for u in calls)
    # 唯一节点时不必再拉详情
    assert not any("getWorkflowRequest" in u for u in calls)
