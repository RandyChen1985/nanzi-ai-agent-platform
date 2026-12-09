"""差旅审核结论卡：Agent 中文卡解析 + Rule fallback 助手（中文契约）。

结论卡顶层四键 ``决策``/``风险``/``AI总结``/``溯源``；**全部展示内容都在 ``AI总结``**
（五段 Markdown：【报销摘要】/【费用明细】/【结论】/【风险点】/【建议】，无内容段省略）。
契约唯一本体：技能 ``references/output-contract.md``；禁止顶层出现旧 8 键/英文键。
"""

from __future__ import annotations

import json

import pytest

from app.services.approval.travel_review import (
    TravelReviewParseError,
    agent_travel_review_card_is_complete,
    build_travel_review_card,
    parse_agent_review_json,
    validate_travel_review_card,
)

pytestmark = pytest.mark.no_infrastructure

# 旧 8 键/英文键：结论卡顶层禁止出现
_LEGACY_TOP_KEYS = (
    "建议动作",
    "一句话结论",
    "建议批注",
    "风险点",
    "checks",
    "confidence",
)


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


def _ai_summary_md(*, risks: tuple[str, ...] = (), conclusion: str = "行程完整，未见阻断性问题。") -> str:
    """五段 AI总结 样例（无内容段省略）；风险点行形如 `- 问题（不通过）`。"""
    md = (
        "**【报销摘要】**\n"
        "报销人：谢阅\n"
        "报销公司：北京金山云网络技术有限公司\n"
        "报销部门：参谋部/信息技术部\n"
        "报销事由：合作伙伴大会\n"
        '实际支付金额：<span style="color:red">**1,864.19**</span>\n'
        '申请报销金额：<span style="color:red">**1,864.19**</span>\n'
        "币种：CNY\n"
        "结算方式：银行代发\n"
        "\n"
        "**【费用明细】**\n"
        "| 费用类型 | 申请报销金额 | 实际报销金额 | 预算占用月份 |\n"
        "| --- | ---: | ---: | --- |\n"
        '| 住宿费 | **440.00** | <span style="color:red">**440.00**</span> | 2026-11 |\n'
        "\n"
        "**【结论】**\n"
        f"{conclusion}"
    )
    if risks:
        md += "\n\n**【风险点】**\n" + "".join(f"- {item}\n" for item in risks).rstrip("\n")
    md += "\n\n**【建议】**\n建议批准。"
    return md


def _cn_card_json() -> str:
    """中文契约四键完整卡（技能 references/output-contract.md 形状）。"""
    return json.dumps(
        {
            "AI总结": _ai_summary_md(),
            "溯源": {"流程数字ID": "1", "单据编号": "KSCCL20260001", "工作流ID": "63"},
        },
        ensure_ascii=False,
    )


def test_build_card_fallback_helper_flags_prior_reject_and_empty_attachment():
    """规则卡构建：仅联调兜底，非主路径；出参为两键中文结论卡。"""
    card = build_travel_review_card(_detail_2107180())
    validate_travel_review_card(card)

    assert set(card) == {"AI总结", "溯源"}  # 顶层两键，无旧 8 键/分流锚点
    for banned in _LEGACY_TOP_KEYS:
        assert banned not in card
    assert card["溯源"]["流程数字ID"] == "2107180"
    assert card["溯源"]["工作流ID"] == "63"
    assert "存在退回记录" in card["AI总结"]  # 结论段体现退回 → 消费方推断需核对
    # 展示内容全在 AI总结（Rule 卡无摘要/明细段则省略）：
    assert "【结论】" in card["AI总结"]
    assert "【风险点】" in card["AI总结"]
    assert "【建议】" in card["AI总结"]
    assert "（不通过）" in card["AI总结"]  # 原 风险点[].结论=不通过
    assert "（存疑）" in card["AI总结"]  # 原 风险点[].结论=存疑（空附件提示）
    assert "不允许去" in card["AI总结"]  # 原 风险点[].问题 / 建议批注
    assert "无附件" in card["AI总结"]  # 原 空附件风险点


def test_build_card_fallback_helper_pass_when_clean_trail():
    """规则 fallback 助手：干净轨迹时结论放行，且无【风险点】段（无内容段省略）。"""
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
    assert set(card) == {"AI总结", "溯源"}
    assert "未见阻断性问题" in card["AI总结"]  # 干净轨迹 → 结论放行
    assert "【结论】" in card["AI总结"] and "【建议】" in card["AI总结"]
    assert "【风险点】" not in card["AI总结"]  # 无风险 → 省该段，不再有 风险点=[]


def test_parse_agent_json_accepts_fenced_block():
    raw = "```json\n" + _cn_card_json() + "\n```"
    card = parse_agent_review_json(raw)
    assert card == json.loads(_cn_card_json())  # 围栏内 JSON 原样采信
    assert card["溯源"]["流程数字ID"] == "1"


def test_parse_agent_json_accepts_prose_wrapped_object():
    raw = (
        "以下是结论卡：\n"
        + _cn_card_json()
        + "\n请门户采用。"
    )
    card = parse_agent_review_json(raw)
    assert card == json.loads(_cn_card_json())  # 前后叙述剥离后原样采信


def test_parse_agent_json_rejects_garbage():
    with pytest.raises(TravelReviewParseError):
        parse_agent_review_json("我觉得可以批")


def test_validate_ai_summary_required_and_whitelist_pass_through():
    """新语义：AI总结 非空必填；顶层白名单外键放行仅日志；无 风险点[] 结构校验。"""
    base = {
        "AI总结": _ai_summary_md(
            risks=("金额超标准（存疑）",),
            conclusion="有疑点。",
        ),
        "溯源": {"流程数字ID": "1", "工作流ID": "63"},
    }
    assert validate_travel_review_card(dict(base))

    empty = dict(base)
    empty["AI总结"] = "  "
    with pytest.raises(TravelReviewParseError):
        validate_travel_review_card(empty)

    missing = dict(base)
    del missing["AI总结"]
    with pytest.raises(TravelReviewParseError):
        validate_travel_review_card(missing)

    # 旧 8 键/英文键混入 → 白名单放行仅日志（不误杀）；风险点[] 不再做结构校验
    legacy = dict(base)
    legacy.update(
        {
            "建议动作": "退回",
            "一句话结论": "有疑点",
            "建议批注": "请核对",
            "风险点": [{"问题": "金额超标准", "结论": "已通过"}],  # 旧结构也不校验
            "checks": [],
            "confidence": "high",
        }
    )
    assert validate_travel_review_card(legacy) is legacy


def test_validate_requires_process_number_and_bans_nothing_extra():
    """溯源.流程数字ID 必填；白名单外顶层字段放行仅日志（不误杀）。"""
    base = {
        "AI总结": _ai_summary_md(),
        "溯源": {"流程数字ID": "", "工作流ID": "63"},
    }
    with pytest.raises(TravelReviewParseError):
        validate_travel_review_card(dict(base))

    ok = dict(base)
    ok["溯源"] = {"流程数字ID": "2107180", "工作流ID": "63"}
    ok["extra_field"] = "放行"
    assert validate_travel_review_card(ok) is ok


def test_agent_card_complete_requires_summary_and_source():
    """完整卡两要素：AI总结（非空）+ 溯源（对象）。

    ``溯源.流程数字ID`` 必填面由 validate_travel_review_card 把关。
    """
    base = {
        "AI总结": _ai_summary_md(),
        "溯源": {"流程数字ID": "1", "工作流ID": "-801", "单据编号": "1333"},
    }
    assert agent_travel_review_card_is_complete(base) is True

    # 两要素齐即可判定完整
    two = {"AI总结": _ai_summary_md(), "溯源": {"流程数字ID": "1"}}
    assert agent_travel_review_card_is_complete(two) is True

    no_source = {"AI总结": _ai_summary_md()}
    assert agent_travel_review_card_is_complete(no_source) is False

    no_summary = {"溯源": {"流程数字ID": "1"}}
    assert agent_travel_review_card_is_complete(no_summary) is False

    empty_summary = {
        "AI总结": "",
        "溯源": {"流程数字ID": "1"},
    }
    assert agent_travel_review_card_is_complete(empty_summary) is False

    assert agent_travel_review_card_is_complete(None) is False


def test_build_travel_review_card_degraded_marker():
    """显式降级标记：溯源.degraded/engine 必有；顶层 degraded 为历史标记（白名单放行）。"""
    card = build_travel_review_card(
        {"requestid": "1", "field_values": {"出差说明": "x", "出差明细": []}, "approval_values": []},
        degraded=True,
    )
    assert card.get("degraded") is True
    assert card["溯源"].get("degraded") is True
    assert card["溯源"].get("engine") == "rule"
    assert card["AI总结"]  # 降级卡展示内容仍全在 AI总结
