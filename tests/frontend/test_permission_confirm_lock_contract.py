"""契约：工具审批确认后恢复流期间输入框必须保持锁定，不得被旧轮询、旧流或交接空窗提前释放。

覆盖以下 5 类已发生/已复核的缺陷：
1. 残留历史同步轮询（`syncLatestSessionHistory`）在重试耗尽时不得在 `streamInFlight` 或仍有待确认卡时把 `isProcessing` 置 false；
2. 恢复流启动时必须取消残留历史同步、停止旧主流看门狗、同步 `markRunStarted()`，并先自增 `liveWriterToken` 再 `abort()` 旧流；
3. 主发送流 `finally` 必须无条件 `stopStreamLivenessWatch()`（防止看门狗泄漏 15s 后误杀恢复流），并按 `liveWriterToken === streamToken` 门控锁态与计时器收尾；
4. 子智能体授权交接（`subagent_permission_handoff`）在确认流收尾到 `dispatchResumeDirective` 接棒发出续聊期间保持 `subagentHandoffPending` 锁定，且 `stopGeneration` 通过 `handoffGeneration` 立即作废在途轮询；
5. `AgentDebug.vue` 对齐以上令牌归属、子智能体交接与停止行为，且 `stopGeneration` 不误增 `liveWriterToken`（避免恢复流收尾跳过 `flush()` 与 logs 收尾）。
"""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
EMBED_INTERACTIVE = ROOT / "frontend/src/composables/embed/useEmbedInteractiveActions.ts"
EMBED_RECOVERY = ROOT / "frontend/src/composables/embed/useEmbedStreamRecovery.ts"
EMBED_SEND = ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts"
AGENT_DEBUG = ROOT / "frontend/src/views/AgentDebug.vue"
pytestmark = pytest.mark.no_infrastructure


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _body(source: str, signature: str) -> str:
    start = source.index(signature)
    brace = source.index("{", start)
    depth = 0
    for idx in range(brace, len(source)):
        ch = source[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : idx + 1]
    raise AssertionError(f"未找到与签名配对的结束花括号: {signature}")


def test_history_sync_retry_exhaustion_guards_in_flight_stream_and_pending_card():
    assert "useEmbedStreamRecovery(" in _read(EMBED_CHAT)
    source = _read(EMBED_RECOVERY)
    sync_body = _body(source, "const syncLatestSessionHistory = async (")
    exhausted = sync_body.split("} else if (maxAttempts > 1) {", 1)[1]
    assert "if (options.isProcessing.value && !options.getStreamInFlight() && !hasPendingConfirmation()) {" in exhausted
    # 取消旧历史同步必须带代次作废，防止在途请求回来重新 scheduleHistoryRetry。
    assert "const syncGeneration = visibilitySyncGeneration;" in sync_body
    assert "if (syncGeneration !== visibilitySyncGeneration) return;" in sync_body

    finish_body = _body(source, "const finishRecoveredTurn = () => {")
    normalized_finish = " ".join(finish_body.split())
    assert "if ( !options.getStreamInFlight() && options.isProcessing.value && !options.pendingPermissionLocking.value )" in normalized_finish
    assert "options.isProcessing.value = false;" in finish_body
    assert (
        "if ( !options.getStreamInFlight() && options.isProcessing.value "
        "&& !options.pendingPermissionLocking.value ) { "
        "options.invalidateSavedReportRuns?.(); options.isProcessing.value = false; }"
        in normalized_finish
    ), "解锁及报表作废赋值必须被「流不在途 + 无待确认」这个门控包住，不能拆成两个独立出现"


def test_embed_resume_streams_cancel_old_timers_stop_watchdog_and_bump_token_before_abort():
    assert "useEmbedInteractiveActions(" in _read(EMBED_CHAT)
    source = _read(EMBED_INTERACTIVE)
    for sig in (
        "const submitPendingExternalExecution = async (msg: Message) => {",
        "const confirmPendingPermission = async (",
    ):
        body = _body(source, sig)
        assert "options.stopStreamLivenessWatch();" in body, sig
        assert "options.cancelPendingHistorySync();" in body, sig
        assert "options.clearRunStatusNudge();" in body, sig
        assert "options.markRunStarted();" in body, sig
        assert "options.nudgeRunStatusConvergence();" in body, sig
        # 必须先自增写入方令牌再 abort 旧控制器，确保主流的 catch/finally 识别已交权。
        assert body.index("const resumeToken = options.nextLiveWriterToken();") < body.index(
            "options.getAbortController()?.abort();"
        ), sig


def test_embed_main_stream_always_stops_watchdog_and_guards_lock_reset_by_token():
    assert "useEmbedSendMessage(" in _read(EMBED_CHAT)
    source = _read(EMBED_SEND)
    send_body = _body(source, "const sendMessageInternal = async (snapshot: ChatSendSnapshot) => {")
    assert "const streamToken = options.nextLiveWriterToken();" in send_body
    assert "else if (options.getLiveWriterToken() === streamToken && !options.isEmbedUnmounted())" in send_body

    finally_block = send_body.rsplit("} finally {", 1)[1]
    assert "const ownsLiveWriter = options.getLiveWriterToken() === streamToken;" in finally_block
    # 看门狗必须在 finally 中按本轮 streamToken 归属停止，且位于 ownsLiveWriter 门控之外
    # （被恢复流接管时立即停旧表、跨会话快切快发时不误杀新流表）。
    assert finally_block.index("options.stopStreamLivenessWatch(streamToken);") < finally_block.index(
        "const ownsLiveWriter = options.getLiveWriterToken() === streamToken;"
    )
    assert "if (ownsLiveWriter) {\n        options.setStreamInFlight(false);" in finally_block
    assert "if (ownsLiveWriter) {\n            options.isProcessing.value =" in finally_block


def test_subagent_handoff_locks_gap_and_cancels_cleanly_on_stop():
    for path, actions_path, dispatch_path, stop_sig, handoff_set, proc_set, is_embed in (
        (
            EMBED_CHAT,
            EMBED_INTERACTIVE,
            EMBED_SEND,
            "const stopGeneration = (options?: StopGenerationOptions) => {",
            "options.subagentHandoffPending.value = true;",
            "options.isProcessing.value = Boolean(",
            True,
        ),
        (
            AGENT_DEBUG,
            AGENT_DEBUG,
            AGENT_DEBUG,
            "const stopGeneration = (options?: StopGenerationOptions) => {",
            "subagentHandoffPending.value = true;",
            "isProcessing.value = Boolean(",
            False,
        ),
    ):
        source = _read(path)
        actions_source = _read(actions_path)
        dispatch_source = _read(dispatch_path)
        assert "const subagentHandoffPending = ref(false);" in source
        assert "let handoffGeneration = 0;" in source
        assert "subagentHandoffPending.value || hasActivePendingPermission()" in source

        confirm_body = _body(actions_source, "const confirmPendingPermission = async (")
        assert f"if (hasSubagentHandoff) {{\n          {handoff_set}" in confirm_body or f"if (hasSubagentHandoff) {{\n        {handoff_set}" in confirm_body
        # 立起交接锁必须早于写 isProcessing，保证零解锁空窗。
        assert confirm_body.index(handoff_set) < confirm_body.index(proc_set)

        dispatch_body = _body(dispatch_source, "const dispatchResumeDirective = async (msg: Message, directive: string) => {")
        if is_embed:
            assert "const handoffGen = options.nextHandoffGeneration();" in dispatch_body
            assert "options.getHandoffGeneration() !== handoffGen" in dispatch_body
            assert "options.hasActivePendingPermission()" in dispatch_body
            assert "options.subagentHandoffPending.value = false;\n          await sendMessage({ content: directive });" in dispatch_body
            assert "if (options.getHandoffGeneration() === handoffGen) {\n        options.subagentHandoffPending.value = false;" in dispatch_body
        else:
            assert "const handoffGen = ++handoffGeneration;" in dispatch_body
            assert "handoffGeneration !== handoffGen" in dispatch_body
            assert "hasActivePendingPermission()" in dispatch_body
            assert "subagentHandoffPending.value = false;\n        await sendMessage({ content: directive });" in dispatch_body
            assert "if (handoffGeneration === handoffGen) {\n      subagentHandoffPending.value = false;" in dispatch_body

        stop_body = _body(source, stop_sig)
        assert "subagentHandoffPending.value = false;" in stop_body
        assert "handoffGeneration += 1;" in stop_body


def test_agent_debug_stop_does_not_bump_live_writer_token_and_wires_subagent_handoff():
    source = _read(AGENT_DEBUG)
    stop_body = _body(source, "const stopGeneration = (options?: StopGenerationOptions) => {")
    # 原地停止当前流不得自增 liveWriterToken，否则恢复流 finally 会跳过 flush() 与 logs 收尾。
    assert "liveWriterToken +=" not in stop_body
    assert "++liveWriterToken" not in stop_body

    apply_body = _body(source, "const applyPermissionStreamEvent = (msg: Message, data: any) => {")
    assert 'data?.type === "subagent_permission_handoff"' in apply_body
    assert "msg.pendingPermission.resumeDirective = data.directive;" in apply_body

    revoke_body = _body(source, "const revokeSessionPermission = async (msg: Message) => {")
    assert "pending?.sessionGrantScope || conversationId.value" in revoke_body
