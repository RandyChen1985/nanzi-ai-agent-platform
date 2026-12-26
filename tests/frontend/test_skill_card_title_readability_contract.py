"""契约：技能工作台卡片标题优先可读，并由标题打开快捷信息抽屉。

用户截图反馈经历两轮：
1. 桌面卡片里标题被徽章、开关挤成 ``Loki 日志日报...`` / ``Token ...``，需要标题完整换行；
2. 落地后单行标题下方被「预留两行」撑出一大块空白，徽章与 ID 又分成多行；
   同时原型里的「点击标题开信息抽屉、点其他区域进原详情页」没有实现。

对应的交互原型：``prototypes/2026-12-26-skill-card-title-readability.html``。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SKILLS_VIEW = ROOT / "frontend/src/views/SkillsManagement.vue"


def _read() -> str:
    return SKILLS_VIEW.read_text(encoding="utf-8")


def _card_view() -> str:
    source = _read()
    return source.split("<!-- 卡片视图 -->", 1)[1].split("<!-- 列表视图 -->", 1)[0]


def _quick_drawer() -> str:
    source = _read()
    return source.split("<!-- 技能快捷信息抽屉", 1)[1].split("</Teleport>", 1)[0]


def test_card_title_owns_its_row_and_has_quick_info_button():
    card = _card_view()
    match = re.search(r"<h3\b[^>]*>.*?</h3>", card, re.S)
    assert match, "卡片视图必须保留以 skill.name 为内容的 h3 标题"
    title_block = match.group(0)
    title_tag = title_block.split(">", 1)[0]
    assert "skill-card-title" in title_tag
    assert "truncate" not in title_tag, "标题不能再走单行省略"
    assert "sm:w-auto" not in title_tag, "桌面端不能把标题宽度退回内容宽度"
    assert ':title="skill.name"' in title_tag, "仍需保留原生 title 作为长名称兜底"
    assert "skill-card-title-button" in title_block, "标题文字本身要成为快捷信息入口"
    assert '@click.stop="openQuickSkillDrawer(skill)"' in title_block, (
        "点击标题只开快捷信息抽屉，不能冒泡到卡片的旧详情入口"
    )
    assert "{{ skill.name }}" in title_block
    # 标题和徽章不能再由 sm:flex-nowrap 绑成一行。
    before_meta = card[: card.index('class="skill-card-meta')]
    assert "sm:flex-nowrap" not in before_meta


def test_card_other_area_keeps_original_detail_entry():
    card = _card_view()
    assert '@click="openSkillDetail(skill.id)"' in card
    assert '@keydown.enter.self.prevent="openSkillDetail(skill.id)"' in card
    assert '@keydown.space.self.prevent="openSkillDetail(skill.id)"' in card


def test_card_badges_and_id_stay_together_on_one_line():
    card = _card_view()
    meta_at = card.index('class="skill-card-meta')
    meta_open = card[meta_at:].split(">", 1)[0]
    assert "flex-nowrap" in meta_open, "徽章和 ID 固定在标题下方同一行，不再分成多行"
    assert "flex-wrap" not in meta_open

    after_meta = card[meta_at:]
    meta_block = after_meta.split("</div>", 1)[0]
    title_end = card.index("</h3>")
    assert title_end < meta_at, "徽章行必须排在标题之后"

    assert "skill.scope === 'personal' && !personalOnly" in meta_block
    assert "skillLockInfoFor(skill)?.badge" in meta_block
    assert "skill.forbidden && !skillLockInfoFor(skill)" in meta_block
    assert "publicationBadgeLabel(skill)" in meta_block
    assert "ID: {{ skill.id }}" in meta_block
    assert "{{ skill.name }}" not in meta_block
    # ID 较长时只能在本行内收敛，不能把整行顶成两行。
    id_at = meta_block.index("ID: {{ skill.id }}")
    assert "truncate" in meta_block[id_at - 140 : id_at]


def test_card_title_has_balanced_wrapping_css_without_reserved_blank():
    source = _read()
    assert ".skill-card-title {" in source
    title_css = source.split(".skill-card-title {", 1)[1].split("}", 1)[0]
    assert "white-space: normal;" in title_css
    assert "overflow-wrap: anywhere;" in title_css, "极长英文 / 连续 ID 也不能把卡片撑破"
    assert "word-break: keep-all;" in title_css, "中文优先在空格或顿号处换行"
    assert "text-wrap: balance;" in title_css, "两行标题保持均衡，避免最后一行只剩一个字"
    assert "min-height:" not in title_css, "不能为了对齐再给单行标题预留两行空白"
    assert "line-height: 1.48;" in title_css
    assert ".skill-card-title-button {" in source


def test_quick_info_drawer_matches_prototype_content():
    drawer = _quick_drawer()
    for text in ("技能描述", "技能信息", "业务分组", "当前状态", "源文件路径", "更新时间"):
        assert text in drawer, f"快捷信息抽屉缺少原型字段：{text}"
    assert 'id="skill-quick-drawer-title"' in drawer
    assert 'aria-labelledby="skill-quick-drawer-title"' in drawer
    assert 'aria-modal="true"' in drawer
    assert "quickSkill.name" in drawer
    assert "quickSkill.id" in drawer
    assert "quickSkill.description" in drawer
    assert "quickSkill.group" in drawer
    assert "quickSkill.path" in drawer
    assert "formatModifiedAt(quickSkill.modified_at)" in drawer
    assert "closeQuickSkillDrawer()" in drawer
    assert "submitSkillPublication(quickSkill)" in drawer
    assert "skillPublicationActionLabel(quickSkill.publication_status)" in drawer
    assert "withdrawSkillPublication(quickSkill)" in drawer
    assert "enterSkillDetailFromQuickDrawer(quickSkill)" in drawer


def test_quick_info_drawer_open_and_close_logic():
    source = _read()
    start = source.index("const openQuickSkillDrawer = (skill: Skill) => {")
    end = source.index("\n}\n", start) + 3
    handler = source[start:end]
    assert "notifyLockedSkill(skill)" in handler
    assert "quickSkill.value = skill" in handler
    assert "openSkillDetail(" not in handler, "标题入口不该直接把用户带进旧详情大抽屉"

    close_start = source.index("const closeQuickSkillDrawer = () => {")
    close_end = source.index("\n}\n", close_start) + 3
    close_handler = source[close_start:close_end]
    assert "quickSkill.value = null" in close_handler

    keydown = source.split("const handleDrawerKeydown = (e: KeyboardEvent) => {", 1)[1].split("\n}\n", 1)[0]
    assert "closeQuickSkillDrawer()" in keydown
    assert 'aria-labelledby="skill-quick-drawer-title"' in keydown
