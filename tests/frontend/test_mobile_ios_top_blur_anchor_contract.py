"""契约：移动端顶边放置实底 fixed 锚点，抑制 iOS 26 Safari / PWA 顶部渐进模糊。

## 现场问题（2026-12-14）

iPhone（iOS 26）移动端打开聊天页首屏时，顶部标题栏第一行（「智能体名 + 锁定」）被一层
约 25–30px 高的渐进模糊盖住，而第二行（「准备就绪 退出」）清晰；左滑打开侧边栏再收起后，
顶部又变清晰。

## 根因

iOS 26 WebKit 在顶层文档 `top: 0` 缺少铺满宽度的实底 `position: fixed` 容器时，会自动
叠加系统级顶部渐进模糊（Scroll Edge Effect / soft pocket）。聊天页移动端默认隐藏平台顶栏，
标题栏位于全屏 `<iframe>` 内部，宿主文档顶边没有实底 `fixed` 锚点；左滑唤出实底 `fixed`
侧栏后触发 WebKit 顶边重采样，才切回清晰硬边。

## 约定

1. 仅移动端（`v-if="isMobile"`）在宿主文档 `Dashboard.vue` 顶边渲染一条铺满宽度的实底
   `position: fixed; top: 0` 锚点，高度 `max(12px,env(safe-area-inset-top))`（满足 WebKit
   实底边界采样高度，同时兼容非零顶部安全区）；
2. 锚点必须是不透明实底且禁止带 `backdrop-blur`（WebKit 见到 `backdrop-filter` 会退回模糊采样）；
   平台顶栏可见时用白色，聊天页顶栏收起时跟随 iframe 上报的主题底色；
3. 必须 `pointer-events-none` 且 `aria-hidden="true"`，绝不拦点击、双击与手势；
4. 层级 `z-30` 必须低于移动端抽屉遮罩（`z-40`）和侧边栏（`z-50`），展开菜单时不穿帮；
5. 主内容列同步仅在移动端增加同等 `pt-[max(12px,env(safe-area-inset-top))]`，避免削切
   聊天标题栏第一行文字；桌面端零 DOM、零高度变化。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = ROOT / "frontend/src/views/Dashboard.vue"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"


def _source() -> str:
    return DASHBOARD.read_text(encoding="utf-8")


def _anchor_tag(source: str) -> str:
    match = re.search(
        r'<div\b[^>]*data-testid="mobile-top-edge-anchor"[^>]*>',
        source,
        re.S,
    )
    assert match is not None, "Dashboard.vue 缺少移动端顶部实底锚点（mobile-top-edge-anchor）"
    return match.group(0)


def test_mobile_top_edge_anchor_is_solid_fixed_and_mobile_only() -> None:
    source = _source()
    tag = _anchor_tag(source)

    assert 'v-if="isMobile"' in tag, "顶边锚点必须只在移动端渲染，不能影响桌面端"
    assert 'aria-hidden="true"' in tag, "纯视觉锚点应对辅助技术隐藏"
    assert "pointer-events-none" in tag, "顶边锚点不能拦截点击或手势"
    assert "fixed inset-x-0 top-0" in tag, "必须紧贴宿主文档顶边并铺满宽度以触发 WebKit 实底硬边"
    assert "h-[max(12px,env(safe-area-inset-top))]" in tag, (
        "高度需至少 12px 并兼容顶部安全区，否则 status-bar-style=default 下 safe-area 为 0 会失效"
    )
    assert "bg-white" in tag, "必须为不透明实色背景以触发 WebKit 实底采样"
    assert "backdrop-blur" not in tag, "顶边锚点不能带 backdrop-blur，否则 WebKit 仍会走模糊采样"


def test_mobile_top_edge_anchor_stays_below_mobile_drawer_overlay() -> None:
    source = _source()
    tag = _anchor_tag(source)

    assert "z-30" in tag, "顶边锚点应保持 z-30，高于主内容区且低于抽屉遮罩(z-40)与侧栏(z-50)"
    assert "z-40" in source and "z-50" in source


def test_main_content_offsets_same_top_inset_on_mobile_only() -> None:
    source = _source()
    main_col_match = re.search(
        r"<!-- Main Content Area -->\s*<div\b[^>]*>",
        source,
        re.S,
    )
    assert main_col_match is not None, "未找到 Main Content Area 容器"
    main_col = main_col_match.group(0)

    assert ":class=\"isMobile ? 'pt-[max(12px,env(safe-area-inset-top))]' : ''\"" in main_col, (
        "主内容列必须在移动端同步让出同等顶部高度，避免 12px 实底锚点削切标题第一行，同时保持桌面端零偏移"
    )


def test_mobile_top_edge_anchor_follows_chat_iframe_surface() -> None:
    """聊天页隐藏平台顶栏时，锚点颜色必须跟随 iframe 主题，不能固定白色露白条。"""
    dashboard = _source()
    embed_chat = EMBED_CHAT.read_text(encoding="utf-8")
    host_bridge = (ROOT / "frontend/src/composables/embed/useEmbedHostBridge.ts").read_text(encoding="utf-8")

    assert "useEmbedHostBridge(" in embed_chat
    assert "const mobileTopEdgeAnchorStyle = computed(() =>" in dashboard
    assert "var(--chat-iframe-top-bg, #ffffff)" in dashboard
    assert "--chat-iframe-top-bg" in host_bridge
    assert "window.parent.document.documentElement.style.setProperty" in host_bridge
    # 仅主聊天页非预览 iframe 可写顶边锚点主题，卸载与离开聊天路由时必须清理防残留黑条
    assert 'parentPath.startsWith("/dashboard/chat")' in host_bridge
    assert "resetParentChatTopBg()" in host_bridge
    assert 'removeProperty("--chat-iframe-top-bg")' in host_bridge
    assert 'removeProperty("--chat-iframe-top-bg")' in dashboard
