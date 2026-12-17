"""与 Java ``com.weaver.openapi.service.FlowService`` 同构（本期方法）。

公开方法按业务顺序排列：
1. 流程目录：类型 → 流程基础信息 → 节点
2. 待办
3. 已办（含未归档）
4. 已归档已办
5. 单据详情与审批意见
6. 提交与退回
"""

from __future__ import annotations

import json
from typing import Any, MutableMapping, Optional

import httpx

from app.plugins.ecology10 import sys_modules as SM
from app.plugins.ecology10.http_transport import request_json
from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
from app.plugins.ecology10.pojo.flow.res.BaseInfoByConditionResultVo import (
    BaseInfoByConditionResultVo,
)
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

_JSON = "application/json"
_FORM = "application/x-www-form-urlencoded"
_DEFAULT_WORKFLOW_STATUS = "1"  # 启用


def _headers_or_empty(
    headers: Optional[MutableMapping[str, str]],
) -> MutableMapping[str, str]:
    """调用方没传 headers 时给一个空字典，避免后面写 Content-Type 报错。"""
    return {} if headers is None else headers


def _prepare_request(
    host: str,
    headers: Optional[MutableMapping[str, str]],
    content_type: str,
) -> tuple[str, MutableMapping[str, str]]:
    """补 Content-Type，并去掉 host 末尾多余的 /。"""
    hdrs = _headers_or_empty(headers)
    host = HostUtil.beforeRequestCheckHeaders(host, hdrs, content_type)
    return host, hdrs


def _auth_fields(flowVo: FlowVo) -> dict[str, Any]:
    """所有流程接口共用的鉴权字段。``userid`` 必须是 OA 员工 ID。"""
    return {
        "access_token": flowVo.accessToken,
        "userid": flowVo.userid,
    }


def _paged_list_body(flowVo: FlowVo) -> dict[str, Any]:
    """待办 / 已办 / 已归档列表与数量共用的分页入参。"""
    body = _auth_fields(flowVo)
    body["pageNo"] = flowVo.pageNo
    body["pageSize"] = flowVo.pageSize
    body["condition"] = flowVo.condition
    return body


def _put_if_present(body: dict[str, Any], key: str, value: Any) -> None:
    """可选入参：没传就不写进请求体，避免把 None 发给上游。"""
    if value is not None:
        body[key] = value


def _workflow_type_name_map(rows: Any) -> dict[str, str]:
    """把 classify 目录收成 {类型ID: 类型名称}。"""
    mapping: dict[str, str] = {}
    if not isinstance(rows, list):
        return mapping
    for row in rows:
        if isinstance(row, dict):
            type_id = row.get("id")
            type_name = row.get("name")
        else:
            type_id = getattr(row, "id", None)
            type_name = getattr(row, "name", None)
        if type_id is None:
            continue
        mapping[str(type_id)] = "" if type_name is None else str(type_name)
    return mapping


async def _post_json(
    *,
    host: str,
    path: str,
    body: dict[str, Any],
    headers: Optional[MutableMapping[str, str]],
    transport: httpx.BaseTransport | None,
    sys_module: str,
) -> dict[str, Any]:
    """发 JSON POST。``path`` 不含 host，例如 ``/api/workflow/...``。"""
    host, hdrs = _prepare_request(host, headers, _JSON)
    return await request_json(
        method="POST",
        url=f"{host}{path}",
        headers=hdrs,
        json_body=body,
        transport=transport,
        sys_module=sys_module,
    )


async def _get_query(
    *,
    host: str,
    path: str,
    params: dict[str, Any],
    headers: Optional[MutableMapping[str, str]],
    transport: httpx.BaseTransport | None,
    sys_module: str,
) -> dict[str, Any]:
    """发 form GET，参数走 query。``path`` 不含 host。"""
    host, hdrs = _prepare_request(host, headers, _FORM)
    return await request_json(
        method="GET",
        url=f"{host}{path}",
        headers=hdrs,
        params=params,
        transport=transport,
        sys_module=sys_module,
    )


async def _load_workflow_type_names(
    flowVo: FlowVo,
    host: str,
    headers: Optional[MutableMapping[str, str]],
    transport: httpx.BaseTransport | None,
) -> dict[str, str]:
    """一次拉全部分类目录。失败时返回空字典，不打断流程列表。"""
    try:
        classified = await FlowService.classifyFlowV2(
            flowVo, host, headers, transport=transport
        )
        return _workflow_type_name_map(classified.data)
    except Exception:  # noqa: BLE001 — 类型目录失败不阻断流程列表
        return {}


def _fill_workflow_type_names(
    result: BaseInfoByConditionResultVo,
    type_names: dict[str, str],
) -> None:
    """按类型 ID 把 ``workflowTypeName`` 填回每条流程。对不上就留空。"""
    if not result.baseInfoList:
        return
    for item in result.baseInfoList:
        type_id = "" if item.workflowType is None else str(item.workflowType)
        item.workflowTypeName = type_names.get(type_id) or None


class FlowService:
    # ------------------------------------------------------------------
    # 1. 流程目录：类型、流程基础信息、节点
    # ------------------------------------------------------------------

    @staticmethod
    async def classifyFlowV2(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowResultVo:
        """获取全部工作流类型（分类目录）。

        用途：列出当前用户可见的流程类型，例如「费用报销」「借&还款」「其它」。
        给 ``getBaseInfoByCondition`` 补类型名称时，也是先调本方法拿全量目录。

        请求：``GET {host}/workflow/v2/classify``
        （host 已含 ``/papi/openapi``。不要走 ``/api/workflow/v2/classify``，
        金蝶云测试环境会返回无权限。）

        入参：``accessToken``、``userid``。
        返回：``FlowResultVo``。``data`` 为类型列表，每项含 ``id``、``name``。
        实机原始字段在 ``formCategories``，这里会归一到 ``data``。
        """
        payload = await _get_query(
            host=host,
            path="/workflow/v2/classify",
            params=_auth_fields(flowVo),
            headers=headers,
            transport=transport,
            sys_module=SM.FLOW_CLASSIFY,
        )
        result = FlowResultVo.model_validate(payload)
        # 实机列表在 formCategories，Java 同构字段是 data
        if result.data is None and isinstance(payload, dict):
            categories = payload.get("formCategories")
            if categories is not None:
                result.data = categories
        return result

    @staticmethod
    async def getBaseInfoByCondition(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> BaseInfoByConditionResultVo:
        """按条件查询工作流基础信息（流程定义，不是某张审批单）。

        用途：拿流程 ID、流程名称、类型。查「有哪些流程」用这个，不要和待办列表混淆。

        请求：``POST {host}/api/workflow/pathdef/openapi/getBaseInfoByCondition``

        入参：
        - 必填 ``accessToken``、``userid``
        - 可选 ``workflowType``（类型 ID，``-1`` 表示其它）、``workflowName``
        - ``status``：``1`` 启用 / ``2`` 历史版本 / ``5`` 停用 / ``9`` 模板；
          不传时默认 ``1``，只查启用流程

        返回：``baseInfoList``，每项只保留
        ``id``、``workflowName``、``workflowDesc``、``workflowType``、
        ``workflowTypeName``、``status``。

        类型名称：先拉本列表，再一次性调用 ``classifyFlowV2`` 拿全部分类，
        按类型 ID 在本地回填。不是按类型 ID 逐条去查。目录失败时列表仍返回，
        只是 ``workflowTypeName`` 为空。
        """
        body = _auth_fields(flowVo)
        body["status"] = (
            flowVo.status if flowVo.status is not None else _DEFAULT_WORKFLOW_STATUS
        )
        _put_if_present(body, "workflowType", flowVo.workflowType)
        _put_if_present(body, "workflowName", flowVo.workflowName)
        payload = await _post_json(
            host=host,
            path="/api/workflow/pathdef/openapi/getBaseInfoByCondition",
            body=body,
            headers=headers,
            transport=transport,
            sys_module=SM.FLOW_GET_BASE_INFO,
        )
        result = BaseInfoByConditionResultVo.model_validate(payload)
        if result.baseInfoList:
            type_names = await _load_workflow_type_names(
                flowVo, host, headers, transport
            )
            _fill_workflow_type_names(result, type_names)
        return result

    @staticmethod
    async def getNodeInfoByCondition(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> NodeInfoByConditionResultVo:
        """按流程 ID 查询该流程的节点定义。

        用途：看某个流程有哪些节点、起始节点是谁；不是查某张单当前停在哪一节点。

        请求：``POST {host}/api/workflow/pathdef/openapi/getNodeInfoByCondition``

        入参：
        - 必填 ``accessToken``、``userid``、``workflowId``（流程 ID，来自
          ``getBaseInfoByCondition`` 的 ``id``）
        - 可选 ``needNextNode``、``needRejectLink``、``nodeId``

        返回：``startNodeId``、``nodeList``（节点 id、名称、类型等）。
        """
        body = _auth_fields(flowVo)
        body["workflowId"] = flowVo.workflowId
        _put_if_present(body, "needNextNode", flowVo.needNextNode)
        _put_if_present(body, "needRejectLink", flowVo.needRejectLink)
        _put_if_present(body, "nodeId", flowVo.nodeId)
        payload = await _post_json(
            host=host,
            path="/api/workflow/pathdef/openapi/getNodeInfoByCondition",
            body=body,
            headers=headers,
            transport=transport,
            sys_module=SM.FLOW_GET_NODE_INFO,
        )
        return NodeInfoByConditionResultVo.model_validate(payload)

    # ------------------------------------------------------------------
    # 2. 待办
    # ------------------------------------------------------------------

    @staticmethod
    async def getToDoWorkflowRequestListV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowListResultVo:
        """待办列表：当前用户还没处理的审批单。

        请求：``POST {host}/api/workflow/list/paService/v1/getToDoWorkflowRequestList``

        入参：``accessToken``、``userid``、``pageNo``、``pageSize``、可选 ``condition``。
        实机 ``pageSize`` 上限 200。

        返回：``data`` 为本页单据，关键字段 ``requestid``、``requestname``、
        ``flowStatus``、``creatorName``、``receiveTime`` 等。
        只要总数、不要明细时用 ``getToDoWorkflowRequestCountV1``。
        """
        payload = await _post_json(
            host=host,
            path="/api/workflow/list/paService/v1/getToDoWorkflowRequestList",
            body=_paged_list_body(flowVo),
            headers=headers,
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
        """待办数量：当前用户还有多少张待处理审批单。

        请求：``POST {host}/api/workflow/list/paService/v1/getToDoWorkflowRequestCount``

        入参：与待办列表相同（``accessToken``、``userid``、``pageNo``、
        ``pageSize``、可选 ``condition``）。
        返回：``data`` 为数量，不含单据明细。适合角标、算总页数。
        """
        payload = await _post_json(
            host=host,
            path="/api/workflow/list/paService/v1/getToDoWorkflowRequestCount",
            body=_paged_list_body(flowVo),
            headers=headers,
            transport=transport,
            sys_module=SM.FLOW_TODO_COUNT,
        )
        return FlowResultVo.model_validate(payload)

    # ------------------------------------------------------------------
    # 3. 已办（含未归档）
    # ------------------------------------------------------------------

    @staticmethod
    async def getHandledWorkflowRequestListV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowListResultVo:
        """已办列表（含未归档）：当前用户已经处理过、但不要求必须归档的单据。

        和 ``getProcessed*`` 的区别：这里包含还在流转、尚未归档的已办；
        已归档口径请用 ``getProcessedWorkflowRequestListV1``。

        请求：``POST {host}/api/workflow/list/paService/v1/getHandledWorkflowRequestList``

        入参：``accessToken``、``userid``、``pageNo``、``pageSize``、可选 ``condition``。
        实机 ``pageSize`` 上限 200。
        返回：本页单据明细（``requestid``、标题、``flowStatus`` 等）。
        """
        payload = await _post_json(
            host=host,
            path="/api/workflow/list/paService/v1/getHandledWorkflowRequestList",
            body=_paged_list_body(flowVo),
            headers=headers,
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
        """已办数量（含未归档）。

        口径与 ``getHandledWorkflowRequestListV1`` 相同，只返回条数，不含明细。
        常见用法：先 Count 看规模，再按页调 List。

        请求：``POST {host}/api/workflow/list/paService/v1/getHandledWorkflowRequestCount``
        入参：与已办列表相同。返回：``data`` 为数量。
        """
        payload = await _post_json(
            host=host,
            path="/api/workflow/list/paService/v1/getHandledWorkflowRequestCount",
            body=_paged_list_body(flowVo),
            headers=headers,
            transport=transport,
            sys_module=SM.FLOW_HANDLED_COUNT,
        )
        return FlowResultVo.model_validate(payload)

    # ------------------------------------------------------------------
    # 4. 已归档已办
    # ------------------------------------------------------------------

    @staticmethod
    async def getProcessedWorkflowRequestListV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowListResultVo:
        """已归档已办列表：当前用户处理过、并且已经归档的单据。

        不含未归档已办。要查含未归档的已办，用 ``getHandledWorkflowRequestListV1``。

        请求：``POST {host}/api/workflow/list/paService/v1/getProcessedWorkflowRequestList``
        入参：``accessToken``、``userid``、``pageNo``、``pageSize``、可选 ``condition``。
        实机 ``pageSize`` 上限 200。
        返回：本页已归档单据明细。
        """
        payload = await _post_json(
            host=host,
            path="/api/workflow/list/paService/v1/getProcessedWorkflowRequestList",
            body=_paged_list_body(flowVo),
            headers=headers,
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
        """已归档已办数量。

        口径与 ``getProcessedWorkflowRequestListV1`` 相同，只返回条数。

        请求：``POST {host}/api/workflow/list/paService/v1/getProcessedWorkflowRequestCount``
        入参：与已归档列表相同。返回：``data`` 为数量。
        """
        payload = await _post_json(
            host=host,
            path="/api/workflow/list/paService/v1/getProcessedWorkflowRequestCount",
            body=_paged_list_body(flowVo),
            headers=headers,
            transport=transport,
            sys_module=SM.FLOW_PROCESSED_COUNT,
        )
        return FlowResultVo.model_validate(payload)

    # ------------------------------------------------------------------
    # 5. 单据详情与审批意见
    # ------------------------------------------------------------------

    @staticmethod
    async def getWorkflowRequestV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> WorkFlowRequestInfoResultVo:
        """按审批单 ID 查询流程详情。

        用途：打开一张具体单据，看表单、当前状态、流程基础信息。
        ``requestId`` 来自待办 / 已办列表的 ``requestid``，不是流程定义 ID。

        请求：``GET {host}/api/workflow/core/paService/v1/getWorkflowRequest``
        入参：``accessToken``、``userid``、``requestId``。
        返回：``data.workflowBaseInfo``、``data.formData``、
        ``data.workflowRequestLogs``、``data.status``。
        附件 fileId 从 ``formData`` 解析，本类不单独提供附件方法。
        """
        payload = await _get_query(
            host=host,
            path="/api/workflow/core/paService/v1/getWorkflowRequest",
            params={
                **_auth_fields(flowVo),
                "requestId": flowVo.requestId,
            },
            headers=headers,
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
        """按审批单 ID 查询签字意见 / 审批日志。

        请求：``GET {host}/api/workflow/core/paService/v1/getRequestLog``
        入参：``accessToken``、``userid``、``requestId``、可选 ``otherParams``。
        ``otherParams`` 若是对象，会先序列化成 JSON 字符串再放入 query。

        返回：``data`` 为意见列表，关键字段 ``content``、``addTime``、
        ``stepName``、``commentor``、``commentType`` 等。
        """
        other = flowVo.otherParams
        if other is not None and not isinstance(other, (str, int, float, bool)):
            other = json.dumps(other, ensure_ascii=False)
        payload = await _get_query(
            host=host,
            path="/api/workflow/core/paService/v1/getRequestLog",
            params={
                **_auth_fields(flowVo),
                "requestId": flowVo.requestId,
                "otherParams": other,
            },
            headers=headers,
            transport=transport,
            sys_module=SM.FLOW_GET_REQUEST_LOG,
        )
        return FlowSignResultVo.model_validate(payload)

    # ------------------------------------------------------------------
    # 6. 提交与退回
    # ------------------------------------------------------------------

    @staticmethod
    async def submitRequestV1(
        flowVo: FlowVo,
        host: str,
        headers: Optional[MutableMapping[str, str]] = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> FlowRequestResultVo:
        """提交 / 同意一张审批单。会改变单据状态，不是查询接口。

        请求：``POST {host}/api/workflow/core/paService/v1/submitRequest``
        入参：``accessToken``、``userid``、``requestId``、``remark``、
        可选 ``formData``、``otherParams``。
        返回：``message.errcode`` / ``errmsg``，成功一般为 0 / success。
        """
        payload = await _post_json(
            host=host,
            path="/api/workflow/core/paService/v1/submitRequest",
            body={
                **_auth_fields(flowVo),
                "requestId": flowVo.requestId,
                "remark": flowVo.remark,
                "formData": flowVo.formData,
                "otherParams": flowVo.otherParams,
            },
            headers=headers,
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
        """退回一张审批单。会改变单据状态，不是查询接口。

        请求：``POST {host}/api/workflow/core/paService/v1/rejectRequest``
        入参：``accessToken``、``userid``、``requestId``、``remark``、
        可选 ``otherParams``（例如退回到哪个节点）。本方法不传 ``formData``。
        返回：``message.errcode`` / ``errmsg``。
        """
        payload = await _post_json(
            host=host,
            path="/api/workflow/core/paService/v1/rejectRequest",
            body={
                **_auth_fields(flowVo),
                "requestId": flowVo.requestId,
                "remark": flowVo.remark,
                "otherParams": flowVo.otherParams,
            },
            headers=headers,
            transport=transport,
            sys_module=SM.FLOW_REJECT,
        )
        return FlowRequestResultVo.model_validate(payload)
