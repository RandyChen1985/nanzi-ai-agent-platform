"""契约：平台技能的发布归属与个人技能的发布状态，必须真的渲染出来。

后端已经返回 ``publisher``（见 tests/api/portal/test_skill_publisher_label.py），
但如果模板没接上，用户依然看不到——这两条用例钉住三个视图的接线：
卡片视图、移动端列表、桌面表格。
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VIEW = ROOT / "frontend/src/views/SkillsManagement.vue"

pytestmark = pytest.mark.no_infrastructure


def _source() -> str:
    return VIEW.read_text(encoding="utf-8")


def test_card_view_shows_publisher_for_platform_skills():
    source = _source()
    assert "skill.scope !== 'personal' && skill.publisher" in source
    assert "由 <span class=\"truncate font-semibold text-gray-700\">{{ skill.publisher.name }}</span> 发布" in source


def test_mobile_list_shows_publisher():
    source = _source()
    assert "由 {{ skill.publisher.name }} 发布" in source


def test_desktop_table_has_publisher_and_publication_status_columns():
    source = _source()
    # 表头：发布人只在平台技能视图出现，发布状态只在个人技能视图出现
    assert '''<th v-if="!personalOnly && activeScope === 'global'" class="px-6 py-4 text-center">发布人</th>''' in source
    assert '''<th v-if="personalOnly || activeScope === 'personal'" class="px-6 py-4 text-center">发布状态</th>''' in source
    # 单元格与表头同条件，避免列错位
    assert '''<td v-if="!personalOnly && activeScope === 'global'" class="px-6 py-4 text-center whitespace-nowrap">''' in source
    assert '''<td v-if="personalOnly || activeScope === 'personal'" class="px-6 py-4 text-center whitespace-nowrap">''' in source
    # 没有发布记录时占位，不留空白单元格
    assert '未发布' in source


def test_publisher_payload_is_typed():
    source = _source()
    assert "publisher?: { user_id?: number | null; name?: string | null } | null" in source
