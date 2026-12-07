"""浏览器面板空闲计时（B2-a 顶部内嵌）契约。

用户对原方案 B 的反馈：「独占一条，太占空间了，能不能放顶部」。
最终形态是**零增高**地塞进 header：副行换成空闲文案（可点）、header 底边压 2px 进度线、
详情收进气泡。本组断言锁住这个形态，防止回退成多一行横条或丢掉「保持活跃」入口。

后端那半（巡检调度 + 接口字段）见 ``tests/services/test_browser_idle_recycle.py``
与 ``tests/api/v1/test_browser_idle_endpoints.py``。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
PANEL = ROOT / "frontend/src/components/embed/BrowserPanel.vue"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
IDLE_UTIL = ROOT / "frontend/src/utils/sandboxIdle.ts"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_panel_accepts_idle_snapshot_props():
    src = _read(PANEL)
    assert "idleSnapshot?: Record<string, unknown> | null;" in src
    assert "idleCapturedAt?: number;" in src


def test_idle_text_reuses_shared_formatter():
    """文案必须复用 utils/sandboxIdle，避免出现「浏览器说 26 分钟、沙箱说 26 分 45 秒」。"""
    src = _read(PANEL)
    assert "from '../../utils/sandboxIdle'" in src
    for name in (
        "formatSandboxDuration",
        "formatSandboxIdleLeftText",
        "formatSandboxLastUsedText",
        "sandboxIdleTone",
    ):
        assert name in src
    util = _read(IDLE_UTIL)
    assert "export function formatSandboxDuration" in util


def test_idle_sits_in_header_not_in_its_own_row():
    """副行承载空闲文案，进度压成 header 底边 2px——不许回退成独立横条。"""
    src = _read(PANEL)
    # 副行是可点按钮（busy / 空闲两态都走它）
    assert 'data-testid="browser-idle-trigger"' in src
    assert 'data-testid="browser-idle-subtitle"' in src
    assert 'idleView.subtitle' in src
    # 进度线：绝对定位在 header 内、2px 高
    assert "absolute inset-x-0 bottom-[-1px] h-[2px]" in src
    assert ":style=\"{ width: idleLinePercent + '%' }\"" in src
    # 反方案 B：不再有独占一行的 idle-strip 容器
    assert "idle-strip" not in src


def test_bubble_holds_details_and_keep_alive():
    src = _read(PANEL)
    assert 'data-testid="browser-idle-bubble"' in src
    assert 'data-testid="browser-keep-active"' in src
    # 四个事实都要在气泡里：已空闲 / 阈值 / 最近活动 / 巡检节奏
    for label in ("已空闲", "空闲阈值", "最近一次活动", "回收巡检"):
        assert label in src
    assert "emit('keep-active')" in src
    # 忙碌时禁点：本来就不会被回收，点了只会误导
    assert "idleView.keepDisabled" in src


def test_countdown_ticks_locally_and_cleans_up():
    src = _read(PANEL)
    assert "const idleClock = ref(Date.now())" in src
    assert "idleTicker = setInterval(" in src
    assert "clearInterval(idleTicker)" in src
    # 忙碌中不推进（服务端心跳在刷新，计时本就该停住）
    assert "const elapsed = busy || !capturedAt ? 0" in src


def test_host_fetches_and_refreshes_snapshot():
    src = _read(EMBED_CHAT)
    assert "const browserIdleSnapshot = ref<Record<string, unknown> | null>(null);" in src
    assert "const refreshBrowserIdle = async () => {" in src
    assert "const keepBrowserActive = async () => {" in src
    # 打开面板后立刻回源一次，并在可见期间定时校准
    assert "void refreshBrowserIdle();" in src
    assert "BROWSER_IDLE_REFRESH_INTERVAL_MS" in src
    assert "() => [browserPanelVisible.value, browserSessionId.value] as const" in src
    # 关闭会话要清空快照，否则下次打开会闪一下旧数字
    assert "browserIdleSnapshot.value = null;" in src


def test_host_forwards_props_and_event():
    src = _read(EMBED_CHAT)
    assert ':idle-snapshot="browserIdleSnapshot"' in src
    assert ':idle-captured-at="browserIdleCapturedAt"' in src
    assert '@keep-active="keepBrowserActive"' in src


def test_snapshot_refetch_covers_every_open_path():
    """「有时有倒计时、有时没有」的根因回归。

    AI 调 browser_open 自动弹面板时，visible 先变、sessionId 后到；只盯 visible 会漏掉
    这一路。现在必须同时盯两者，且「会话已存在直接显示面板」的捷径也要补一次拉取。
    """
    src = _read(EMBED_CHAT)
    assert "() => [browserPanelVisible.value, browserSessionId.value] as const" in src
    assert "if (!visible || !sessionId) {" in src
    # 捷径分支必须自己拉一次，别指望 watch（visible 已经是 true 时它不会再触发）
    shortcut = src[src.index("if (browserSessionId.value && browserViewerToken.value) {"):]
    shortcut = shortcut[: shortcut.index("}") + 1]
    assert "void refreshBrowserIdle();" in shortcut
    # 失败不能再静默：留痕 + 面板可点重试
    assert "console.debug?.('[browser] 空闲计时拉取失败'" in src
    assert '@refresh-idle="refreshBrowserIdle"' in src


def test_panel_offers_retry_when_idle_unavailable():
    src = _read(PANEL)
    assert "(event: 'refresh-idle'): void;" in src
    assert 'data-testid="browser-idle-retry"' in src
    assert "emit('refresh-idle')" in src
    # 降级文案仍是原来那句（用户已经熟悉），只是变成可点
    assert "已连接，可人工接管" in src


def test_touch_uses_dedicated_endpoint_not_a_page_action():
    """「保持活跃」只打 touch 接口：不许顺手 reload 或重新 open（会把页面状态洗掉）。"""
    src = _read(EMBED_CHAT)
    block = src[src.index("const keepBrowserActive = async () => {"):]
    block = block[: block.index("const BROWSER_IDLE_REFRESH_INTERVAL_MS")] if (
        "const BROWSER_IDLE_REFRESH_INTERVAL_MS" in block
    ) else block[:600]
    assert "/touch`" in block
    assert "/reload" not in block
    assert "/sessions/open" not in block
