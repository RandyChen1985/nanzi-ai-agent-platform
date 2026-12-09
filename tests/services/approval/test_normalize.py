"""Weaver record_to_pending_item / detail 标准化单测（无网络）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.services.approval.weaver.normalize import (
    portal_detail_to_record_detail,
    record_to_pending_item,
)

pytestmark = pytest.mark.no_infrastructure


def _sample_record() -> dict:
    # 近时 receiveTime（随跑测时间取值）：urgency 因「>3 天」会被标成 overdue，
    # 写死历史日期会随时间漂移变红
    recent = datetime.now(tz=UTC) - timedelta(hours=1)
    stamp = recent.strftime("%Y-%m-%d %H:%M:%S")
    return {
        "requestId": "1911962",
        "requestName": "行业云账单-测试",
        "requestLevel": "正常",
        "workflowName": "行业云账单审批",
        "creatorId": "5901",
        "creatorName": "田金秀",
        "creatorEmail": "tianjinxiu",
        "createTime": stamp,
        "receiveTime": stamp,
        "sysCode": "pulsar",
        "mobileWflowUrl": "https://oa-test.example/spa/workflow/#/req?requestid=1911962",
        "currentNodeId": "100",
        "showSubmitBtn": "true",
        "showRejectBtn": "1",
    }


def test_record_to_pending_item_camel_case():
    record = _sample_record()
    item = record_to_pending_item(record)
    assert item.request_id == "1911962"
    assert item.title == "行业云账单-测试"
    assert item.category == "pulsar"
    assert item.category_label == "行业云账单审批"
    assert item.applicant_name == "田金秀"
    assert item.applicant_id == "5901"
    assert item.submitted_at == datetime.strptime(
        record["receiveTime"], "%Y-%m-%d %H:%M:%S"
    ).replace(tzinfo=UTC)
    assert item.external_url and "1911962" in item.external_url
    assert item.summary["currentNodeId"] == "100"
    assert item.summary["show_submit_btn"] is True
    assert item.summary["show_reject_btn"] is True
    assert item.urgency == "normal"


def test_record_to_pending_item_snake_case_and_urgent():
    item = record_to_pending_item(
        {
            "request_id": "99",
            "request_name": "紧急单",
            "request_level": "紧急",
            "workflow_name": "付款",
            "creator_name": "张三",
            "receive_time": "2025-01-01 00:00:00",
            "sys_code": "koa",
        }
    )
    assert item.request_id == "99"
    assert item.urgency == "urgent"
    assert item.category == "koa"


def test_portal_detail_to_record_detail():
    detail = portal_detail_to_record_detail(
        {
            "requestid": "1911962",
            "flow_name": "行业云合同申请",
            "flow_node_name": "事业部VP",
            "field_values": {"合同名称": "智能云项目"},
            "approval_values": [
                {
                    "节点ID": "1",
                    "节点名称": "提出申请",
                    "操作人员": "辛盼盼",
                    "操作类型": "提交",
                    "操作时间": "2025-11-20 10:47:49",
                    "签字意见": "请审批",
                }
            ],
        },
        "1911962",
        "pulsar",
    )
    assert detail.request_id == "1911962"
    assert detail.title == "行业云合同申请"
    assert detail.status_label == "事业部VP"
    assert detail.applicant_name == "辛盼盼"
    assert detail.fields["合同名称"] == "智能云项目"
    assert detail.approval_trail[0]["node_id"] == "1"
