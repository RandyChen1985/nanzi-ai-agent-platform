"""契约：技能发布历史的前端入口与只读边界。

产品口径（原型评审确认）：

1. 入口只加两处，**不新开页面** —— 卡片/列表行的「⋯」菜单一项，加「已发布」列表操作列一个按钮；
2. 两处打开的是同一个抽屉，作者走个人技能接口，管理员按 ``publication_id`` 查任意谱系；
3. 抽屉是**只读**的：历史里任何操作都不能改状态，也不该出现提交/下架/删除按钮；
4. 旧版本快照在驳回/撤销/下架时已被清理，界面必须明说「只看得到元数据」。
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VIEW = ROOT / "frontend/src/views/SkillsManagement.vue"
DRAWER = ROOT / "frontend/src/components/skill/SkillPublicationHistoryDrawer.vue"

pytestmark = pytest.mark.no_infrastructure


def _view() -> str:
    return VIEW.read_text(encoding="utf-8")


def _drawer() -> str:
    return DRAWER.read_text(encoding="utf-8")


def test_menu_has_history_item_and_action_is_wired():
    source = _view()
    assert "发布历史" in source
    assert "runSkillAction('history')" in source
    assert "'history'" in source
    # 桌面菜单与移动端底部菜单都要有，否则窄屏用户看不到入口
    assert source.count("runSkillAction('history')") >= 2


def test_history_action_opens_drawer_instead_of_navigating():
    source = _view()
    assert "openSkillPublicationHistory(skill)" in source
    assert "const publicationHistoryTarget = ref" in source
    assert "const closePublicationHistory" in source


def test_published_list_exposes_history_button():
    source = _view()
    assert "openPublishedSkillHistory(item)" in source
    # 已发布列表按 publication_id 定位，个人技能 ID 不能跨用户唯一定位
    assert "publicationId: item.publication_id" in source


def test_drawer_is_mounted_once_with_both_modes():
    source = _view()
    assert "<SkillPublicationHistoryDrawer" in source
    assert ':admin-mode="!!publicationHistoryTarget?.adminMode"' in source
    assert ":publication-id=\"publicationHistoryTarget?.publicationId || null\"" in source
    assert source.count("<SkillPublicationHistoryDrawer") == 1


def test_drawer_calls_frozen_endpoints():
    source = _drawer()
    assert "'/api/portal/skills/publication-history'" in source
    assert "/api/portal/skills/personal/${encodeURIComponent(props.skillId || '')}/publication-history" in source
    assert "publication_id: props.publicationId" in source


def test_drawer_is_read_only():
    """历史抽屉不得出现任何写请求或改状态的动作。"""
    source = _drawer()
    for method in ("axios.post", "axios.put", "axios.patch", "axios.delete"):
        assert method not in source
    for label in ("提交审核", "下架该版本", "撤销审核", "删除技能"):
        assert label not in source


def test_drawer_states_that_only_metadata_is_kept():
    source = _drawer()
    assert "只保留元数据" in source
    assert "无法回看当时的文件内容" in source


def test_drawer_handles_empty_and_missing_history():
    source = _drawer()
    assert "这个技能还没有提交过平台审核" in source
    # 404 是「从未提交过」而不是错误，不能弹红条
    assert "error?.response?.status === 404" in source


def test_drawer_renders_grouped_timeline_with_filters():
    source = _drawer()
    assert "groupHistoryByDay" in source
    assert "summarizeHistory" in source
    assert "historyActionLabel" in source
    assert "activeFilter" in source


def test_history_menu_item_is_personal_only():
    """平台技能没有「个人 → 平台」谱系：从平台技能菜单点历史只会查到空记录。

    平台侧的历史入口放在「已发布 / 下架管理」列表（按 publication_id 定位），
    所以卡片菜单里这一项必须只对个人技能出现。
    """
    source = _view()
    marker = "runSkillAction('history')"
    index = 0
    while True:
        index = source.find(marker, index)
        if index == -1:
            break
        window = source[max(0, index - 900):index]
        assert "scope === 'personal'" in window, "「发布历史」菜单项只应对个人技能渲染"
        index += len(marker)


def test_drawer_survives_revoker_override_and_keyboard_close():
    """下架会覆盖审核人：抽屉要能展示「记录已被覆盖」的说明，而不是假装有人审核。

    同时补两个 basic 交互：Esc 关闭、打开时锁背景滚动（否则长列表会在抽屉背后滚动）。
    """
    source = _drawer()
    assert "event.note" in source
    assert "审核人未记录" in source
    assert "addEventListener('keydown'" in source
    assert "removeEventListener('keydown'" in source
    assert "document.body.style.overflow" in source


def test_drawer_reloads_when_target_changes_while_open():
    """同一个打开状态下切换目标（例如以后做「上一条/下一条」）必须重新取数。"""
    source = _drawer()
    assert "() => props.skillId" in source
    assert "() => props.publicationId" in source


def test_menu_separates_release_group_from_maintenance_group():
    """三组结构：分享/提交/发布历史 → 导出/重命名/分组 → 删除。

    分割线放在「发布历史」之后，而不是「分享给同事」之后——后者会把只有一项的
    协作组单独隔出来，菜单显得碎。
    """
    source = _view()
    history_idx = source.index("runSkillAction('history')")
    export_idx = source.index("runSkillAction('export')")
    between = source[history_idx:export_idx]
    assert "border-gray-200" in between, "「发布历史」与「导出」之间缺少组间分割线"
    # 组间线与删除前的线必须同色，否则同一条菜单里深浅不一
    assert source.count("my-1 border-t border-gray-200") >= 2


def test_mobile_action_sheet_uses_three_group_containers():
    """移动端底部菜单改成分组容器，避免「整块 divide-y + 组间线」叠出双线。"""
    source = _view()
    # 只截「卡片 ⋯」这一个 Bottom Sheet：桌面菜单在文件更前面，
    # 而后面还有「排序与工具」自己的 divide-y 容器，全局切分会测错对象
    mobile = source[source.index("卡片「⋯」Bottom Sheet"):source.index("排序 / 统计 / 刷新 Bottom Sheet")]
    assert 'divide-y divide-gray-100 text-sm font-medium' not in mobile, (
        "移动端菜单不应再让整块 divide-y 包住全部分组"
    )
    assert mobile.count('class="border-t border-gray-200"') == 2


def test_group_divider_follows_the_first_group_scope():
    """桌面端与移动端第一组容器及分割线统一由 `hasFirstActionMenuGroup` 控制。

    个人技能或带 `publication_id` 的平台管理员技能同时显示第一组按钮和下方分割线；
    普通平台技能既不渲染空容器占位，也不残留多余分割线。
    """
    source = _view()
    assert "const hasFirstActionMenuGroup = (skill: Skill | null | undefined): boolean => {" in source
    assert "skill.scope === 'personal' || (canManagePlatformSkills.value && Boolean(skill.publication_id))" in source
    assert '''    <div
      v-if="hasFirstActionMenuGroup(actionMenu.skill)"
      class="my-1 border-t border-gray-200"
    ></div>''' in source
    assert '''          <div
            v-if="hasFirstActionMenuGroup(actionMenu.skill)"
            class="border-t border-gray-200"
          ></div>''' in source
    assert '''          <div
            v-if="hasFirstActionMenuGroup(actionMenu.skill)"
            class="divide-y divide-gray-100"
          >''' in source


def test_leaving_published_panel_resets_to_online_only():
    """「返回平台技能」后要把视图复位成「仅在线」，否则下次进来会带着已下架行。

    已下架行没有下架按钮（防护已做），但把它当成默认视图会让人误以为列表里都是
    可下架对象；复位到「仅在线」与「下架管理」这个主用途一致。
    """
    source = _view()
    body = source[source.index("const closePublications = () => {"):source.index("const closePublications = () => {") + 300]
    assert "showRevokedPublications.value = false" in body
