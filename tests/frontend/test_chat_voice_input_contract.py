"""AI 聊天输入框语音转文字（方案 A）前端契约测试。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHAT_INPUT = ROOT / "frontend" / "src" / "components" / "embed" / "ChatInput.vue"
VOICE_RECORDER = ROOT / "frontend" / "src" / "composables" / "chat" / "useVoiceRecorder.ts"


def test_chat_input_voice_button_and_states_contract():
    source = CHAT_INPUT.read_text(encoding="utf-8")

    # 方案 A：独立麦克风受 voiceEnabled 控制，且带完整状态栏锚点
    assert 'v-if="voiceEnabled"' in source
    assert 'data-testid="voice-input-btn"' in source
    assert 'data-testid="voice-recording-bar"' in source
    assert 'data-testid="voice-transcribing-bar"' in source
    assert 'data-testid="voice-input-error"' in source

    # 录音与转写期间：Enter 不得误发草稿，Escape 取消录音/转写
    assert 'if (e.key === "Escape" && (isVoiceRecording.value || isVoiceTranscribing.value))' in source
    assert "if (isVoiceRecording.value || isVoiceTranscribing.value) return;" in source

    # 嵌入聊天鉴权异步就绪后必须按真实字段 user_id / user_name 重新探测语音能力
    assert "props.currentUser?.user_id" in source
    assert "props.currentUser?.user_name" in source
    assert "refreshVoiceStatus()" in source

    # 启动录音前统一收起输入框浮层，防止弹层残留
    assert "handleStartVoiceRecording" in source
    assert "showPlusMenu.value = false" in source
    assert "showModelDropdown.value = false" in source


def test_voice_recorder_composable_guards_and_endpoints_contract():
    source = VOICE_RECORDER.read_text(encoding="utf-8")

    assert '"/api/v1/audio/status"' in source
    assert '"/api/v1/audio/transcribe"' in source
    # /audio/status 返回的 reason 仅在允许展示（管理员）时写入，且异常/恢复时必须清理旧提示
    assert "res.data?.reason" in source
    assert "serverVoiceError" in source
    assert "clearServerVoiceError()" in source
    assert "clearUnavailableVoiceError()" in source
    assert "showServerStatusReason" in source
    # 状态探测并发序号与卸载守卫：防止旧请求覆盖新身份状态
    assert "let statusRequestSeq = 0;" in source
    assert "if (reqSeq !== statusRequestSeq || isDisposed) return;" in source
    # 录音器异常中断与 finishRecording 停止异常兜底，防止 UI 卡死在录音态
    assert "recorder.onerror = () => {" in source
    assert "closeAudioContextSafely" in source
    assert "isStoppingForTranscribe" in source
    # 防双击并发授权泄漏、卸载释放音轨、兜底 MediaRecorder 异常清理
    assert "isRequestingPermission" in source
    assert "isDisposed" in source
    assert "cleanupMediaResources()" in source
    assert "当前浏览器无法初始化录音器" in source
    # start() 抛异常时同样要释放音轨并回 idle，避免停在半启动状态
    assert "mediaRecorder.start(250)" in source
    assert "当前浏览器无法开始录音" in source
    # 达最大时长时先清计时器再结束，防重复弹窗
    assert "recordingSeconds.value >= MAX_VOICE_RECORDING_SECONDS" in source
    assert "clearInterval(timerHandle)" in source
    timer_start = source.index("timerHandle = setInterval(")
    timer_end = source.index("const finishRecording", timer_start)
    assert "if (discardOnStop) return;" in source[timer_start:timer_end]


def test_voice_recorder_transcodes_webm_to_wav_before_upload():
    """Chrome 录出的 webm 必须先转 WAV 再上传。

    上游网关按音频时长计费，缺 EBML 解析器时对 webm 直接 500
    （`count_token_failed: webm duration parsing requires full EBML parser`）；
    同一份音频转 wav / m4a 立刻 200。所以 webm 必须转码，且不能让转码失败吞掉录音。
    """
    source = VOICE_RECORDER.read_text(encoding="utf-8")

    # 只对 webm 转码，m4a / wav 原样直传（Safari 的 audio/mp4 不需要多转一次）
    assert 'from "@/utils/audioTranscode"' in source
    assert "needsWavTranscode(" in source
    assert "transcodeToWav(" in source
    assert '.wav`' in source
    # 转码失败要降级回原格式，而不是把这段录音丢掉
    assert "转码失败" in source
    assert "回退原始格式上传" in source
    # 转码期间取消不再发请求
    assert "controller.signal.aborted" in source

    transcode_source = (
        ROOT / "frontend" / "src" / "utils" / "audioTranscode.ts"
    ).read_text(encoding="utf-8")
    assert "TRANSCODE_TARGET_SAMPLE_RATE = 16000" in transcode_source
    assert "encodeWavFromFloat32" in transcode_source
    # 单声道 + PCM16 编码
    assert "view.setUint16(20, 1, true)" in transcode_source
    assert "view.setUint16(22, 1, true)" in transcode_source
    assert "view.setUint16(34, 16, true)" in transcode_source


def test_voice_cancel_invalidates_stale_upload_and_cancels_on_session_switch():
    """取消转写后旧请求不得回写状态；切会话/换身份必须先取消语音。"""
    recorder = VOICE_RECORDER.read_text(encoding="utf-8")
    chat_input = CHAT_INPUT.read_text(encoding="utf-8")
    embed_chat = (
        ROOT / "frontend" / "src" / "views" / "EmbedChat.vue"
    ).read_text(encoding="utf-8")
    agent_debug = (
        ROOT / "frontend" / "src" / "views" / "AgentDebug.vue"
    ).read_text(encoding="utf-8")

    # 每次录音/转写带代次，旧请求的 finally 不得把新会话状态改回 idle
    assert "voiceSessionToken" in recorder
    assert "isCurrentVoiceSession(sessionToken)" in recorder
    assert "voiceSessionToken += 1" in recorder
    # 授权弹窗期间也必须能取消：取消推进代次，授权返回后旧代次直接清理退出
    assert "if (isRequestingPermission) {" in recorder
    assert "const stopMediaStream" in recorder
    assert "if (sessionToken === voiceSessionToken) isRequestingPermission = false;" in recorder
    assert "const sessionChunks: Blob[] = [];" in recorder
    assert "if (!isCurrentVoiceSession(sessionToken)) return;" in recorder
    # 取消转写必须推进代次并中止请求
    assert "abortController?.abort();" in recorder
    # 取消录音必须同步推进代次、try/catch 保护 stop() 并立即释放资源回归 idle
    cancel_start = recorder.index("const cancelRecording = () => {")
    cancel_end = recorder.index("onMounted(", cancel_start)
    cancel_body = recorder[cancel_start:cancel_end]
    assert cancel_body.count("voiceSessionToken += 1") >= 3
    assert "recorder.stop();" in cancel_body
    assert "cleanupMediaResources();" in cancel_body
    # finishRecording 不能把已经取消过的录制重新标记为可上传
    finish_start = recorder.index("const finishRecording = () => {")
    finish_end = recorder.index("const cancelRecording", finish_start)
    assert "discardOnStop = false" not in recorder[finish_start:finish_end]

    # ChatInput 仅向管理员展示服务端语音配置诊断条，避免干扰普通聊天用户
    assert 'showServerStatusReason: () => props.currentUser?.role === "admin"' in chat_input
    # 换身份或登出时同步清理撤销快照、旧报错与语音状态，且录音态全局监听 Escape 取消
    assert "resetVoiceState();" in chat_input
    assert "handleGlobalVoiceEscape" in chat_input
    # 清空输入框与进入锁定态必须无条件取消语音（覆盖等待麦克风授权阶段）
    clear_start = chat_input.index("const clearComposerContent = () => {")
    clear_end = chat_input.index("const undoClearComposer", clear_start)
    clear_body = chat_input[clear_start:clear_end]
    assert "cancelVoiceRecording();" in clear_body
    assert "if (isVoiceRecording.value || isVoiceTranscribing.value) cancelVoiceRecording();" not in clear_body
    lock_start = chat_input.rindex("watch(isInteractionLocked,")
    lock_end = chat_input.index("// 暴露属性给父组件", lock_start)
    lock_body = chat_input[lock_start:lock_end]
    assert "cancelVoiceRecording();" in lock_body
    assert "isVoiceRecording.value || isVoiceTranscribing.value" not in lock_body

    # ChatInput 必须向宿暴露取消方法，宿在切会话/换身份时调用
    assert "cancelVoiceRecording," in chat_input
    assert "chatInputRef.value?.cancelVoiceRecording?.()" in embed_chat
    assert "chatInputRef.value?.cancelVoiceRecording?.()" in agent_debug
    # 宿主驱动切会话（INIT_CONFIG / 实例切换 / 历史点击）也要统一取消语音并作废清空撤销条
    assert "const cancelVoiceOnConversationSwitch = (nextId: string, prevId: string) => {" in embed_chat
    assert "watch(conversationId, cancelVoiceOnConversationSwitch" in embed_chat
    switch_start = embed_chat.index("const cancelVoiceOnConversationSwitch = (nextId: string, prevId: string) => {")
    switch_end = embed_chat.index("watch(conversationId, cancelVoiceOnConversationSwitch", switch_start)
    assert "chatInputRef.value?.discardClearUndo?.();" in embed_chat[switch_start:switch_end]
    # 初始化仅跳过「从空会话首次确立 ID」；已有会话切到新会话或初始化失败/被抢断不能误判
    assert "let conversationInitInFlight = 0;" in embed_chat
    assert "if (!prevId && nextId && conversationInitInFlight > 0) return;" in embed_chat
    assert "let initialInitEstablished = false;" in embed_chat
    assert "if (initialInitEstablished && conversationInitInFlight === 0)" in embed_chat
    # AgentDebug 同样跳过首次空会话恢复，避免初始化完成前打断语音
    assert "watch(conversationId, (nextId, prevId) => {" in agent_debug
    assert "if (!prevId && nextId) return;" in agent_debug
