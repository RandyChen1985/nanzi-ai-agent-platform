"""编码场景守则段落契约。

守则只在「具备改文件 / 跑命令能力」的智能体上注入，内容是平台对写代码场景的
最小工程纪律：先读后改、最小改动、必须真验证、git 与副作用边界、交付口径。
"""

import pytest

from app.services.ai.agent_prompts import AgentServicePrompts

pytestmark = pytest.mark.no_infrastructure

SECTION_TITLE = "## 编码场景守则"


def _prompt(tools) -> str:
    """统一走 runtime_tool_names：避免隐式工具推导把结果变得不 hermetic。"""
    return AgentServicePrompts.prepend_platform_global_system_prompt(
        None, runtime_tool_names=list(tools)
    )


@pytest.mark.parametrize("tool", ["Write", "Edit", "Bash"])
def test_coding_section_injected_for_each_coding_capable_tool(tool):
    assert SECTION_TITLE in _prompt([tool])


def test_coding_section_injected_via_agentscope_alias():
    """配置里写 exec_command 时运行时别名归一为 Bash，守则同样要出现。"""
    assert SECTION_TITLE in _prompt(["exec_command"])


@pytest.mark.parametrize(
    "tools",
    [
        [],
        ["search_knowledge_base", "list_accessible_knowledge_bases"],
        ["execute_sql_query", "get_dataset_schema"],
        # 只读能力不够：Read/Grep/Glob 改不了文件，也跑不了命令
        ["Read", "Grep", "Glob"],
    ],
)
def test_coding_section_absent_without_write_or_exec_capability(tools):
    assert SECTION_TITLE not in _prompt(tools)


def test_coding_section_lives_in_dynamic_segment_not_fixed_prefix():
    """固定段是稳定缓存前缀：编码守则若混进去，ChatBI/知识库也要为它付 token。"""
    assert SECTION_TITLE not in AgentServicePrompts.platform_fixed_system_prompt()
    dynamic = AgentServicePrompts.platform_dynamic_capability_prompt(
        runtime_tool_names=["Write"]
    )
    assert SECTION_TITLE in dynamic


def test_coding_section_states_read_before_edit_and_minimal_change():
    section = AgentServicePrompts._PLATFORM_CODING_DISCIPLINE_SECTION
    assert "先用 Read 查看目标文件及其相邻实现" in section
    assert "old_string" in section
    assert "只改完成当前需求必需的代码" in section
    assert "不擅自引入新框架" in section


def test_coding_section_forbids_claiming_success_without_verification():
    section = AgentServicePrompts._PLATFORM_CODING_DISCIPLINE_SECTION
    assert "必须明确写「未验证」" in section
    assert "禁止声称已修复、测试通过或功能正常" in section


def test_coding_section_keeps_git_and_side_effect_boundaries():
    section = AgentServicePrompts._PLATFORM_CODING_DISCIPLINE_SECTION
    assert "git commit / push" in section
    assert "改写提交历史" in section
    assert "先说明范围与风险并等待用户确认" in section


def test_coding_section_routes_body_code_block_vs_file_write():
    """与全局 HTML 原型规则并存：正文贴代码仍是展示场景，改已有文件才落盘。"""
    section = AgentServicePrompts._PLATFORM_CODING_DISCIPLINE_SECTION
    assert "仍按全局规则直接在正文输出并标注语言" in section
    assert "用 Read/Write/Edit 真正落盘" in section


def test_coding_section_does_not_claim_top_priority():
    """安全与保密已是最高优先级，本段只能补充纪律，不得自述最高优先级。"""
    assert "最高优先级" not in AgentServicePrompts._PLATFORM_CODING_DISCIPLINE_SECTION


def test_coding_section_gate_is_write_or_exec_only():
    assert AgentServicePrompts._PLATFORM_CODING_CAPABLE_TOOLS == {"Bash", "Write", "Edit"}


def test_prompt_doc_keeps_runtime_text_in_sync():
    """`architech/prompts/` 是提示词的版本化落档，改代码必须同步改文档。"""
    from pathlib import Path

    doc = Path(__file__).resolve().parents[2] / (
        "architech/prompts/system_agents/platform/coding_discipline.md"
    )
    text = doc.read_text(encoding="utf-8")
    begin, end = "<!-- BEGIN_RUNTIME_TEXT -->", "<!-- END_RUNTIME_TEXT -->"
    assert begin in text and end in text, "文档缺少运行时段落的起止标记"
    block = text.split(begin, 1)[1].split(end, 1)[0]

    missing = [
        line
        for line in AgentServicePrompts._PLATFORM_CODING_DISCIPLINE_SECTION.splitlines()
        if line.strip() and line not in block
    ]
    assert not missing, f"文档与运行时文案不一致：{missing}"
