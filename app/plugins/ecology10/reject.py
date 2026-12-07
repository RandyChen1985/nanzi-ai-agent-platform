"""退回辅助（非 Java SDK 表面）：默认退回「上一节点」。

策略（只服务「退回上一节点」，不用意见日志反推）：

1. 调用方已指定 ``RejectToNodeid`` → 原样退回
2. ``getRejectNodes`` 仅 1 个可选 → 即上一可退节点，自动填入
3. 多个可选 → 读详情 ``workflowBaseInfo.lastNodeId``，若在可选列表中则用之
4. 仍无法唯一确定 → ``RejectNodeRequiredError``

``getRejectNodes`` 决定合法目标；``lastNodeId`` 在多选时表达「上一操作节点」。
"""

from __future__ import annotations

import json
from typing import Any, Mapping, MutableMapping, Optional, Sequence

import httpx

from app.plugins.ecology10 import sys_modules as SM
from app.plugins.ecology10.http_transport import request_json
from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
from app.plugins.ecology10.pojo.flow.res.FlowRequestResultVo import (
    FlowRequestResultVo,
)
from app.plugins.ecology10.service.FlowService import FlowService
from app.plugins.ecology10.util.HostUtil import HostUtil


class RejectNodeRequiredError(ValueError):
    """无法唯一确定退回目标节点时抛出。"""

    def __init__(self, nodes: Sequence[Mapping[str, Any]]):
        self.nodes = list(nodes)
        names = [
            str(n.get("nodeName") or n.get("id") or "")
            for n in self.nodes
            if isinstance(n, Mapping)
        ]
        super().__init__(
            "退回需指定目标节点 RejectToNodeid，可选："
            + ", ".join(x for x in names if x)
        )


def _as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        if isinstance(parsed, Mapping):
            return dict(parsed)
    return {}


def _reject_node_id(other: Mapping[str, Any]) -> str:
    for key in ("RejectToNodeid", "RejectToNodeId", "rejectToNodeId", "rejectNodeId"):
        val = other.get(key)
        if val not in (None, ""):
            return str(val)
    return ""


def _normalize_nodes(reject_nodes: Sequence[Any]) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for raw in reject_nodes or []:
        if isinstance(raw, Mapping):
            nodes.append(dict(raw))
    return nodes


def resolve_reject_other_params(
    other_params: Any,
    *,
    reject_nodes: Sequence[Any],
    preferred_node_id: str | None = None,
) -> str:
    """合并 ``otherParams``，按「上一节点」策略写入 ``RejectToNodeid``。"""
    other = _as_dict(other_params)
    if _reject_node_id(other):
        return json.dumps(other, ensure_ascii=False)

    nodes = _normalize_nodes(reject_nodes)
    if len(nodes) == 1:
        nid = nodes[0].get("id")
        if nid not in (None, ""):
            other["RejectToNodeid"] = str(nid)
            return json.dumps(other, ensure_ascii=False)

    preferred = str(preferred_node_id or "").strip()
    if preferred and len(nodes) > 1:
        for node in nodes:
            if str(node.get("id") or "") == preferred:
                other["RejectToNodeid"] = preferred
                return json.dumps(other, ensure_ascii=False)

    if not nodes:
        raise RejectNodeRequiredError([])
    raise RejectNodeRequiredError(nodes)


async def fetch_reject_nodes(
    flowVo: FlowVo,
    host: str,
    headers: Optional[MutableMapping[str, str]] = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> list[dict[str, Any]]:
    """``GET /api/workflow/core/paService/v1/getRejectNodes``。"""
    hdrs: MutableMapping[str, str] = {} if headers is None else headers
    host = HostUtil.beforeRequestCheckHeaders(
        host, hdrs, "application/x-www-form-urlencoded"
    )
    payload = await request_json(
        method="GET",
        url=f"{host}/api/workflow/core/paService/v1/getRejectNodes",
        headers=hdrs,
        params={
            "access_token": flowVo.accessToken,
            "userid": flowVo.userid,
            "requestId": flowVo.requestId,
        },
        transport=transport,
        sys_module=SM.FLOW_GET_REJECT_NODES,
    )
    data = payload.get("data")
    if isinstance(data, Mapping):
        nodes = data.get("rejectNodes")
        if isinstance(nodes, list):
            return [dict(n) for n in nodes if isinstance(n, Mapping)]
    nodes = payload.get("rejectNodes")
    if isinstance(nodes, list):
        return [dict(n) for n in nodes if isinstance(n, Mapping)]
    return []


async def _fetch_last_node_id(
    flowVo: FlowVo,
    host: str,
    headers: Optional[MutableMapping[str, str]],
    *,
    transport: httpx.BaseTransport | None,
) -> str:
    """详情 ``workflowBaseInfo.lastNodeId``（上一操作节点）。"""
    detail = await FlowService.getWorkflowRequestV1(
        flowVo, host, headers, transport=transport
    )
    data = detail.data.model_dump() if detail.data is not None else {}
    base = data.get("workflowBaseInfo")
    if isinstance(base, Mapping):
        last = base.get("lastNodeId")
        if last not in (None, ""):
            return str(last)
    return ""


async def reject_workflow_request(
    flowVo: FlowVo,
    host: str,
    headers: Optional[MutableMapping[str, str]] = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> FlowRequestResultVo:
    """退回上一节点（自动补 ``RejectToNodeid``）。"""
    nodes = await fetch_reject_nodes(
        flowVo, host, headers, transport=transport
    )
    preferred: str | None = None
    if len(nodes) > 1 and not _reject_node_id(_as_dict(flowVo.otherParams)):
        preferred = await _fetch_last_node_id(
            flowVo, host, headers, transport=transport
        )
    other = resolve_reject_other_params(
        flowVo.otherParams,
        reject_nodes=nodes,
        preferred_node_id=preferred or None,
    )
    vo = flowVo.model_copy(update={"otherParams": other})
    return await FlowService.rejectRequestV1(
        vo, host, headers, transport=transport
    )
