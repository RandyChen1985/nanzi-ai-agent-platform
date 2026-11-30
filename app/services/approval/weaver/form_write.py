"""流程中心提交写表单、指定退回的请求体整理（自 Mozi portal_form_write 精简移植）。"""

from __future__ import annotations

import re
from typing import Any

from app.services.approval.weaver.errors import PortalFormWriteError

DEFAULT_IS_SUBMIT_DIRECT = "0"
_IS_SUBMIT_DIRECT_VALUES = frozenset({"0", "1"})
_IS_SUBMIT_DIRECT_ERROR = "isSubmitDirect只能为0-逐级审批,1-退回后提交直达本节点"
_DETAIL_DELETE_ERROR = "明细 deleteAll / deleteKeys 暂不支持：流程中心该能力未确认可用"
_FORM_REQUIRED_FIELD = re.compile(r"([^:：,，;；\n]+?)\s*必填不能为空")


def parse_form_required_fields(errmsg: str) -> tuple[str, ...]:
    """从 errno=66668 文案里取出 OA 点名的字段。"""
    names: list[str] = []
    for match in _FORM_REQUIRED_FIELD.finditer(errmsg or ""):
        name = match.group(1).strip()
        if "失败" in name:
            name = name.split("失败")[-1].strip()
        name = name.lstrip(":：").strip()
        if name and name not in names:
            names.append(name)
    return tuple(names)


def normalize_main_data(value: Any) -> list[dict[str, str]] | None:
    if value is None or value == [] or value == "":
        return None
    if not isinstance(value, list):
        raise PortalFormWriteError("mainData格式错误，应为JSON数组")
    rows: list[dict[str, str]] = []
    for item in value:
        if not isinstance(item, dict):
            raise PortalFormWriteError("mainData格式错误，应为JSON数组")
        name = str(item.get("fieldName") or item.get("field_name") or "").strip()
        if not name:
            raise PortalFormWriteError("mainData 缺少 fieldName")
        raw_value = item.get("fieldValue", item.get("field_value", ""))
        rows.append({"fieldName": name, "fieldValue": _field_value_text(raw_value, "mainData")})
    return rows or None


def normalize_detail_data(value: Any) -> list[dict[str, Any]] | None:
    if value is None or value == [] or value == "":
        return None
    if not isinstance(value, list):
        raise PortalFormWriteError("detailData格式错误，应为JSON数组")
    tables: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            raise PortalFormWriteError("detailData格式错误，应为JSON数组")
        if _present(item, "deleteAll", "delete_all") or _present(item, "deleteKeys", "delete_keys"):
            raise PortalFormWriteError(_DETAIL_DELETE_ERROR)
        table_name = str(item.get("tableDBName") or item.get("table_db_name") or "").strip()
        if not table_name:
            raise PortalFormWriteError("detailData 缺少 tableDBName")
        records_raw = item.get("workflowRequestTableRecords", item.get("workflow_request_table_records"))
        if not isinstance(records_raw, list) or not records_raw:
            raise PortalFormWriteError("detailData 的 workflowRequestTableRecords 必须为非空数组")
        records: list[dict[str, Any]] = []
        for record in records_raw:
            if not isinstance(record, dict):
                raise PortalFormWriteError("detailData格式错误，应为JSON数组")
            fields_raw = record.get(
                "workflowRequestTableFields",
                record.get("workflow_request_table_fields"),
            )
            if not isinstance(fields_raw, list) or not fields_raw:
                raise PortalFormWriteError("明细行 workflowRequestTableFields 必须为非空数组")
            fields: list[dict[str, str]] = []
            for field_item in fields_raw:
                if not isinstance(field_item, dict):
                    raise PortalFormWriteError("detailData格式错误，应为JSON数组")
                field_name = str(field_item.get("fieldName") or field_item.get("field_name") or "").strip()
                if not field_name:
                    raise PortalFormWriteError("明细行缺少 fieldName")
                raw_value = field_item.get("fieldValue", field_item.get("field_value", ""))
                fields.append({
                    "fieldName": field_name,
                    "fieldValue": _field_value_text(raw_value, "detailData"),
                })
            records.append({
                "recordOrder": _record_order(record.get("recordOrder", record.get("record_order", 0))),
                "workflowRequestTableFields": fields,
            })
        tables.append({
            "tableDBName": table_name,
            "workflowRequestTableRecords": records,
        })
    return tables or None


def normalize_reject_node_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if not text.isdigit() or int(text) <= 0:
        raise PortalFormWriteError(f"驳回节点ID必须大于0:{text}")
    return text


def normalize_is_submit_direct(value: Any) -> str:
    if value is None:
        return DEFAULT_IS_SUBMIT_DIRECT
    text = str(value).strip()
    if not text:
        return DEFAULT_IS_SUBMIT_DIRECT
    if text not in _IS_SUBMIT_DIRECT_VALUES:
        raise PortalFormWriteError(_IS_SUBMIT_DIRECT_ERROR)
    return text


def _present(item: dict[str, Any], *keys: str) -> bool:
    return any(key in item and item.get(key) not in (None, "") for key in keys)


def _field_value_text(value: Any, label: str) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    raise PortalFormWriteError(f"{label} 的 fieldValue 必须是字符串或数字")


def _record_order(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        raise PortalFormWriteError("明细行 recordOrder 必须为整数")
    if isinstance(value, int):
        order = value
    elif isinstance(value, str) and value.strip().isdigit():
        order = int(value.strip())
    else:
        raise PortalFormWriteError("明细行 recordOrder 必须为整数")
    if order < 0:
        raise PortalFormWriteError("明细行 recordOrder 不能小于 0")
    return order
