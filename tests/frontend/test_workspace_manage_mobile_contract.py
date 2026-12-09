"""契约：工作空间（/dashboard/workspace）移动端方案 A 响应式布局与触屏交互。

对应原型：`prototypes/2026-11-29-workspace-mobile.html`（方案 A）。
锁定 6 项核心改造（桌面端零回归）：
1. 顶栏瘦身：移动端隐藏重复 Hero 大卡，改用双行精简顶栏（快捷目录胶囊 + 用量 + 「+ 操作」抽屉；搜索内嵌「含子目录」+ 筛选排序抽屉 + 视图切换）+ 按需轻面包屑；
2. 触屏双行文件流：<768px 列表视图改为双行文件流（全选条 + 缩略图/图标 + 完整文件名 + 大小/时间 + 行动作抽屉），桌面端保留 5 列表格；
3. 单击直达预览：移动端列表行单击直接 `openItem(item)`，卡片视图通过 `onMobileGridFileTap` 支持 `<768px` 单击预览且不影响桌面双击；
4. 行内菜单 Bottom Sheet：`WorkspaceRowActions` 移动端渲染 `<Teleport to="body">` 全宽底部抽屉并隔离内部滚动误关；
5. 全量 Bottom Sheet 与吸底批量栏：新建/上传/最近、筛选/排序均走底部抽屉；批量操作栏在移动端吸底并适配 iOS 安全区；
6. 锁宽防横滑：外层与滚动容器均含 `overflow-x-hidden`。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "frontend/src/views/WorkspaceManage.vue"
ROW_ACTIONS = ROOT / "frontend/src/components/workspace/WorkspaceRowActions.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_workspace_mobile_compact_header_and_sheets():
    src = _read(PAGE)
    # 外层补移动端边距并锁横向防晃屏
    assert "overflow-x-hidden px-3 pt-2.5 sm:gap-3 sm:px-0 sm:pt-0" in src
    # 桌面端 Hero 大卡在移动端隐藏
    assert "hero-surface relative z-20 hidden rounded-2xl border border-gray-200/80 p-4 shadow-sm sm:p-5 md:block" in src
    # 移动端双行顶栏与 Bottom Sheet 状态（移动端顶栏隐藏用量角标，释放目录胶囊空间）
    assert "mobileAddSheetOpen" in src
    assert "mobileFilterSheetOpen" in src
    assert "openMobileAddSheet" in src
    assert "hasMobileFilterOrSort" in src
    assert "← 上一级" in src
    mobile_header = src.split("<!-- 移动端（<768px）方案 A 精简双行顶栏")[1].split("<!-- 桌面端（md 及以上）标题卡")[0]
    assert "usageStats" not in mobile_header


def test_workspace_mobile_file_rows_and_single_tap_preview():
    src = _read(PAGE)
    # 桌面 5 列表格仅 md 及以上显示
    assert '<table class="hidden w-full border-collapse text-sm md:table">' in src
    # 移动端双行文件流与全选条（回收站文件拦截直接预览并提示走右侧 ⋮）
    assert 'key="`m-row-${item.path}`"' in src
    assert "全选本页" in src
    assert "const onMobileListItemTap = (item: FsItem) => {" in src
    assert '@click="onMobileListItemTap(item)"' in src
    # 卡片视图通过 onMobileGridFileTap 仅在 <768px 支持单击文件预览，不破坏桌面双击契约
    assert "const onMobileGridFileTap = (item: FsItem) => {" in src
    assert '@click="onMobileGridFileTap(item)"' in src
    assert '@click="item.is_dir ? navigate(item.path) : undefined"' in src
    assert "回收站文件请点击右侧 ⋮ 选择还原或彻底删除" in src


def test_workspace_mobile_sticky_batch_dock_and_row_actions_sheet():
    src = _read(PAGE)
    # 吸底批量操作栏（覆盖常规目录与回收站，适配安全区）
    assert "fixed bottom-3 left-3 right-3 z-[70] mb-[env(safe-area-inset-bottom)]" in src
    assert "pb-[calc(1rem+env(safe-area-inset-bottom))]" in src

    row_src = _read(ROW_ACTIONS)
    # 桌面浮层与移动端 Bottom Sheet 双态互斥
    assert "hidden md:block fixed z-[1200]" in row_src
    # 宽度来自共享样式常量（与聊天抽屉的行菜单同一份，见 workspaceActionMenuStyles）
    assert "ACTION_MENU_WIDTH_CLASS" in row_src
    assert "ACTION_MENU_PANEL_CLASS" in row_src
    assert "fixed inset-0 z-[1200] flex items-end bg-gray-900/45 backdrop-blur-[1px] md:hidden" in row_src
    assert "mobileSheetRef" in row_src
    assert "const onWindowScroll = (event: Event) => {" in row_src
    assert "window.innerWidth < 768" in row_src
