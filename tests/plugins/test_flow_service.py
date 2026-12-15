"""FlowService 与 Java SDK 契约。"""

from __future__ import annotations

import json

import httpx
import pytest

pytestmark = pytest.mark.no_infrastructure


def _json_transport(recorder: dict, response_json: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        recorder["method"] = request.method
        recorder["url"] = str(request.url)
        recorder["headers"] = dict(request.headers)
        body = request.content or b""
        ct = request.headers.get("content-type", "")
        if request.method == "GET":
            recorder["params"] = dict(request.url.params)
        elif "application/json" in ct:
            recorder["json"] = json.loads(body.decode() or "{}")
        else:
            recorder["form"] = dict(httpx.QueryParams(body.decode() if body else ""))
        return httpx.Response(200, json=response_json)

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_classify_flow_v2_query_get():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(
        recorder,
        {
            "message": {"errcode": "0", "errmsg": "success"},
            "data": [{"id": "t1", "name": "人事"}],
        },
    )
    vo = FlowVo(accessToken="tok", userid="u1")
    result = await FlowService.classifyFlowV2(
        vo, "https://api.eteams.cn/papi/openapi", {}, transport=transport
    )
    assert recorder["method"] == "GET"
    assert recorder["url"].startswith(
        "https://api.eteams.cn/papi/openapi/api/workflow/v2/classify"
    )
    assert recorder["params"]["access_token"] == "tok"
    assert recorder["params"]["userid"] == "u1"
    assert result.data[0]["id"] == "t1"


@pytest.mark.asyncio
async def test_get_node_info_by_condition_json_body():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(
        recorder,
        {
            "message": {"errcode": "0", "errmsg": "success"},
            "startNodeId": "n0",
            "nodeList": [{"id": "n0", "nodeName": "发起节点", "nodeType": "START"}],
        },
    )
    vo = FlowVo(
        accessToken="tok",
        userid="u1",
        workflowId="wf-1",
        needNextNode=True,
        needRejectLink=False,
    )
    result = await FlowService.getNodeInfoByCondition(
        vo, "https://api.eteams.cn/papi/openapi", {}, transport=transport
    )
    assert recorder["method"] == "POST"
    assert recorder["url"].endswith(
        "/api/workflow/pathdef/openapi/getNodeInfoByCondition"
    )
    assert recorder["json"]["access_token"] == "tok"
    assert recorder["json"]["userid"] == "u1"
    assert recorder["json"]["workflowId"] == "wf-1"
    assert recorder["json"]["needNextNode"] is True
    assert recorder["json"]["needRejectLink"] is False
    assert "nodeId" not in recorder["json"]
    assert result.startNodeId == "n0"
    assert result.nodeList[0]["nodeName"] == "发起节点"


@pytest.mark.asyncio
async def test_get_todo_list_v1_json_body():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(
        recorder,
        {"message": {"errcode": 0}, "data": [{"requestid": "r1", "requestname": "t"}]},
    )
    vo = FlowVo(
        accessToken="tok",
        userid="u1",
        pageNo="1",
        pageSize="10",
        condition={"k": "v"},
    )
    result = await FlowService.getToDoWorkflowRequestListV1(
        vo, "https://api.eteams.cn/", {}, transport=transport
    )
    assert recorder["method"] == "POST"
    assert recorder["url"].endswith(
        "/api/workflow/list/paService/v1/getToDoWorkflowRequestList"
    )
    assert recorder["json"]["access_token"] == "tok"
    assert recorder["json"]["userid"] == "u1"
    assert recorder["json"]["pageNo"] == "1"
    assert recorder["json"]["pageSize"] == "10"
    assert recorder["json"]["condition"] == {"k": "v"}
    assert result.data[0].requestid == "r1"


@pytest.mark.asyncio
async def test_get_todo_count_v1_json_body():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(recorder, {"message": {"errcode": 0}})
    vo = FlowVo(accessToken="tok", userid="u1", pageNo="1", pageSize="10")
    await FlowService.getToDoWorkflowRequestCountV1(
        vo, "https://api.eteams.cn", {}, transport=transport
    )
    assert recorder["url"].endswith(
        "/api/workflow/list/paService/v1/getToDoWorkflowRequestCount"
    )
    assert recorder["json"]["access_token"] == "tok"


@pytest.mark.asyncio
async def test_get_handled_list_v1_json_body():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(
        recorder,
        {
            "message": {"errcode": 0},
            "data": [{"requestid": "r3", "requestname": "handled"}],
        },
    )
    vo = FlowVo(
        accessToken="tok",
        userid="u1",
        pageNo="1",
        pageSize="10",
        condition={"k": "v"},
    )
    result = await FlowService.getHandledWorkflowRequestListV1(
        vo, "https://api.eteams.cn/", {}, transport=transport
    )
    assert recorder["method"] == "POST"
    assert recorder["url"].endswith(
        "/api/workflow/list/paService/v1/getHandledWorkflowRequestList"
    )
    assert recorder["json"]["access_token"] == "tok"
    assert recorder["json"]["userid"] == "u1"
    assert recorder["json"]["pageNo"] == "1"
    assert recorder["json"]["pageSize"] == "10"
    assert recorder["json"]["condition"] == {"k": "v"}
    assert result.data[0].requestid == "r3"


@pytest.mark.asyncio
async def test_get_handled_count_v1_json_body():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(recorder, {"message": {"errcode": 0}})
    vo = FlowVo(accessToken="tok", userid="u1", pageNo="1", pageSize="10")
    await FlowService.getHandledWorkflowRequestCountV1(
        vo, "https://api.eteams.cn", {}, transport=transport
    )
    assert recorder["method"] == "POST"
    assert recorder["url"].endswith(
        "/api/workflow/list/paService/v1/getHandledWorkflowRequestCount"
    )
    assert recorder["json"]["access_token"] == "tok"
    assert recorder["json"]["userid"] == "u1"


@pytest.mark.asyncio
async def test_get_processed_list_v1_json_body():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(
        recorder,
        {"message": {"errcode": 0}, "data": [{"requestid": "r2", "requestname": "done"}]},
    )
    vo = FlowVo(
        accessToken="tok",
        userid="u1",
        pageNo="1",
        pageSize="10",
        condition={"k": "v"},
    )
    result = await FlowService.getProcessedWorkflowRequestListV1(
        vo, "https://api.eteams.cn/", {}, transport=transport
    )
    assert recorder["method"] == "POST"
    assert recorder["url"].endswith(
        "/api/workflow/list/paService/v1/getProcessedWorkflowRequestList"
    )
    assert recorder["json"]["access_token"] == "tok"
    assert recorder["json"]["userid"] == "u1"
    assert recorder["json"]["pageNo"] == "1"
    assert recorder["json"]["pageSize"] == "10"
    assert recorder["json"]["condition"] == {"k": "v"}
    assert result.data[0].requestid == "r2"


@pytest.mark.asyncio
async def test_get_processed_count_v1_json_body():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(recorder, {"message": {"errcode": 0}})
    vo = FlowVo(accessToken="tok", userid="u1", pageNo="1", pageSize="10")
    await FlowService.getProcessedWorkflowRequestCountV1(
        vo, "https://api.eteams.cn", {}, transport=transport
    )
    assert recorder["method"] == "POST"
    assert recorder["url"].endswith(
        "/api/workflow/list/paService/v1/getProcessedWorkflowRequestCount"
    )
    assert recorder["json"]["access_token"] == "tok"
    assert recorder["json"]["userid"] == "u1"


@pytest.mark.asyncio
async def test_get_workflow_request_v1_form_get():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(
        recorder,
        {
            "message": {"errcode": 0},
            "data": {"status": "open", "formData": {}, "workflowBaseInfo": {}},
        },
    )
    vo = FlowVo(accessToken="tok", userid="u1", requestId="req-9")
    result = await FlowService.getWorkflowRequestV1(
        vo, "https://api.eteams.cn", {}, transport=transport
    )
    assert recorder["method"] == "GET"
    assert "/api/workflow/core/paService/v1/getWorkflowRequest" in recorder["url"]
    assert recorder["params"]["access_token"] == "tok"
    assert recorder["params"]["userid"] == "u1"
    assert recorder["params"]["requestId"] == "req-9"
    assert result.data.status == "open"


@pytest.mark.asyncio
async def test_get_request_log_v1_form_get():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(
        recorder,
        {"message": {"errcode": 0}, "data": [{"id": "1", "content": "同意"}]},
    )
    vo = FlowVo(
        accessToken="tok", userid="u1", requestId="req-9", otherParams={"a": 1}
    )
    result = await FlowService.getRequestLogV1(
        vo, "https://api.eteams.cn", {}, transport=transport
    )
    assert recorder["method"] == "GET"
    assert "/getRequestLog" in recorder["url"]
    assert recorder["params"]["requestId"] == "req-9"
    assert result.data[0].content == "同意"


@pytest.mark.asyncio
async def test_submit_request_v1_json_body():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(
        recorder, {"message": {"errcode": 0, "errmsg": "ok"}}
    )
    vo = FlowVo(
        accessToken="tok",
        userid="u1",
        requestId="req-9",
        remark="通过",
        formData={"f": 1},
        otherParams={"o": 2},
    )
    await FlowService.submitRequestV1(
        vo, "https://api.eteams.cn", {}, transport=transport
    )
    assert recorder["method"] == "POST"
    assert recorder["url"].endswith(
        "/api/workflow/core/paService/v1/submitRequest"
    )
    assert recorder["json"]["remark"] == "通过"
    assert recorder["json"]["formData"] == {"f": 1}
    assert recorder["json"]["otherParams"] == {"o": 2}


@pytest.mark.asyncio
async def test_reject_request_v1_json_body():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _json_transport(
        recorder, {"message": {"errcode": 0, "errmsg": "ok"}}
    )
    vo = FlowVo(
        accessToken="tok",
        userid="u1",
        requestId="req-9",
        remark="退回",
        otherParams={"node": "n1"},
    )
    await FlowService.rejectRequestV1(
        vo, "https://api.eteams.cn", {}, transport=transport
    )
    assert recorder["url"].endswith(
        "/api/workflow/core/paService/v1/rejectRequest"
    )
    assert "formData" not in recorder["json"]
    assert recorder["json"]["remark"] == "退回"
    assert recorder["json"]["otherParams"] == {"node": "n1"}
