"""Contract: 生成中切换审批模式（仅放宽）与已挂起确认的自动放行。"""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CHAT_INPUT = ROOT / "frontend/src/components/embed/ChatInput.vue"
EMBED_CHAT = ROOT / "frontend/src/views/EmbedChat.vue"
SSE_HANDLERS = ROOT / "frontend/src/utils/agentscopeSseHandlers.ts"
APPROVAL_MODE_UTIL = ROOT / "frontend/src/utils/approvalMode.ts"


def test_chat_input_approval_trigger_is_not_locked_while_generating():
    text = CHAT_INPUT.read_text(encoding="utf-8")

    trigger_idx = text.index('ref="approvalTriggerRef"')
    trigger_block = text[trigger_idx : trigger_idx + 900]
    assert ':disabled="isInteractionLocked"' not in trigger_block

    toggle_idx = text.index("const toggleApprovalMenu")
    toggle_block = text[toggle_idx : toggle_idx + 250]
    assert "if (isInteractionLocked.value) return;" not in toggle_block

    confirm_idx = text.index("const confirmUnattendedApproval")
    confirm_block = text[confirm_idx : confirm_idx + 320]
    assert "if (isInteractionLocked.value) return;" not in confirm_block


def test_chat_input_blocks_tightening_while_generating():
    text = CHAT_INPUT.read_text(encoding="utf-8")

    assert "isApprovalModeWidening" in text
    assert "const isApprovalOptionDisabled = (mode: ApprovalMode) =>" in text
    assert "!props.allowRuntimeApprovalSwitch || !isApprovalModeWidening(activeApprovalMode.value, mode)" in text
    assert ':disabled="isApprovalOptionDisabled(option.value)"' in text
    assert "生成中只能切到更宽松模式；收严请生成结束后再切。" in text

    select_idx = text.index("const selectApprovalMode")
    select_block = text[select_idx : select_idx + 700]
    assert "!props.allowRuntimeApprovalSwitch || !isApprovalModeWidening(activeApprovalMode.value, mode)" in select_block
    # 不支持运行时切换的页面（AgentDebug）保持生成中锁死控件的旧行为
    assert "const approvalControlLocked = computed(" in text


def test_embed_chat_enables_runtime_approval_switch_for_chat_input():
    text = EMBED_CHAT.read_text(encoding="utf-8")
    assert ':allow-runtime-approval-switch="true"' in text


def test_approval_mode_util_exposes_widening_helper():
    util = APPROVAL_MODE_UTIL.read_text(encoding="utf-8")

    assert "export function isApprovalModeWidening(" in util
    assert "deny: 0" in util
    assert "ask: 1" in util
    assert "allow: 2" in util
    assert "unattended: 3" in util


def test_embed_chat_switches_through_backend_while_generating():
    text = EMBED_CHAT.read_text(encoding="utf-8")

    assert '@update:approval-mode="handleEmbedApprovalModeChange"' in text
    assert "handleEmbedApprovalModeChange" in text
    assert "/api/v1/chat/conversations/${encodeURIComponent(originConversationId)}/approval-mode" in text
    assert "from_approval_mode: from" in text
    assert "instance_id: config.instanceId" in text

    handler_idx = text.index("const handleEmbedApprovalModeChange")
    handler_block = text[handler_idx : handler_idx + 3400]
    # 生成中只允许放宽；空闲时保持只改本地的旧路径
    assert "isApprovalModeWidening(config.approvalMode, mode)" in handler_block
    assert "if (!generating) {" in handler_block
    # 后端成功后才更新本地状态并保存（只看生成中分支，跳过空闲分支里的本地写入）
    api_idx = handler_block.index("const from = config.approvalMode;")
    api_block = handler_block[api_idx:]
    assert api_block.index("if (!isApiSuccess(res.data))") < api_block.index(
        "config.approvalMode = effectiveMode;"
    )
    # 并发下以服务端返回的生效模式为准，而不是本地目标
    assert "isApprovalMode(data.approval_mode)" in api_block
    assert "const effectiveMode: ApprovalMode" in api_block
    assert "saveRoutingSettings();" in handler_block
    # 成功后自动确认服务端生效模式下本来就不会弹的挂起卡片
    assert "await autoConfirmPendingPermissionsForMode(effectiveMode, originConversationId)" in handler_block
    # 响应回来后会话已切换或组件已卸载：整次结果作废，不碰新会话
    assert "if (seq !== approvalModeSwitchSeq || embedUnmounted) return;" in handler_block
    assert 'if (String(conversationId.value || "").trim() !== originConversationId) return;' in handler_block
    assert 'const originConversationId = String(conversationId.value || "").trim();' in handler_block
    assert 'confirmPendingPermission(msg, true, "once")' in text
    assert 'auto_confirm_modes || []).includes(mode)' in text

    # 生成中判定必须与 ChatInput 的锁定口径一致，否则会出现“界面能切但本轮不生效”
    generating_idx = handler_block.index("const generating =")
    generating_block = handler_block[generating_idx : generating_idx + 260]
    for flag in (
        "isProcessing.value",
        "remoteRunBusy.value",
        "recoveryLocking.value",
        "pendingPermissionLocking.value",
        "sendLocked.value",
    ):
        assert flag in generating_block, flag

    # 快速连点/本地切换时只认最后一次选择的结果
    assert "approvalModeSwitchSeq" in text
    assert "if (seq !== approvalModeSwitchSeq || embedUnmounted) return;" in handler_block
    # 自动确认过程中切走会话后不能继续用旧卡片触发恢复
    assert 'while (!embedUnmounted && String(conversationId.value || "") === originConversationId)' in text
    # 切换响应之后才到达的挂起卡片也自动确认
    assert "runtimeAutoConfirmMode" in text
    assert "watch(runtimeAutoConfirmSignature" in text


def test_permission_event_carries_auto_confirm_modes():
    text = SSE_HANDLERS.read_text(encoding="utf-8")

    assert "auto_confirm_modes?: string[];" in text
    assert "auto_confirm_modes: Array.isArray(data.auto_confirm_modes)" in text
