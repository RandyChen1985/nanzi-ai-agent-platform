"""输出契约单一来源：双技能 output-contract.md 防漂移 + 文档即测试 + 消费端派生。

结论卡契约定稿（已批）：顶层两键 ``AI总结``/``溯源``；AI总结 为五段 Markdown
（【报销摘要】/【费用明细】/【结论】/【风险点】/【建议】，无内容段省略）；禁止顶层
出现分流锚点或旧 8 键/英文键（决策/风险/建议动作/一句话结论/建议批注/风险点[]/
checks/confidence）——分流是消费方从 AI总结 推断的事。契约唯一本体：技能
``references/output-contract.md``。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.services.approval import travel_review

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[3]
SKILL_SEEDS = ROOT / "app/services/ai/skill_seeds"
TRAVEL_SKILL_DIR = SKILL_SEEDS / "travel-expense-review-checklist"
EXPENSE_SKILL_DIR = SKILL_SEEDS / "expense-review-checklist"
TRAVEL_CONTRACT = TRAVEL_SKILL_DIR / "references" / "output-contract.md"
EXPENSE_CONTRACT = EXPENSE_SKILL_DIR / "references" / "output-contract.md"

_SECTION_ORDER = ["报销摘要", "费用明细", "结论", "风险点", "建议"]
_LEGACY_FIELD_NAMES = (
    "建议动作",
    "一句话结论",
    "建议批注",
    "风险点[]",
    "suggested_action",
    "suggested_comment",
    "headline",
    "confidence",
    "checks",
)


def _contract_text() -> str:
    assert TRAVEL_CONTRACT.is_file(), f"契约文件缺失：{TRAVEL_CONTRACT}"
    return TRAVEL_CONTRACT.read_text(encoding="utf-8")


def _contract_card_json_block() -> str:
    """从契约提取结论卡 JSON 示例块（首个 ``` 包裹的 JSON 对象）。"""
    text = _contract_text()
    m = re.search(r"```[a-z]*[ \t]*\n(\{[\s\S]*?\n\})", text)
    assert m, "output-contract.md 缺结论卡 JSON 示例"
    return m.group(1)


def _ai_summary_template_block() -> str:
    """从契约提取 AI总结 五段模板块（含五个段标题的 ``` 块）。"""
    text = _contract_text()
    for m in re.finditer(r"```[a-z]*[ \t]*\n([\s\S]*?)```", text):
        block = m.group(1)
        if re.findall(r"\*\*【(.+?)】\*\*", block) == _SECTION_ORDER:
            return block
    raise AssertionError("output-contract.md 缺 AI总结 五段模板块")


def test_two_output_contracts_byte_identical():
    """双技能共用一份契约：两份 output-contract.md 逐字节相同（防双技能漂移）。"""
    assert TRAVEL_CONTRACT.is_file() and EXPENSE_CONTRACT.is_file()
    assert TRAVEL_CONTRACT.read_bytes() == EXPENSE_CONTRACT.read_bytes()


def test_doc_top_level_two_keys_match_card_keys():
    """文档即测试：契约 JSON 示例的顶层两键与 travel_review.CARD_KEYS 一致。"""
    block = _contract_card_json_block()
    top_keys = set(re.findall(r'^[ \t]{2}"([^"]+)":', block, flags=re.M))
    assert top_keys == {"AI总结", "溯源"}
    assert top_keys == set(travel_review.CARD_KEYS)


def test_doc_conclusion_words_match_decision_constant():
    """文档即测试：【结论】定性词与 travel_review.DECISIONS 一致（分流推断口径）。"""
    text = _contract_text()
    m = re.search(r"（(可批/需核对/违规拦截) \+ 核心理由）", text)
    assert m, "契约缺【结论】定性词（可批/需核对/违规拦截 + 核心理由）"
    decisions = set(m.group(1).split("/"))
    assert decisions == {"可批", "需核对", "违规拦截"}
    assert decisions == set(travel_review.DECISIONS)
    # 【风险点】行格式结论词（消费端风险推断口径）
    m2 = re.search(r"（(不通过\|存疑)）", text)
    assert m2, "契约缺【风险点】结论词（不通过|存疑）"
    assert set(m2.group(1).split("|")) == {"不通过", "存疑"}


def test_doc_ai_summary_five_sections_in_order():
    """文档即测试：AI总结 五段标题（顺序固定），全文无第六段。"""
    text = _contract_text()
    titles = re.findall(r"\*\*【(.+?)】\*\*", _ai_summary_template_block())
    assert titles == _SECTION_ORDER
    assert set(re.findall(r"\*\*【(.+?)】\*\*", text)) == set(_SECTION_ORDER)


@pytest.mark.parametrize(
    "skill_path",
    [TRAVEL_SKILL_DIR / "SKILL.md", EXPENSE_SKILL_DIR / "SKILL.md"],
    ids=["travel-expense", "expense"],
)
def test_skill_md_has_no_field_list_only_contract_pointer(skill_path: Path):
    """SKILL.md 不再列字段清单（含旧 8 键名），只指向 output-contract.md。"""
    assert skill_path.is_file(), f"技能文件缺失：{skill_path}"
    text = skill_path.read_text(encoding="utf-8")
    for banned in _LEGACY_FIELD_NAMES:
        assert banned not in text, f"{skill_path.name} 不应再出现字段名：{banned}"
    assert "output-contract.md" in text


def test_travel_card_ai_for_ui_derives_display_from_ai_summary():
    """消费端派生：summary/pref/boundary 全部从 AI总结 段落解析，不再读旧键。"""
    from app.services.approval.domain.queueing import travel_card_ai_for_ui

    card = {
        "AI总结": (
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
            "存在历史退回记录，需先处理。\n"
            "\n"
            "**【风险点】**\n"
            "- 上级已退回：不允许去（不通过）\n"
            "- 无附件（存疑）\n"
            "\n"
            "**【建议】**\n"
            "建议驳回或退回申请人：不允许去。"
        ),
        "溯源": {"流程数字ID": "2107180", "单据编号": "KSCCL20260001", "工作流ID": "63"},
    }
    ai = travel_card_ai_for_ui(card)
    assert ai["summary"] == card["AI总结"]  # summary = AI总结 全文
    assert ai["pref"] == "建议驳回或退回申请人：不允许去。"  # pref = 【建议】段
    boundary = ai["boundary"]  # boundary = 【风险点】段解析
    assert [(b["item"], b["result"]) for b in boundary] == [
        ("上级已退回：不允许去", "未通过"),
        ("无附件", "存疑"),
    ]
    assert ai["risk"] == "red"  # 风险点含（不通过）→ red（从 AI总结 推断）
