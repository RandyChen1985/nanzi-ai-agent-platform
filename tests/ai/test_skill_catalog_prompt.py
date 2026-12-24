"""目录常驻 prompt 接线：目录始终渲染，旧 hint 只在无目录时兜底。"""

from types import SimpleNamespace

import pytest

from app.services.ai.prompt_assembler import PromptAssemblyInput, assemble_system_prompt

pytestmark = pytest.mark.no_infrastructure

CATALOG = "[Available Skills Catalog]\n- 周报助手（skill_id: weekly-report，personal）：整理本周工作"
ACTIVE = "=== 已启用技能: 周报助手 (ID: weekly-report) ===\n- 完整指令: 已预载"


def _params(**overrides):
    base = dict(
        agent_system_prompt="Agent DB prompt",
        agent_config=SimpleNamespace(agent_name="TestAgent"),
        engine_type="LOCAL",
        skills_injection=[],
        skills_already_loaded=False,
        skills_dir="/tmp/skills",
    )
    base.update(overrides)
    return PromptAssemblyInput(**base)


def test_catalog_block_renders_without_active_skills_and_replaces_old_hint():
    assembled = assemble_system_prompt(_params(skill_catalog_block=CATALOG))

    assert CATALOG in assembled.full_text
    assert "[Skill Discovery Hint]" not in assembled.full_text
    # 目录在 skills 段里，仍不进入稳定前缀。
    assert "skills" in assembled.section_names
    assert assembled.section_char_counts["skills"] >= len(CATALOG)


def test_catalog_block_renders_even_when_active_skills_exist():
    assembled = assemble_system_prompt(
        _params(
            skill_catalog_block=CATALOG,
            skills_injection=[ACTIVE],
            skills_already_loaded=True,
        )
    )

    assert CATALOG in assembled.full_text
    assert ACTIVE in assembled.full_text
    assert "[Skill Discovery Hint]" not in assembled.full_text


def test_enabled_layout_also_renders_catalog_block():
    assembled = assemble_system_prompt(
        _params(skill_catalog_block=CATALOG, layout_mode="enabled")
    )

    assert CATALOG in assembled.full_text
    assert "skills" in assembled.section_names


def test_no_catalog_keeps_old_discovery_hint_fallback():
    assembled = assemble_system_prompt(_params())

    assert "[Skill Discovery Hint]" in assembled.full_text


def test_legacy_skills_usage_text_directs_model_to_catalog():
    from app.services.ai.agent_prompts import AgentServicePrompts

    text = AgentServicePrompts._PLATFORM_SKILLS_USAGE_SECTION
    assert "[Available Skills Catalog]" in text
    assert "list_available_skills(keyword=" in text
