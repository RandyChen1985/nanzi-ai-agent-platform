"""AI 消息 URL 打开到 EmbedChat/WebPreviewPanel 的契约测试。"""

from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_embed_chat_wires_browser_url_to_web_preview_for_current_and_history_messages():
    source = _source("frontend/src/views/EmbedChat.vue")
    agent_msg = _source("frontend/src/components/embed/EmbedAgentMessage.vue")
    browser_composable = _source("frontend/src/composables/embed/useEmbedBrowserPanel.ts")
    trace_modal = _source("frontend/src/components/embed/EmbedTraceModal.vue")
    # 当前消息流（EmbedAgentMessage）与历史详情弹窗（EmbedTraceModal）均启用浏览器内打开链接并接入同一预览处理函数
    assert "useEmbedBrowserPanel(" in source
    assert "<EmbedAgentMessage" in source
    assert agent_msg.count(':enable-browser-open="true"') + trace_modal.count(':enable-browser-open="true"') >= 2
    assert source.count('@open-browser-url="handleOpenWebPreviewUrl"') >= 2
    assert "@open-browser-url=\"emit('open-browser-url', $event)\"" in agent_msg
    assert "@open-browser-url=\"emit('open-browser-url', $event)\"" in trace_modal
    assert "import WebPreviewPanel from \"@/components/embed/WebPreviewPanel.vue\";" in source
    assert "const webPreviewUrl = ref<string | null>(null);" in browser_composable
    assert "const handleOpenWebPreviewUrl = (url: string) =>" in browser_composable
    assert "webPreviewUrl.value = url;" in browser_composable
    assert "webPreviewVisible.value = true;" in browser_composable
    assert ":url=" in source
    assert ":url=\"webPreviewUrl\"" in source
    assert "BrowserPanel" in source
    assert ':open-url="browserOpenUrl"' not in source
    assert "const webPreviewPinned = ref(false);" in source
    assert "const webPreviewPanelWidthReactive = ref(448);" in source
    assert 'v-model:pinned="webPreviewPinned"' in source
    assert 'v-model:panel-width="webPreviewPanelWidthReactive"' in source
    assert "webPreviewPanelWidthPx" in source


def test_automation_browser_panel_does_not_receive_web_preview_url():
    source = _source("frontend/src/components/embed/BrowserPanel.vue")
    assert "openUrl?: string | null;" not in source
    assert "messageBrowserLinks" not in source
    assert "consumeOpenUrl" not in source
