from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _assert_send_lock_contract(source: str) -> None:
    assert 'createChatSendGate' in source
    assert 'const { locked: sendLocked, runExclusive: runSendExclusive }' in source
    assert 'const sendPreparedMessage = async (' in source
    assert 'return sendMessageInternal(snapshot);' in source
    assert 'clientRequestId' in source
    assert 'groundingAction' in source
    assert 'const sendMessageInternal = async (snapshot: ChatSendSnapshot)' in source
    assert 'client_request_id = snapshot.clientRequestId;' in source


def test_chat_surfaces_lock_duplicate_sends_before_async_preflight_finishes():
    embed_source = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    embed_send = (ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts").read_text(encoding="utf-8")
    assert "useEmbedSendMessage(" in embed_source
    _assert_send_lock_contract(f"{embed_source}\n{embed_send}")
    # EmbedChat 额外叠加 recoveryLocking（运行态未知但仍有未收敛草稿时也要锁住）。
    assert ':is-processing="isProcessing || remoteRunBusy' in embed_source
    assert ':is-submitting="sendLocked"' in embed_source

    debug_source = (ROOT / "frontend/src/views/AgentDebug.vue").read_text(encoding="utf-8")
    _assert_send_lock_contract(debug_source)
    assert ':is-processing="isProcessing || remoteRunBusy' in debug_source
    assert ':is-submitting="sendLocked"' in debug_source


def test_preflight_send_paths_claim_the_gate_before_history_or_render_awaits():
    for relative_path in (
        "frontend/src/views/EmbedChat.vue",
        "frontend/src/views/AgentDebug.vue",
    ):
        source = (ROOT / relative_path).read_text(encoding="utf-8")
        assert 'await sendPreparedMessage(async () =>' in source
        assert 'await truncateServerHistory(keepCount)' in source
        assert 'await nextTick();\n  sendMessage();' not in source


def test_chat_input_does_not_treat_submission_lock_as_a_cancelable_generation():
    source = (ROOT / "frontend/src/components/embed/ChatInput.vue").read_text(encoding="utf-8")
    assert "isSubmitting?: boolean;" in source
    assert "const isInteractionLocked = computed" in source
    assert 'type="button"' in source
    # 发送前要过 sendWithImageParams（它把本次生图参数并进正文），但三条分支的语义不变：
    # 生成中才可停止，提交锁期间既不能停止也不能重发。
    assert "isProcessing ? emit('stop') : isSubmitting ? null : sendWithImageParams()" in source
    assert ':disabled="!isProcessing && (isSubmitting || !canSend)"' in source
    # 生成中与提交中的提示必须分属不同状态分支（生成分支新增了 grounding 严格核验文案）。
    # 生成中提示按用户要求以句号收尾，不再用省略号。
    assert "'AI 正在努力生成回复中，请稍候。'" in source
    assert "isProcessing ? (enableGrounding ?" in source
    assert ") : isSubmitting ? '准备发送…'" in source
