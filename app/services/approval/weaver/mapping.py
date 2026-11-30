"""Portal records / detail → 领域 DTO 映射。"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

from app.services.approval.weaver.types import PendingItem, RecordDetail

logger = logging.getLogger(__name__)

_PORTAL_FIELD_KEYS_LOGGED = False


def pick(rec: dict[str, Any], *keys: str) -> Any:
    """按顺序拿 record 字段，兼容下划线/驼峰。"""
    for key in keys:
        if key in rec and rec[key] not in (None, ""):
            return rec[key]
    return None


def coerce_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("true", "1", "yes", "y"):
            return True
        if s in ("false", "0", "no", "n"):
            return False
    return None


def parse_dt(value: object) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if not value:
        return datetime.now(tz=UTC)
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return datetime.now(tz=UTC)


def format_portal_datetime(dt: datetime | None) -> str:
    if not dt:
        return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def urgency_from_record(rec: dict[str, Any], submitted: datetime) -> str:
    level = str(pick(rec, "request_level", "requestLevel") or "")
    if "紧急" in level or "urgent" in level.lower():
        return "urgent"
    now = datetime.now(tz=UTC)
    if (now - submitted).days > 3:
        return "overdue"
    return "normal"


def normalize_portal_ai_summary_text(data: Any) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        raw = data.strip()
    elif isinstance(data, dict):
        raw = ""
        for key in (
            "content",
            "summary",
            "text",
            "markdown",
            "aiSummary",
            "ai_summary",
            "result",
            "message",
        ):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                raw = val.strip()
                break
        if not raw and data:
            raw = str(data).strip()
    else:
        raw = str(data).strip() if data else ""
    return _format_ai_summary_display(raw)


def _format_ai_summary_display(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return ""
    fenced = re.match(
        r"^```(?:markdown|md)?\s*\r?\n(.*)\r?\n```\s*$",
        s,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if fenced:
        s = fenced.group(1).strip()
    elif s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    return s.strip()


def _pick_system_display_name(rec: dict[str, Any]) -> str:
    name = pick(rec, "sys_name", "sysName", "system_name", "systemName", "app_name", "appName")
    if name:
        return str(name).strip()
    sys_code = str(pick(rec, "sys_code", "sysCode") or "").strip()
    if sys_code in ("pulsar", ""):
        return "流程中心"
    return sys_code


def _pick_process_number(rec: dict[str, Any], request_id: str) -> str:
    raw = pick(
        rec,
        "process_no",
        "processNo",
        "flow_no",
        "flowNo",
        "request_mark",
        "requestMark",
        "requestmark",
        "request_code",
        "requestCode",
        "serial_no",
        "serialNo",
        "business_no",
        "businessNo",
    )
    if raw is not None and str(raw).strip():
        return str(raw).strip()
    return request_id


def _pick_pending_operators(rec: dict[str, Any]) -> str:
    raw = pick(
        rec,
        "unoperated_user_names",
        "unOperatedUserNames",
        "unoperated_users",
        "unOperatedUsers",
        "pending_user_names",
        "pendingUserNames",
        "no_operate_users",
        "noOperateUsers",
        "current_node_users",
        "currentNodeUsers",
        "operator_names",
        "operatorNames",
        "unoperator",
        "unOperator",
        "pending_operators",
        "pendingOperators",
        "un_operate_user",
        "unOperateUser",
    )
    if isinstance(raw, list):
        parts = [str(x).strip() for x in raw if x is not None and str(x).strip()]
        return " ".join(parts)
    if isinstance(raw, str):
        return raw.strip()
    return str(raw).strip() if raw else ""


def record_to_pending_item(rec: dict[str, Any]) -> PendingItem:
    """标准化待办 records[] → PendingItem。"""
    request_id = str(pick(rec, "request_id", "requestId", "business_key", "businessKey", "id") or "")
    workflow_name = str(pick(rec, "workflow_name", "workflowName") or "")
    sys_code = str(pick(rec, "sys_code", "sysCode") or "pulsar")
    submitted = parse_dt(pick(rec, "receive_time", "receiveTime", "create_time", "createTime"))
    created_display = format_portal_datetime(submitted)
    system_display = _pick_system_display_name(rec)
    process_no = _pick_process_number(rec, request_id)
    pending_operators = _pick_pending_operators(rec)
    flow_id = pick(rec, "flowId", "flow_id", "flowid")
    workflow_id = pick(rec, "workflowid", "workflowId", "workflow_id")
    current_node_id = pick(rec, "currentNodeId", "current_node_id", "nodeId", "node_id")
    show_ai_explicit = coerce_bool(pick(rec, "show_ai_btn", "showAiBtn"))
    if show_ai_explicit is not None:
        show_ai_btn = show_ai_explicit
    else:
        show_ai_btn = bool(request_id and current_node_id)
    show_submit_btn = coerce_bool(pick(rec, "show_submit_btn", "showSubmitBtn"))
    show_reject_btn = coerce_bool(pick(rec, "show_reject_btn", "showRejectBtn"))
    reject_nodeid = pick(rec, "reject_nodeid", "rejectNodeid", "rejectNodeId")
    current_node_name = pick(rec, "current_node_name", "currentNodeName", "nodeName")
    current_node_type = pick(rec, "currentnodetype", "current_node_type", "currentNodeType", "nodeType")
    creator_email = pick(rec, "creator_email", "creatorEmail", "email")
    creator_id = pick(rec, "creator_id", "creatorId")
    creator_name = pick(rec, "creator_name", "creatorName")
    creator_avatar = pick(rec, "creator_avatar", "creatorAvatar")
    request_level = pick(rec, "request_level", "requestLevel")
    view_type = pick(rec, "viewtype", "viewType", "view_type")
    node_status = pick(rec, "status", "node_status", "nodeStatus")
    receive_time = pick(rec, "receive_time", "receiveTime")
    create_time = pick(rec, "create_time", "createTime")
    pc_wflow_url = pick(rec, "pcWflowUrl", "pc_url", "pcUrl", "link_pc_url", "linkPcUrl")
    mobile_wflow_url = pick(rec, "mobileWflowUrl", "mobile_wflow_url", "mobile_url", "linkMobileUrl")
    external_url = pc_wflow_url or mobile_wflow_url
    inline_ai_summary = normalize_portal_ai_summary_text(pick(rec, "aiSummary", "ai_summary"))

    if not request_id:
        global _PORTAL_FIELD_KEYS_LOGGED
        if not _PORTAL_FIELD_KEYS_LOGGED:
            logger.warning(
                "portal_pending_record_missing_id sample_keys=%s",
                sorted(rec.keys())[:40],
            )
            _PORTAL_FIELD_KEYS_LOGGED = True

    summary_fields: dict[str, Any] = {
        "pcWflowUrl": pc_wflow_url,
        "mobileWflowUrl": mobile_wflow_url,
        "request_level": request_level,
        "requestLevel": request_level,
        "workflowid": workflow_id,
        "workflowId": workflow_id,
        "flow_id": flow_id,
        "flowId": flow_id,
        "workflow_name": workflow_name,
        "workflowName": workflow_name,
        "system_name": system_display,
        "process_no": process_no,
        "pending_operators": pending_operators,
        "created_at_display": created_display,
        "current_node_id": current_node_id,
        "currentNodeId": current_node_id,
        "current_node_name": current_node_name,
        "currentNodeName": current_node_name,
        "current_node_type": current_node_type,
        "currentnodetype": current_node_type,
        "sys_code": sys_code,
        "sysCode": sys_code,
        "creator_email": creator_email,
        "creatorEmail": creator_email,
        "creator_id": creator_id,
        "creatorId": creator_id,
        "creator_name": creator_name,
        "creatorName": creator_name,
        "creator_avatar": creator_avatar,
        "creatorAvatar": creator_avatar,
        "viewtype": view_type,
        "view_type": view_type,
        "status": node_status,
        "node_status": node_status,
        "show_ai_btn": show_ai_btn,
        "show_submit_btn": show_submit_btn,
        "show_reject_btn": show_reject_btn,
        "reject_nodeid": reject_nodeid,
        "node_id": current_node_id,
        "receive_time": receive_time,
        "receiveTime": receive_time,
        "create_time": create_time,
        "createTime": create_time,
    }
    if inline_ai_summary:
        summary_fields["ai_summary"] = inline_ai_summary
        summary_fields["ai_summary_source"] = "portal_todo_list_showAiSummary"

    return PendingItem(
        request_id=request_id,
        title=str(pick(rec, "request_name", "requestName") or request_id),
        category=sys_code,
        category_label=workflow_name or sys_code,
        applicant_name=str(creator_name or ""),
        applicant_id=str(creator_id or creator_email or ""),
        submitted_at=submitted,
        summary=summary_fields,
        urgency=urgency_from_record(rec, submitted),
        external_url=external_url,
    )


def approval_node_id(row: dict[str, Any]) -> str:
    raw = row.get("节点ID")
    if raw is None or str(raw).strip() == "":
        raw = row.get("node_id")
    text = str(raw or "").strip()
    if not text.isdigit() or int(text) <= 0:
        return ""
    return text


def resolve_start_reject_node(
    rows: list[Any],
    *,
    current_node_id: str = "",
) -> tuple[str, str]:
    """退回开始节点要用的节点 ID。返回 (node_id, error_message)。"""
    current = str(current_node_id or "").strip()
    parsed: list[tuple[str, str, str]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        node_id = approval_node_id(row)
        if not node_id:
            continue
        acted_at = str(row.get("操作时间") or row.get("acted_at") or "")
        name = str(row.get("节点名称") or row.get("node_name") or "").strip()
        parsed.append((acted_at, node_id, name))
    if not parsed:
        return "", "审批意见里没有开始节点的节点ID，不能退回开始节点"
    parsed.sort(key=lambda item: item[0])
    node_id = parsed[0][1]
    if current and node_id == current:
        return "", "当前已在开始节点，不能退回开始节点"
    return node_id, ""


def portal_detail_to_record_detail(data: dict[str, Any], request_id: str, category: str) -> RecordDetail:
    """Portal 详情 data → RecordDetail。"""
    flow_name = str(data.get("flow_name") or "")
    field_values = data.get("field_values") if isinstance(data.get("field_values"), dict) else {}
    approval_values = data.get("approval_values") if isinstance(data.get("approval_values"), list) else []

    trail: list[dict[str, Any]] = []
    applicant_name = ""
    for row in approval_values:
        if not isinstance(row, dict):
            continue
        if not applicant_name and row.get("操作类型") == "提交":
            applicant_name = str(row.get("操作人员") or "")
        trail.append(
            {
                "node_id": approval_node_id(row),
                "node_name": row.get("节点名称"),
                "approver_name": row.get("操作人员"),
                "status": row.get("操作类型"),
                "acted_at": row.get("操作时间"),
                "comment": row.get("签字意见"),
                "email": row.get("email"),
            }
        )

    return RecordDetail(
        request_id=str(data.get("requestid") or request_id),
        title=flow_name or request_id,
        category=category or "workflow",
        category_label=flow_name or "流程",
        status="pending",
        status_label=str(data.get("flow_node_name") or "审批中"),
        applicant_name=applicant_name,
        applicant_id="",
        submitted_at=datetime.now(tz=UTC),
        fields=dict(field_values),
        approval_trail=trail,
        attachments=[],
        external_url=None,
    )


def detail_payload_is_empty(data: dict[str, Any]) -> bool:
    if not data:
        return True
    field_values = data.get("field_values") if isinstance(data.get("field_values"), dict) else {}
    flow_name = str(data.get("flow_name") or "").strip()
    requestid = str(data.get("requestid") or "").strip()
    return not field_values and not flow_name and not requestid
