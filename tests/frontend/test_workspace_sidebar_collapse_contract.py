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
    for label in ("我的目录", "我的文档", "我的项目", "上传目录", "回收站", "公共资源", "团队空间"):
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


# --------------------------------------------------------------------------- #
# 导航图标用 SVG（heroicons），不再用 emoji
# --------------------------------------------------------------------------- #

TREE_ICON = ROOT / "frontend" / "src" / "components" / "workspace" / "WorkspaceTreeIcon.vue"


def test_tree_icons_are_svg_components_not_emoji():
    """左栏导航图标必须是 heroicons SVG 组件。

    emoji 在不同系统/字体里形状、大小、基线都不一样（macOS 彩色贴纸、Windows 另一套），
    也无法跟随 `currentColor` 变色——选中态只能靠文字颜色表达。目录树与左栏收起后的
    窄条共用同一个组件，两处图标才不会走样。
    """
    icon = _read(TREE_ICON)
    assert "from \"@heroicons/vue/24/outline\"" in icon
    assert "<component :is=\"iconComponent\"" in icon
    for name in ("folder", "document", "upload", "trash", "public", "team"):
        assert f'{name}:' in icon, f"缺少语义图标「{name}」"

    tree = _read(TREE)
    view = _read(PAGE)
    # 树里五类导航（我的四项 + 公共资源条目 + 团队空间行 + 团队子目录）都走组件
    assert tree.count("<WorkspaceTreeIcon") >= 4
    assert "icon: 'folder'" in tree and "icon: 'document'" in tree
    assert "icon: 'upload'" in tree and "icon: 'trash'" in tree
    assert "icon: 'public'" in tree
    assert '<WorkspaceTreeIcon name="team"' in tree
    # 左栏收起后的窄条同一份图标
    assert '<WorkspaceTreeIcon :name="shortcut.icon" />' in view
    for key, name in (
        ("mine", "folder"),
        ("docs", "document"),
        ("uploads", "upload"),
        ("trash", "trash"),
        ("public", "public"),
        ("team", "team"),
    ):
        assert f'key: "{key}"' in view and f'icon: "{name}"' in view, f"窄条「{key}」的图标名不对"

    # 导航区不得再有 emoji 图标。只查**导航区**：
    # `TeamSpaceTree.vue` 全文件（它整份都是导航），以及页面里窄条快捷入口那一段——
    # 工具栏的「上传文件夹 / 新建文件」按钮仍用 emoji，那是动作按钮，不在本次范围。
    for emoji in ("📁", "📄", "⬆", "🗑", "📚", "🗂"):
        assert f'>{emoji}<' not in tree, f"目录树里仍有 emoji 图标 {emoji}"
    rail_block = view.split('v-for="shortcut in railShortcuts"', 1)[1].split("</button>", 1)[0]
    for emoji in ("📁", "📄", "⬆", "🗑", "📚", "🗂"):
        assert emoji not in rail_block, f"左栏窄条里仍有 emoji 图标 {emoji}"


def test_team_group_shows_a_count_badge():
    """「团队空间」标题带计数：用户要能一眼看出自己有几个空间，不用数。"""
    tree = _read(TREE)
    assert ':title="`共 ${spaces.length} 个团队空间`"' in tree
    assert "{{ spaces.length }}" in tree
    # 0 个时不显示「0」——空态下面已经有「还没有可访问的团队空间」文案
    badge = tree.split(':title="`共 ${spaces.length} 个团队空间`"', 1)[0].rsplit("<span", 1)[1]
    assert 'v-if="spaces.length"' in badge


def test_action_menus_use_svg_icons_not_emoji():
    """菜单动作图标同样必须是 SVG。

    和导航图标不同，动作图标是**按动作 key** 映射的：`entry.icon` 的类型是字面量联合
    `WorkspaceActionIconName`，漏登记或写错名字会被 `vue-tsc` 直接拦下来（改这轮时
    它一次性列出了全部漏网处）。危险项（删除/永久删除）还能靠 `currentColor`
    跟文字一起变红——emoji 做不到。
    """
    icons = _read(ROOT / "frontend" / "src" / "utils" / "workspaceActionIcons.ts")
    assert "from \"@heroicons/vue/24/outline\"" in icons
    assert "export function resolveActionIcon" in icons
    for name in (
        "open-dir",
        "preview",
        "download",
        "rename",
        "delete",
        "restore",
        "purge",
        "copy-path",
        "share",
        "mount",
        "extract",
        "create-file",
        "create-dir",
        "upload",
        "grant",
        "grant-directory",
    ):
        # 合法标识符（preview / delete…）不必加引号，带连字符的必须加
        assert f'"{name}":' in icons or f"{name}:" in icons, f"动作图标缺少映射「{name}」"

    entries = _read(ROOT / "frontend" / "src" / "utils" / "workspaceActionEntries.ts")
    # icon 字段是语义名联合类型，不是任意 string
    assert "icon: WorkspaceActionIconName" in entries
    # 条目里不得再出现 emoji 图标
    for emoji in ("📂", "📄", "📁", "⬆", "🗑", "♻", "👁", "📋", "🔗", "✏", "📎", "🗜", "🔒", "🗂", "⬇"):
        assert f"'{emoji}" not in entries, f"动作条目里仍有 emoji 图标 {emoji}"

    # 四个渲染点都走组件
    for path in (
        ROOT / "frontend" / "src" / "components" / "workspace" / "WorkspaceRowActions.vue",
        ROOT / "frontend" / "src" / "components" / "workspace" / "TeamSpaceTree.vue",
        ROOT / "frontend" / "src" / "components" / "embed" / "WorkspaceActionMenu.vue",
        PAGE,
    ):
        text = _read(path)
        assert "{{ entry.icon }}" not in text, f"{path.name} 仍在直接渲染 entry.icon 文本"
        assert "<WorkspaceActionIcon" in text, f"{path.name} 没接 WorkspaceActionIcon"


def test_quick_nav_has_a_team_space_chip_with_count():
    """顶部快捷导航要有「团队空间」入口，并带计数。

    左栏虽然有完整的团队空间树，但顶部那排 chips 是「我在哪、还能去哪」的快捷方式；
    少了团队空间，用户在有团队空间的情况下会觉得那一排缺了一块（也是这次用户反馈）。
    有多个空间时 chip 只能指向其中一个，所以必须带计数——否则用户会以为只有那一个。
    """
    src = _read(PAGE)
    # 有空间才出现
    assert 'if (space) {\n    links.push({\n      key: "team",' in src
    # 目标：优先当前所在空间，其次第一个
    assert (
        'teamSpaces.value.find((item) => item.id === activeSpaceId.value) ?? teamSpaces.value[0]'
        in src
    )
    # 带计数 + 指向 team/<id>（不是 slug）
    assert "count: teamSpaces.value.length" in src
    assert "ref: `team/${space.id}`" in src
    # 计数徽标：桌面快捷 chip 与移动端「我的」Sheet 行都读同一个 link.count
    assert src.count('v-else-if="link.count"') >= 2
    assert ':title="`共 ${link.count} 个团队空间`"' in src
