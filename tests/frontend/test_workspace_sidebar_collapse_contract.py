"""工作空间左栏折叠契约（用户反馈 2026-12-04 三项 UI）。

1. 工具栏的「授权此目录」改成纯图标（见 `test_team_space_grant_contract`）；
2. 左栏目录栏整体可收起（`railCollapsed`），收起后留一列图标快捷入口；
3. 左栏三个分组（我的 / 公共资源 / 团队空间）各自可折叠。

折叠态一律存 localStorage：这是「这台设备屏幕够不够宽 / 我现在想看什么」的本地偏好，
写后端会让同一账号在另一台机器上被同步成一样的折叠态。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend" / "src" / "views" / "WorkspaceManage.vue"
TREE = ROOT / "frontend" / "src" / "components" / "workspace" / "TeamSpaceTree.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# 左栏整体折叠
# --------------------------------------------------------------------------- #


def test_rail_collapse_state_is_persisted_and_restored():
    src = _read(PAGE)
    assert 'const RAIL_COLLAPSED_STORAGE_KEY = "workspace.left-rail.collapsed"' in src
    assert "const railCollapsed = ref(false)" in src
    # 读、写、恢复三条都在，否则「折叠后刷新又弹回来」
    assert 'localStorage.getItem(RAIL_COLLAPSED_STORAGE_KEY) === "1"' in src
    assert "localStorage.setItem(RAIL_COLLAPSED_STORAGE_KEY" in src
    assert re.search(r"const restoreRailCollapsed = \(\): void => \{", src), "缺少恢复函数"
    # 挂载时必须调，否则刷新后不恢复
    assert re.search(r"onMounted\(\(\) => \{\s*restoreRailCollapsed\(\)", src), (
        "onMounted 里必须先恢复左栏折叠态"
    )


def test_rail_collapse_toggle_is_accessible_and_hides_the_tree():
    src = _read(PAGE)
    # 收起按钮要能被读屏与键盘找到（图标按钮靠 aria-label + aria-expanded 表达状态）
    assert ":aria-expanded=\"!railCollapsed\"" in src
    assert "aria-controls=\"workspace-tree-rail\"" in src
    assert '@click="toggleRail"' in src
    # 收起后目录树不渲染（不是 display:none 里藏一份可聚焦的副本）
    assert re.search(r'<TeamSpaceTree\s*\n\s*v-if="!railCollapsed"', src), (
        "收起的目录树必须 v-if 移除，不能只是视觉隐藏"
    )
    # 宽度跟着变，收起后是一条窄栏
    assert "railCollapsed ? 'w-11 px-1' : 'w-[232px] px-2'" in src


def test_collapsed_rail_keeps_icon_shortcuts():
    """收起后不能变成死胡同：保留图标快捷入口，点一下就展开并跳过去。"""
    src = _read(PAGE)
    assert "const railShortcuts: RailShortcut[]" in src
    for label in ("我的目录", "我的文档", "上传目录", "回收站", "公共资源", "团队空间"):
        assert f'label: "{label}"' in src, f"收起态缺少「{label}」快捷入口"
    assert "const goFromCollapsedRail = (shortcut: RailShortcut): void => {" in src
    # 点击先展开、再跳转——否则用户点完不知道自己去哪了
    body = src.split("const goFromCollapsedRail = (shortcut: RailShortcut): void => {", 1)[1].split(
        "\n}", 1
    )[0]
    assert "railCollapsed.value = false" in body
    assert "void load(shortcut.ref)" in body
    # 图标按钮必须有无障碍名（图标本身对读屏不可见）
    assert ':aria-label="shortcut.label"' in src


# --------------------------------------------------------------------------- #
# 分组折叠
# --------------------------------------------------------------------------- #


def test_tree_groups_are_collapsible_and_persisted():
    tree = _read(TREE)
    assert "const COLLAPSED_GROUPS_STORAGE_KEY = 'workspace.tree.collapsed-groups'" in tree
    assert "const collapsedGroups = reactive<Record<TreeGroupKey, boolean>>" in tree
    # 三个分组都能切换
    for key in ("mine", "public", "team"):
        assert f"toggleGroup('{key}')" in tree, f"「{key}」分组缺少折叠开关"
    # 折叠态落到 localStorage，且存的是「已折叠组名数组」（加组时旧数据天然兼容）
    assert "localStorage.setItem(COLLAPSED_GROUPS_STORAGE_KEY, JSON.stringify(collapsed))" in tree
    assert "parsed.includes(key)" in tree
    # 挂载时恢复
    assert re.search(r"onMounted\(\(\) => \{\s*restoreCollapsedGroups\(\)", tree), (
        "树挂载时必须恢复分组折叠态"
    )


def test_collapsed_group_hides_only_its_own_children():
    tree = _read(TREE)
    for key, dom_id in (("mine", "tree-group-mine"), ("public", "tree-group-public"), ("team", "tree-group-team")):
        assert f'aria-controls="{dom_id}"' in tree, f"「{key}」分组缺少 aria-controls"
        assert f'v-show="!collapsedGroups.{key}"' in tree, f"「{key}」分组的子项没有跟随折叠"
        # 表头本身必须留下（否则收起来就没有「再展开」的入口）
        assert f":aria-expanded=\"!collapsedGroups.{key}\"" in tree
    # 折叠只隐藏子项：分组容器本身仍由「有没有条目」决定是否渲染
    assert 'v-if="showPublicGroup"' in tree
    assert 'v-if="mineLinks.length"' in tree


def test_collapse_prefs_never_break_the_page():
    """localStorage 写失败 / 坏数据不能影响导航：两处都必须 try/catch 兜住。"""
    tree = _read(TREE)
    src = _read(PAGE)
    for text, fn in (
        (tree, "function persistCollapsedGroups(): void {"),
        (tree, "function restoreCollapsedGroups(): void {"),
        (src, "const persistRailCollapsed = (): void => {"),
        (src, "const restoreRailCollapsed = (): void => {"),
    ):
        body = text.split(fn, 1)[1].split("\n}", 1)[0]
        assert "try {" in body and "catch" in body, f"{fn} 必须兜住 localStorage 异常"
