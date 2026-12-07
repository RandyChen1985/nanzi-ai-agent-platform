"""与 Java ``com.weaver.openapi.service.FlowService`` 同构（本期方法）。"""

from __future__ import annotations

import json
from typing import Any, MutableMapping, Optional

import httpx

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
from app.plugins.ecology10.pojo.flow.res.WorkFlowRequestInfoResultVo import (
    WorkFlowRequestInfoResultVo,
)
from app.plugins.ecology10.util.HostUtil import HostUtil


def _hdrs(headers: Optional[MutableMapping[str, str]]) -> MutableMapping[str, str]:
    return {} if headers is None else headers


class FlowService:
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
        )
        return FlowRequestResultVo.model_validate(payload)
