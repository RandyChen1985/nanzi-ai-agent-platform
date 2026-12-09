"""四队列分流：Agent 先接手；无 AI 态不进需你决策；出差结论卡映射。

结论卡顶层两键 ``AI总结``/``溯源``；展示内容全在 ``AI总结``（五段 Markdown，
无内容段省略）。分流与风险等级都从 ``AI总结`` 推断（【结论】段定档、【风险点】
段定风险）；对外出参的 summary/pref/boundary 一律从 ``AI总结`` 段落派生。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.approval.domain.queueing import (
    BADGE_BY_QUEUE,
    is_travel_pending,
    map_pending_to_queue,
    map_travel_card_to_queue,
    risk_sort_key,
    travel_card_list_fields,
)

pytestmark = pytest.mark.no_infrastructure


def _card(
    conclusion: str = "行程与事由核对完成，可批。",
    *,
    risks: tuple[str, ...] = (),
    comment: str = "建议批准。",
) -> dict:
    """两键结论卡 fixture；AI总结 为五段 Markdown 样例（无内容段省略）。"""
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
    md += f"\n\n**【建议】**\n{comment}"
    return {
        "AI总结": md,
        "溯源": {"流程数字ID": "2107180", "单据编号": "KSCCL20260001", "工作流ID": "63"},
    }


def test_no_ai_state_does_not_enter_decide():
    item = SimpleNamespace(summary={})
    assert map_pending_to_queue(item) is None


def test_explicit_queue_still_honored():
    item = SimpleNamespace(summary={"queue": "confirm"})
    assert map_pending_to_queue(item) == "confirm"


def test_done_portal_module():
    item = SimpleNamespace(summary={})
    assert map_pending_to_queue(item, portal_module=8) == "done"


def test_travel_card_reject_or_verify_goes_decide():
    assert map_travel_card_to_queue(_card("金额异常，违规拦截。")) == "decide"
    assert map_travel_card_to_queue(_card("存在退回记录，需核对后提交。")) == "decide"
    # 结论段给不出定性词也进需你决策（保守）
    assert map_travel_card_to_queue(_card("行程与事由核对完成。")) == "decide"


def test_travel_card_pass_green_goes_auto_l2():
    assert map_travel_card_to_queue(_card("检查项均通过，可批。")) == "auto"


def test_travel_card_soft_warn_goes_confirm():
    card = _card("主项通过，可批。", risks=("无附件（存疑）",))
    assert map_travel_card_to_queue(card) == "confirm"


def test_travel_card_queue_derives_from_ai_summary():
    """分流全部从 AI总结 推断：【结论】段定档、【风险点】段决定 auto/confirm。"""
    # 可批 + 有风险点 → confirm（展示内容参与分流推断）
    card = _card("主项通过，可批。", risks=("上级已退回：不允许去（不通过）",))
    assert map_travel_card_to_queue(card) == "confirm"
    # 结论段含需核对 → 仍进需你决策
    card = _card("历史退回未回应，需核对。")
    assert map_travel_card_to_queue(card) == "decide"


def test_is_travel_pending_by_workflow_id_or_name():
    assert is_travel_pending(
        SimpleNamespace(summary={"workflowId": "63"}, title="x", category_label="")
    )
    assert is_travel_pending(
        SimpleNamespace(
            summary={"workflow_name": "金山云出差申请"},
            title="",
            category_label="",
        )
    )
    assert not is_travel_pending(
        SimpleNamespace(summary={"workflowId": "1"}, title="报销", category_label="费用")
    )


def test_badge_copy_matches_prototype():
    assert BADGE_BY_QUEUE["decide"] == "需你决策"
    assert BADGE_BY_QUEUE["confirm"] == "待你确认"
    assert BADGE_BY_QUEUE["auto"] == "AI 已自动处理"


def test_risk_sort_red_before_green():
    assert risk_sort_key("red") < risk_sort_key("yellow") < risk_sort_key("green")


def test_travel_card_list_fields_exposes_ai_boundary_for_picc():
    """出参字段名/码值保持英文原样（picc 依赖）；取值全部从 AI总结 派生。"""
    card = _card(
        "历史退回未回应，需核对。",
        risks=("上级已退回：不允许去（不通过）", "无附件（存疑）"),
        comment="请补充说明出差必要性后再批准。",
    )
    fields = travel_card_list_fields(card)
    assert fields["queue"] == "decide"
    assert fields["risk"] == "red"  # 对外英文码：风险点含（不通过）→ red
    assert isinstance(fields["ai"], dict)
    ai = fields["ai"]
    assert ai["summary"] == card["AI总结"]  # summary = AI总结 全文
    assert ai["pref"] == "请补充说明出差必要性后再批准。"  # pref = 【建议】段
    boundary = ai["boundary"]  # boundary = 【风险点】段解析
    assert [b["item"] for b in boundary] == ["上级已退回：不允许去", "无附件"]
    assert [b["result"] for b in boundary] == ["未通过", "存疑"]
