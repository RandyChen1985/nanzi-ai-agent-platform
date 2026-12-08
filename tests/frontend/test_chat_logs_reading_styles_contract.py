"""聊天日志排版样式选择弹层与导出/按样式打印契约。

锁住四条关键边界：
1. 桌面端专属：排版按钮与主题样式只作用于桌面端（`hidden md:block` / `@media (min-width: 768px), print`），
   不占用移动端空间；
2. 零污染隔离：排版样式表仅由 `ChatLogs.vue` 引入并限定在 `.chat-log-reading-area` 内，
   `EmbedChat.vue` / `AgentDebug.vue` 绝不引用；
3. 导出下拉与按样式打印：详情头改为「导出」下拉（导出 Markdown + 打印），打印通过
   `body.chat-logs-printing` 隔离，不干扰平台其它页面的原生打印；
4. 偏好持久化与非法值回落：通过 Node 真转译运行 `chatLogReadingStyle.ts` 验证。
"""

import json
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CHAT_LOGS = ROOT / "frontend/src/views/ChatLogs.vue"
STYLE_POPOVER = ROOT / "frontend/src/components/chat/ChatLogStylePopover.vue"
STYLE_TS = ROOT / "frontend/src/utils/chatLogReadingStyle.ts"
STYLE_CSS = ROOT / "frontend/src/styles/chatLogReadingThemes.css"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
AGENT_DEBUG = ROOT / "frontend/src/views/AgentDebug.vue"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_reading_styles_are_isolated_from_ai_chat_pages():
    """排版主题严禁污染 AI 聊天页与智能体调试页。"""
    assert "chatLogReadingThemes.css" in _read(CHAT_LOGS)
    assert "chatLogReadingThemes.css" not in _read(EMBED_CHAT)
    assert "chatLogReadingThemes.css" not in _read(AGENT_DEBUG)
    assert "ChatLogStylePopover" not in _read(EMBED_CHAT)

    css = _read(STYLE_CSS)
    # 桌面端 + 打印生效，移动端不介入
    assert "@media (min-width: 768px), print" in css
    # 打印规则必须挂在 body.chat-logs-printing 下，避免影响其它页面打印
    assert "body.chat-logs-printing" in css
    assert "html:has(body.chat-logs-printing)" in css
    # 字号切换必须覆盖 messageMarkdownHost 的固定 14px，否则 AI 回复正文不变
    assert ".chat-log-message-host .markdown-body" in css
    # 打印态必须解除桌面宽表 min-width:680px 与横向滚动，且不对整轮设 avoid-page 避免长回复留大白页
    assert "min-width: 0 !important;" in css
    assert "overflow: visible !important;" in css
    assert "break-inside: avoid-page;" not in css
    # 纯净阅读与打印净化规则：支持隐藏轮次序号分隔带与隐藏选中轮次高亮外框（含默认主题蓝标清零与轮次间距统一）
    assert ".chat-log-reading-area.chat-log-hide-turn-divider .chat-log-turn-divider" in css
    assert ".chat-log-reading-area.chat-log-hide-turn-highlight .chat-log-turn-article" in css
    assert ".chat-log-reading-area[data-reading-style='default'].chat-log-hide-turn-highlight .chat-log-turn-badge" in css
    assert "body.chat-logs-printing .chat-log-reading-area[data-reading-style='default'] .chat-log-turn-badge" in css


def test_popover_is_desktop_only_and_offers_six_presets():
    popover = _read(STYLE_POPOVER)
    assert 'class="hidden md:block relative"' in popover
    assert "CHAT_LOG_READING_STYLES" in popover
    assert "选择日志排版样式" in popover
    assert "纯净阅读" in popover
    assert "隐藏轮次序号" in popover
    assert "隐藏选中高亮" in popover
    assert "一键极致纯净" in popover
    assert "hasCustomReadingPrefs" in popover


def test_chat_logs_filter_label_and_export_print_dropdown():
    source = _read(CHAT_LOGS)

    # 筛选按钮文案精简为「筛选」
    assert '<span class="hidden md:inline">筛选</span>' in source
    assert '<span class="hidden md:inline">高级筛选</span>' not in source

    # 接入桌面端排版选择器与阅读区属性
    assert "<ChatLogStylePopover v-model=\"readingPrefs\" />" in source
    assert ':data-reading-style="readingPrefs.styleId"' in source
    assert ':data-reading-size="readingPrefs.size"' in source
    assert "'chat-log-hide-turn-divider': readingPrefs.hideTurnDivider" in source
    assert "'chat-log-hide-turn-highlight': readingPrefs.hideTurnHighlight" in source
    assert "chat-log-print-header" in source

    # 导出下拉同时包含「导出 Markdown」和「打印」，并走 chat-logs-printing 打印隔离
    assert "导出 Markdown" in source
    assert "const printSession = async () =>" in source
    assert "document.body.classList.add('chat-logs-printing')" in source
    assert "document.body.classList.remove('chat-logs-printing')" in source
    assert "cancelAnimationFrame(" in source
    assert "window.print()" in source
    assert "cleanupPrintClass?.()" in source
    assert "document.addEventListener('pointerdown', handleExportMenuOutsidePointerDown, true)" in source
    assert "document.addEventListener('pointerdown', handleDocumentPointerDown, true)" in _read(STYLE_POPOVER)


def test_chat_log_reading_style_runtime_behavior():
    """Node 真转译执行 TS 纯函数，验证 10 套样式与非法偏好回落语义。"""
    ts_runner = r"""
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
const src = fs.readFileSync('./frontend/src/utils/chatLogReadingStyle.ts', 'utf8');
const { outputText } = ts.transpileModule(src, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 }
});
const mod = { exports: {} };
new Function('exports', 'require', 'module', outputText)(mod.exports, require, mod);
const api = mod.exports;

const out = {
  count: api.CHAT_LOG_READING_STYLES.length,
  ids: api.CHAT_LOG_READING_STYLES.map((x) => x.id),
  fallbackStyle: api.getChatLogReadingStyle('unknown-style').id,
  editorialName: api.getChatLogReadingStyle('editorial').name,
  validPrefs: api.normalizeChatLogReadingPrefs({
    styleId: 'magazine',
    size: 'comfort',
    hideMeta: true,
    hideTurnDivider: true,
    hideTurnHighlight: true,
  }),
  legacyPrefs: api.normalizeChatLogReadingPrefs({ styleId: 'tech', size: 'compact', hideMeta: true }),
  invalidPrefs: api.normalizeChatLogReadingPrefs({ styleId: 'hack', size: 'huge', hideMeta: 0 }),
  nullPrefs: api.normalizeChatLogReadingPrefs(null),
};
console.log(JSON.stringify(out));
"""
    proc = subprocess.run(
        ["node", "-e", ts_runner],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout.strip())

    assert data["count"] == 10
    assert data["ids"] == [
        "default",
        "editorial",
        "magazine",
        "notion",
        "executive",
        "warm",
        "violet",
        "tech",
        "official",
        "sage",
    ]
    assert data["fallbackStyle"] == "default"
    assert data["editorialName"] == "公文纪要"
    assert data["validPrefs"] == {
        "styleId": "magazine",
        "size": "comfort",
        "hideMeta": True,
        "hideTurnDivider": True,
        "hideTurnHighlight": True,
    }
    assert data["legacyPrefs"] == {
        "styleId": "tech",
        "size": "compact",
        "hideMeta": True,
        "hideTurnDivider": False,
        "hideTurnHighlight": False,
    }
    assert data["invalidPrefs"] == {
        "styleId": "default",
        "size": "normal",
        "hideMeta": False,
        "hideTurnDivider": False,
        "hideTurnHighlight": False,
    }
    assert data["nullPrefs"] == {
        "styleId": "default",
        "size": "normal",
        "hideMeta": False,
        "hideTurnDivider": False,
        "hideTurnHighlight": False,
    }


def test_chat_logs_collapsible_detail_header_and_scroll_auto_collapse():
    """桌面端详情头支持单行紧凑条折叠、滚动自动收起（带余量与冷却防抖）与 localStorage 记忆。"""
    source = _read(CHAT_LOGS)

    # 持久化键与手动固定 / 滚动自动双态合成
    assert "DETAIL_HEADER_COLLAPSED_STORAGE_KEY = 'nanzi_chat_logs_detail_header_collapsed'" in source
    assert "isDetailHeaderPinnedCollapsed" in source
    assert "isDetailHeaderAutoCollapsed" in source
    assert "isDetailHeaderCollapsed = computed(" in source

    # 防抖冷却锁、可滚余量门禁与手动展开抬高阈值
    assert "DETAIL_HEADER_MIN_SCROLL_SLACK" in source
    assert "DETAIL_HEADER_SCROLL_COOLDOWN_MS" in source
    assert "const collapseDetailHeaderPinned = () =>" in source
    assert "const expandDetailHeader = () =>" in source
    assert "const handleDetailBodyScroll = (event: Event) =>" in source

    # 桌面端专属：展开态仅在 md 及以上隐藏，紧凑条仅在 md 及以上显示（不干扰移动端）
    assert ":class=\"isDetailHeaderCollapsed ? 'md:hidden' : ''\"" in source
    assert 'v-show="isDetailHeaderCollapsed"' in source
    assert "chat-log-no-print hidden md:flex relative z-20 shrink-0 h-[38px]" in source
    assert 'aria-label="折叠详情头部"' in source
    assert 'aria-label="展开详情头部"' in source

    # 对话流与轨迹流均绑定被动滚动监听，导出下拉按触发源单点挂载并在 resize 时自动关闭
    assert '@scroll.passive="handleDetailBodyScroll"' in source
    assert 'ref="conversationScrollRef"' in source
    assert 'ref="traceScrollRef"' in source
    assert 'ref="exportMenuCompactRef"' in source
    assert "exportMenuCompactRef.value?.contains(target)" in source
    assert "exportMenuPlacement === 'full'" in source
    assert "exportMenuPlacement === 'compact'" in source
    assert "window.addEventListener('resize', closeExportMenu)" in source
    assert "window.removeEventListener('resize', closeExportMenu)" in source

