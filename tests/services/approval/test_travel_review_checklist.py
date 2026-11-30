"""差旅预审检查清单：归一化 / rule / merge（no_infrastructure）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.services.approval.travel_review import (
    build_travel_review_card,
    merge_travel_review_card,
    normalize_travel_detail,
    run_travel_rule_checks,
)

pytestmark = pytest.mark.no_infrastructure

_ANALYSIS = Path("/tmp/travel-analysis")


def _legacy_2107180() -> dict:
    return {
        "requestid": "2107180",
        "flow_name": "金山云出差申请",
        "flow_node_name": "加签审批",
        "field_values": {
            "标题": "金山云出差申请-谢阅-2026-04-08",
            "申请人": "谢阅",
            "是否项目出差": "否",
            "出差说明": "合作伙伴大会",
            "出发日期": "2026-04-20",
            "最终返回日期": "2026-04-22",
            "出差天数(天)": 3.0,
            "附件": "",
            "出差明细": [
                {
                    "交通方式": "火车",
                    "出发地点": "南京市",
                    "到达地点": "上海市",
                    "开始日期": "2026-04-20",
                    "结束日期": "2026-04-22",
                }
            ],
        },
        "approval_values": [
            {
                "节点名称": "直属上级",
                "操作人员": "李春",
                "操作类型": "退回",
                "签字意见": "不允许去",
            }
        ],
        "workflow_id": "63",
        "node_id": "1535",
    }


def test_normalize_accepts_live_fields_and_strips_nbsp():
    detail = {
        "request_id": "2126163",
        "title": "金山云出差申请",
        "status_label": "直属上级",
        "fields": {
            "出差说明": "商务出差",
            "商机编号": "O20200714003&nbsp;",
            "出差明细": [{"交通方式": "飞机", "出发地点": "北京市\xa0", "到达地点": "上海市"}],
        },
        "approval_trail": [],
        "attachments": [],
    }
    view = normalize_travel_detail(detail)
    assert view["is_travel_form"] is True
    assert view["fields"]["商机编号"] == "O20200714003"
    assert view["fields"]["出差明细"][0]["出发地点"] == "北京市"


def test_normalize_gate_form_is_not_travel():
    detail = {
        "request_id": "1",
        "fields": {
            "申请原因": "开会",
            "是否来自金山云出差申请": "是",
            "员工姓名": "张三",
        },
        "approval_trail": [],
    }
    view = normalize_travel_detail(detail)
    assert view["is_travel_form"] is False
    checks = run_travel_rule_checks(view)
    by_id = {c["id"]: c for c in checks}
    assert by_id["form_is_travel"]["result"] == "fail"
    assert by_id["purpose_present"]["result"] == "skip"


def test_rule_checks_flag_prior_reject_on_legacy_detail():
    view = normalize_travel_detail(_legacy_2107180())
    checks = run_travel_rule_checks(view)
    by_id = {c["id"]: c for c in checks}
    assert by_id["prior_reject"]["result"] == "fail"
    assert "不允许去" in by_id["prior_reject"]["note"]
    assert by_id["purpose_present"]["result"] == "pass"
    assert by_id["attachment_hint"]["result"] == "warn"


def test_merge_rule_hard_not_overwritten_by_agent():
    detail = _legacy_2107180()
    rules = run_travel_rule_checks(normalize_travel_detail(detail))
    card = merge_travel_review_card(
        detail,
        rule_checks=rules,
        agent_partial={
            "checks": [
                {"id": "prior_reject", "result": "pass", "note": "模型试图洗白"},
                {"id": "purpose_quality", "result": "warn", "note": "偏简"},
                {"id": "reject_addressed", "result": "fail", "note": "未回应不允许去"},
            ],
            "headline": "需处理退回",
            "suggested_comment": "建议驳回",
        },
    )
    by_id = {c["id"]: c for c in card["checks"]}
    assert by_id["prior_reject"]["result"] == "fail"
    assert by_id["prior_reject"]["engine"] == "rule"
    assert by_id["purpose_quality"]["engine"] == "llm"
    assert card["decision"] == "challenge"
    assert card["suggested_action"] == "reject"


def test_build_card_rule_only_still_succeeds_without_llm():
    card = build_travel_review_card(_legacy_2107180())
    assert card["decision"] == "challenge"
    assert any(c["id"] == "prior_reject" for c in card["checks"])
    assert "不允许去" in card["suggested_comment"]


@pytest.mark.skipif(not (_ANALYSIS / "detail_2126163.json").exists(), reason="no live sample")
def test_live_sample_2126163_project_pass_attachment_warn():
    detail = json.loads((_ANALYSIS / "detail_2126163.json").read_text(encoding="utf-8"))
    card = build_travel_review_card(detail)
    by_id = {c["id"]: c for c in card["checks"]}
    assert by_id["form_is_travel"]["result"] == "pass"
    assert by_id["project_meta"]["result"] == "pass"
    assert by_id["attachment_hint"]["result"] == "warn"
    assert by_id["prior_reject"]["result"] == "pass"
    assert card["decision"] == "pass"
    assert card["risk"] == "yellow"
