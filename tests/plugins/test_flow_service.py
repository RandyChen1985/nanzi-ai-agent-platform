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


def _route_transport(recorder: dict, routes: dict):
    """按 URL 后缀返回不同 JSON；recorder 记下最近一次请求。"""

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
        url = str(request.url)
        calls = recorder.setdefault("calls", [])
        calls.append(
            {
                "method": recorder["method"],
                "url": recorder["url"],
                "json": recorder.get("json"),
                "params": recorder.get("params"),
            }
        )
        for suffix, payload in routes.items():
            if suffix in url:
                return httpx.Response(200, json=payload)
        return httpx.Response(404, json={"message": {"errcode": "404"}})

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
        "https://api.eteams.cn/papi/openapi/workflow/v2/classify"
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
async def test_get_base_info_by_condition_json_body():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _route_transport(
        recorder,
        {
            "/api/workflow/pathdef/openapi/getBaseInfoByCondition": {
                "message": {"errcode": "0", "errmsg": "success"},
                "baseInfoList": [
                    {
                        "id": "wf-9",
                        "workflowName": "费用报销申请",
                        "workflowDesc": "费用报销",
                        "workflowType": "1103035116023498936",
                        "status": "VALID",
                        "tenantKey": "should-drop",
                        "createTime": [2026, 12, 17, 11, 0, 0],
                        "bridgeService": "fna",
                    }
                ],
            },
            "/workflow/v2/classify": {
                "message": {"errcode": "0", "errmsg": "success"},
                "formCategories": [
                    {"id": "1103035116023498936", "name": "费用报销"},
                    {"id": "-1", "name": "其它"},
                ],
            },
        },
    )
    vo = FlowVo(
        accessToken="tok",
        userid="u1",
        workflowType="-1",
        workflowName="费用报销申请",
        status="1",
    )
    result = await FlowService.getBaseInfoByCondition(
        vo, "https://api.eteams.cn/papi/openapi", {}, transport=transport
    )
    post = next(
        c
        for c in recorder["calls"]
        if c["url"].endswith("/api/workflow/pathdef/openapi/getBaseInfoByCondition")
    )
    assert post["method"] == "POST"
    assert post["json"]["access_token"] == "tok"
    assert post["json"]["userid"] == "u1"
    assert post["json"]["workflowType"] == "-1"
    assert post["json"]["workflowName"] == "费用报销申请"
    assert post["json"]["status"] == "1"
    item = result.baseInfoList[0]
    dumped = item.model_dump() if hasattr(item, "model_dump") else dict(item)
    assert dumped["id"] == "wf-9"
    assert dumped["workflowName"] == "费用报销申请"
    assert dumped["workflowDesc"] == "费用报销"
    assert dumped["workflowType"] == "1103035116023498936"
    assert dumped["status"] == "VALID"
    assert dumped["workflowTypeName"] == "费用报销"
    assert set(dumped) == {
        "id",
        "workflowName",
        "workflowDesc",
        "workflowType",
        "workflowTypeName",
        "status",
    }


@pytest.mark.asyncio
async def test_get_base_info_by_condition_omits_optional_filters():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _route_transport(
        recorder,
        {
            "/api/workflow/pathdef/openapi/getBaseInfoByCondition": {
                "message": {"errcode": "0"},
                "baseInfoList": [],
            },
            "/workflow/v2/classify": {
                "message": {"errcode": "0"},
                "formCategories": [],
            },
        },
    )
    vo = FlowVo(accessToken="tok", userid="u1")
    await FlowService.getBaseInfoByCondition(
        vo, "https://api.eteams.cn/papi/openapi", {}, transport=transport
    )
    assert recorder["json"]["access_token"] == "tok"
    assert recorder["json"]["userid"] == "u1"
    assert "workflowType" not in recorder["json"]
    assert "workflowName" not in recorder["json"]
    assert recorder["json"]["status"] == "1"


@pytest.mark.asyncio
async def test_get_base_info_by_condition_keeps_explicit_status():
    from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
    from app.plugins.ecology10.service.FlowService import FlowService

    recorder: dict = {}
    transport = _route_transport(
        recorder,
        {
            "/api/workflow/pathdef/openapi/getBaseInfoByCondition": {
                "message": {"errcode": "0"},
                "baseInfoList": [],
            },
            "/workflow/v2/classify": {
                "message": {"errcode": "0"},
                "formCategories": [],
            },
        },
    )
    vo = FlowVo(accessToken="tok", userid="u1", status="5")
    await FlowService.getBaseInfoByCondition(
        vo, "https://api.eteams.cn/papi/openapi", {}, transport=transport
    )
    assert recorder["json"]["status"] == "5"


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
