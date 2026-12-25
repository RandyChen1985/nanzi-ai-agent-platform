"""Embed Chat 输入框「优化表达」星星契约。

用户确认的范围：桌面端才做（移动端输入区空间太小，不做星星入口）。
锚点：星星在右上角浮标组内 → 调 /api/v1/chat/input-polish → 建议浮层可编辑 →
点「替换输入框」只改文字、不发送、8 秒内可撤销。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"
PANEL = ROOT / "frontend/src/components/embed/InputPolishPanel.vue"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
AGENT_DEBUG = ROOT / "frontend/src/views/AgentDebug.vue"
UTIL = ROOT / "frontend/src/utils/inputPolish.ts"
BEHAVIOR_PROBE = ROOT / "tests/frontend/input_polish.mjs"


def _source() -> str:
    return CHAT_INPUT.read_text(encoding="utf-8")


def test_star_lives_in_pills_group_and_is_desktop_only():
    source = _source()
    pills_start = source.index('data-tour="composer-pills"')
    star_button = source.rindex('data-testid="composer-input-polish-btn"')
    voice_bar = source.index("<!-- 内联录音条", star_button)
    assert pills_start < star_button < voice_bar

    trigger = source[source.index("const showInputPolishTrigger"): source.index("const canRequestInputPolish")]
    assert "shouldShowInputPolishTrigger(isMobileViewport.value, isInteractionLocked.value)" in trigger
    assert "!isMobileViewport" not in trigger  # 只走纯函数，别在组件里再写一份移动端判定

    button = source[source.rindex("<button", 0, star_button) : source.index("</button>", star_button) + 9]
    assert 'v-if="showInputPolishTrigger"' in button
    assert "SparklesIcon" in button
    assert ':disabled="!canRequestInputPolish"' in button
    assert 'aria-haspopup="dialog"' in button

    assert "watch(isMobileViewport" in source

    util = UTIL.read_text(encoding="utf-8")
    assert "return !mobile && !locked;" in util
    assert "export const INPUT_POLISH_MAX_CHARS = 2000;" in util
    assert BEHAVIOR_PROBE.exists()


def test_desktop_textarea_reserves_room_without_touching_existing_classes():
    source = _source()
    # 原有 textareaPaddingRightClass 仍是清空 / 上下文浮标的唯一留白来源（本轮圆环统一后数值收窄）
    assert 'return "pr-12 sm:pr-10";' in source
    assert 'return "pr-20 sm:pr-16";' in source
    assert 'sm:pr-[30px]' in source
    # textarea 被包在一层只缩桌面可用宽度的容器里
    wrapper = source.index("sm:pr-[30px]")
    assert wrapper < source.index('ref="inputRef"')


def test_request_is_guarded_against_stale_responses_when_input_changes():
    source = _source()
    start = source.index("const requestInputPolish = async")
    block = source[start : source.index("const toggleInputPolish", start)]

    assert '"/api/v1/chat/input-polish"' in block
    assert "AbortController" in block
    assert "signal: controller.signal" in block
    assert "if (seq !== inputPolishRequestSeq) return;" in block
    # 请求序号要在 await 之后的回包处再次校验，而不是只在发起时
    after_await = block[block.index("await axios.post") :]
    assert "if (seq !== inputPolishRequestSeq) return;" in after_await

    assert "model: props.selectedModel || undefined," in block
    assert "variant: inputPolishVariant.value," in block
    # 输入变空/锁定/移动端都不发请求
    assert "if (!showInputPolishTrigger.value) return;" in block
    assert 'const text = String(props.modelValue || "").trim();' in block

    assert "inputPolishPhase.value !== \"idle\" && value !== inputPolishOriginal.value" in source
    assert "inputPolishRequestSeq += 1;" in source


def test_apply_only_replaces_text_and_offers_guarded_undo():
    source = _source()
    start = source.index("const applyInputPolish = () => {")
    block = source[start : source.index("const undoInputPolish", start)]

    assert 'emit("update:modelValue", next);' in block
    assert "emit(\"send\")" not in block
    assert "inputPolishUndo.value = { before, after: next };" in block
    assert "showInputPolishUndo.value = true;" in block
    assert "setTimeout(hideInputPolishUndo, INPUT_POLISH_UNDO_MS)" in block
    # 不碰附件 / 技能 / 知识库 / 图片参数
    assert "uploadedFiles.value =" not in block
    assert "imageParam" not in block

    undo = source[source.index("const undoInputPolish = () => {"): source.index("const discardInputPolish", source.index("const undoInputPolish = () => {"))]
    assert "shouldRestoreInputPolish(snapshot.before, snapshot.after, props.modelValue)" in undo
    assert 'emit("update:modelValue", before);' in undo
    assert 'data-testid="composer-input-polish-undo"' in source
    assert 'data-testid="composer-input-polish-undo-btn"' in source
    assert "undoInputPolish" in source


def test_panel_is_editable_and_does_not_claim_to_send():
    panel = PANEL.read_text(encoding="utf-8")
    assert 'role="dialog"' in panel
    assert 'aria-label="优化表达"' in panel
    assert 'data-testid="composer-input-polish-draft"' in panel
    assert "可以直接改" in panel
    assert "换一版" in panel
    assert "替换输入框" in panel
    assert "不会发送" in panel
    assert 'emit("update:draft", (event.target as HTMLTextAreaElement).value)' in panel

    source = _source()
    assert 'import InputPolishPanel from "@/components/embed/InputPolishPanel.vue";' in source
    assert "<InputPolishPanel" in source
    assert '@update:draft="inputPolishDraft = $event"' in source


def test_shortcut_and_close_paths():
    source = _source()
    assert '(e.key === "E" || e.key === "e")' in source
    assert "toggleInputPolish();" in source
    assert 'data-testid="composer-input-polish-panel"' in PANEL.read_text(encoding="utf-8")
    # 点浮层/星星以外关闭，且必须排除触发器（否则打开的同一次冒泡会立刻关掉）
    assert '[data-testid="composer-input-polish-panel"], [data-testid="composer-input-polish-btn"]' in source
    assert "closeInputPolish(true);" in source
    # 生成中关闭浮层并作废替换撤销
    locked_block = source[source.index("watch(isInteractionLocked, (locked)"):]
    assert "closeInputPolish();" in locked_block[:300]
    assert "hideInputPolishUndo();" in locked_block[:300]


def test_polish_state_is_discarded_on_conversation_switch():
    embed = EMBED_CHAT.read_text(encoding="utf-8")
    assert "chatInputRef.value?.discardInputPolish?.();" in embed
    debug = AGENT_DEBUG.read_text(encoding="utf-8")
    assert "chatInputRef.value?.discardInputPolish?.();" in debug
    source = _source()
    assert "discardInputPolish," in source


def test_open_moves_focus_into_panel_and_shortcut_still_closes_from_panel():
    """键盘路径：快捷键打开后焦点必须进浮层，否则继续打字会直接把浮层关掉。"""
    panel = PANEL.read_text(encoding="utf-8")
    assert 'tabindex="-1"' in panel
    assert "focusPanel: () => rootRef.value?.focus()" in panel
    assert "focusDraft: () => draftRef.value?.focus()" in panel
    assert 'ref="draftRef"' in panel

    source = _source()
    assert "inputPolishPanelRef.value?.focusPanel?.()" in source
    assert "inputPolishPanelRef.value?.focusDraft?.()" in source
    assert 'ref="inputPolishPanelRef"' in source
    assert '@keydown="handleInputPolishPanelKeydown"' in source
    assert "const handleInputPolishPanelKeydown = (event: KeyboardEvent) => {" in source


def test_outside_click_uses_capture_so_click_stop_controls_still_close_panel():
    """上下文圆环 / 清空 / + 等控件都带 @click.stop，冒泡阶段的点外监听收不到。"""
    source = _source()
    assert "const handleInputPolishOutsideClick = (event: MouseEvent) => {" in source
    assert "document.addEventListener('click', handleInputPolishOutsideClick, true);" in source
    assert "document.removeEventListener('click', handleInputPolishOutsideClick, true);" in source
    assert '[data-testid="composer-input-polish-panel"], [data-testid="composer-input-polish-btn"]' in source


def test_instance_switch_with_empty_conversation_also_discards_polish_state():
    embed = EMBED_CHAT.read_text(encoding="utf-8")
    # 3 处：会话变化监听、resetConversationScopedState、实例切换（空 conversationId 时也走这里）
    assert embed.count("discardInputPolish") >= 3
    block = embed[embed.index("const instanceChanged = Boolean(incomingInstanceId)"):]
    assert "discardInputPolish" in block[:1200]


def test_plan_a_context_bar_and_shimmer_skeleton_contract():
    """方案 A 契约：透明上下文条 + 结合上下文开关 + 原文锚定紫调流光骨架屏（含减动效降级）。"""
    panel = PANEL.read_text(encoding="utf-8")
    assert 'data-testid="composer-input-polish-context-bar"' in panel
    assert 'data-testid="composer-input-polish-context-toggle"' in panel
    assert 'role="switch"' in panel
    assert "结合上下文" in panel
    assert 'data-testid="composer-input-polish-skeleton"' in panel
    assert "polish-shimmer-violet" in panel
    assert "polishShimmerSweep" in panel
    assert "prefers-reduced-motion: reduce" in panel
    assert "正在生成建议…" in panel
    assert ":global(.dark)" not in panel
    assert ".dark .polish-shimmer {" in panel

    source = _source()
    assert "buildInputPolishContext" in source
    assert "use_context: inputPolishUseContext.value," in source
    assert "toggleInputPolishContext" in source
    assert '@toggle-context="toggleInputPolishContext"' in source

    embed = EMBED_CHAT.read_text(encoding="utf-8")
    assert ':get-polish-context="getEmbedPolishContext"' in embed
    debug = AGENT_DEBUG.read_text(encoding="utf-8")
    assert ':get-polish-context="getDebugPolishContext"' in debug


def test_polish_panel_width_follows_chat_column_not_viewport():
    """浮动建议框在窄多栏里不能按 100vw 计算宽度后被中间栏从左侧裁掉。"""
    panel = PANEL.read_text(encoding="utf-8")
    assert "max-w-[calc(100%-0.5rem)]" in panel
    assert "max-w-[calc(100vw-2rem)]" not in panel


def test_dragging_selection_out_of_polish_panel_does_not_close_it():
    """pointerdown 起点在浮层内时，拖选到外面松手的 click 不能误关面板。"""
    source = _source()
    assert "handleInputPolishPointerDown" in source
    assert "if (startedInside) return;" in source
    assert "pointerdown', handleInputPolishPointerDown, true" in source
