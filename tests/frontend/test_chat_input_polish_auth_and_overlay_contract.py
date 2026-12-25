"""输入框优化表达的嵌入认证、浮层互斥与输入法 Esc 回归契约。"""

from pathlib import Path

pytestmark = __import__("pytest").mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"


def _source() -> str:
    return CHAT_INPUT.read_text(encoding="utf-8")


def test_chat_input_accepts_auth_headers_and_merges_them_into_polish_request():
    source = _source()
    assert "authHeaders?: Record<string, string> | (() => Record<string, string> | undefined);" in source

    start = source.index("const requestInputPolish = async")
    block = source[start : source.index("const toggleInputPolish", start)]
    assert "props.authHeaders" in block
    assert "signal: controller.signal" in block
    assert "timeout: 30000" in block
    assert "headers: { ...(requestAuthHeaders || {}) }" in block
    assert "{ ...(requestAuthHeaders || {}), signal" not in block


def test_embed_chat_passes_embed_auth_headers_to_chat_input():
    source = EMBED_CHAT.read_text(encoding="utf-8")
    start = source.index("<ChatInput")
    end = source.index(">", start)
    assert ':auth-headers="embedAuthHeaders"' in source[start:end]
    assert "const embedAuthHeaders = (): Record<string, string> | undefined => {" in source


def test_opening_polish_closes_context_detail_overlays():
    source = _source()
    start = source.index("const requestInputPolish = async")
    block = source[start : source.index("const toggleInputPolish", start)]
    assert "closeContextUsageDetails();" in block
    assert "closeContextCompactionDetails();" in block


def test_global_escape_ignores_ime_composition():
    source = _source()
    start = source.index("const handleGlobalKeydown = (event: KeyboardEvent) => {")
    block = source[start : source.index("if (event.key === 'Escape')", start)]
    assert "event.isComposing" in block
    assert "isComposing.value" in block
    assert "return;" in block
