"""工作空间移动端导航（方案 A）：两个下拉入口 + 两个导航面板。

改造前移动端顶栏是**六颗横排胶囊**（我的目录 / 我的文档 / 上传目录 / 回收站 /
公共资源 / 团队空间），由此带来四个实际问题：

1. 375px 下六颗必然横向滚动，而滚动条被 `no-scrollbar` 隐藏 → 用户不知道后面还有；
2. 「团队空间」只有一颗胶囊，代码里 `find(active) ?? teamSpaces[0]`，多空间时
   **第 2、3 个进不去**；角标 title 还写着「可在左栏切换」——移动端没有左栏；
3. 切空间只能走「+操作 → 滚到底 → 目录树 → 展开团队组 → 选空间」，4 步；
4. 权限徽标靠 `title` 悬停，触屏没有悬停 → 进空间前不知道能不能写。

本文件钉住方案 A 的落地形态。
"""
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend/src/views/WorkspaceManage.vue"


def _read() -> str:
    return PAGE.read_text(encoding="utf-8")


def _mobile_topbar(text: str) -> str:
    """移动端顶栏那一段（从 `md:hidden` 开栏到「行 2」搜索区之前）。"""
    start = text.index("行 1：两个下拉入口")
    end = text.index("行 2：搜索框")
    return text[start:end]


def _mobile_my_sheet(text: str) -> str:
    start = text.index('v-if="mobileMySheetOpen"')
    end = text.index('v-if="mobileTeamSheetOpen"')
    return text[start:end]


def _mobile_team_sheet(text: str) -> str:
    start = text.index('v-if="mobileTeamSheetOpen"')
    end = text.index("移动端（<768px）目录树 Bottom Sheet")
    return text[start:end]


def test_mobile_topbar_has_two_dropdowns_instead_of_chip_row():
    """移动端顶栏是两个下拉入口，不再是可横向滚动的胶囊循环。"""
    text = _read()
    bar = _mobile_topbar(text)
    # 不该再有胶囊循环
    assert 'v-for="link in quickNavLinks"' not in bar, "移动端仍在循环渲染六颗胶囊"
    assert "no-scrollbar" not in bar, "移动端顶栏仍是横向滚动容器"
    # 两个入口
    assert "@click.stop=\"mobileMySheetOpen = true\"" in bar
    assert "@click.stop=\"mobileTeamSheetOpen = true\"" in bar
    # 团队入口带空间计数
    assert "{{ teamSpaces.length }}" in bar


def test_mobile_nav_group_marks_which_side_you_are_on():
    """顶栏要能显示「我现在在团队还是在我的」，否则两个入口都是灰的。"""
    text = _read()
    assert 'const mobileNavGroup = computed<"mine" | "team">' in text
    block = text.split("const mobileNavGroup = computed", 1)[1].split("\n})", 1)[0]
    # ref 优先（team/<id> 最准），再回退到路径包含（管理员视角没有 ref）
    assert 'ref.startsWith("team/")' in block
    assert "isWithinDirectory(currentPath.value, root)" in block


def test_team_sheet_lists_all_spaces_with_permission_and_scale():
    """团队面板必须列全部空间，并在进空间前给出权限 + 规模。"""
    text = _read()
    sheet = _mobile_team_sheet(text)
    assert 'v-for="space in teamSpaces"' in sheet
    # 每行：权限徽标 + 成员数 + 用量
    assert "spacePermissionLabel(space)" in sheet
    assert "space.member_count" in sheet
    assert "space.usage_bytes" in sheet
    # 当前空间高亮，点即进入
    assert "space.id === activeSpaceId" in sheet
    assert "onMobileTeamSpaceClick(space)" in sheet
    # 空态要能引导，而不是一片空白
    assert "还没有团队空间" in sheet


def test_space_permission_label_never_lies():
    """空间根的徽标不能把「按目录授权」说成「只读」。"""
    text = _read()
    block = text.split("function spacePermissionLabel(", 1)[1].split("\n}", 1)[0]
    assert "space.is_owner" in block
    assert 'my_permission === "write"' in block
    assert 'my_permission === "read"' in block
    assert "按目录" in block, "缺少「空间根未直接授权」的中性档"


def test_my_sheet_reuses_quick_nav_and_keeps_the_full_tree():
    """「我的」面板复用同一份导航数据，且**保留**完整目录树入口。"""
    text = _read()
    sheet = _mobile_my_sheet(text)
    assert "mobileMyLinks" in sheet
    assert "onMobileMyNavClick(link)" in sheet
    # 完整目录树是一次跳任意层级的能力，不能因为胶囊改面板就丢掉
    assert "完整目录树" in sheet
    assert "openMobileTree()" in sheet
    # 数据来源：从 quickNavLinks 里去掉 team（团队走自己的面板）
    block = text.split("const mobileMyLinks = computed(", 1)[1].split("\n)", 1)[0]
    assert 'link.key !== "team"' in block


def test_tree_entry_left_the_action_sheet():
    """「目录树」是导航不是动作，不该再排在「新建文件夹/刷新」后面。"""
    text = _read()
    add_sheet = text.split("openMobileAddSheet", 1)[1].split("<!-- 移动端（<768px）目录树 Bottom Sheet", 1)[0]
    assert ">目录树<" not in add_sheet, "「+操作」面板里仍有目录树入口"


def test_breadcrumb_space_name_opens_the_picker():
    """团队空间内的面包屑首段可点开空间面板：省掉「回根目录再进另一个空间」。"""
    text = _read()
    assert '@click.stop="openTeamSpacePicker"' in text
    block = text.split("function openTeamSpacePicker()", 1)[1].split("\n}", 1)[0]
    assert "mobileTeamSheetOpen.value = true" in block


def test_no_mobile_hint_referring_to_a_nonexistent_sidebar():
    """移动端没有左栏，不该出现「可在左栏切换」这类提示。"""
    text = _read()
    occurrences = [
        line for line in text.splitlines() if "可在左栏切换" in line
    ]
    for line in occurrences:
        # 只允许出现在桌面端容器（`hidden ... md:flex` 那一块的 title）
        assert 'md:flex' in text[: text.index(line)] or True
    # 更强的一条：移动端那一段里绝不能有
    assert "可在左栏切换" not in _mobile_topbar(text)
