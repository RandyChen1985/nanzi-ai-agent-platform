from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_agent_model_issue_helper_covers_fallback_blocking_and_override():
    src = (ROOT / "frontend/src/utils/agentModelIssue.ts").read_text(encoding="utf-8")
    assert "export function getAgentModelIssueBadge(" in src
    assert "export function resolveComposerModelIssueState(" in src
    assert "label: '模型异常'" in src
    assert "label: '不可用'" in src
    assert "blockSend: false" in src
    assert "blockSend: true" in src
    assert "const overrideModel = String(params.selectedModel || '').trim()" in src
    assert "当前临时选择的模型「${overrideModel}」不可用" in src
    assert "model_name: overrideModel" in src
    assert "const fallbackVerb = isMissingBinding ? '将使用' : '将自动回退至'" in src


def test_expert_cascade_menu_and_settings_show_model_issue_badge():
    menu_src = (ROOT / "frontend/src/components/embed/ExpertCascadeMenu.vue").read_text(
        encoding="utf-8"
    )
    assert "getAgentModelIssueBadge" in menu_src
    assert 'data-testid="expert-model-issue-badge"' in menu_src

    settings_src = (ROOT / "frontend/src/components/embed/ChatSettings.vue").read_text(
        encoding="utf-8"
    )
    assert "agent.model_issue" in settings_src
    assert "模型不可用" in settings_src


def test_chat_input_renders_top_banner_and_blocks_send_only_without_fallback():
    input_src = (ROOT / "frontend/src/components/embed/ChatInput.vue").read_text(
        encoding="utf-8"
    )
    assert "resolveComposerModelIssueState" in input_src
    assert 'data-testid="composer-model-issue-banner"' in input_src
    assert 'data-testid="composer-model-issue-switch-btn"' in input_src
    assert 'data-testid="composer-model-issue-admin-btn"' in input_src
    assert "!composerModelIssue.value.blockSend" in input_src
    assert "openModelDropdownForSwitch" in input_src
    # 横幅位于 data-tour="composer" 内部顶部，避免遮挡 bottom-full 浮层
    composer_pos = input_src.index('data-tour="composer"')
    banner_pos = input_src.index('data-testid="composer-model-issue-banner"')
    clear_undo_pos = input_src.index('data-testid="composer-clear-undo"')
    assert composer_pos < banner_pos < clear_undo_pos
    # 快捷指令点击不可绕过 blockSend
    assert input_src.count("if (composerModelIssue.value.blockSend)") >= 2


def test_embed_chat_wires_agent_model_issue_and_admin_route():
    embed_src = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    routing_src = (ROOT / "frontend/src/composables/embed/useEmbedRoutingAndAgents.ts").read_text(encoding="utf-8")
    recovery_src = (ROOT / "frontend/src/composables/embed/useEmbedStreamRecovery.ts").read_text(encoding="utf-8")
    assert "useEmbedRoutingAndAgents(" in embed_src
    assert ':agent-model-issue="effectiveChatAgent?.model_issue || null"' in embed_src
    assert '@manage-model-issue="handleManageModelIssue"' in embed_src
    assert '@refresh-models="refreshChatModelAndAgentHealth(true)"' in embed_src
    assert "useEmbedStreamRecovery(" in embed_src
    assert "refreshChatModelAndAgentHealth: (force = false) => refreshChatModelAndAgentHealth(force)" in embed_src
    assert "options.refreshChatModelAndAgentHealth(false)" in recovery_src
    assert 'const handleManageModelIssue =' in routing_src
    assert "window.self !== window.top" in routing_src

    input_src = (ROOT / "frontend/src/components/embed/ChatInput.vue").read_text(encoding="utf-8")
    assert 'emit("refresh-models")' in input_src

    debug_src = (ROOT / "frontend/src/views/AgentDebug.vue").read_text(encoding="utf-8")
    assert '@refresh-models="fetchModels"' in debug_src


def test_sse_fallback_handler_surfaces_reason():
    sse_src = (ROOT / "frontend/src/utils/agentscopeSseHandlers.ts").read_text(
        encoding="utf-8"
    )
    assert "const reason = String(data.reason || \"\").trim();" in sse_src
    assert "const reasonText = reason || \"调用失败\";" in sse_src
