"""智能体中心（/dashboard/agent-management）移动端方案 A 响应式布局契约测试。

覆盖：
1. AgentManagement 主视图外壳留白、640–767px 保留「显示指引」、移动端紧凑筛选图标与
   AgentMobileFilterSheet（不重复主视图 v-model，刷新不立即卸载）、AgentCreateButton mobile-sheet、
   卡片 40px 触控区与「⋯」全宽分组 Bottom Sheet、引用计数 useBodyScrollLock + overscroll-contain、
   编辑智能体弹窗 mobile-sheet、跨断点与冒泡 Escape 状态复位；
2. AgentVersionsDrawer 移动端去 pl-10 全屏显示、单返回按钮、活跃版本卡 40px 3+1 等宽触控栏、
   更多操作 Bottom Sheet（引用计数滚动锁 + 按 isOpen 挂卸 Escape 监听）、归档历史防挤压；
3. AgentVersionEditorDrawer 移动端两行吸底安全区 Footer（flex-auto 防 375px 提前折行）与主题预览 mobile-sheet；
4. AgentShareReceivedPanel / AgentShareSentPanel 等宽触控按钮；
5. AgentSystemReviewDrawer 移动端详情返回可读文案、窄屏元数据列宽与底部安全区。
"""
from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
AGENT_VIEW = ROOT / "frontend/src/views/AgentManagement.vue"
MOBILE_FILTER_SHEET = ROOT / "frontend/src/components/agent/AgentMobileFilterSheet.vue"
CREATE_BUTTON = ROOT / "frontend/src/components/agent/AgentCreateButton.vue"
BODY_SCROLL_LOCK = ROOT / "frontend/src/composables/useBodyScrollLock.ts"
VERSIONS_DRAWER = ROOT / "frontend/src/components/agent/AgentVersionsDrawer.vue"
EDITOR_DRAWER = ROOT / "frontend/src/components/agent/AgentVersionEditorDrawer.vue"
SHARE_RECEIVED = ROOT / "frontend/src/components/agent/AgentShareReceivedPanel.vue"
SHARE_SENT = ROOT / "frontend/src/components/agent/AgentShareSentPanel.vue"
REVIEW_DRAWER = ROOT / "frontend/src/components/agent/AgentSystemReviewDrawer.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_agent_management_mobile_shell_and_bottom_sheets():
    src = _read(AGENT_VIEW)
    # 根容器移动端留白（桌面仍 p-0）
    assert "space-y-3 px-3 py-2.5 sm:space-y-5 sm:p-0" in src
    # 守住既有 header 状态胶囊、大标题与页头动作区契约锚点
    assert 'class="flex flex-wrap items-center gap-x-2.5 gap-y-1"' in src
    assert 'class="shrink-0 whitespace-nowrap text-xl font-bold text-gray-900 sm:text-2xl"' in src
    assert 'class="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-4"' in src
    assert 'class="flex flex-wrap items-center gap-1.5 sm:shrink-0 sm:flex-nowrap sm:gap-2"' in src
    # 页头动作区按 <640px 隐藏，避免 640–767px 把「显示指引 / 收起指引」一起藏掉
    assert ":class=\"windowWidth < 640 ? 'hidden' : ''\"" in src

    # 移动端筛选抽屉与卡片动作表状态、引用计数滚动锁与复位
    for token in (
        "AgentMobileFilterSheet",
        "mobileFilterSheetOpen",
        "activeMobileMenuAgent",
        "anyMobileSheetOpen",
        "useBodyScrollLock(anyMobileSheetOpen)",
        "resetMobileOverlays",
        "openMobileFilterSheet",
        "handleAgentPageKeydown",
        "runMobileCardAction",
        "overscroll-contain",
        'aria-labelledby="agent-card-menu-sheet-title"',
        'id="agent-card-menu-sheet-title"',
    ):
        assert token in src, f"AgentManagement 缺少 {token}"

    # 冒泡阶段 Escape 监听必须检查 event.defaultPrevented，避免抢占 ConfirmModal
    assert "if (event.key !== 'Escape' || event.defaultPrevented) return" in src
    # 卡片桌面浮层仅非移动端渲染，移动端走 Teleport Bottom Sheet；触控热区 40×40px
    assert "openCardMenuId === agent.id && !isMobile" in src
    assert 'v-if="activeMobileMenuAgent && isMobile"' in src
    assert "min-h-[40px] min-w-[40px]" in src
    # 搜索行移动端保留 AgentCreateButton 组件并启用 mobile-sheet
    assert '<AgentCreateButton\n        v-if="isMobile"\n        mobile-sheet' in src
    # 编辑智能体弹窗启用 mobile-sheet
    assert "mobile-sheet" in src


def test_shared_body_scroll_lock_and_mobile_sheets():
    lock_src = _read(BODY_SCROLL_LOCK)
    assert "let activeLocks = 0" in lock_src
    assert "let savedOverflow: string | null = null" in lock_src
    assert "onUnmounted" in lock_src

    filter_sheet = _read(MOBILE_FILTER_SHEET)
    assert '<Teleport to="body">' in filter_sheet
    assert 'aria-labelledby="agent-mobile-filter-sheet-title"' in filter_sheet
    assert 'id="agent-mobile-filter-sheet-title"' in filter_sheet
    assert "overscroll-contain" in filter_sheet
    assert "env(safe-area-inset-bottom)" in filter_sheet
    # 刷新列表不立即关闭 Sheet，确保用户能看到 loading 状态与实时匹配数变化
    assert "@click=\"emit('refresh')\"" in filter_sheet
    assert "@click=\"emit('close'); emit('refresh')\"" not in filter_sheet
    assert "export interface" not in filter_sheet
    for label in ("状态", "类型", "引擎", "就绪度", "来源", "权属人", "专家团主专家", "子专家", "所属团", "刷新列表"):
        assert label in filter_sheet, f"AgentMobileFilterSheet 缺少 {label}"

    create_btn = _read(CREATE_BUTTON)
    assert "mobileSheet?: boolean" in create_btn
    assert '<Teleport to="body">' in create_btn
    assert 'aria-labelledby="agent-create-sheet-title"' in create_btn
    assert 'id="agent-create-sheet-title"' in create_btn
    assert "useBodyScrollLock" in create_btn
    assert "() => props.mobileSheet" in create_btn
    assert "if (event.key !== 'Escape' || event.defaultPrevented) return" in create_btn
    assert "env(safe-area-inset-bottom)" in create_btn


def test_agent_versions_drawer_mobile_full_width_and_touch_bar():
    src = _read(VERSIONS_DRAWER)
    # 移动端去 pl-10 全屏铺满，桌面端保留 sm:pl-10 与 sm:max-w-md
    assert "pl-0 sm:pl-10" in src
    assert "w-screen max-w-full sm:max-w-md" in src
    # 移动端清晰返回按钮，且右上角 ✕ 仅桌面显示避免重复
    assert 'aria-label="返回列表"' in src
    assert "<span>返回</span>" in src
    assert "hidden sm:flex ml-2 h-7 items-center shrink-0" in src
    # 桌面端竖排动作保留并隐藏于移动端；移动端改 40px 3+1 等宽触控栏 + Bottom Sheet
    assert "hidden sm:flex flex-col space-y-2 ml-4 flex-shrink-0" in src
    assert "min-h-[40px]" in src
    assert "w-10 h-10" in src
    for token in (
        "mobileVersionMenu",
        "openMobileVersionMenu",
        "closeMobileVersionMenu",
        "runMobileVersionAction",
        "handleVersionDrawerKeydown",
        "setKeydownListening",
        "handleDesktopBreakpointChange",
        "useBodyScrollLock",
        "overscroll-contain",
        'aria-labelledby="agent-version-menu-sheet-title"',
        'id="agent-version-menu-sheet-title"',
    ):
        assert token in src, f"AgentVersionsDrawer 缺少 {token}"
    assert "if (event.key !== 'Escape' || event.defaultPrevented) return" in src
    assert "env(safe-area-inset-bottom)" in src
    # 归档版本移动端改上下布局防挤压
    assert "flex-col" in src and "sm:flex-row" in src


def test_agent_version_editor_drawer_mobile_two_row_safe_footer():
    src = _read(EDITOR_DRAWER)
    footer = src[src.index("<!-- Footer") : src.index("</Teleport>", src.index("<!-- Footer"))]
    # 移动端两行吸底安全区 Footer + flex-auto 防止 375px 提前折行（按关键语义 token 断言，避免整串脆弱匹配）
    for token in (
        "pb-[max(0.75rem,env(safe-area-inset-bottom))]",
        "flex-col",
        "sm:flex-row",
        "flex-wrap",
        "sm:flex-nowrap",
        "flex-auto sm:flex-none",
    ):
        assert token in footer, f"AgentVersionEditorDrawer Footer 缺少 {token}"
    # 头部/正文收紧移动端内边距
    assert "px-3.5 py-3 sm:px-6 sm:py-4" in src
    assert "px-3.5 py-4 sm:px-6 sm:py-5 version-editor-body" in src
    # 推荐排版预览 Modal 启用 mobile-sheet
    assert "mobile-sheet" in src


def test_agent_shares_and_system_review_mobile_polish():
    received = _read(SHARE_RECEIVED)
    for token in ("w-full", "sm:w-auto", "flex-1 sm:flex-none"):
        assert token in received, f"AgentShareReceivedPanel 缺少 {token}"

    sent = _read(SHARE_SENT)
    assert "w-full sm:w-auto" in sent

    review = _read(REVIEW_DRAWER)
    assert 'aria-label="返回待审列表"' in review
    assert "<span>返回</span>" in review
    assert "grid-cols-[72px_1fr] sm:grid-cols-[88px_1fr]" in review
    assert "pb-[max(0.75rem,env(safe-area-inset-bottom))]" in review
