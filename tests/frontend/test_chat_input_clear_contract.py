"""Embed Chat 输入框「一键清空」契约测试。

用户诉求：输错一大段只能逐字删，想要一键清空；并发出了两个约束——桌面与移动端
都要有入口、不能为了腾位置删掉输入框右上角的上下文浮标。

实现口径：× 与浮标同排（浮标保持贴右）、清空范围含附件、3 秒撤销、生成中/上传中
不出现、快捷键只认 Ctrl/Cmd+Shift+X（避开 Firefox 控制台与 Mac Chrome 清除数据的组合）。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
AGENT_DEBUG = ROOT / "frontend/src/views/AgentDebug.vue"
COMPOSER_CLEAR = ROOT / "frontend/src/utils/composerClear.ts"
BEHAVIOR_PROBE = ROOT / "tests/frontend/composer_clear.mjs"


def _source() -> str:
    return CHAT_INPUT.read_text(encoding="utf-8")


def test_clear_button_lives_next_to_context_pills():
    source = _source()

    pills_start = source.index('data-tour="composer-pills"')
    grounding_start = source.index('data-testid="grounding-status-pill"')
    clear_button = source.index('data-testid="composer-clear-btn"')

    # 清空按钮必须在浮标组内、且在浮标之前——移动端浮标常驻，不能为了腾位置把它删掉
    assert pills_start < clear_button < grounding_start
    # 移动端 32px 触控区、桌面 22px 与浮标同高
    assert "h-8 w-8" in source[clear_button : clear_button + 900]
    assert "sm:h-[22px] sm:w-[22px]" in source[clear_button : clear_button + 900]
    # 触控区与视觉尺寸要分开：32px 的热区里只画 22px 的小圆，否则移动端就是个大圆贴纸
    assert "h-[22px] w-[22px]" in source[clear_button : clear_button + 1200]
    assert "group-hover:border-red-200" in source[clear_button : clear_button + 1200]


def test_clear_visibility_rules():
    source = _source()

    assert "const showComposerClear = computed(() => Boolean(" in source
    block = source[source.index("const showComposerClear"): source.index("const activeComposerPillCount")]
    assert "!isInteractionLocked.value" in block
    assert "!isUploading.value" in block
    # 用 length 而不是 trim：纯空格也算有内容，避免「快捷键能清、按钮不出现」
    assert "props.modelValue.length > 0" in block
    # 附件计数统一排除 knowledge_settings，避免空输入框冒出清空按钮
    assert "countClearableAttachments(uploadedFiles.value) > 0" in block


def test_clear_covers_attachments_and_refunds_them_via_undo():
    source = _source()

    assert "const clearComposerContent = () => {" in source
    block = source[source.index("const clearComposerContent"): source.index("const undoClearComposer")]
    assert 'emit("update:modelValue", "")' in block
    # 只清空可见附件，保留不可见的 knowledge_settings 设置项
    assert 'uploadedFiles.value = uploadedFiles.value.filter((f) => f?.type === "knowledge_settings");' in block
    assert "clearSnapshot.value = {" in block
    assert "text," in block
    assert "files," in block
    # 录音中先取消，否则停止录音会把内容写回输入框
    assert "cancelVoiceRecording();" in block
    # 改图模式依赖输入里的图片，图片清空后必须一起退
    assert "exitImageEditMode();" in block

    undo = source[source.index("const undoClearComposer"): source.index("onUnmounted(() => {", source.index("const undoClearComposer"))]
    assert 'emit("update:modelValue", snapshot.text);' in undo
    assert "...snapshot.files," in undo
    # 撤销多行文本后必须重算 textarea 高度，否则会塌成单行
    assert 'el.style.height = "auto";' in undo
    assert 'el.style.height = Math.min(el.scrollHeight, 120) + "px";' in undo


def test_undo_window_and_cleanup():
    source = _source()

    # 常量与撤销判定收敛到纯模块，行为由 node 探针验证
    assert "CLEAR_UNDO_MS," in source
    assert "export const CLEAR_UNDO_MS = 3000;" in COMPOSER_CLEAR.read_text(encoding="utf-8")
    assert "setTimeout(hideClearUndo, CLEAR_UNDO_MS)" in source
    assert 'data-testid="composer-clear-undo"' in source
    assert 'data-testid="composer-clear-undo-btn"' in source
    assert "if (clearUndoTimer) clearTimeout(clearUndoTimer);" in source
    assert BEHAVIOR_PROBE.exists()


def test_undo_restores_hidden_state_and_refuses_to_overwrite_new_input():
    """撤销只回填正文与附件会漏掉「隐式内容」；而用户重新输入后再撤销，
    会把新内容盖掉——这两条都是数据丢失级问题，必须钉住。"""

    source = _source()
    clear_block = source[source.index("const clearComposerContent"): source.index("const undoClearComposer")]
    assert "imageEditMode: imageEditMode.value" in clear_block
    assert "imageParamStyle: imageParamStyle.value" in clear_block
    assert "imageParamSize: imageParamSize.value" in clear_block
    assert "imageParamCount: imageParamCount.value" in clear_block

    undo_block = source[source.index("const undoClearComposer"): source.index("onUnmounted(() => {", source.index("const undoClearComposer"))]
    assert "shouldRestoreClearSnapshot(" in undo_block
    assert "countClearableAttachments(uploadedFiles.value)" in undo_block
    assert "busyWriting" in undo_block
    # 拒绝覆盖时要明确告知，而不是让「撤销」静默失效
    assert "输入框已有新内容，撤销没有覆盖它" in undo_block
    assert "正在上传或语音输入，已取消撤销" in undo_block
    assert "imageEditMode.value = snapshot.imageEditMode;" in undo_block
    assert "imageParamStyle.value = snapshot.imageParamStyle;" in undo_block

    # 清空时把生成参数也归零（快照里已存，撤销能原样回来），否则清完还挂着尺寸 chip
    assert "resetImageParams();" in clear_block

    # 重新打字、开始上传、开始录音、切专家都必须作废撤销快照
    handle_input = source[source.index("const handleInput = (e: Event) => {"):]
    assert "if (showClearUndo.value) hideClearUndo();" in handle_input[: handle_input.index("props.activeLtmPreference")]
    upload_block = source[source.index("const uploadSingleFile = async"): source.index("const formData = new FormData();")]
    assert "hideClearUndo();" in upload_block
    voice_start = source[source.index("const handleStartVoiceRecording = () => {"): source.index("void startVoiceRecording();")]
    assert "hideClearUndo();" in voice_start
    agent_watch = source[source.index("watch(() => props.agentId,"): source.index("const showDataKnowledgeCascade")]
    assert "hideClearUndo();" in agent_watch


def test_shortcut_avoids_browser_conflicts():
    source = _source()

    keydown = source[source.index("const handleKeydown = (e: KeyboardEvent) => {"):]
    block = keydown[: keydown.index("if (showMentionList.value")]
    assert '(e.ctrlKey || e.metaKey) && e.shiftKey && !e.altKey && (e.key === "X" || e.key === "x")' in block
    assert "clearComposerContent();" in block
    # 绑定里只能出现 X；K 与 Backspace 的组合只允许出现在说明注释里
    code = "\n".join(
        line for line in block.splitlines() if not line.strip().startswith("//")
    )
    assert 'e.key === "K"' not in code
    assert "Backspace" not in code


def test_padding_grows_only_when_clear_button_shows():
    source = _source()

    padding = source[source.index("const textareaPaddingRightClass"): source.index("const fileInputRef")]
    assert "const hasClear = showComposerClear.value;" in padding
    # 上下文用量已统一成小圆环（不再随 token 位数变化），留白按实测浮标宽重新分档；
    # 双浮标在移动端抬到输入区顶行（order-first），仅桌面端加 sm:pr-* 余量。
    assert 'return "pr-14 sm:pr-12";' in padding
    assert 'return "sm:pr-48";' in padding
    assert 'return "pr-44 sm:pr-40";' in padding
    assert 'return "sm:pr-40";' in padding
    assert 'return "pr-32";' in padding
    assert "order-first relative mb-1.5 w-full justify-end sm:order-none sm:absolute sm:right-2 sm:top-2" in source


def test_undo_snapshot_is_discarded_on_conversation_and_identity_switches():
    """评审发现的 P1：撤销快照不随会话/身份切换清理，会在空输入框里把
    上一个会话（甚至上一位用户）的正文搬过来。"""

    source = _source()
    assert "discardClearUndo: hideClearUndo," in source

    embed = EMBED_CHAT.read_text(encoding="utf-8")
    embed_send = (ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts").read_text(encoding="utf-8")
    assert "useEmbedSendMessage(" in embed
    reset_block = embed[embed.index("const resetConversationScopedState = () => {"):]
    assert "chatInputRef.value?.discardClearUndo?.();" in reset_block[:1200]
    # 发送成功后（含本地改图表与系统命令分支）也不该还能撤销回输入框（很容易二次发送）
    chart_patch_block = embed_send[embed_send.index("options.tryLocalChartOptionPatch(content)"):]
    assert "options.chatInputRef.value?.discardClearUndo?.();" in chart_patch_block[:250]
    send_block = embed_send[
        embed_send.index("const systemCommandHandled = await options.handleSystemCommand(content);"):
    ]
    assert "options.chatInputRef.value?.discardClearUndo?.();" in send_block[:600]

    # 第二个 ChatInput 宿主（AgentDebug.vue）也必须同步作废快照，防止跨调试会话串数据
    debug = AGENT_DEBUG.read_text(encoding="utf-8")
    debug_conv_watch = debug[debug.index("const chatInputRef = ref<any>(null);"):]
    assert "watch(conversationId," in debug_conv_watch[:240]
    assert "chatInputRef.value?.discardClearUndo?.();" in debug_conv_watch[:240]
    debug_send = debug[debug.index("if (files.length === 0 && tryLocalChartOptionPatch(content)) {"):]
    assert debug_send[:1000].count("chatInputRef.value?.discardClearUndo?.();") >= 3

    # 任意宿主进入生成/提交锁态时都应彻底作废快照，防止快速回复后旧撤销条闪回
    lock_watch = source[source.index("watch(isInteractionLocked, (locked) => {"):]
    assert "hideClearUndo();" in lock_watch[:260]


def test_undo_bar_hides_while_generating_and_after_transcription():
    source = _source()

    assert 'v-if="showClearUndo && !isInteractionLocked && !isUploading && !isVoiceRecording && !isVoiceTranscribing"' in source

    transcribed = source[source.index("const insertTranscribedText = (text: string) => {"):]
    assert "hideClearUndo();" in transcribed[:300]

    clear_block = source[source.index("const clearComposerContent = () => {"): source.index("const undoClearComposer")]
    # 上传中通过快捷键触发时要有反馈，不能静默吞掉
    assert "附件还在上传，完成后再清空" in clear_block

    # 监听新写入自动隐藏撤销条时，录音/上传/转写必须用 false -> true 边沿触发，
    # 否则录音中点清空（cancelVoiceRecording 异步 stop）会在 0ms 秒杀刚弹出的撤销条。
    undo_watch = source[source.index("const startedBusy ="): source.index("onUnmounted(() => {", source.index("const startedBusy ="))]
    assert "(!prevUploading && uploading)" in undo_watch
    assert "(!prevRecording && recording)" in undo_watch
    assert "(!prevTranscribing && transcribing)" in undo_watch
    assert "(!prevEditMode && editMode)" in undo_watch
    assert "(paramCount > 0 && paramCount > prevParamCount)" in undo_watch


def test_clear_button_is_hidden_while_generating():
    """生成中整块输入区被锁，按钮不能出现——否则「停止生成」旁边就是个清空键。"""

    source = _source()

    testid_at = source.index('data-testid="composer-clear-btn"')
    start = source.rindex("<button", 0, testid_at)
    button = source[start:source.index("</button>", start)]
    assert 'v-if="showComposerClear"' in button
