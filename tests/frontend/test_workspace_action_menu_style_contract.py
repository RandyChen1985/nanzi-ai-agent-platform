"""工作空间行操作菜单的样式单一来源契约。

## 需求来源（用户截图）

聊天里「浏览工作空间」抽屉的 `⋯` 菜单与工作空间页的 `⋯` 菜单，条目一样、样式两样：
抽屉那份是**粗体 + 40px 行高 + 被长文案撑宽的浮动面板 + ring**，工作空间页那份是
**12px 常规字 + 约 28px 紧凑行 + 固定 11rem 宽**。同一个文件在两处点开像是两个产品。

## 根因

同一个菜单有两套**交互**实现（工作空间页跟随按钮、抽屉按锚点坐标），但它们**视觉**
本应共用一份样式，实际却各自写了一份 class，于是必然漂移。

## 本次做法

样式抽到 `frontend/src/utils/workspaceActionMenuStyles.ts`，三处菜单（工作空间页
`WorkspaceRowActions.vue` 的桌面浮层、抽屉 `WorkspaceActionMenu.vue`、抽屉里团队空间
那套内联菜单）都引用同一份常量；团队菜单的定位宽度常量（`TEAM_MENU_WIDTH`）必须与
`w-44` 一致，否则右对齐会溢出视口。

断言方式：源码级「引用共享常量 + 不许再各写一份」。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STYLES = ROOT / "frontend/src/utils/workspaceActionMenuStyles.ts"
ROW_ACTIONS = ROOT / "frontend/src/components/workspace/WorkspaceRowActions.vue"
DRAWER_MENU = ROOT / "frontend/src/components/embed/WorkspaceActionMenu.vue"
DRAWER = ROOT / "frontend/src/components/embed/WorkspaceBrowserDrawer.vue"

SHARED_IMPORTS = (
    "ACTION_MENU_PANEL_CLASS",
    "ACTION_MENU_WIDTH_CLASS",
    "ACTION_MENU_ITEM_CLASS",
    "ACTION_MENU_ITEM_TONE_CLASS",
    "ACTION_MENU_SEPARATOR_CLASS",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_styles_module_is_the_single_source_of_the_menu_panel():
    source = _read(STYLES)

    for name in SHARED_IMPORTS + ("ACTION_MENU_HEADER_CLASS",):
        assert f"export const {name}" in source, f"缺少共享常量 {name}"

    # 面板口径以工作空间页为准：紧凑行 + 固定宽度 + gray-800 深色底
    assert "rounded-xl border border-gray-200 bg-white py-1 shadow-xl" in source
    assert "w-44" in source
    assert "dark:bg-gray-800" in source
    # 抽屉旧样式里的这些都不该回到面板上：它们是「两套观感」的直接来源
    assert "font-bold" not in _panel_block(source), "面板不应整块加粗（只有表头项加粗）"
    assert "min-w-[11rem]" not in source
    assert "ring-1 ring-black/5" not in source


def _panel_block(source: str) -> str:
    return source.split("export const ACTION_MENU_PANEL_CLASS =", 1)[1].split("\n\n", 1)[0]


def test_all_three_menus_import_the_shared_styles():
    row_src = _read(ROW_ACTIONS)
    menu_src = _read(DRAWER_MENU)
    drawer_src = _read(DRAWER)

    for source, label in ((row_src, "工作空间页"), (menu_src, "抽屉菜单"), (drawer_src, "抽屉团队菜单")):
        assert "from \"@/utils/workspaceActionMenuStyles\"" in source or \
            "from '@/utils/workspaceActionMenuStyles'" in source, f"{label}未引用共享样式"
        assert "ACTION_MENU_PANEL_CLASS" in source, f"{label}未使用共享面板样式"
        assert "ACTION_MENU_ITEM_CLASS" in source, f"{label}未使用共享条目样式"


def test_menus_no_longer_hand_write_their_own_panel_or_rows():
    """不许再各写一份——这正是上次漂移的成因。"""
    row_src = _read(ROW_ACTIONS)
    drawer_src = _read(DRAWER)

    # 工作空间页：桌面浮层不再手写宽度与面板底色
    assert "hidden md:block fixed z-[1200] w-44" not in row_src

    # 抽屉团队菜单：不再用 152px 的独立宽度与手写行样式
    assert "w-[152px]" not in drawer_src
    assert "const TEAM_MENU_WIDTH = 176" in drawer_src, "定位宽度必须与 w-44（176px）对齐"
    assert ":class=\"[ACTION_MENU_ITEM_CLASS, ACTION_MENU_ITEM_TONE_CLASS.normal]\"" in drawer_src


def test_drawer_menu_keeps_only_its_own_responsibilities():
    """抽屉菜单与工作空间页的差异只允许剩下「锚点定位 / 限高 / 移动端触控热区」。"""
    source = _read(DRAWER_MENU)

    assert "position.left" in source and "position.top" in source
    assert "maxHeight" in source
    assert "min-h-[40px] md:min-h-0" in source
    # 键盘可达性与外点关闭不能因为改样式被丢掉
    assert "@keydown.esc" in source
    assert "@keydown.down" in source
    assert "document.addEventListener('mousedown'" in source
