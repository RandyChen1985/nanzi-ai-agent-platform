from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_both_chat_surfaces_use_shared_saved_report_workflow():
    shared = _read("frontend/src/composables/chat/useSavedReportWorkflow.ts")
    embed = _read("frontend/src/views/EmbedChat.vue")
    embed_saved_report = _read("frontend/src/composables/embed/useEmbedSavedReport.ts")
    embed_combined = f"{embed}\n{embed_saved_report}"
    debug = _read("frontend/src/views/AgentDebug.vue")

    for name in (
        "detectSavedReportDateTemplate",
        "todayDateString",
        "todayMonthString",
        "parseSavedReportTags",
        "renderSavedReportDataToMarkdown",
        "composeSavedReportExecuteMarkdown",
        "extractColumnMetaFromAgentMessage",
        "mergeSavedReportAnalysisIntoResult",
        "buildSavedReportRunParams",
        "extractSavedReportExecuteErrorMessage",
    ):
        assert f"export const {name}" in shared
        if name in ("renderSavedReportDataToMarkdown", "parseSavedReportTags"):
            # 表格渲染/标签解析仅在组合式内部或行为测试中复用，页面入口改为
            # composeSavedReportExecuteMarkdown；这里继续禁止在视图内重复定义。
            assert f"const {name} =" not in embed_combined
            assert f"const {name} =" not in debug
            continue
        assert name in embed_combined
        assert name in debug
        assert f"const {name} =" not in embed_combined
        assert f"const {name} =" not in debug

    assert '@/composables/embed/useEmbedSavedReport' in embed or "@/composables/embed/useEmbedSavedReport" in embed
    assert '@/composables/chat/useSavedReportWorkflow' in embed_saved_report or "@/composables/chat/useSavedReportWorkflow" in embed_saved_report
    assert '@/composables/chat/useSavedReportWorkflow' in debug


def test_chat_surface_refactor_keeps_existing_shared_feature_entrypoints():
    embed = _read("frontend/src/views/EmbedChat.vue")
    debug = _read("frontend/src/views/AgentDebug.vue")

    for source in (embed, debug):
        for contract in (
            "useDatasetPortal",
            "useKnowledgePortal",
            "handleExecuteSavedReport",
            "handleWorkspaceFilePreview",
            "stopGeneration",
            "confirmPendingPermission",
            "submitPendingExternalExecution",
            "ChatCanvas",
            "DatasetPortalDrawer",
            "KnowledgePortalDrawer",
        ):
            assert contract in source


def test_chat_surfaces_keep_permission_and_external_execution_panels():
    embed = _read("frontend/src/views/EmbedChat.vue")
    embed_agent_msg = _read("frontend/src/components/embed/EmbedAgentMessage.vue")
    debug = _read("frontend/src/views/AgentDebug.vue")
    timeline = _read("frontend/src/components/chat/ChatExecutionTimeline.vue")

    assert 'v-if="msg.pendingPermission"' not in timeline
    assert "confirmPendingPermission" not in timeline
    assert "<EmbedAgentMessage" in embed
    assert '@confirm-permission="(confirmed, scope) => confirmPendingPermission(msg, confirmed, scope)"' in embed
    assert '@revoke-permission="revokeSessionPermission(msg)"' in embed
    assert '@submit-external-execution="submitPendingExternalExecution(msg)"' in embed

    for source, is_embed_child in ((embed_agent_msg, True), (debug, False)):
        timeline_at = source.find("<ChatExecutionTimeline")
        permission_at = source.find('v-if="msg.pendingPermission"')
        external_at = source.find('v-if="msg.pendingExternalExecution"')
        assert timeline_at >= 0
        assert permission_at > timeline_at
        assert external_at > permission_at
        # 权限卡已抽成 ToolPermissionCard，允许/拒绝通过 submit(true/false, scope) 回传。
        assert '<ToolPermissionCard' in source
        assert source.find("<ToolPermissionCard") < permission_at
        if is_embed_child:
            assert '@submit="(confirmed, scope) => emit(\'confirm-permission\', confirmed, scope)"' in source
            assert '@revoke="emit(\'revoke-permission\')"' in source
            assert '@click="emit(\'submit-external-execution\')"' in source
        else:
            assert '@submit="(confirmed, scope) => confirmPendingPermission(msg, confirmed, scope)"' in source
            assert '@revoke="revokeSessionPermission(msg)"' in source
            assert '@click="submitPendingExternalExecution(msg)"' in source

    # 允许/拒绝按钮文案与提交语义保留在共享权限卡组件内。
    permission_card = _read("frontend/src/components/chat/ToolPermissionCard.vue")
    assert '@click="submit(true)"' in permission_card
    assert '@click="submit(false)"' in permission_card
    assert "允许" in permission_card
    assert "拒绝" in permission_card


def test_external_execution_resume_consumes_shared_sse_parser_payloads_directly():
    shared = _read("frontend/src/utils/agentscopeSseHandlers.ts")
    resume_stream = shared[shared.index("export async function resumeExternalExecutionStream") :]

    assert "for (const payload of lines)" in resume_stream
    assert "for (const payload of parser.flush())" in resume_stream
    assert 'startsWith("data:")' not in resume_stream


def test_stop_generation_cancels_backend_run_before_aborting_sse():
    embed = _read("frontend/src/views/EmbedChat.vue")
    debug = _read("frontend/src/views/AgentDebug.vue")
    util = _read("frontend/src/utils/cancelConversationRun.ts")

    assert "/api/v1/chat/cancel" in util
    for source in (embed, debug):
        # 只在 stopGeneration 函数体内比较顺序：EmbedChat 里别处（如身份切换重置会话）
        # 也会 abortController.abort()，用全文 find 会把顺序断言打在无关代码上。
        stop_at = source.index("const stopGeneration")
        stop_body = source[stop_at:]
        next_top_level_const = stop_body.find("\nconst ", 1)
        if next_top_level_const > 0:
            stop_body = stop_body[:next_top_level_const]
        cancel_at = stop_body.index("cancelConversationRun(")
        abort_at = stop_body.index("abortController.abort()")
        assert cancel_at < abort_at, "必须先请求后端释放会话锁，再断开本地 SSE"



def test_both_chat_surfaces_use_shared_workspace_canvas_lifecycle():
    shared = _read("frontend/src/composables/chat/useWorkspaceCanvas.ts")
    embed = _read("frontend/src/views/EmbedChat.vue")
    embed_citations = _read("frontend/src/composables/embed/useEmbedCitationsAndPreview.ts")
    embed_combined = f"{embed}\n{embed_citations}"
    debug = _read("frontend/src/views/AgentDebug.vue")

    assert "useEmbedCitationsAndPreview(" in embed
    for name in (
        "canvasVisible",
        "canvasFromWorkspace",
        "canvasData",
        "handleWorkspaceFilePreview",
        "handleOpenCanvas",
        "closeCanvas",
        "revokeActiveBlobUrl",
    ):
        assert name in shared
        assert name in embed_combined
        assert name in debug

    for source in (embed_combined, debug):
        assert "useWorkspaceCanvas" in source
        assert "const canvasVisible = ref" not in source
        assert "const handleWorkspaceFilePreview =" not in source
        assert "const handleOpenCanvas =" not in source

    assert "URL.revokeObjectURL" in shared
    assert "openWorkspaceFileInCanvas" in shared
    assert "shouldAttachWorkspaceSourcePath" in shared


def test_both_chat_surfaces_use_shared_attachment_context_builder():
    shared = _read("frontend/src/composables/chat/useChatAttachments.ts")
    embed = _read("frontend/src/views/EmbedChat.vue")
    debug = _read("frontend/src/views/AgentDebug.vue")

    for source in (embed, debug):
        assert "useChatAttachments" in source
        assert "const buildImageAttachmentHint =" not in source
        assert "const buildSkillAttachmentHint =" not in source
        assert "const appendAttachmentContext =" not in source

    assert "export const useChatAttachments" in shared
    assert "buildKnowledgeBaseAttachmentHint" in shared
    assert "USER_MESSAGE_CONTEXT_DIVIDER" in shared
    assert "getServerAttachmentPath" in shared
    assert "isImageAttachment" in shared


def test_both_chat_surfaces_use_shared_history_date_grouping():
    shared = _read("frontend/src/composables/chat/useChatHistoryGroups.ts")
    embed = _read("frontend/src/views/EmbedChat.vue")
    embed_history = _read("frontend/src/composables/embed/useEmbedHistory.ts")
    debug = _read("frontend/src/views/AgentDebug.vue")

    assert "export const groupChatHistoryByDate" in shared
    assert 'title: "今天"' in shared
    assert 'title: "更早"' in shared
    # 两个聊天面都改用共享的「置顶 + 日期」分组入口；日期分组仍由
    # groupChatHistoryByDate 在共享模块内部完成，不允许各自手写一份分组逻辑。
    assert "export const splitHistoryByPin" in shared
    assert "groupChatHistoryByDate(rest" in shared
    assert "useEmbedHistory(" in embed
    for source in (embed_history, debug):
        assert "splitHistoryByPin" in source
        assert "groupChatHistoryByDate" not in source
        assert "const groupedHistoryList = computed(() =>" in source
        assert 'today: { title: "今天"' not in source


def test_both_chat_surfaces_use_shared_thinking_header_component():
    component = _read("frontend/src/components/chat/ChatThinkingHeader.vue")
    embed = _read("frontend/src/views/EmbedChat.vue")
    debug = _read("frontend/src/views/AgentDebug.vue")
    timeline = _read("frontend/src/components/chat/ChatExecutionTimeline.vue")

    assert 'defineModel<boolean>("expanded"' in component
    assert "isThinking" in component
    assert "stepCount" in component
    assert "hiddenStepCount" in component
    assert "skillSummary" in component
    assert "<ChatThinkingHeader" in timeline
    assert 'v-model:expanded="expanded"' in timeline
    embed_send = _read("frontend/src/composables/embed/useEmbedSendMessage.ts")
    embed_agent_msg = _read("frontend/src/components/embed/EmbedAgentMessage.vue")
    assert "useEmbedSendMessage(" in embed
    assert "<EmbedAgentMessage" in embed
    for source in (embed_agent_msg, debug):
        assert "<ChatThinkingHeader" not in source
        assert "<ChatExecutionTimeline" in source
        assert 'v-model="msg.isThoughtExpanded"' in source
        assert ':skill-badges="getSkillFlowBadgesForMessage(msg, messages)"' in source
    assert "appendAssistantBodyDelta" in embed_send
    assert "appendAssistantBodyDelta" in debug
    assert ":title=\"headerTitle\"" in timeline
    assert '"执行完成"' in timeline
    assert "resolveTimelineCurrentStep" in timeline
    assert "timelineHasPending" in timeline
    assert ':is-thinking="!hasAnswer && (isThinking || hasPending)"' in timeline
    # 折叠决策收敛成一处（纯函数 resolveTimelineExpanded）：生成完（有正文且无 pending）
    # 一律折叠，「思考过程」开关只决定生成过程中是否展开。
    assert "[hasPending, () => props.hasAnswer, () => props.expandThoughts]" in timeline
    assert "resolveTimelineExpanded({" in timeline
    # 用户手动切换过就不再接受自动决策
    assert 'userToggled: userToggledExpanded.value' in timeline
    assert "过程消息" not in timeline
    assert "reasoning" in timeline
    assert "tool" in timeline
    assert "mergeTimelineLogs" in timeline
    assert "skillBadges" in timeline
    assert "skillNoticeLabel" in timeline
    assert "headerSkillSummary" in timeline
    # AI 消息列必须带宽度上限、不能满宽铺开。上限现在跟「隐藏聊天头像」开关联动
    # （藏头像时放开到满宽），所以断言这对绑定，而不是钉死某一串 class。
    assert 'class="w-full min-w-0"' in embed_agent_msg
    assert "hideChatAvatar ? 'max-w-full' : 'max-w-[90%]'" in embed_agent_msg


def test_both_chat_surfaces_share_stream_trace_and_citation_normalization():
    shared = _read("frontend/src/utils/agentscopeSseHandlers.ts")
    embed = _read("frontend/src/views/EmbedChat.vue")
    embed_send = _read("frontend/src/composables/embed/useEmbedSendMessage.ts")
    debug = _read("frontend/src/views/AgentDebug.vue")

    assert "useEmbedSendMessage(" in embed
    for name in ("applyStreamTraceId", "mergeStreamCitations"):
        assert f"export function {name}" in shared
        assert name in embed_send
        assert name in debug
    assert "chunk_id" in shared
    assert "doc_name" in shared
    # 顶层 trace_id 优先：嵌套事件的 data.data.trace_id 属于子智能体，
    # 不能覆盖本轮主 trace（否则产物归集、断线重放、取消全对不上那一轮）。
    assert "data?.trace_id || data?.data?.trace_id" in shared
    assert 'msg.trace_id = incoming as T["trace_id"]' in shared


def test_embed_chat_uses_shared_sse_parser_for_process_events():
    embed = _read("frontend/src/views/EmbedChat.vue")
    embed_send = _read("frontend/src/composables/embed/useEmbedSendMessage.ts")

    assert "useEmbedSendMessage(" in embed
    assert "const sseLineParser = createSseLineParser();" in embed_send
    assert "sseLineParser.feed(decoder.decode(value, { stream: true }))" in embed_send
    assert 'let buffer = ""; // 缓冲区，用于处理跨 chunk 的不完整行' not in embed
    assert 'let buffer = ""; // 缓冲区，用于处理跨 chunk 的不完整行' not in embed_send


def test_embed_chat_keeps_ltm_state_outside_workspace_canvas_extraction():
    embed = _read("frontend/src/views/EmbedChat.vue")
    embed_send = _read("frontend/src/composables/embed/useEmbedSendMessage.ts")
    send_message_index = embed.index("useEmbedSendMessage({")

    for declaration in (
        "const activeLtmPreference = ref<any>(null)",
        "const ignoreLtmThisTurn = ref(false)",
        "const ltmAlertedInSession = ref(false)",
        "const handleIgnoreLtm = () =>",
    ):
        assert embed.count(declaration) == 1
        assert embed.index(declaration) < send_message_index

    assert "watch(conversationId, () =>" in embed
    assert "const ltmIgnoredVal = options.ignoreLtmThisTurn.value" in embed_send
    assert ':active-ltm-preference="activeLtmPreference"' in embed
    assert '@ignore-ltm="handleIgnoreLtm"' in embed


def test_agent_message_actions_wait_until_stream_finishes():
    embed = _read("frontend/src/views/EmbedChat.vue")
    embed_agent_msg = _read("frontend/src/components/embed/EmbedAgentMessage.vue")
    debug = _read("frontend/src/views/AgentDebug.vue")

    assert "<EmbedAgentMessage" in embed
    assert ':is-last-agent-message="msg.id === lastAgentMessage?.id"' in embed
    assert 'v-if="!(isProcessing && isLastAgentMessage)"' in embed_agent_msg
    # 操作栏容器新增 sm:overflow-x-visible（桌面端不再滚动），用稳定前缀匹配。
    actions_row_class = "flex min-w-0 max-w-full flex-nowrap items-center space-x-2 overflow-x-auto"
    assert actions_row_class in embed_agent_msg
    assert embed_agent_msg.index('v-if="!(isProcessing && isLastAgentMessage)"') < embed_agent_msg.index(
        actions_row_class
    )
    # 原生 title 已按 c790b226 全量移除，改用 aria-label + 自定义 Tooltip。
    assert 'aria-label="复制"' in embed_agent_msg
    assert 'aria-label="复制"' in debug


def test_agent_debug_removes_redundant_top_mode_selector_and_aligns_chat_input_routing():
    debug = _read("frontend/src/views/AgentDebug.vue")
    assert "智能委派 (Auto)" not in debug
    assert "指定智能体 (Specific)" not in debug
    assert "agentDropdownRef" not in debug
    assert "showAgentDropdown" not in debug
    assert ":routing-mode=\"debugMode === 'specific' ? 'expert' : 'auto'\"" in debug
    assert ":expert-agent-id=\"agentParams.agent_id || ''\"" in debug
    assert '@switch-to-auto="debugMode = \'auto\'; agentParams.agent_id = null"' in debug
    assert "@switch-to-expert=\"(id: string) => { debugMode = 'specific'; agentParams.agent_id = id }\"" in debug
    assert 'title="清空会话"' not in debug
    assert "运行逻辑" not in debug
    # 移除顶部【清空/运行逻辑】按钮后，原专属处理随之成为不可达死代码，须一并清理
    assert "showLogicFlowModal" not in debug
    assert "AgentLogicFlowModal" not in debug
    assert "clearHistory" not in debug


def test_chat_surfaces_share_sandbox_workspace_composable():
    shared = _read("frontend/src/composables/chat/useSandboxWorkspace.ts")
    embed = _read("frontend/src/views/EmbedChat.vue")
    debug = _read("frontend/src/views/AgentDebug.vue")

    assert "export function useSandboxWorkspace" in shared
    assert "useSandboxWorkspace" in embed
    assert "useSandboxWorkspace" in debug
    assert "@/composables/chat/useSandboxWorkspace" in embed
    assert "@/composables/chat/useSandboxWorkspace" in debug

    for state_or_method in (
        "sandboxWorkspaceStatus",
        "sandboxWorkspaceInstanceId",
        "sandboxWorkspaceStartedAt",
        "sandboxWorkspaceUptimeSeconds",
        "sandboxWorkspaceError",
        "sandboxBackend",
        "ensureSandboxWorkspace",
        "refreshSandboxWorkspaceStatus",
        "handleStopSandboxWorkspaceRequest",
        "stopSandboxWorkspace",
        "restartSandboxWorkspace",
        "openDockerTerminal",
    ):
        assert state_or_method in shared


def test_agent_debug_binds_sandbox_workspace_actions_and_terminals():
    debug = _read("frontend/src/views/AgentDebug.vue")

    assert ':sandbox-workspace-status="sandboxWorkspaceStatus"' in debug
    assert ':sandbox-workspace-instance-id="sandboxWorkspaceInstanceId"' in debug
    assert ':sandbox-backend="sandboxBackend"' in debug
    assert '@start-sandbox-workspace="ensureSandboxWorkspace"' in debug
    assert '@refresh-sandbox-workspace="refreshSandboxWorkspaceStatus"' in debug
    assert '@stop-sandbox-workspace="handleStopSandboxWorkspaceRequest"' in debug
    assert '@restart-sandbox-workspace="restartSandboxWorkspace"' in debug
    assert '@open-docker-terminal="openDockerTerminal"' in debug

    assert "<DockerTerminalModal" in debug
    assert "<K8sTerminalModal" in debug
    assert "<ConfirmModal" in debug


