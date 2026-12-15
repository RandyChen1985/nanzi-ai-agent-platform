"""与 Java ``com.weaver.openapi.service.FlowService`` 同构（本期方法）。"""

from __future__ import annotations

import json
from typing import Any, MutableMapping, Optional

import httpx

from app.plugins.ecology10 import sys_modules as SM
from app.plugins.ecology10.http_transport import request_json
from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
from app.plugins.ecology10.pojo.flow.res.FlowListResultVo import (
    FlowListResultVo,
)
from app.plugins.ecology10.pojo.flow.res.FlowRequestResultVo import (
    FlowRequestResultVo,
)
from app.plugins.ecology10.pojo.flow.res.FlowResultVo import FlowResultVo
from app.plugins.ecology10.pojo.flow.res.FlowSignResultVo import (
    FlowSignResultVo,
)
from app.plugins.ecology10.pojo.flow.res.NodeInfoByConditionResultVo import (
    NodeInfoByConditionResultVo,
)
from app.plugins.ecology10.pojo.flow.res.WorkFlowRequestInfoResultVo import (
    WorkFlowRequestInfoResultVo,
)
from app.plugins.ecology10.util.HostUtil import HostUtil


def _hdrs(headers: Optional[MutableMapping[str, str]]) -> MutableMapping[str, str]:
    return {} if headers is None else headers


class FlowService:
    @staticmethod
    async def classifyFlowV2(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowResultVo:
        """获取全部工作流类型。Java ``FlowService.classifyFlowV2`` 同构。"""
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(
            host, hdrs, "application/x-www-form-urlencoded"
        )
        params = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
        }
        payload = await request_json(
            method="GET",
            url=f"{host}/api/workflow/v2/classify",
            headers=hdrs,
            params=params,
            transport=transport,
            sys_module=SM.FLOW_CLASSIFY,
        )
        return FlowResultVo.model_validate(payload)

    @staticmethod
    async def getNodeInfoByCondition(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> NodeInfoByConditionResultVo:
        """按 workflowId 查询工作流节点（含可选下节点）。

        OpenDoc pathdef：``POST /api/workflow/pathdef/openapi/getNodeInfoByCondition``。
        非 Java ``FlowService`` 表面方法。
        """
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(host, hdrs, "application/json")
        body: dict[str, Any] = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "workflowId": flowVo.workflowId,
        }
        if flowVo.needNextNode is not None:
            body["needNextNode"] = flowVo.needNextNode
        if flowVo.needRejectLink is not None:
            body["needRejectLink"] = flowVo.needRejectLink
        if flowVo.nodeId is not None:
            body["nodeId"] = flowVo.nodeId
        payload = await request_json(
            method="POST",
            url=f"{host}/api/workflow/pathdef/openapi/getNodeInfoByCondition",
            headers=hdrs,
            json_body=body,
            transport=transport,
            sys_module=SM.FLOW_GET_NODE_INFO,
        )
        return NodeInfoByConditionResultVo.model_validate(payload)

    @staticmethod
    async def getToDoWorkflowRequestListV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowListResultVo:
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(host, hdrs, "application/json")
        body = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "pageNo": flowVo.pageNo,
            "pageSize": flowVo.pageSize,
            "condition": flowVo.condition,
        }
        payload = await request_json(
            method="POST",
            url=f"{host}/api/workflow/list/paService/v1/getToDoWorkflowRequestList",
            headers=hdrs,
            json_body=body,
            transport=transport,
            sys_module=SM.FLOW_TODO_LIST,
        )
        return FlowListResultVo.model_validate(payload)

    @staticmethod
    async def getToDoWorkflowRequestCountV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowResultVo:
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(host, hdrs, "application/json")
        body = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "pageNo": flowVo.pageNo,
            "pageSize": flowVo.pageSize,
            "condition": flowVo.condition,
        }
        payload = await request_json(
            method="POST",
            url=f"{host}/api/workflow/list/paService/v1/getToDoWorkflowRequestCount",
            headers=hdrs,
            json_body=body,
            transport=transport,
            sys_module=SM.FLOW_TODO_COUNT,
        )
        return FlowResultVo.model_validate(payload)

    @staticmethod
    async def getHandledWorkflowRequestListV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowListResultVo:
        """已办列表（含未归档）。Java ``FlowService.getHandledWorkflowRequestListV1`` 同构。

        按 ``pageNo`` / ``pageSize`` 拉这一页单据明细（``requestid``、标题、
        ``flowStatus`` 等），用于列表展示与翻页。与
        ``getHandledWorkflowRequestCountV1`` 同口径；只关心第一页、不要总数时
        可只调本方法。
        """
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(host, hdrs, "application/json")
        body = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "pageNo": flowVo.pageNo,
            "pageSize": flowVo.pageSize,
            "condition": flowVo.condition,
        }
        payload = await request_json(
            method="POST",
            url=f"{host}/api/workflow/list/paService/v1/getHandledWorkflowRequestList",
            headers=hdrs,
            json_body=body,
            transport=transport,
            sys_module=SM.FLOW_HANDLED_LIST,
        )
        return FlowListResultVo.model_validate(payload)

    @staticmethod
    async def getHandledWorkflowRequestCountV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowResultVo:
        """已办数量（含未归档）。Java ``FlowService.getHandledWorkflowRequestCountV1`` 同构。

        只返回有多少条已办（如 ``data.count``），不带单据明细。用于角标、算总页数、
        先看规模；与 ``getHandledWorkflowRequestListV1`` 同口径。常见用法：先 Count
        再按页调 List。
        """
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(host, hdrs, "application/json")
        body = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "pageNo": flowVo.pageNo,
            "pageSize": flowVo.pageSize,
            "condition": flowVo.condition,
        }
        payload = await request_json(
            method="POST",
            url=f"{host}/api/workflow/list/paService/v1/getHandledWorkflowRequestCount",
            headers=hdrs,
            json_body=body,
            transport=transport,
            sys_module=SM.FLOW_HANDLED_COUNT,
        )
        return FlowResultVo.model_validate(payload)

    @staticmethod
    async def getProcessedWorkflowRequestListV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowListResultVo:
        """已归档已办列表。Java ``FlowService.getProcessedWorkflowRequestListV1`` 同构。"""
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(host, hdrs, "application/json")
        body = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "pageNo": flowVo.pageNo,
            "pageSize": flowVo.pageSize,
            "condition": flowVo.condition,
        }
        payload = await request_json(
            method="POST",
            url=f"{host}/api/workflow/list/paService/v1/getProcessedWorkflowRequestList",
            headers=hdrs,
            json_body=body,
            transport=transport,
            sys_module=SM.FLOW_PROCESSED_LIST,
        )
        return FlowListResultVo.model_validate(payload)

    @staticmethod
    async def getProcessedWorkflowRequestCountV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowResultVo:
        """已归档已办数量。Java ``FlowService.getProcessedWorkflowRequestCountV1`` 同构。"""
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(host, hdrs, "application/json")
        body = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "pageNo": flowVo.pageNo,
            "pageSize": flowVo.pageSize,
            "condition": flowVo.condition,
        }
        payload = await request_json(
            method="POST",
            url=f"{host}/api/workflow/list/paService/v1/getProcessedWorkflowRequestCount",
            headers=hdrs,
            json_body=body,
            transport=transport,
            sys_module=SM.FLOW_PROCESSED_COUNT,
        )
        return FlowResultVo.model_validate(payload)

    @staticmethod
    async def getWorkflowRequestV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> WorkFlowRequestInfoResultVo:
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(
            host, hdrs, "application/x-www-form-urlencoded"
        )
        params = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "requestId": flowVo.requestId,
        }
        payload = await request_json(
            method="GET",
            url=f"{host}/api/workflow/core/paService/v1/getWorkflowRequest",
            headers=hdrs,
            params=params,
            transport=transport,
            sys_module=SM.FLOW_GET_REQUEST,
        )
        return WorkFlowRequestInfoResultVo.model_validate(payload)

    @staticmethod
    async def getRequestLogV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowSignResultVo:
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(
            host, hdrs, "application/x-www-form-urlencoded"
        )
        other = flowVo.otherParams
        if other is not None and not isinstance(other, (str, int, float, bool)):
            other = json.dumps(other, ensure_ascii=False)
        params: dict[str, Any] = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "requestId": flowVo.requestId,
            "otherParams": other,
        }
        payload = await request_json(
            method="GET",
            url=f"{host}/api/workflow/core/paService/v1/getRequestLog",
            headers=hdrs,
            params=params,
            transport=transport,
            sys_module=SM.FLOW_GET_REQUEST_LOG,
        )
        return FlowSignResultVo.model_validate(payload)

    @staticmethod
    async def submitRequestV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowRequestResultVo:
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(host, hdrs, "application/json")
        body = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "requestId": flowVo.requestId,
            "remark": flowVo.remark,
            "formData": flowVo.formData,
            "otherParams": flowVo.otherParams,
        }
        payload = await request_json(
            method="POST",
            url=f"{host}/api/workflow/core/paService/v1/submitRequest",
            headers=hdrs,
            json_body=body,
            transport=transport,
            sys_module=SM.FLOW_SUBMIT,
        )
        return FlowRequestResultVo.model_validate(payload)

    @staticmethod
    async def rejectRequestV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowRequestResultVo:
        hdrs = _hdrs(headers)
        host = HostUtil.beforeRequestCheckHeaders(host, hdrs, "application/json")
        body = {
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "requestId": flowVo.requestId,
            "remark": flowVo.remark,
            "otherParams": flowVo.otherParams,
        }
        payload = await request_json(
            method="POST",
            url=f"{host}/api/workflow/core/paService/v1/rejectRequest",
            headers=hdrs,
            json_body=body,
            transport=transport,
            sys_module=SM.FLOW_REJECT,
        )
        return FlowRequestResultVo.model_validate(payload)
