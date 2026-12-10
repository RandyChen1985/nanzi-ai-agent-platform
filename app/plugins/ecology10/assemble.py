"""把 OpenAPI 详情/意见组装成接近 Portal 的业务报文（非 Java SDK 表面）。

目标形态::

    {
      "errno": 10000,
      "errmsg": "OK",
      "data": {
        "requestid": "...",
        "flow_name": "...",
        "flow_node_name": "...",
        "field_values": {...},
        "approval_values": [...]
      }
    }
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, MutableMapping, Optional, Sequence

import httpx

from app.plugins.ecology10.pojo.flow.params.FlowVo import FlowVo
from app.plugins.ecology10.service.FlowService import FlowService

_COMMENT_TYPE_LABELS = {
    "submit": "提交",
    "approve": "批准",
    "reject": "退回",
    "forward": "转发",
    "intervenor": "干预",
    "drawback": "强制收回",
    "save": "保存",
    "add": "加签",
    "consult": "征询",
}


def _as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "model_dump"):
        return dict(value.model_dump())
    return {}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return []


def _option_content(detail: Mapping[str, Any]) -> str:
    options = detail.get("dataOptions")
    if isinstance(options, list) and options:
        parts: list[str] = []
        for opt in options:
            if not isinstance(opt, Mapping):
                continue
            content = opt.get("content")
            if content is None or content == "":
                content = opt.get("optionId")
            if content is not None and content != "":
                parts.append(str(content))
        if parts:
            return ",".join(parts)
    # 富文本/长文本字段（TextArea 等）的值在 dataText.content / dataText.richContent，
    # 不在 dataOptions 也不在 detail 顶层——漏掉它会把有值字段误判为空（请示正文丢失事故）。
    data_text = detail.get("dataText")
    if isinstance(data_text, Mapping):
        for key in ("content", "richContent", "text"):
            val = data_text.get(key)
            if val not in (None, ""):
                return str(val)
    for key in ("content", "dataContent", "text"):
        if detail.get(key) not in (None, ""):
            return str(detail.get(key))
    return ""


def _is_file_field(detail: Mapping[str, Any]) -> bool:
    field = _as_dict(detail.get("formField"))
    ck = str(field.get("componentKey") or field.get("type") or "").lower()
    if "file" in ck or "attach" in ck or "document" in ck:
        return True
    for opt in _as_list(detail.get("dataOptions")):
        if not isinstance(opt, Mapping):
            continue
        if str(opt.get("type") or "").lower() == "file":
            return True
        obj = opt.get("optionObj")
        if isinstance(obj, Mapping) and (
            obj.get("fileid") or obj.get("fileId") or obj.get("name")
        ):
            return True
    return False


def _file_attachment_item(opt: Mapping[str, Any]) -> dict[str, Any]:
    """只保留下载所需 ``文件ID`` + ``文件名称``（对接 ``FileService.downloadFileV2`` 的 fileId）。"""
    obj = opt.get("optionObj") if isinstance(opt.get("optionObj"), Mapping) else {}
    file_id = (
        obj.get("fileid")
        or obj.get("fileId")
        or opt.get("optionId")
        or obj.get("id")
        or ""
    )
    name = obj.get("name") or opt.get("content") or ""
    return {
        "文件ID": str(file_id) if file_id not in (None, "") else "",
        "文件名称": str(name) if name not in (None, "") else "",
    }


def _field_value(detail: Mapping[str, Any]) -> Any:
    """普通字段拼字符串；附件字段输出对象数组。"""
    if _is_file_field(detail):
        rows: list[dict[str, Any]] = []
        for opt in _as_list(detail.get("dataOptions")):
            if not isinstance(opt, Mapping):
                continue
            rows.append(_file_attachment_item(opt))
        return rows
    return _option_content(detail)


def _subform_id(detail: Mapping[str, Any]) -> str:
    """明细归属：OpenAPI 主表字段通常 ``subForm is null``；明细带 ``subForm.id``。"""
    sub = detail.get("subForm")
    if not isinstance(sub, Mapping):
        field = _as_dict(detail.get("formField"))
        nested = field.get("subForm")
        if isinstance(nested, Mapping) and nested.get("id") not in (None, ""):
            return str(nested.get("id"))
        return ""
    sid = sub.get("id")
    if sid in (None, "", "main", -1, "-1"):
        return ""
    return str(sid)


def _subform_display_name(
    detail: Mapping[str, Any],
    *,
    subform_titles: Mapping[str, str] | None = None,
) -> str:
    sub = detail.get("subForm")
    field = _as_dict(detail.get("formField"))
    nested = field.get("subForm") if isinstance(field.get("subForm"), Mapping) else {}
    for src in (sub if isinstance(sub, Mapping) else {}, nested, field):
        for key in ("name", "title", "tableName", "showName", "subFormTitle"):
            val = src.get(key) if isinstance(src, Mapping) else None
            if val not in (None, ""):
                # formField.title 是字段名，不能当表名
                if src is field and key == "title":
                    continue
                return str(val)
    sid = _subform_id(detail)
    if sid and subform_titles:
        named = subform_titles.get(sid)
        if named:
            return str(named)
    return sid  # 最后用 id 占位，避免明细被摊进主表


def build_subform_title_map(form_fields: Sequence[Any] | None) -> dict[str, str]:
    """从调用方传入的 formFields 提取 ``subFormId → subFormTitle``。"""
    out: dict[str, str] = {}
    for raw in form_fields or []:
        field = _as_dict(raw)
        sid = field.get("subFormId")
        if sid in (None, "", -1, "-1"):
            continue
        title = field.get("subFormTitle") or field.get("subFormName")
        if title in (None, ""):
            continue
        out[str(sid)] = str(title)
    return out


def assemble_field_values(
    form_data: Any,
    *,
    subform_titles: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """``formData.dataDetails`` → ``field_values``（明细行打成 list[dict]）。

    明细表名只来自 OpenAPI/表单元数据（``subForm.name`` / ``subFormTitle`` 映射），
    **不**按列名猜业务表名——流程不固定，硬编码会错。
    拿不到名称时用 ``subForm.id`` 作为键。
    """
    fd = _as_dict(form_data)
    details = _as_list(fd.get("dataDetails"))
    field_values: dict[str, Any] = {}
    # table_key(id) -> dataIndex -> row dict；另记展示名
    tables: dict[str, dict[Any, dict[str, Any]]] = {}
    table_labels: dict[str, str] = {}

    for raw in details:
        detail = _as_dict(raw)
        field = _as_dict(detail.get("formField"))
        title = str(field.get("title") or field.get("dataKey") or "").strip()
        if not title:
            continue
        content = _field_value(detail)
        sid = _subform_id(detail)
        if sid:
            label = _subform_display_name(detail, subform_titles=subform_titles)
            table_labels.setdefault(sid, label or sid)
            idx = detail.get("dataIndex")
            if idx is None:
                idx = detail.get("rowId") or detail.get("id") or 0
            bucket = tables.setdefault(sid, {})
            row = bucket.setdefault(idx, {})
            row[title] = content
        else:
            # 主表同名字段后写覆盖（与常见 Portal 行为接近）
            field_values[title] = content

    for sid, rows in tables.items():
        try:
            ordered = [rows[k] for k in sorted(rows.keys(), key=lambda x: (str(type(x)), x))]
        except TypeError:
            ordered = list(rows.values())
        label = table_labels.get(sid) or sid
        # 重名表合并行（少见）
        existing = field_values.get(label)
        if isinstance(existing, list):
            existing.extend(ordered)
        else:
            field_values[label] = ordered

    return field_values


def _format_operate_time(value: Any) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, str) and not value.isdigit():
        return value
    try:
        ms = int(value)
        if ms > 10_000_000_000:  # ms
            dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).astimezone()
        else:
            dt = datetime.fromtimestamp(ms, tz=timezone.utc).astimezone()
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError, OverflowError):
        return str(value)


def _operate_type(log: Mapping[str, Any]) -> str:
    comment_name = str(log.get("commentName") or "").strip()
    if comment_name:
        # 「机器人自动处理」等保留原样；短动作名直接用
        if comment_name in ("提交", "批准", "退回", "加签", "转发", "征询", "保存"):
            return comment_name
    ctype = str(log.get("commentType") or "").strip().lower()
    if ctype in _COMMENT_TYPE_LABELS:
        return _COMMENT_TYPE_LABELS[ctype]
    if comment_name:
        return comment_name
    return ctype or ""


def _commentor_bits(log: Mapping[str, Any]) -> tuple[str, str, str]:
    """返回 (姓名, 员工ID, email)。

    Portal 字段名仍叫 ``user_code``，语义是员工 ID（userid），不是工号 jobNum。
    """
    commentor = _as_dict(log.get("commentor"))
    name = str(
        commentor.get("name")
        or commentor.get("username")
        or commentor.get("lastName")
        or ""
    )
    # 员工 ID：优先 commentor / userDataMap 的 userid，绝不拿 jobNum 顶替
    user_id = str(
        commentor.get("userid")
        or commentor.get("userId")
        or commentor.get("employeeId")
        or commentor.get("id")
        or ""
    )
    email = str(commentor.get("email") or commentor.get("mail") or "")
    if not name or not user_id:
        for row in _as_list(log.get("userDataMap")):
            item = _as_dict(row)
            if not name:
                name = str(item.get("UserName") or item.get("userName") or "")
            if not user_id:
                user_id = str(item.get("userId") or item.get("userid") or "")
    return name, user_id, email


def assemble_approval_values(logs: Sequence[Any]) -> list[dict[str, Any]]:
    """``getRequestLog`` 列表 → ``approval_values``。"""
    rows: list[dict[str, Any]] = []
    for raw in logs:
        log = _as_dict(raw)
        name, user_id, email = _commentor_bits(log)
        node = str(
            log.get("stepName")
            or _as_dict(log.get("operateNode")).get("nodeName")
            or ""
        ).strip()
        attachments = _as_list(log.get("attachments"))
        rows.append(
            {
                # Portal 键名保留 user_code；值是员工 ID，不是工号
                "user_code": user_id,
                "操作类型": _operate_type(log),
                "操作时间": _format_operate_time(
                    log.get("addTime") or log.get("createTime")
                ),
                "签字意见": str(log.get("content") or log.get("originContent") or ""),
                "操作人员": name,
                "email": email,
                "节点名称": node,
                "附件": attachments,
            }
        )
    return rows


def _flow_name(base: Mapping[str, Any], detail: Mapping[str, Any]) -> str:
    for key in (
        "requestNameTitle",
        "requestnametitle",
        "requestName",
        "requestname",
        "workflowName",
    ):
        val = base.get(key)
        if val not in (None, ""):
            return str(val)
    status = detail.get("status")
    return str(status or "")


def _flow_node_name(base: Mapping[str, Any], detail: Mapping[str, Any]) -> str:
    nodes = base.get("currentNodeList")
    if isinstance(nodes, list) and nodes:
        first = _as_dict(nodes[0])
        name = first.get("nodeName") or first.get("name")
        if name:
            return str(name)
    for key in ("lastNodeName", "status"):
        val = base.get(key) or detail.get(key)
        if val not in (None, ""):
            return str(val)
    return ""


def assemble_workflow_business_detail(
    detail: Any,
    logs: Sequence[Any] | None = None,
    *,
    subform_titles: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """组装业务详情报文。

    ``detail`` 可为 ``WorkFlowRequestInfo`` / ``model_dump`` / 原始 dict。
    ``logs`` 为 ``getRequestLogV1`` 的 data 列表；为空则尝试用详情内嵌
    ``workflowRequestLogs``。
    ``subform_titles`` 可选：``subFormId → 中文明细表名``。详情里没有表名时用 subForm.id。
    """
    raw = _as_dict(detail)
    # 兼容包了一层 data 的 ResultVo
    if "formData" not in raw and isinstance(raw.get("data"), Mapping):
        raw = _as_dict(raw.get("data"))

    base = _as_dict(raw.get("workflowBaseInfo"))
    form_data = raw.get("formData")
    request_id = str(
        base.get("requestId")
        or base.get("requestid")
        or raw.get("requestId")
        or raw.get("requestid")
        or ""
    )

    log_rows = list(logs) if logs is not None else _as_list(raw.get("workflowRequestLogs"))

    return {
        "errno": 10000,
        "errmsg": "OK",
        "data": {
            "requestid": request_id,
            "flow_name": _flow_name(base, raw),
            "flow_node_name": _flow_node_name(base, raw),
            "field_values": assemble_field_values(
                form_data, subform_titles=subform_titles
            ),
            "approval_values": assemble_approval_values(log_rows),
        },
    }


def _raise_on_api_error(res: Any, *, api: str) -> None:
    """E10 ``message.errcode != 0`` 视为失败；否则组装层会把错误吞成空壳假成功。"""
    msg = getattr(res, "message", None)
    errcode = str(
        getattr(msg, "errcode", None)
        or getattr(msg, "code", None)
        or getattr(res, "errcode", None)
        or ""
    ).strip()
    if errcode and errcode != "0":
        errmsg = str(
            getattr(msg, "errmsg", None)
            or getattr(msg, "msg", None)
            or getattr(res, "errmsg", None)
            or "未知错误"
        ).strip()
        raise ValueError(f"E10 {api} 返回错误 {errcode}：{errmsg}")


async def fetch_workflow_business_detail(
    flowVo: FlowVo,
    host: str,
    headers: Optional[MutableMapping[str, str]] = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """调用 ``getWorkflowRequestV1`` + ``getRequestLogV1`` 后组装。

    明细表名只用详情里的 subForm 名称；没有名称时用 subForm.id。
    任一接口报错（errcode != 0）直接抛错，禁止返回空壳假成功。
    """
    detail_res = await FlowService.getWorkflowRequestV1(
        flowVo, host, headers, transport=transport
    )
    _raise_on_api_error(detail_res, api="getWorkflowRequest")
    log_res = await FlowService.getRequestLogV1(
        flowVo, host, headers, transport=transport
    )
    _raise_on_api_error(log_res, api="getRequestLog")
    detail_data = detail_res.data.model_dump() if detail_res.data is not None else {}
    logs = [item.model_dump() for item in (log_res.data or [])]
    return assemble_workflow_business_detail(detail_data, logs)
