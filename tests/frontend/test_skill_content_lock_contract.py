"""技能工作台「公共技能内容锁罩」接线契约。

产品口径：普通用户看到已禁用或无权限的平台技能时，整卡/整行变成红色带锁遮罩，
不再展示描述，点击与键盘都只能收到原因提示、不能打开详情；平台技能管理员仍可管理，
个人技能不参与这份锁罩。判定和文案都走 ``utils/skillContentLock.ts``。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPONENT = ROOT / "frontend/src/views/SkillsManagement.vue"


def _source() -> str:
    return COMPONENT.read_text(encoding="utf-8")


def test_workbench_uses_the_shared_lock_judgement_and_copy():
    source = _source()
    assert "from '@/utils/skillContentLock'" in source
    assert "const skillLockInfoFor = (skill: Skill) => getSkillContentLockInfo(skill, canManagePlatformSkills.value)" in source
    assert "const notifyLockedSkill = (skill: Skill): boolean => {" in source
    assert "无法查看技能内容" in source


def test_open_detail_has_a_state_guard_before_any_drawer_state_is_set():
    """不能只靠 :disabled / 样式：任何入口调用 openSkillDetail 都必须先碰到守卫。"""
    source = _source()
    start = source.index("const openSkillDetail = async (skillId: string) => {")
    end = source.index("activeSkillId.value = skillId", start)
    guard = source[start:end]

    assert "targetSkill" in guard
    assert "notifyLockedSkill(targetSkill)" in guard
    assert "return" in guard
    assert "currentScopeSkills" in guard, "需按当前作用域取技能，避免同名个人技能被平台技能误锁"


def test_search_does_not_use_a_locked_skills_hidden_description():
    source = _source()
    start = source.index("const toGroupableSkill = (skill: Skill): GroupableTool => ({")
    end = source.index("const skillFilterState = computed", start)
    mapper = source[start:end]

    assert "description: skillLockInfoFor(skill) ? '' : (skill.description || '')" in mapper
    assert "const SKILL_SEARCH_FIELDS: readonly ToolSearchField[] = ['id', 'name', 'description']" in source


def test_cards_and_both_list_layouts_render_the_red_lock_cover():
    source = _source()
    assert source.count(":data-content-lock=") == 3, "卡片、移动端列表、桌面表格行都要带锁罩标记"
    assert source.count(":aria-disabled=\"skillLockInfoFor(skill) ? 'true' : undefined\"") == 3
    assert source.count("skill-lock-panel") >= 3
    assert source.count("技能内容不可查看") >= 3
    assert "cursor-not-allowed border-red-200 bg-red-50/40" in source
    assert "bg-red-600" in source
    assert "已禁止进入" in source
    assert "禁止进入" in source


def test_locked_cards_hide_description_and_footer_metadata_behind_v_else():
    source = _source()
    assert source.count("{{ skill.description || '暂无描述' }}") == 3, "卡片、移动端列表、桌面表格各一处（只在可查看分支）"
    assert "<template v-else>" in source
    assert "v-if=\"skillLockInfoFor(skill)\"" in source
    # 锁罩触发时，旧的无权限/已禁用灰色徽标必须让位给同一个红色锁徽标（管理员回退不受影响）。
    assert source.count("skill.forbidden && !skillLockInfoFor(skill)") == 2
    assert source.count("!isSkillEnabled(skill.enabled) && !skillLockInfoFor(skill)") >= 2


def test_locked_rows_remove_view_entry_and_hide_path():
    source = _source()
    assert "技能内容不可查看 · {{ skillLockInfoFor(skill)?.reason }}" in source
    assert "<span v-if=\"skillLockInfoFor(skill)\">已隐藏</span>" in source
    assert "禁止进入" in source


def test_locked_cards_hide_publisher_and_modified_time_metadata():
    source = _source()
    assert source.count(
        "v-if=\"skill.scope !== 'personal' && skill.publisher && !skillLockInfoFor(skill)\""
    ) == 2, "桌面卡片与移动端列表都不能在锁罩态继续展示发布人"
    assert "v-if=\"skill.shared_from && !skillLockInfoFor(skill)\"" in source
    assert "v-if=\"skill.publisher && !skillLockInfoFor(skill)\"" in source
    assert "技能时间信息已隐藏" in source
    # 高级筛选的选项/计数/命中不能把主视图隐藏的发布人、时间重新展示出来。
    assert "modifiedAt: skillLockInfoFor(skill) ? 0 : (skill.modified_at || 0) * 1000" in source
    assert "publisherName: skill.scope === 'personal' || skillLockInfoFor(skill) ? null : skill.publisher?.name || null" in source
    # 锁定态不能落到“没有发布记录”的错误提示。
    assert "发布人已隐藏" in source
    assert "skillLockInfoFor(skill) ? '已隐藏' : '—'" in source


def test_locked_rows_and_mobile_list_are_keyboard_reachable_without_swallowing_inner_keys():
    source = _source()
    # .self 不能丢：内部开关 /「⋯」按钮的按键冒泡到整卡或整行时，不能截获并改成打开详情。
    assert source.count('@keydown.enter.self.prevent="openSkillDetail(skill.id)"') == 3
    assert source.count('@keydown.space.self.prevent="openSkillDetail(skill.id)"') == 3
    assert ":role=\"skillLockInfoFor(skill) ? 'button' : undefined\"" in source
    assert source.count('@click.stop="notifyLockedSkill(skill)"') == 2
    assert source.count(':tabindex="skillLockInfoFor(skill) ? 0 : undefined"') == 2
