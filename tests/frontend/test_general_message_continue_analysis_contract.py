from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
COMPONENT = ROOT / "frontend/src/components/chat/MessageContinueAnalysis.vue"
CONTINUE_ACTIONS = ROOT / "frontend/src/components/chat/continueAnalysisActions.ts"
EMBED = ROOT / "frontend/src/views/EmbedChat.vue"
DEBUG = ROOT / "frontend/src/views/AgentDebug.vue"
AGENT_SCHEMA = ROOT / "app/schemas/agent.py"
AGENT_MANAGER = ROOT / "app/services/ai/agent_manager.py"
AGENT_SERVICE = ROOT / "app/services/ai/agent_service.py"
EXECUTION_STEP = ROOT / "app/services/ai/pipeline/steps/execution_step.py"
CHAT_ENDPOINT = ROOT / "app/api/v1/endpoints/chat.py"


def test_generic_continue_analysis_contains_asset_prompts_and_emits_queries():
    source = COMPONENT.read_text(encoding="utf-8")
    # 动作文案已抽到共享模块（移动端操作抽屉复用同一批），断言指向唯一来源。
    actions = CONTINUE_ACTIONS.read_text(encoding="utf-8")

    assert '<span aria-hidden="true">✨</span>' not in source
    for label in ("生成可视化分析报告", "保存为 Markdown", "保存为 Word", "提炼生成 Skill"):
        assert label in actions
    assert "CONTINUE_ANALYSIS_ACTIONS" in source
    assert 'emit("select", action.query)' in source
    assert "直接调用 create_skills 工具" in actions
    assert "scope 使用 personal" in actions
    assert "不要只输出 Skill 草稿，必须实际调用工具创建" in actions
    assert "当前工作区的 docs 目录" in actions
    assert "完整路径" in actions
    assert "合法的 ```chart ECharts 代码块" in actions
    assert "图表数据必须完全来自当前回复" in actions
    assert "数据不足以生成可靠图表" in actions
    # 移动端抽屉改由公共壳承载（自绘遮罩已删除），桌面浮层保留。
    assert "<MobileActionSheet" in source
    assert ':open="open && props.isMobile"' in source
    assert "absolute bottom-full" in source
    assert 'aria-label="关闭继续分析"' in source


def test_generic_continue_analysis_is_wired_to_non_chatbi_agent_messages():
    embed_send = (ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts").read_text(encoding="utf-8")
    embed_routing = (ROOT / "frontend/src/composables/embed/useEmbedRoutingAndAgents.ts").read_text(encoding="utf-8")
    embed_agent_msg = (ROOT / "frontend/src/components/embed/EmbedAgentMessage.vue").read_text(encoding="utf-8")
    for source_path in (EMBED, DEBUG):
        source = source_path.read_text(encoding="utf-8")
        is_embed = source_path == EMBED
        combined = f"{source}\n{embed_send}\n{embed_routing}" if is_embed else source
        msg_surface = embed_agent_msg if is_embed else source
        if is_embed:
            assert "useEmbedSendMessage(" in source
            assert "useEmbedRoutingAndAgents(" in source
            assert "<EmbedAgentMessage" in source
            assert ':is-general-agent="isGeneralAgentMessage(msg)"' in source
            assert '@quick-question="(content, action, sourceContent) => handleQuickQuestion(content, action, sourceContent)"' in source
        assert 'import MessageContinueAnalysis from "@/components/chat/MessageContinueAnalysis.vue"' in msg_surface
        assert "<MessageContinueAnalysis" in msg_surface
        assert ":is-mobile=" in msg_surface
        if is_embed:
            assert "@select=\"(query) => emit('quick-question', query, 'send', visibleStreamBody(msg))\"" in msg_surface
        else:
            assert "@select=\"(query) => handleQuickQuestion(query, 'send', visibleStreamBody(msg))\"" in msg_surface
        assert "msg.agentType === 'GENERAL'" in combined or 'msg.agentType === "GENERAL"' in combined
        assert "isGeneralAgentMessage(msg)" in source
        assert "!msg.chatbiInsight?.actions?.length" in msg_surface
        assert "if (data.agent_type)" in combined
        assert "!msg.isThinking" in msg_surface


def test_saved_report_execute_attaches_chatbi_continue_analysis():
    embed_saved = (ROOT / "frontend/src/composables/embed/useEmbedSavedReport.ts").read_text(encoding="utf-8")
    embed_send = (ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts").read_text(encoding="utf-8")
    embed_agent_msg = (ROOT / "frontend/src/components/embed/EmbedAgentMessage.vue").read_text(encoding="utf-8")
    for source_path in (EMBED, DEBUG):
        source = source_path.read_text(encoding="utf-8")
        is_embed = source_path == EMBED
        combined = f"{source}\n{embed_saved}\n{embed_send}" if is_embed else source
        msg_surface = embed_agent_msg if is_embed else source
        if is_embed:
            assert "useEmbedSavedReport(" in source
            assert "useEmbedSendMessage(" in source
            assert "<EmbedAgentMessage" in source
            assert '@chatbi-continue-select="handleChatBIContinueSelect"' in source
        assert "chatbi_insight" in combined
        assert "agentMsg.value.chatbiInsight = execResult.chatbi_insight" in combined
        assert "<ChatBIContinueAnalysis" in msg_surface
        assert "msg.chatbiInsight?.actions?.length" in msg_surface
        # 黄金报表「继续分析」须强制走查数智能体，并保证会话 ID 以写入 last_data_result
        if is_embed:
            assert "@select=\"(query) => emit('chatbi-continue-select', query)\"" in msg_surface
        else:
            assert "@select=\"handleChatBIContinueSelect\"" in msg_surface
        assert "forceDataQueryAgentOnce" in source
        assert "armDataQueryAgentForFollowup" in source
        assert "forcedDataAgentIdForTurn" in combined
        assert "Redis last_data_result" in combined or "last_data_result" in combined
        assert "if (!conversationId.value)" in combined or "if (!options.conversationId.value)" in combined


def test_generic_continue_analysis_preserves_selected_message_context():
    for source_path in (EMBED, DEBUG):
        source = source_path.read_text(encoding="utf-8")
        assert "sourceContent?: string" in source
        assert "USER_MESSAGE_CONTEXT_DIVIDER" in source
        assert "【被点击的 AI 回复】" in source


def test_agent_type_is_carried_from_resolved_config_to_sse_meta():
    schema = AGENT_SCHEMA.read_text(encoding="utf-8")
    manager = AGENT_MANAGER.read_text(encoding="utf-8")
    service = AGENT_SERVICE.read_text(encoding="utf-8")
    execution_step = EXECUTION_STEP.read_text(encoding="utf-8")

    assert "agent_type: AgentType = AgentType.GENERAL" in schema
    assert "agent_type=resolve_agent_type(agent)" in manager
    assert "agent_type=resolve_agent_type(version.agent)" in manager
    assert "def _public_agent_type(agent_config: Any) -> str:" in service
    # meta 事件组装已搬入 pipeline execution_step，SSE meta 仍携带公开 agent_type。
    assert '"type": "meta"' in execution_step
    assert '"agent_type": _public_agent_type(agent_config)' in execution_step


def test_conversation_history_preserves_agent_type_for_generic_actions():
    endpoint = CHAT_ENDPOINT.read_text(encoding="utf-8")
    assert "agent_type_by_name" in endpoint
    assert 'message["agent_type"] = agent_type' in endpoint
    assert '"agent_type": agent_type_by_id.get(str(r.agent_id))' in endpoint
