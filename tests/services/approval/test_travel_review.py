"""差旅审核结论卡 v0.1：Agent JSON 解析 + 规则 fallback 助手。"""

from __future__ import annotations

import pytest

from app.services.approval.travel_review import (
    TravelReviewParseError,
    agent_travel_review_card_is_complete,
    build_travel_review_card,
    parse_agent_review_json,
    validate_travel_review_card,
)

pytestmark = pytest.mark.no_infrastructure


def _detail_2107180() -> dict:
    return {
        "requestid": "2107180",
        "flow_name": "金山云出差申请",
        "flow_node_name": "加签审批",
        "field_values": {
            "标题": "金山云出差申请-谢阅-2026-04-08",
            "申请人": "谢阅",
            "流水号": "20260408630606",
            "申请人部门": "参谋部/信息技术部",
            "申请日期": "2026-04-08",
            "是否项目出差": "否",
            "出差人": "谢阅",
            "出差说明": "合作伙伴大会",
            "出发日期": "2026-04-20",
            "最终返回日期": "2026-04-22",
            "出差起、止城市（含经停）": "中国上海 中国江苏南京",
            "出差天数(天)": 3.0,
            "附件": "",
            "出差人部门": "参谋部/信息技术部",
            "出差明细": [
                {
                    "交通方式": "火车",
                    "出发地点": "南京市",
                    "到达地点": "上海市",
                    "开始日期": "2026-04-20",
                    "结束日期": "2026-04-22",
                    "出差城市范围": "国内",
                },
                {
                    "交通方式": "火车",
                    "出发地点": "上海市",
                    "到达地点": "南京市",
                    "开始日期": "2026-04-22",
                    "结束日期": "2026-04-22",
                    "出差城市范围": "国内",
                },
            ],
        },
        "approval_values": [
            {
                "节点ID": "496",
                "节点名称": "开始",
                "操作人员": "谢阅",
                "操作类型": "提交",
                "操作时间": "2026-04-08 17:17:26",
                "签字意见": "",
                "email": "xieyue1",
            },
            {
                "节点ID": "1535",
                "节点名称": "加签审批",
                "操作人员": "谢阅",
                "操作类型": "批准",
                "操作时间": "2026-04-08 17:17:29",
                "签字意见": "",
                "email": "xieyue1",
            },
            {
                "节点ID": "497",
                "节点名称": "直属上级",
                "操作人员": "李春",
                "操作类型": "退回",
                "操作时间": "2026-06-08 20:48:13",
                "签字意见": "不允许去",
                "email": "lichun3",
            },
        ],
        "workflow_id": "63",
        "node_id": "1535",
    }


def test_build_card_fallback_helper_flags_prior_reject_and_empty_attachment():
    """规则卡构建：仅 TRAVEL_REVIEW_RULES_FALLBACK 联调兜底，非主路径。"""
    card = build_travel_review_card(_detail_2107180())
    validate_travel_review_card(card)

    assert card["source"]["request_id"] == "2107180"
    assert card["source"]["workflow_id"] == "63"
    assert card["source"]["flow_name"] == "金山云出差申请"
    assert card["decision"] == "challenge"
    assert card["suggested_action"] == "reject"
    assert card["risk"] in {"yellow", "red"}
    assert any(r["code"] == "prior_reject" for r in card["reasons"])
    assert "不允许去" in card["suggested_comment"]

    fields = {c["field"]: c for c in card["field_checks"]}
    assert fields["出差说明"]["result"] == "ok"
    assert fields["附件"]["result"] == "warn"
    assert fields["出差天数(天)"]["result"] == "ok"


def test_build_card_fallback_helper_pass_when_clean_trail():
    """规则 fallback 助手：干净轨迹时应 pass。"""
    detail = _detail_2107180()
    detail["approval_values"] = [
        {
            "节点ID": "496",
            "节点名称": "开始",
            "操作人员": "谢阅",
            "操作类型": "提交",
            "操作时间": "2026-04-08 17:17:26",
            "签字意见": "",
        }
    ]
    detail["field_values"]["附件"] = "会议邀请.pdf"
    card = build_travel_review_card(detail)
    assert card["decision"] == "pass"
    assert card["suggested_action"] == "approve"
    assert card["risk"] == "green"


def test_parse_agent_json_accepts_fenced_block():
    raw = """```json
{"decision":"pass","suggested_action":"approve","risk":"green","confidence":"high",
 "headline":"行程完整","reasons":[],"field_checks":[],
 "suggested_comment":"建议批准","source":{"request_id":"1","workflow_id":"63","node_id":"","flow_name":"x"}}
```"""
    card = parse_agent_review_json(raw)
    assert card["decision"] == "pass"


def test_parse_agent_json_accepts_prose_wrapped_object():
    raw = (
        "以下是结论卡：\n"
        '{"decision":"pass","suggested_action":"approve","risk":"green","confidence":"high",'
        '"headline":"行程完整","reasons":[],"field_checks":[],'
        '"suggested_comment":"建议批准",'
        '"source":{"request_id":"1","workflow_id":"63","node_id":"","flow_name":"x"}}\n'
        "请门户采用。"
    )
    card = parse_agent_review_json(raw)
    assert card["decision"] == "pass"


def test_parse_agent_json_rejects_garbage():
    with pytest.raises(TravelReviewParseError):
        parse_agent_review_json("我觉得可以批")


def test_agent_card_complete_requires_usable_checks():
    base = {
        "decision": "pass",
        "source": {"request_id": "1", "workflow_id": "63", "node_id": "", "flow_name": "x"},
        "checks": [],
    }
    assert agent_travel_review_card_is_complete(base) is False
    base["checks"] = [{"id": "purpose_present", "result": "pass", "note": ""}]
    assert agent_travel_review_card_is_complete(base) is True


def test_agent_card_complete_accepts_markdown_ai_summary():
    base = {
        "decision": "pass",
        "source": {"request_id": "1", "workflow_id": "-801", "flow_id": "1333"},
        "checks": [],
        "ai_summary": "- **单据**：`1333`｜差旅报销\n- **费用**：住宿 900",
    }
    assert agent_travel_review_card_is_complete(base) is True


def test_build_travel_review_card_degraded_marker():
    card = build_travel_review_card(
        {"requestid": "1", "field_values": {"出差说明": "x", "出差明细": []}, "approval_values": []},
        degraded=True,
    )
    assert card.get("degraded") is True
    assert card["source"].get("degraded") is True
    assert card["source"].get("engine") == "rule"
