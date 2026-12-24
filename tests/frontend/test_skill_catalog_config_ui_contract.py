"""系统配置 › 上下文管理 › 技能目录：配置入口与专用数字控件契约。

这 3 个预算原本只在后端读 ConfigService、没有页面入口。新增入口必须满足：
- 分区放在「历史压缩」之后、「工具结果配额」之前，不新开一级分组；
- 中文名、默认值、短说明、长说明都有，能参与保存 / 未保存 / 审阅；
- 页面为它们提供数字输入 + 常用档位 + 范围提示，避免输入带单位或小数。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SYSTEM_CONFIG = ROOT / "frontend/src/views/SystemConfig.vue"
CONFIG_SCHEMA = ROOT / "frontend/src/constants/configSchema.ts"

SKILL_CATALOG_KEYS = [
    "skill_catalog_max_chars",
    "skill_catalog_desc_chars",
    "skill_catalog_max_entries",
]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _agent_context_block(schema: str) -> str:
    match = re.search(
        r"^  'agent_context': \[(.*?)^  \],",
        schema,
        re.S | re.M,
    )
    assert match is not None, "configSchema.ts 缺少 agent_context 分组"
    return match.group(1)


def test_skill_catalog_section_sits_between_compaction_and_tool_quota():
    block = _agent_context_block(_read(CONFIG_SCHEMA))
    history_pos = block.index("id: '历史压缩'")
    skill_pos = block.index("id: '技能目录'")
    tools_pos = block.index("id: '工具结果配额'")
    assert history_pos < skill_pos < tools_pos

    section_line = next(
        (line for line in block.splitlines() if "id: '技能目录'" in line),
        "",
    )
    assert "title: '技能目录'" in section_line
    assert "items:" in section_line
    for key in SKILL_CATALOG_KEYS:
        assert f"'{key}'" in section_line
    assert "list_available_skills" in section_line


def test_skill_catalog_meta_has_titles_and_defaults():
    schema = _read(CONFIG_SCHEMA)
    meta = schema.split("export const CONFIG_ITEM_META", 1)[1]
    expected = {
        "skill_catalog_max_chars": ("技能目录总字符预算", "4000"),
        "skill_catalog_desc_chars": ("单条描述上限", "100"),
        "skill_catalog_max_entries": ("最多列出条数", "50"),
    }
    for key, (title, default) in expected.items():
        line = next((line for line in meta.splitlines() if f"'{key}': {{" in line), "")
        assert line, f"CONFIG_ITEM_META 缺少 {key}"
        assert title in line
        assert f"default: '{default}'" in line


def test_skill_catalog_short_and_long_descriptions_exist():
    page = _read(SYSTEM_CONFIG)
    short_block = page.split("const configShortDescriptions", 1)[1].split(
        "const getVisibleItems", 1
    )[0]
    tips_block = page.split("const CONFIG_TIPS", 1)[1].split("const getCategoryTip", 1)[0]
    for key in SKILL_CATALOG_KEYS:
        assert f"{key}:" in short_block, f"configShortDescriptions 缺少 {key}"
    assert "技能目录" in short_block
    assert "description" in short_block
    assert "最多" in short_block
    for key in SKILL_CATALOG_KEYS:
        assert f"'{key}': `" in tips_block, f"CONFIG_TIPS 缺少 {key} 的长说明"


def test_skill_catalog_has_dedicated_numeric_controls():
    page = _read(SYSTEM_CONFIG)
    assert "SKILL_CATALOG_PRESETS" in page
    assert 'v-else-if="SKILL_CATALOG_PRESETS[item.key]"' in page
    assert "v-for=\"preset in SKILL_CATALOG_PRESETS[item.key]\"" in page
    for key in SKILL_CATALOG_KEYS:
        assert f"{key}: [" in page, f"缺少 {key} 的常用档位"

    # 与工具结果上限同一套纯数字输入拦截，避免 4k / 4000 字符这类值发到后端才报错。
    block = page.split('v-else-if="SKILL_CATALOG_PRESETS[item.key]"', 1)[1]
    block = block.split("v-else-if=", 1)[0]
    assert "handleDigitsOnlyKeydown" in block
    assert "handleDigitsOnlyInput(item, $event)" in block
    assert "skillCatalogRangeText(item.key)" in block
    assert "skillCatalogUnitText(item.key)" in block


def test_context_group_subtitle_mentions_skill_catalog():
    page = _read(SYSTEM_CONFIG)
    block = page.split("const getGroupSubtitle", 1)[1].split("const getCategoryLabel", 1)[0]
    assert "技能目录" in block


def test_agent_context_search_order_keeps_skill_catalog_before_tool_quota():
    """搜索复用 getVisibleItems() 的旧顺序数组，新三项也要排在工具结果配额前。"""
    page = _read(SYSTEM_CONFIG)
    block = page.split("if (category === 'agent_context')", 1)[1].split(
        "if (category === 'general')", 1
    )[0]
    assert block.index("'skill_catalog_max_chars'") < block.index("'skill_catalog_desc_chars'")
    assert block.index("'skill_catalog_desc_chars'") < block.index("'skill_catalog_max_entries'")
    assert block.index("'skill_catalog_max_entries'") < block.index("'tool_log_display_max_chars'")
