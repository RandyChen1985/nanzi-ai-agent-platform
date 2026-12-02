"""MCP 工具集（/dashboard/mcp）移动端方案 A 响应式布局契约测试。

覆盖：
1. McpManagement 外壳留白、独立页隐藏重复 h1、Scope Tab 紧凑化；
2. McpCallSummary 移动端默认折叠为 1 行摘要条（不破坏初始 collapsed=ref(false) 契约）；
3. McpServerRegistry 取消 52vh 硬锁、移动端 1 行工具栏 + 筛选/添加/卡片/详情更多 4 个 Teleport Bottom Sheet、
   待办预警横滑条、详情返回条 + 同步 + 更多、工具 2 格等宽文字按钮 + 参数折叠 + 吸底安全区批量条、跨断点状态复位；
4. McpToolTester 3 处复制按钮触屏常显 + Teleport + 安全区底栏；
5. McpAuditLogTab & McpServerLogModal 移动端 1 行 4 列紧凑指标条与单行筛选；
6. McpDefinitionChangesTab 移动端原生卡片流替代 890px 宽表 + McpDefinitionChangeDetail 上下双块 Diff；
7. ReceivedMcpSharesPanel / SentMcpSharesPanel / PlatformMcpCredentialPanel 移动端防挤压布局。
"""
from __future__ import annotations

from pathlib import Path
import re

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
MCP_VIEW = ROOT / "frontend/src/views/McpManagement.vue"
REGISTRY = ROOT / "frontend/src/components/system/McpServerRegistry.vue"
CALL_SUMMARY = ROOT / "frontend/src/components/mcp/McpCallSummary.vue"
TESTER = ROOT / "frontend/src/components/system/McpToolTester.vue"
AUDIT_TAB = ROOT / "frontend/src/components/mcp/McpAuditLogTab.vue"
LOG_MODAL = ROOT / "frontend/src/components/system/McpServerLogModal.vue"
AGENTS_DRAWER = ROOT / "frontend/src/components/system/McpServerAgentsDrawer.vue"
CHANGES_TAB = ROOT / "frontend/src/components/mcp/McpDefinitionChangesTab.vue"
CHANGES_DRAWER = ROOT / "frontend/src/components/mcp/McpDefinitionChangesDrawer.vue"
CHANGE_DETAIL = ROOT / "frontend/src/components/mcp/McpDefinitionChangeDetail.vue"
RECEIVED_SHARES = ROOT / "frontend/src/components/mcp/ReceivedMcpSharesPanel.vue"
SENT_SHARES = ROOT / "frontend/src/components/mcp/SentMcpSharesPanel.vue"
PLATFORM_CRED = ROOT / "frontend/src/components/mcp/PlatformMcpCredentialPanel.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_mcp_shell_and_call_summary_mobile_compact():
    view = _read(MCP_VIEW)
    assert "px-3 pt-2.5 sm:px-0 sm:pt-0" in view
    # 静态 class 必须保持 "flex flex-col space-y-4"（服务台一致性契约按整串匹配），
    # 手机端收紧只能走 :class 绑定
    assert 'class="flex flex-col space-y-4"' in view
    assert "'max-md:space-y-2.5'" in view

    summary = _read(CALL_SUMMARY)
    assert "const collapsed = ref(false)" in summary
    assert "window.matchMedia?.('(max-width: 767px)').matches" in summary
    assert "collapsed.value = true" in summary
    # 跨断点必须跟随：只在挂载时判一次会让窄屏一直停在单行、宽屏反过来卡在折叠态
    assert "addEventListener?.('change', handlePhoneBreakpoint)" in summary
    assert "removeEventListener?.('change', handlePhoneBreakpoint)" in summary
    # 接口未返回/失败时折叠摘要不能误显示成 100%
    assert "summary?.success_rate ?? 100" not in summary
    assert "summary?.success_rate != null ? `${summary.success_rate}%` : '—'" in summary


def test_mcp_shell_hides_header_entirely_on_mobile_by_product_decision():
    """独立页在手机端整块隐藏 header（产品口径，不是遗漏）。

    手机顶栏已展示页面名，重复大标题只占首屏高度；`?` 设计规范与「显示指引」因此只在
    桌面端可达——流程指引横幅关掉后要恢复请在桌面操作。个人中心复用（personalOnly）
    时 header 始终显示，且保留自己的标题字号。
    """
    view = _read(MCP_VIEW)
    assert ":class=\"personalOnly ? 'flex' : 'hidden md:flex'\"" in view
    assert ":class=\"personalOnly ? 'text-lg sm:text-xl' : 'text-xl sm:text-2xl'\"" in view
    # 入口随 header 一起隐藏即可，不要为手机端另留一份重复入口
    assert '@click="showHelp = true"' in view
    assert '@click="restoreMcpFlowGuide"' in view


def test_mcp_registry_mobile_plan_a_sheets_and_detail_controls():
    src = _read(REGISTRY)
    # 取消 52vh 硬锁，移动端列表吃满剩余视口
    assert "max-h-[min(52vh,28rem)]" not in src
    # 移动端筛选 / 添加 / 详情更多 + 跨断点复位
    for token in (
        "mobileFilterSheetOpen",
        "mobileAddSheetOpen",
        "mobileDetailMoreOpen",
        "resetMobileOverlays",
        "handleBreakpointChange",
        "toggleToolParamsExpanded",
        "openMobileFilterSheet",
        "openMobileAddSheet",
        "openMobileDetailMore",
    ):
        assert token in src, f"McpServerRegistry 缺少 {token}"

    # 详情移动端返回条 + 工具底部 2 格等宽文字按钮
    assert "<span>服务列表</span>" in src
    assert "<span>在线测试</span>" in src
    assert "{{ tool.is_published ? '下线工具' : '发布工具' }}" in src
    assert "env(safe-area-inset-bottom)" in src
    # 写入口权限收口与只读待办过滤 + 防锁死出口
    assert 'v-if="mobileAddSheetOpen && canSave"' in src
    assert 'v-if="mobileDetailMoreOpen && selectedServer && canSave"' in src
    assert "const mobileTodoCounts = computed(" in src
    assert 'v-if="mobileTodoCounts.length > 0 || todoFilter"' in src
    assert 'v-if="todoFilter && !mobileTodoCounts.some((item) => item.key === todoFilter)"' in src

    # Bottom Sheet：锁 body 滚动（含手机端卡片 ⋯ 菜单）+ 每个 dialog 都有 aria-labelledby 与焦点面板 id
    assert "const anyMobileSheetOpen = computed(" in src
    assert "(Boolean(actionMenu.value) && isPhoneViewport.value)" in src
    assert 'id="mcp-action-sheet-panel"' in src
    assert "document.body.style.overflow = 'hidden'" in src
    assert "releaseBodyScrollLock()" in src
    for title_id in (
        "mcp-action-sheet-title",
        "mcp-filter-sheet-title",
        "mcp-add-sheet-title",
        "mcp-detail-more-sheet-title",
    ):
        assert f'aria-labelledby="{title_id}"' in src
        assert f'id="{title_id}"' in src
    # 卡片「⋯」在手机上必须给出足够大的热区（桌面常驻图标在 <lg 全部隐藏，它是唯一入口）
    assert "rounded p-2.5 text-gray-400 transition-all" in src


def test_mcp_tool_tester_copy_buttons_visible_on_touch():
    src = _read(TESTER)
    assert "<Teleport to=\"body\">" in src
    # 3 处复制按钮均需各自具备移动端常显 `opacity-100` 与桌面隐藏 `md:opacity-0`（不可被单按钮凑数）
    for group in ("curl", "request", "result"):
        match = re.search(
            rf'class="[^"]*md:group-hover/{group}:opacity-100[^"]*"',
            src,
        )
        assert match is not None, f"缺少 {group} 复制按钮的 hover 显隐类"
        tokens = set(match.group(0).split('class="', 1)[1].rstrip('"').split())
        assert "opacity-100" in tokens, f"{group} 复制按钮缺少触屏常显 opacity-100"
        assert "md:opacity-0" in tokens, f"{group} 复制按钮缺少桌面隐藏 md:opacity-0"
    assert "env(safe-area-inset-bottom)" in src
    assert "handleTesterKeydown" in src
    assert "event.preventDefault()" in src


def test_mcp_logs_compact_metrics_and_modal_mobile_filters():
    audit = _read(AUDIT_TAB)
    assert "grid shrink-0 grid-cols-4 divide-x" in audit
    assert "hidden md:grid md:grid-cols-4" in audit

    modal = _read(LOG_MODAL)
    assert "const mobileFiltersOpen = ref(false)" in modal
    # 防止 immediate watch 早于 ref 声明触发 TDZ
    assert modal.index("const mobileFiltersOpen = ref(false)") < modal.index("mobileFiltersOpen.value = false")
    assert "grid shrink-0 grid-cols-4 divide-x" in modal
    assert "h-[92dvh]" in modal
    assert "env(safe-area-inset-bottom)" in modal
    assert "MCP 出站调用日志与链路审计" in modal

    agents = _read(AGENTS_DRAWER)
    assert "<Teleport to=\"body\">" in agents


def test_mcp_definition_changes_mobile_cards_and_stacked_diff():
    tab = _read(CHANGES_TAB)
    assert "grid shrink-0 grid-cols-4 divide-x" in tab
    assert "hidden shrink-0 items-center gap-2.5 border-b border-gray-200 bg-gray-50 px-3.5 py-2 text-[10px] font-bold uppercase tracking-wider text-gray-500 md:grid" in tab
    assert "flex cursor-pointer items-start gap-2.5 px-3 py-2.5 transition-colors md:hidden" in tab
    # 桌面筛选行：pills 组用 md:contents 直接参与外层 flex（display:contents 用在 flex item 上合法），
    # 第二轮筛选组用 md:flex-1 吃掉剩余宽度，否则「共 N 条记录」的 ml-auto 无处可推。
    assert '<div class="flex items-center gap-2 md:contents">' in tab
    assert 'aria-label="刷新变更记录"' in tab
    assert "md:flex md:flex-1" in tab
    assert '<span class="ml-auto text-[11px] text-gray-400">' in tab

    drawer = _read(CHANGES_DRAWER)
    assert "<Teleport to=\"body\">" in drawer
    assert "env(safe-area-inset-bottom)" in drawer
    assert "handleDrawerKeydown" in drawer

    detail = _read(CHANGE_DETAIL)
    assert "hidden w-full text-[11px] md:table" in detail
    assert "space-y-1.5 text-[11px] md:hidden" in detail


def test_mcp_shares_and_platform_credentials_mobile_layout():
    received = _read(RECEIVED_SHARES)
    assert "flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between" in received
    assert "grid grid-cols-2 gap-2 sm:contents" in received

    sent = _read(SENT_SHARES)
    assert "flex-nowrap items-center gap-1.5 overflow-x-auto" in sent

    cred = _read(PLATFORM_CRED)
    assert "const mobileGuideOpen = ref(false)" in cred
    assert "grid w-full grid-cols-[1fr_auto]" in cred
