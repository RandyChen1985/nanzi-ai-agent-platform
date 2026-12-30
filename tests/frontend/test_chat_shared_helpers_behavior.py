import json
import re
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.no_infrastructure


def _run_typescript(module_path: str, expression: str, require_setup: str | None = None):
    if require_setup is None:
        require_setup = f"""
const path = require('path');
const requireModule = id => {{
  if (id.startsWith('./')) {{
    const dependencyPath = path.resolve(path.dirname({json.dumps(module_path)}), id + '.ts');
    const dependencySource = fs.readFileSync(dependencyPath, 'utf8');
    const dependencyCode = ts.transpileModule(dependencySource, {{
      compilerOptions: {{ module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }}
    }}).outputText;
    const dependencyRef = {{ exports: {{}} }};
    new Function('module', 'exports', 'require', dependencyCode)(dependencyRef, dependencyRef.exports, requireModule);
    return dependencyRef.exports;
  }}
  return require(id);
}};
"""
    script = f"""
(async () => {{
const fs = require('fs');
const ts = require('./frontend/node_modules/typescript');
const source = fs.readFileSync({json.dumps(module_path)}, 'utf8');
const code = ts.transpileModule(source, {{
  compilerOptions: {{ module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }}
}}).outputText;
const moduleRef = {{ exports: {{}} }};
{require_setup}
new Function('module', 'exports', 'require', code)(moduleRef, moduleRef.exports, requireModule);
const api = moduleRef.exports;
const result = await (async () => {{ {expression} }})();
process.stdout.write(JSON.stringify(result));
}})().catch(error => {{ console.error(error); process.exit(1); }});
"""
    completed = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


def test_attachment_context_builder_keeps_all_attachment_prompt_variants():
    result = _run_typescript(
        "frontend/src/composables/chat/useChatAttachments.ts",
        """
const workflow = api.useChatAttachments({
  buildKnowledgeBaseAttachmentHint: line => `KNOWLEDGE:${line}`
});
return {
  knowledge: workflow.appendAttachmentContext('问题', [{ type: 'knowledge_base', url: 'kb-1', filename: '知识库' }]),
  image: workflow.appendAttachmentContext('', [{ type: 'local_file', url: '/data/a.png', filename: 'a.png', ext: 'png' }]),
  skill: workflow.appendAttachmentContext('执行', [{ type: 'skill', url: 's1', filename: '分析 (技能)', skillMeta: { name: 'analysis', description: '说明' } }]),
  directory: workflow.appendAttachmentContext('检查', [{ type: 'local_dir', url: '/data/jobs', filename: 'jobs' }])
};
""",
        """
const loadTsModule = id => {
  const resolved = id.startsWith('@/') ? 'frontend/src/' + id.slice(2) : id;
  const target = resolved.endsWith('.ts') ? resolved : resolved + '.ts';
  const dependencyCode = ts.transpileModule(fs.readFileSync(target, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
  }).outputText;
  const dependencyRef = { exports: {} };
  new Function('module', 'exports', 'require', dependencyCode)(
    dependencyRef, dependencyRef.exports, requireModule
  );
  return dependencyRef.exports;
};
const requireModule = id => {
  if (id === '@/utils/attachmentImages') return {
    // 真实契约：技能附件不再解析任何文件系统路径（正文已由后端预载）
    getServerAttachmentPath: file => file.type === 'skill' ? '' : file.url,
    isImageAttachment: file => file.ext === 'png'
  };
  // useChatAttachments 还会引入技能禁用判定（真实实现，避免这里写死成"永不禁用"）
  if (id === '@/utils/skillForbidden') return loadTsModule(id);
  return require(id);
};
""",
    )

    assert result["knowledge"].startswith("问题\n\n---\n\nKNOWLEDGE:")
    assert "dataset_id：kb-1" in result["knowledge"]
    assert result["image"].startswith("\n\n---\n\n用户本轮已从服务器挂载图片：a.png")
    assert "/data/a.png" in result["image"]
    assert "skills meta 为：name: analysis, description: 说明" in result["skill"]
    assert "技能 ID：s1" in result["skill"]
    assert "/app/data/skills" not in result["skill"], "技能提示不该带任何文件系统路径"
    assert "服务器本地目录：jobs" in result["directory"]


def test_agentscope_stream_dispatcher_keeps_reasoning_separate_from_answer():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '回答', reasoningContent: '' };
const consumed = api.dispatchAgentscopeStreamEvent(
  msg,
  { type: 'reasoning_content', content: '思考片段' },
  () => {}
);
return { consumed, content: msg.content, reasoningContent: msg.reasoningContent };
""",
    )

    assert result == {
        "consumed": True,
        "content": "回答",
        "reasoningContent": "思考片段",
    }


def test_agentscope_stream_dispatcher_appends_answer_delta_incrementally():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '', isThinking: true };
const consumed = api.dispatchAgentscopeStreamEvent(
  msg,
  { type: 'answer_delta', content: '正文片段', phase: 'synthesis' },
  () => {}
);
return { consumed, content: msg.content, isThinking: msg.isThinking };
""",
    )

    assert result == {
        "consumed": True,
        "content": "正文片段",
        "isThinking": False,
    }


def test_run_config_event_sets_message_timeout_snapshot():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '' };
const consumed = api.dispatchAgentscopeStreamEvent(
  msg,
  { type: 'run_config', agent_max_toolcall_timeout: 300 },
  () => {}
);
return { consumed, timeout: msg.agentMaxToolcallTimeoutSeconds };
""",
    )

    assert result == {"consumed": True, "timeout": 300}


def test_stale_pending_watchdog_uses_message_timeout_snapshot():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const makeMessage = () => ({
  content: '',
  agentMaxToolcallTimeoutSeconds: 300,
  logs: [{ id: 'agent-1', title: '主 Agent', details: '', status: 'pending', category: 'agent', started_at: 1000 }],
});
const before = makeMessage();
const beforeChanged = api.markStalePendingStreamLogs(before, 300999);
const after = makeMessage();
const afterChanged = api.markStalePendingStreamLogs(after, 301000);
return {
  beforeChanged,
  beforeStatus: before.logs[0].status,
  afterChanged,
  afterStatus: after.logs[0].status,
};
""",
    )

    assert result == {
        "beforeChanged": False,
        "beforeStatus": "pending",
        "afterChanged": True,
        "afterStatus": "error",
    }


def test_stale_pending_watchdog_falls_back_to_180_seconds_without_snapshot():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = {
  content: '',
  logs: [{ id: 'agent-1', title: '主 Agent', details: '', status: 'pending', category: 'agent', started_at: 1000 }],
};
const beforeChanged = api.markStalePendingStreamLogs(msg, 180999);
const afterChanged = api.markStalePendingStreamLogs(msg, 181000);
return { beforeChanged, afterChanged, status: msg.logs[0].status };
""",
    )

    assert result == {
        "beforeChanged": False,
        "afterChanged": True,
        "status": "error",
    }


def test_agentscope_stream_dispatcher_keeps_todo_as_a_timeline_sibling():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '', processTimeline: [] };
const consumed = api.dispatchAgentscopeStreamEvent(
  msg,
  { type: 'todo_update', todos: [
    { content: '检索知识库', status: 'in_progress' },
    { content: '整理答案', status: 'pending' },
  ] },
  () => {}
);
return {
  consumed,
  kinds: msg.processTimeline.map(item => item.kind),
  todo: msg.processTimeline[0],
};
""",
    )

    assert result["consumed"] is True
    assert result["kinds"] == ["todo"]
    assert result["todo"]["counts"] == {"pending": 1, "in_progress": 1, "completed": 0}


def test_agentscope_stream_dispatcher_clears_todo_card_on_empty_update():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '', processTimeline: [] };
api.dispatchAgentscopeStreamEvent(msg, {
  type: 'todo_update',
  todos: [{ content: '执行任务', status: 'in_progress' }],
}, () => {});
api.dispatchAgentscopeStreamEvent(msg, { type: 'todo_update', todos: [] }, () => {});
return msg.processTimeline;
""",
    )

    assert result == []


def test_process_narration_handler_is_shared_across_chat_surfaces():
    handlers = (ROOT / "frontend/src/utils/agentscopeSseHandlers.ts").read_text(encoding="utf-8")
    embed = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    embed_send = (ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts").read_text(encoding="utf-8")
    debug = (ROOT / "frontend/src/views/AgentDebug.vue").read_text(encoding="utf-8")

    assert "export function applyProcessNarrationEvent" in handlers
    assert "export function collapseSecondaryFoldsOnBody" in handlers
    assert "export function appendAssistantBodyDelta" in handlers
    assert "export function isDuplicateAssistantBodyDelta" in handlers
    assert "msg.isProcessNarrationExpanded = false" in handlers
    assert "msg.isReasoningExpanded = false" in handlers
    assert "msg.isThoughtExpanded = false" in handlers
    assert "useEmbedSendMessage(" in embed
    assert "appendAssistantBodyDelta" in embed_send
    assert "appendAssistantBodyDelta" in debug
    assert 'case "process_narration":' in handlers
    assert 'case "process_narration_commit":' in handlers
    assert 'case "process_narration_promote":' in handlers
    assert 'case "retraction":' in handlers
    assert "data.final === false" in handlers
    assert "msg.processNarrationPending" in handlers
    assert "msg.isThinking = false" in handlers
    assert "<EmbedAgentMessage" in embed
    embed_agent_msg = (ROOT / "frontend/src/components/embed/EmbedAgentMessage.vue").read_text(encoding="utf-8")
    assert "<ChatExecutionTimeline" in embed_agent_msg
    assert "<ChatExecutionTimeline" in debug
    assert "processTimeline" in handlers
    assert "syncProcessTimelineLog" in embed_send
    assert "syncProcessTimelineLog" in debug
    timeline = (ROOT / "frontend/src/components/chat/ChatExecutionTimeline.vue").read_text(encoding="utf-8")
    assert ':title="headerTitle"' in timeline
    assert '"执行完成"' in timeline
    assert "resolveTimelineCurrentStep" in timeline
    assert "timelineHasPending" in timeline
    assert "item.kind === 'text'" in timeline
    assert "item.status === 'pending'" in timeline
    assert "process_narration_promote" in (
        ROOT / "frontend/src/composables/embed/useEmbedInteractiveActions.ts"
    ).read_text(encoding="utf-8")
    assert "useEmbedInteractiveActions(" in embed
    assert "process_narration_promote" in debug
    assert ':skill-badges="getSkillFlowBadgesForMessage(msg, messages)"' in embed_agent_msg
    assert ':skill-badges="getSkillFlowBadgesForMessage(msg, messages)"' in debug
    assert "skillNoticeLabel" in timeline
    assert "深度思考" in timeline
    assert "item.textKind === 'reasoning'" in timeline
    assert "CpuChipIcon" in timeline
    assert "isReasoningBodyOpen" in timeline
    assert "isReasoningContentExpanded" in timeline
    assert "formatDuration(item.execution_time_ms)" in timeline
    assert "item.textKind === 'reasoning' ? '🧠'" not in timeline
    assert "text-violet-500" not in timeline
    assert "<blockquote" in timeline
    assert "border-l-2 border-gray-200" in timeline
    # iconFor 仍服务于复制文本序列化，界面渲染由 WrenchScrewdriverIcon 接管。
    assert "🔧" in timeline
    assert "WrenchScrewdriverIcon" in timeline
    assert "isToolTimelineItem" in timeline
    assert 'v-if="isToolTimelineItem(child)"' in timeline
    assert 'if (item.subagent || item.status === "error" || item.category === "tool_resolution") return false;' in timeline
    assert "🛠️" not in timeline
    assert ".thought-status-dot" in timeline
    assert "shrink-0 truncate rounded-full border border-primary/10 bg-primary/5" in (
        ROOT / "frontend/src/components/chat/ChatThinkingHeader.vue"
    ).read_text(encoding="utf-8")


def test_todo_card_follows_thought_timeline_on_both_chat_surfaces():
    embed = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    embed_agent_msg = (ROOT / "frontend/src/components/embed/EmbedAgentMessage.vue").read_text(encoding="utf-8")
    debug = (ROOT / "frontend/src/views/AgentDebug.vue").read_text(encoding="utf-8")

    assert "<ChatExecutionTimeline" in embed_agent_msg
    embed_msg_at = embed.find("<EmbedAgentMessage")
    embed_todo_at = embed.find("<ChatTodoCard")
    assert embed_msg_at >= 0
    assert embed_todo_at > embed_msg_at

    timeline_at = debug.find("<ChatExecutionTimeline")
    todo_at = debug.find("<ChatTodoCard")
    assert timeline_at >= 0
    assert todo_at > timeline_at


def test_todo_card_supports_collapse_close_and_auto_collapse_when_completed():
    source = (ROOT / "frontend/src/components/chat/ChatTodoCard.vue").read_text(encoding="utf-8")

    assert "ref(true)" in source
    assert "aria-expanded" in source
    assert "折叠任务清单" in source
    assert "展开任务清单" in source
    assert "关闭任务清单" in source
    assert "watch(" in source
    assert "todo.value.counts" in source
    assert "todo.value.counts?.completed === todo.value.todos.length" in source


def test_embed_chat_treats_every_parsed_sse_event_as_stream_activity():
    embed = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    embed_send = (ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts").read_text(encoding="utf-8")
    assert "useEmbedSendMessage(" in embed
    assert 'if (dataStr === "[DONE]") {\n            isChatStreamDone = true;\n            break;\n          }' in embed_send
    assert "// Any SSE data frame means the stream is alive" in embed_send
    assert 'if (dataStr === "[DONE]") continue;\n        options.resetStallTimer();\n        try' in embed_send


def test_execution_timeline_uses_readable_width_cap_instead_of_full_column():
    timeline = (ROOT / "frontend/src/components/chat/ChatExecutionTimeline.vue").read_text(encoding="utf-8")
    header = (ROOT / "frontend/src/components/chat/ChatThinkingHeader.vue").read_text(encoding="utf-8")
    embed = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    embed_agent_msg = (ROOT / "frontend/src/components/embed/EmbedAgentMessage.vue").read_text(encoding="utf-8")
    debug = (ROOT / "frontend/src/views/AgentDebug.vue").read_text(encoding="utf-8")

    assert "<EmbedAgentMessage" in embed
    assert "max-w-[42rem]" in timeline
    assert "lg:max-w-[48rem]" in timeline
    assert "2xl:max-w-[52rem]" in timeline
    assert "max-w-[90%]" not in timeline
    assert "bg-gray-50/90" not in timeline
    assert "dark:bg-gray-800/80" not in timeline
    assert 'class="min-w-0 flex-1 truncate text-[10px] font-normal text-gray-400"' in header
    assert "visibleStreamBody(msg) || msg.groundingBlocked || msg.businessConfirmation" in embed_agent_msg
    assert "'min-h-0 bg-transparent'" in embed_agent_msg
    assert "msg.content || (msg.citations && msg.citations.length) || msg.chatbiInsight" in debug
    assert "'overflow-visible bg-transparent'" in debug
    # AI 消息列必须带宽度上限、不能满宽铺开。上限现在跟「隐藏聊天头像」开关联动
    # （藏头像时放开到满宽），所以断言这对绑定，而不是钉死某一串 class。
    assert 'class="w-full min-w-0"' in embed_agent_msg
    assert "hideChatAvatar ? 'max-w-full' : 'max-w-[90%]'" in embed_agent_msg
    assert "flex space-x-3 items-start max-w-[90%]" in debug


def test_thinking_header_keeps_chevron_pinned_right_and_truncates_action_summary():
    header = (ROOT / "frontend/src/components/chat/ChatThinkingHeader.vue").read_text(encoding="utf-8")

    # 展开/折叠时箭头不能左右跳：中间区始终 flex-1、右侧箭头区始终 ml-auto
    assert 'class="flex min-w-0 flex-1 items-center gap-1.5 overflow-hidden sm:gap-2"' in header
    assert ":class=\"{ 'flex-1': expanded }\"" not in header
    assert 'class="ml-auto flex shrink-0 items-center gap-1.5 text-gray-400 sm:gap-2"' in header
    assert "expanded ? 'ml-auto" not in header
    # actionSummary 需用 block + truncate 才能触发省略号，不能用 inline-flex 硬裁字
    assert 'class="hidden min-w-0 truncate text-[10px] font-normal text-gray-500 dark:text-gray-400 sm:block"' in header
    assert "sm:inline-flex items-center text-[10px]" not in header


def test_execution_timeline_uses_compact_nested_step_spacing():
    timeline = (ROOT / "frontend/src/components/chat/ChatExecutionTimeline.vue").read_text(encoding="utf-8")

    assert 'class="mt-0.5 space-y-0.5 px-1 py-0.5"' in timeline
    # 时间线整体不套「固定高度 + 内部滚动」的盒子，否则嵌套步骤的紧凑间距会被破坏；
    # 旁白正文同样不限高（流式打字时要看得见新字）。
    assert "overflow-y-auto" not in timeline
    assert "max-h-[min(520px,60vh)]" not in timeline
    assert 'class="rounded-md px-1 py-0.5 text-[12px] leading-5' in timeline
    assert 'class="ml-5 mt-0.5 border-l' in timeline
    assert 'class="mb-0 flex items-center gap-1 text-[10px]' in timeline
    assert 'class="space-y-0"' in timeline
    assert 'class="rounded-md px-1 py-0.5 text-[11px]' in timeline


def test_execution_timeline_pending_rows_use_indicator_without_full_row_background():
    timeline = (ROOT / "frontend/src/components/chat/ChatExecutionTimeline.vue").read_text(encoding="utf-8")

    assert "'border-l-2 border-primary/60': child.status === 'pending'" not in timeline
    assert "'border-l-2 border-primary/60': item.status === 'pending'" not in timeline
    assert "bg-primary/[0.05]" not in timeline
    assert "dark:bg-primary/10" not in timeline


def test_execution_timeline_pending_indicator_precedes_content_and_action_rows_align_duration():
    timeline = (ROOT / "frontend/src/components/chat/ChatExecutionTimeline.vue").read_text(encoding="utf-8")

    assert timeline.count('class="flex w-full items-center gap-2 text-left"') >= 4
    assert 'class="thought-status-dot shrink-0"' in timeline
    assert timeline.index('class="thought-status-dot shrink-0"') < timeline.index('class="min-w-0 flex-1 truncate"')
    assert 'class="w-fit max-w-full whitespace-pre-wrap break-words font-sans"' in timeline


def test_execution_timeline_does_not_use_thought_shimmer():
    timeline = (ROOT / "frontend/src/components/chat/ChatExecutionTimeline.vue").read_text(encoding="utf-8")
    process_timeline = (ROOT / "frontend/src/utils/processTimeline.ts").read_text(encoding="utf-8")
    embed = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    debug = (ROOT / "frontend/src/views/AgentDebug.vue").read_text(encoding="utf-8")

    assert "thought-shimmer-text" not in timeline
    assert "shouldShowThoughtShimmer" not in process_timeline
    assert "thought-shimmer-text" not in embed
    assert "thought-shimmer-text" not in debug


def test_embed_chat_pending_log_rows_do_not_use_blue_active_border():
    embed = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")

    assert "border-l-2 border-primary/55" not in embed


def test_process_narration_does_not_enter_the_body_until_promote():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '', processTimeline: [], isThinking: true };
api.dispatchAgentscopeStreamEvent(msg, { type: 'process_narration', content: '我先查询。' }, () => {});
const mid = { content: msg.content, pending: msg.processTimeline[0]?.pending, isThinking: msg.isThinking };
api.dispatchAgentscopeStreamEvent(msg, { type: 'process_narration_promote', content: '我先查询。' }, () => {});
return {
  mid,
  content: msg.content,
  timeline: msg.processTimeline,
  isThinking: msg.isThinking,
};
""",
    )

    assert result["mid"] == {"content": "", "pending": True, "isThinking": True}
    assert result["content"] == "我先查询。"
    assert result["timeline"] == []
    assert result["isThinking"] is False


def test_candidate_answer_delta_can_be_retracted_without_finishing_the_stream():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '', processTimeline: [], isThinking: true };
api.dispatchAgentscopeStreamEvent(msg, { type: 'answer_delta', content: '候选正文', phase: 'candidate' }, () => {});
api.dispatchAgentscopeStreamEvent(msg, { type: 'retraction', content: '', final: false }, () => {});
return { content: msg.content, isThinking: msg.isThinking, timeline: msg.processTimeline };
""",
    )

    assert result == {"content": "", "isThinking": True, "timeline": []}


def test_embed_chat_invalidates_raf_buffer_before_dispatching_retraction():
    embed = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    embed_send = (ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts").read_text(encoding="utf-8")
    assert "useEmbedSendMessage(" in embed
    handler = embed_send.index("const handleBufferedBodyEvent")
    retraction = embed_send.index('if (data.type === "retraction")', handler)
    dispatcher = embed_send.index("dispatchAgentscopeStreamEvent(", handler)

    assert "pendingContentBuffer = \"\"" in embed_send[retraction:dispatcher]
    assert "cancelAnimationFrame(contentRafId)" in embed_send[retraction:dispatcher]
    assert embed_send.index("if (handleBufferedBodyEvent(data))", handler) < dispatcher


def test_embed_chat_total_duration_stays_live_until_main_stream_finishes():
    embed = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    embed_send = (ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts").read_text(encoding="utf-8")
    assert "useEmbedSendMessage(" in embed

    assert "const finishThoughtTimer = (msg: Message) =>" in embed
    helper_start = embed.index("const finishThoughtTimer = (msg: Message) =>")
    helper_end = embed.index("const clearStallTimer", helper_start)
    helper = embed[helper_start:helper_end]
    assert "Date.now() - msg.thoughtStartTime" in helper
    assert "msg.thoughtDuration =" in helper
    assert "clearInterval(thoughtTimer)" in helper
    assert "thoughtTimer = null" in helper

    handler_start = embed_send.index("const handleBufferedBodyEvent")
    handler_end = embed_send.index("if (data.type) flushContentBuffer();", handler_start)
    assert "clearThoughtTimer" not in embed_send[handler_start:handler_end]
    assert "clearInterval(thoughtTimer)" not in embed_send[handler_start:handler_end]

    main_stream_finally = embed_send.index("    } finally {", handler_end)
    main_stream = embed_send[handler_end:main_stream_finally]
    assert 'if (data.type === "permission_required") {\n                options.clearThoughtTimer();' in main_stream
    assert main_stream.count("options.clearThoughtTimer()") == 1
    final_cleanup = embed_send.index("finalizeAllPendingStreamLogs(", main_stream_finally)
    assert re.search(
        r"finalizeAllPendingStreamLogs\(\s*agentMsg\.value",
        embed_send[final_cleanup:final_cleanup + 200],
    )
    assert "options.finishThoughtTimer(agentMsg.value);" in embed_send[main_stream_finally:final_cleanup]


def test_process_narration_from_parallel_agents_stays_on_separate_timeline_items():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '', processTimeline: [] };
api.dispatchAgentscopeStreamEvent(msg, { type: 'process_narration', content: '先查营收', agent_name: 'PrimaryAgent' }, () => {});
api.dispatchAgentscopeStreamEvent(msg, { type: 'process_narration', content: '先检索手册', agent_name: 'SecondaryAgent' }, () => {});
api.dispatchAgentscopeStreamEvent(msg, { type: 'process_narration_commit', content: '先查营收', agent_name: 'PrimaryAgent' }, () => {});
return msg.processTimeline.map((item) => ({
  content: item.content,
  pending: item.pending,
  sourceId: item.sourceId,
}));
""",
    )

    assert result == [
        {"content": "先查营收", "pending": False, "sourceId": "PrimaryAgent"},
        {"content": "先检索手册", "pending": True, "sourceId": "SecondaryAgent"},
    ]


def test_thinking_end_finishes_pending_reasoning_in_shared_dispatcher():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '', processTimeline: [] };
api.dispatchAgentscopeStreamEvent(msg, { type: 'reasoning_content', content: '内部推理' }, () => {});
api.dispatchAgentscopeStreamEvent(msg, { type: 'thinking', phase: 'end' }, () => {});
return msg.processTimeline;
""",
    )

    assert result[0]["textKind"] == "reasoning"
    assert result[0]["pending"] is False
    assert result[0]["execution_time_ms"] >= 1


def test_agent_debug_routes_thinking_through_shared_dispatcher():
    debug = (ROOT / "frontend/src/views/AgentDebug.vue").read_text(encoding="utf-8")
    main_loop = debug.split("const sendMessage")[-1].split("const applyPermissionStreamEvent")[0]
    thinking_before_dispatch = main_loop.find('else if (data.type === "thinking")')
    dispatch_idx = main_loop.find("dispatchAgentscopeStreamEvent(agentMsg.value")
    assert dispatch_idx >= 0
    assert thinking_before_dispatch == -1 or thinking_before_dispatch > dispatch_idx


def test_process_narration_promote_removes_candidate_from_message_and_timeline():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '', processTimeline: [] };
api.applyProcessNarrationEvent(msg, { type: 'process_narration', content: '你好，我先介绍一下能力。' });
api.applyProcessNarrationEvent(msg, { type: 'process_narration_promote', content: '你好，我先介绍一下能力。' });
return {
  content: msg.content,
  processNarration: msg.processNarration || '',
  processNarrationPending: msg.processNarrationPending || '',
  timeline: msg.processTimeline
};
""",
    )

    assert result == {
        "content": "你好，我先介绍一下能力。",
        "processNarration": "",
        "processNarrationPending": "",
        "timeline": [],
    }


def test_promote_with_leading_newline_removes_candidate_when_body_already_started():
    """正文以 \\n\\n 开头且与文字同 chunk 时，promote 也应删掉时间线候选，避免整段正文重复展示。"""
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '上一轮正文', processTimeline: [] };
api.applyProcessNarrationEvent(msg, { type: 'process_narration', content: '\\n\\n最终报告第一段' });
api.applyProcessNarrationEvent(msg, { type: 'process_narration', content: '第二段' });
api.applyProcessNarrationEvent(msg, { type: 'process_narration_promote', content: '\\n\\n最终报告第一段第二段' });
return msg.processTimeline;
""",
    )

    assert result == []


def test_promote_with_crlf_removes_candidate_when_body_already_started():
    """正文含 \\r\\n 换行时，promote 也应删掉时间线候选，避免与正文气泡重复。"""
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '上一轮正文', processTimeline: [] };
api.applyProcessNarrationEvent(msg, { type: 'process_narration', content: '最终报告\\r\\n第一段' });
api.applyProcessNarrationEvent(msg, { type: 'process_narration_promote', content: '最终报告\\r\\n第一段' });
return msg.processTimeline;
""",
    )

    assert result == []


def test_process_narration_collapses_blank_lines_without_touching_answer_text():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const msg = { content: '', processTimeline: [] };
api.applyProcessNarrationEvent(msg, { type: 'process_narration', content: '\\n\\n\\n我先查询。\\n\\n' });
api.applyProcessNarrationEvent(msg, { type: 'process_narration', content: '\\n\\n然后整理结果。\\n\\n\\n' });
api.applyProcessNarrationEvent(msg, { type: 'process_narration_commit', content: '\\n\\n\\n我先查询。\\n\\n然后整理结果。\\n\\n\\n' });
return {
  narration: msg.processNarration,
  pending: msg.processNarrationPending,
  timeline: msg.processTimeline,
  answer: msg.content,
};
""",
    )

    assert result["narration"] == "我先查询。\n\n然后整理结果。"
    assert result["pending"] == ""
    assert result["timeline"][0]["content"] == "我先查询。\n\n然后整理结果。"
    assert result["answer"] == ""


def test_plain_answer_delta_discards_only_uncommitted_narration_candidate():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const noTool = { content: '', processTimeline: [] };
api.applyProcessNarrationEvent(noTool, { type: 'process_narration', content: '你好。' });
api.appendAssistantBodyDelta(noTool, '你好。');

const withTool = { content: '', processTimeline: [] };
api.applyProcessNarrationEvent(withTool, { type: 'process_narration', content: '我先查询。' });
api.applyProcessNarrationEvent(withTool, { type: 'process_narration_commit', content: '我先查询。' });
api.appendAssistantBodyDelta(withTool, '最终结果');

return {
  noTool: noTool.processTimeline,
  withTool: withTool.processTimeline,
};
""",
    )

    assert result["noTool"] == []
    assert result["withTool"][0]["content"] == "我先查询。"
    assert result["withTool"][0]["pending"] is False


def test_append_assistant_body_delta_skips_replayed_full_answer():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const intro = '好的，根据已获取的公开信息，为您整理晋景新能 (01783.HK) 的最新情况。';
const body = intro + '\\n\\n' + '正文段落。'.repeat(12);
const msg = { content: body, processTimeline: [] };
api.appendAssistantBodyDelta(msg, 'Let me fetch detailed reports.' + body.replace(/\\n\\n/g, ''));
api.appendAssistantBodyDelta(msg, '补充一句新结论。');
const incremental = { content: intro, processTimeline: [] };
api.appendAssistantBodyDelta(incremental, '继续往下写。');
return {
  skippedReplay: msg.content,
  incremental: incremental.content,
};
""",
    )

    assert result["skippedReplay"].startswith("好的，根据已获取的公开信息")
    assert result["skippedReplay"].count("好的，根据已获取的公开信息") == 1
    assert result["skippedReplay"].endswith("补充一句新结论。")
    assert result["incremental"] == "好的，根据已获取的公开信息，为您整理晋景新能 (01783.HK) 的最新情况。继续往下写。"


def test_append_assistant_body_delta_keeps_unique_suffix_when_whitespace_differs():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const streamed = 'Hello world. More text here that is long.';
const msg = { content: streamed, processTimeline: [] };
api.appendAssistantBodyDelta(msg, 'Hello world.\\nMore text here that is long. UNIQUE CONCLUSION.');
return msg.content;
""",
    )

    assert result.startswith("Hello world.")
    assert result.count("Hello world.") == 1
    assert result.endswith("UNIQUE CONCLUSION.")


def test_process_timeline_keeps_narration_and_tool_order_and_updates_tool_details():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.appendTimelineNarrationDelta(target, '先查时间');
api.commitTimelineNarration(target, '先查时间');
api.upsertTimelineLog(target, { id: 'tool-1', title: '调用工具: time', status: 'pending', category: 'tool' });
api.upsertTimelineLog(target, { id: 'tool-1', details: '结果: 12:00', status: 'success' });
api.appendTimelineNarrationDelta(target, '再整理结果');
return target.processTimeline;
""",
    )

    assert [item["kind"] for item in result] == ["text", "text"]
    assert result[0]["content"] == "先查时间"
    assert result[0]["children"][0]["details"] == "结果: 12:00"
    assert result[0]["children"][0]["status"] == "success"
    assert result[1]["content"] == "再整理结果"


def test_process_timeline_groups_following_tools_under_committed_narration():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.appendTimelineNarrationDelta(target, '我先查看负载。');
api.commitTimelineNarration(target, '我先查看负载。');
api.upsertTimelineLog(target, { id: 'bash', title: '工具完成: Bash', details: '', status: 'success', category: 'tool' });
api.upsertTimelineLog(target, { id: 'process', title: '工具完成: list_process', details: '', status: 'success', category: 'tool' });
api.appendTimelineNarrationDelta(target, '我已拿到数据。');
api.commitTimelineNarration(target, '我已拿到数据。');
api.upsertTimelineLog(target, { id: 'top-level', title: '模型调用: DeepSeek', details: '', status: 'success', category: 'model' });
return target.processTimeline;
""",
    )

    assert result[0]["kind"] == "text"
    assert [child["id"] for child in result[0]["children"]] == ["bash", "process"]
    assert result[1]["kind"] == "text"
    assert result[1]["children"] == []
    assert result[2]["kind"] == "log"


def test_process_timeline_keeps_tool_at_top_level_without_committed_narration():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.upsertTimelineLog(target, { id: 'tool-1', title: '工具完成: Bash', details: '', status: 'success', category: 'tool' });
return target.processTimeline;
""",
    )

    assert result == [{
        "kind": "log",
        "id": "tool-1",
        "title": "工具完成: Bash",
        "details": "",
        "status": "success",
        "category": "tool",
        "isExpanded": False,
        "children": [],
        "childrenExpanded": True,
    }]


def test_hydrate_history_process_timeline_drops_pending_and_appends_reasoning():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
return api.hydrateHistoryProcessTimeline(
  [
    { kind: 'text', id: 'n1', textKind: 'narration', content: '我先搜一下', pending: false, children: [] },
    { kind: 'text', id: 'n2', textKind: 'narration', content: '最终报告', pending: true },
    { kind: 'log', id: 'tool-1', title: '调用工具: search', details: 'ok', status: 'success', category: 'tool' },
  ],
  '深度思考正文',
);
""",
    )

    kinds = [(item["kind"], item.get("textKind"), item.get("pending")) for item in result]
    assert ("text", "narration", True) not in kinds
    assert result[0]["content"] == "我先搜一下"
    assert result[-1]["textKind"] == "reasoning"
    assert result[-1]["content"] == "深度思考正文"
    assert result[-1]["pending"] is False


def test_process_timeline_backfills_logs_received_outside_timeline():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = { processTimeline: [
  { kind: 'text', id: 'n1', textKind: 'narration', content: '先查一下', pending: false },
  { kind: 'log', id: 'tool-1', title: '工具完成: search', details: '', status: 'success' }
] };
const merged = api.mergeTimelineLogs(target.processTimeline, [
  { id: 'tool-1', title: '工具完成: search', details: '', status: 'success' },
  { id: 'model-2', title: '模型调用: DeepSeek', details: '', status: 'pending' }
]);
return merged;
""",
    )

    assert [item["id"] for item in result] == ["n1", "tool-1", "model-2"]


def test_process_timeline_groups_route_stages_under_resolution_parent():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const items = [
  { kind: 'log', id: 'route:target_config', title: '加载目标专家配置', status: 'success', execution_time_ms: 5900 },
  { kind: 'log', id: 'route:target_selection', title: '判断并匹配目标专家', status: 'success', execution_time_ms: 5900 },
  { kind: 'log', id: 'route:candidate_catalog', title: '获取可用专家', status: 'success', execution_time_ms: 1 },
  { kind: 'log', id: 'route:knowledge_catalog', title: '准备知识资源范围', status: 'success', execution_time_ms: 12 },
  { kind: 'log', id: 'route:router_model', title: '匹配目标专家', status: 'success', execution_time_ms: 5900 },
  { kind: 'log', id: 'route:target_permission', title: '校验目标专家权限', status: 'success', execution_time_ms: 1 },
  { kind: 'log', id: 'agent_reply_1', title: 'Agent 回复开始', status: 'success' },
];
return api.groupRouteTimelineItems(items);
""",
    )

    assert [item["id"] for item in result] == ["route:target_config", "agent_reply_1"]
    assert [child["id"] for child in result[0]["children"]] == [
        "route:target_selection",
        "route:candidate_catalog",
        "route:knowledge_catalog",
        "route:router_model",
        "route:target_permission",
    ]


def test_process_timeline_preserves_route_group_collapsed_state():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const items = [
  { kind: 'log', id: 'route:target_config', title: '加载目标专家配置', status: 'success' },
  { kind: 'log', id: 'route:target_selection', title: '判断并匹配目标专家', status: 'success' },
];
return api.groupRouteTimelineItems(items, false)[0].childrenExpanded;
""",
    )

    assert result is False


def test_process_timeline_drops_legacy_router_duplicate_when_target_selection_exists():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const items = [
  { kind: 'log', id: 'route:target_config', title: '加载目标专家配置', status: 'success' },
  { kind: 'log', id: 'route:target_selection', title: '判断并匹配目标专家', status: 'success' },
  { kind: 'log', id: 'router_7', title: '智能路由决策', status: 'success' },
];
return api.groupRouteTimelineItems(items).map((item) => item.id);
""",
    )

    assert result == ["route:target_config"]


def test_process_timeline_step_count_excludes_hidden_legacy_router_duplicate():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const items = [
  { kind: 'log', id: 'route:target_config', title: '加载目标专家配置', status: 'success' },
  { kind: 'log', id: 'route:target_selection', title: '判断并匹配目标专家', status: 'success' },
  { kind: 'log', id: 'router_7', title: '智能路由决策', status: 'success' },
];
const grouped = api.groupRouteTimelineItems(items);
return api.countTimelineSteps(grouped);
""",
    )

    assert result == 2


def test_process_timeline_finishes_reasoning_even_when_narration_is_the_last_item():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.appendTimelineReasoningDelta(target, '思考中');
api.appendTimelineNarrationDelta(target, '开始执行');
api.finishTimelineReasoning(target);
return target.processTimeline;
""",
    )

    assert result[0]["textKind"] == "reasoning"
    assert result[0]["pending"] is False
    assert result[0]["execution_time_ms"] >= 1
    assert result[1]["textKind"] == "narration"


def test_reasoning_duration_stops_when_process_narration_starts():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.appendTimelineReasoningDelta(target, '内部推理');
api.appendTimelineNarrationDelta(target, '开始执行');
return target.processTimeline;
""",
    )

    assert result[0]["textKind"] == "reasoning"
    assert result[0]["pending"] is False
    assert result[0]["execution_time_ms"] >= 1
    assert result[1]["textKind"] == "narration"
    assert result[1]["pending"] is True


def test_reasoning_content_stays_open_while_pending_and_collapses_when_finished():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.appendTimelineReasoningDelta(target, '内部推理');
const pending = target.processTimeline[0];
const pendingOpen = api.isReasoningContentExpanded(pending);
api.finishTimelineReasoning(target);
const finishedClosed = api.isReasoningContentExpanded(pending);
pending.contentExpanded = true;
const forcedOpen = api.isReasoningContentExpanded(pending);
return { pendingOpen, finishedClosed, forcedOpen };
""",
    )

    assert result == {
        "pendingOpen": True,
        "finishedClosed": False,
        "forcedOpen": True,
    }


def test_process_timeline_promotes_narration_when_parallel_log_is_interleaved():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.appendTimelineNarrationDelta(target, '你好');
api.upsertTimelineLog(target, { id: 'other-agent-log', title: '其他 Agent', status: 'success' });
api.promoteTimelineNarration(target, '你好');
return target.processTimeline;
""",
    )

    assert [item["kind"] for item in result] == ["log"]


def test_process_timeline_keeps_parallel_agent_narration_on_separate_items():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.appendTimelineNarrationDelta(target, '先查营收', 'PrimaryAgent');
api.appendTimelineNarrationDelta(target, '先检索手册', 'SecondaryAgent');
api.appendTimelineNarrationDelta(target, '，再对比去年', 'PrimaryAgent');
api.commitTimelineNarration(target, '先查营收，再对比去年', 'PrimaryAgent');
return target.processTimeline.map((item) => ({
  kind: item.kind,
  content: item.content,
  pending: item.pending,
  sourceId: item.sourceId,
  sourceLabel: item.sourceLabel,
}));
""",
    )

    assert result == [
        {
            "kind": "text",
            "content": "先查营收，再对比去年",
            "pending": False,
            "sourceId": "PrimaryAgent",
            "sourceLabel": "PrimaryAgent",
        },
        {
            "kind": "text",
            "content": "先检索手册",
            "pending": True,
            "sourceId": "SecondaryAgent",
            "sourceLabel": "SecondaryAgent",
        },
    ]


def test_process_timeline_does_not_nest_permission_logs_under_narration():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.appendTimelineNarrationDelta(target, '我先调用工具。');
api.commitTimelineNarration(target, '我先调用工具。');
api.upsertTimelineLog(target, {
  id: 'permission_1',
  title: '工具调用需要确认',
  details: '参数: {}',
  status: 'pending',
  category: 'permission',
});
api.upsertTimelineLog(target, {
  id: 'external_1',
  title: '需要客户端执行工具',
  details: '参数: {}',
  status: 'pending',
  category: 'external',
});
return target.processTimeline.map((item) => ({
  kind: item.kind,
  id: item.id,
  category: item.category,
  children: (item.children || []).map((child) => child.id),
}));
""",
    )

    assert result[0]["kind"] == "text"
    assert result[0]["children"] == []
    assert [item["id"] for item in result[1:]] == ["permission_1", "external_1"]
    assert [item["category"] for item in result[1:]] == ["permission", "external"]


def test_process_timeline_resolves_current_step_for_collapsed_header():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const pending = api.resolveTimelineCurrentStep([
  { kind: 'text', id: 'n1', textKind: 'narration', content: '准备搜索', pending: true },
  { kind: 'log', id: 'tool-1', title: '调用工具: search', details: '关键词', status: 'pending' }
], true);
const finished = api.resolveTimelineCurrentStep([
  { kind: 'log', id: 'tool-1', title: '工具完成: search', details: '', status: 'success' }
], false);
return { pending, finished };
""",
    )

    assert result == {"pending": "调用工具 · search · 进行中", "finished": ""}


def test_process_timeline_counts_nested_pending_tools_as_in_progress():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const committedWithChild = [
  {
    kind: 'text',
    id: 'n1',
    textKind: 'narration',
    content: '我先搜索。',
    pending: false,
    children: [{ kind: 'log', id: 'tool-1', title: '调用工具: search', details: '', status: 'pending' }],
  },
];
const idle = [
  {
    kind: 'text',
    id: 'n1',
    textKind: 'narration',
    content: '我先搜索。',
    pending: false,
    children: [{ kind: 'log', id: 'tool-1', title: '工具完成: search', details: '', status: 'success' }],
  },
];
return {
  nestedPending: api.timelineHasPending(committedWithChild),
  nestedStep: api.resolveTimelineCurrentStep(committedWithChild, api.timelineHasPending(committedWithChild)),
  idle: api.timelineHasPending(idle),
};
""",
    )

    assert result == {
        "nestedPending": True,
        "nestedStep": "调用工具 · search · 进行中",
        "idle": False,
    }


def test_process_timeline_ignores_whitespace_only_narration_delta():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.appendTimelineNarrationDelta(target, ' \\n\\t\\u200b');
return target.processTimeline || [];
""",
    )

    assert result == []


def test_workspace_canvas_keeps_workspace_toggle_and_debug_title_normalization():
    result = _run_typescript(
        "frontend/src/composables/chat/useWorkspaceCanvas.ts",
        """
const canvas = api.useWorkspaceCanvas({
  getConversationId: () => 'conv-1',
  resolveFileUrl: value => value,
  showToast: () => {},
  normalizeDirectPayloadTitle: true
});
await canvas.handleWorkspaceFilePreview({ path: '/workspace/a.md', name: 'a.md' });
const firstOpen = {
  visible: canvas.canvasVisible.value,
  title: canvas.canvasData.value.title,
  pinned: canvas.canvasPinned.value
};
canvas.canvasPinned.value = true;
const manuallyPinned = canvas.canvasPinned.value;
await canvas.handleWorkspaceFilePreview({ path: '/workspace/a.md', name: 'a.md' });
const toggledClosed = canvas.canvasVisible.value;
await canvas.handleOpenCanvas({ type: 'html', title: '', content: '<p>x</p>', sourcePath: '/workspace/a.md' });
return {
  firstOpen,
  manuallyPinned,
  toggledClosed,
  direct: canvas.canvasData.value,
  reopenedPinned: canvas.canvasPinned.value
};
""",
        """
const ref = initial => {
  let current = initial;
  const target = { watchers: [] };
  Object.defineProperty(target, 'value', {
    get: () => current,
    set: value => { current = value; target.watchers.forEach(watcher => watcher(value)); }
  });
  return target;
};
const requireModule = id => {
  if (id === 'vue') return { ref, watch: (target, callback) => target.watchers.push(callback), onUnmounted: () => {} };
  if (id === '@/utils/axios') return { default: { get: async () => ({ data: '' }) } };
  if (id === '@/utils/generatedFilePreview') return { openGeneratedFileInCanvas: async () => true };
  if (id === '@/utils/httpErrorDetail') return { readErrorDetail: async () => undefined };
  // useWorkspaceCanvas 文本预览改成「取字节 + 自行探测编码」后新增的依赖：
  // 这里给个透传 mock，等价于「UTF-8 无 BOM、无替换字符」
  if (id === '@/utils/textEncoding') return {
    decodeAxiosTextData: (data) => ({
      text: typeof data === 'string' ? data : '',
      encoding: 'utf-8',
      lossy: false,
    }),
  };
  if (id === '@/utils/workspaceFilePreview') return {
    isSameWorkspacePreviewPath: (left, right) => left === right,
    // 多文件 HTML 目录预览：本用例不验换票，统一回退 srcdoc（等价于票据不可用）
    isWorkspaceHtmlPreview: name => /\.html?$/i.test(String(name || '')),
    requestWorkspaceServeTicket: async () => null,
    computeServeRenewalDelay: () => 0,
    shouldAttachWorkspaceSourcePath: () => true,
    resolveWorkspaceScriptLanguage: () => null,
    resolveWorkspaceCanvasType: () => 'code',
    resolveDocumentViewerMime: () => undefined,
    getWorkspaceFileExtension: name => {
      const parts = name.split('.');
      return parts.length < 2 ? '' : '.' + parts.pop().toLowerCase();
    },
    // 画布分派用的是「仅 Office」集合（.md/.ts 等文本格式必须留在 'code'），
    // 与 useWorkspaceCanvas.ts 的 import 面保持一致，否则 canvas://file 分支会拿到 undefined
    OFFICE_PREVIEW_EXTENSIONS: new Set(['.docx', '.doc', '.xlsx', '.xls', '.xlsm', '.pptx']),
    openWorkspaceFileInCanvas: async options => options.onOpen({ type: 'code', title: options.name, content: 'preview' })
  };
  return require(id);
};
""",
    )

    # 工作空间里打开画布：不默认钉住（预览文件时不该把对话区占满）
    assert result["firstOpen"] == {"visible": True, "title": "a.md", "pinned": False}
    # 用户仍可手动钉住工作空间画布
    assert result["manuallyPinned"] is True
    assert result["toggledClosed"] is False
    assert result["direct"] == {"type": "html", "title": "文件预览", "content": "<p>x</p>"}
    # 对话消息里打开画布：仍然默认钉住（有意保留，方便并排看画布与对话）
    assert result["reopenedPinned"] is True


def test_workspace_canvas_direct_payload_keeps_document_meta_for_office_preview():
    """调试页（normalizeDirectPayloadTitle: true）直连画布时，documentMeta 必须传到画布。

    真跑分支逻辑：`type: 'document'` 且 content 不以 `canvas://` 开头 → 走 normalize 分支。
    该分支是白名单式重建对象，白名单漏了 documentMeta，Office 预览就拿不到 filename/mime。
    同时确认**白名单语义没变**（sourcePath 这类上下文仍然不进画布）。
    """
    result = _run_typescript(
        "frontend/src/composables/chat/useWorkspaceCanvas.ts",
        """
const canvas = api.useWorkspaceCanvas({
  getConversationId: () => 'conv-1',
  resolveFileUrl: value => value,
  showToast: () => {},
  normalizeDirectPayloadTitle: true
});
await canvas.handleOpenCanvas({
  type: 'document',
  title: '',
  content: '/api/v1/chat/fs/preview?path=/workspace/report.docx',
  sourcePath: '/workspace/report.docx',
  documentMeta: {
    filename: 'report.docx',
    mime: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
  }
});
return canvas.canvasData.value;
""",
        """
const ref = initial => {
  let current = initial;
  const target = { watchers: [] };
  Object.defineProperty(target, 'value', {
    get: () => current,
    set: value => { current = value; target.watchers.forEach(watcher => watcher(value)); }
  });
  return target;
};
const requireModule = id => {
  if (id === 'vue') return { ref, watch: (target, callback) => target.watchers.push(callback), onUnmounted: () => {} };
  if (id === '@/utils/axios') return { default: { get: async () => ({ data: '' }) } };
  if (id === '@/utils/generatedFilePreview') return { openGeneratedFileInCanvas: async () => true };
  if (id === '@/utils/httpErrorDetail') return { readErrorDetail: async () => undefined };
  // useWorkspaceCanvas 文本预览改成「取字节 + 自行探测编码」后新增的依赖：
  // 这里给个透传 mock，等价于「UTF-8 无 BOM、无替换字符」
  if (id === '@/utils/textEncoding') return {
    decodeAxiosTextData: (data) => ({
      text: typeof data === 'string' ? data : '',
      encoding: 'utf-8',
      lossy: false,
    }),
  };
  if (id === '@/utils/workspaceFilePreview') return {
    isSameWorkspacePreviewPath: (left, right) => left === right,
    // 多文件 HTML 目录预览：本用例不验换票，统一回退 srcdoc（等价于票据不可用）
    isWorkspaceHtmlPreview: name => /\.html?$/i.test(String(name || '')),
    requestWorkspaceServeTicket: async () => null,
    computeServeRenewalDelay: () => 0,
    shouldAttachWorkspaceSourcePath: () => true,
    resolveWorkspaceScriptLanguage: () => null,
    resolveWorkspaceCanvasType: () => 'code',
    resolveDocumentViewerMime: () => undefined,
    getWorkspaceFileExtension: name => {
      const parts = name.split('.');
      return parts.length < 2 ? '' : '.' + parts.pop().toLowerCase();
    },
    OFFICE_PREVIEW_EXTENSIONS: new Set(['.docx', '.doc', '.xlsx', '.xls', '.xlsm', '.pptx']),
    openWorkspaceFileInCanvas: async options => options.onOpen({ type: 'code', title: options.name, content: 'preview' })
  };
  return require(id);
};
""",
    )

    assert result["title"] == "文件预览"
    assert result["documentMeta"]["filename"] == "report.docx"
    assert result["documentMeta"]["mime"].endswith("wordprocessingml.document")
    # 白名单语义不变：上下文类字段（sourcePath）仍然不会进画布
    assert "sourcePath" not in result


def test_workspace_canvas_mobile_keeps_workspace_and_skips_pin():
    result = _run_typescript(
        "frontend/src/composables/chat/useWorkspaceCanvas.ts",
        """
const canvas = api.useWorkspaceCanvas({
  getConversationId: () => 'conv-1',
  resolveFileUrl: value => value,
  showToast: () => {},
  isMobile: () => true
});
await canvas.handleWorkspaceFilePreview({ path: '/workspace/b.html', name: 'b.html' });
return {
  visible: canvas.canvasVisible.value,
  pinned: canvas.canvasPinned.value,
  fromWorkspace: canvas.canvasFromWorkspace.value
};
""",
        """
const ref = initial => {
  let current = initial;
  const target = { watchers: [] };
  Object.defineProperty(target, 'value', {
    get: () => current,
    set: value => { current = value; target.watchers.forEach(watcher => watcher(value)); }
  });
  return target;
};
const requireModule = id => {
  if (id === 'vue') return { ref, watch: (target, callback) => target.watchers.push(callback), onUnmounted: () => {} };
  if (id === '@/utils/axios') return { default: { get: async () => ({ data: '' }) } };
  if (id === '@/utils/generatedFilePreview') return { openGeneratedFileInCanvas: async () => true };
  if (id === '@/utils/httpErrorDetail') return { readErrorDetail: async () => undefined };
  // useWorkspaceCanvas 文本预览改成「取字节 + 自行探测编码」后新增的依赖：
  // 这里给个透传 mock，等价于「UTF-8 无 BOM、无替换字符」
  if (id === '@/utils/textEncoding') return {
    decodeAxiosTextData: (data) => ({
      text: typeof data === 'string' ? data : '',
      encoding: 'utf-8',
      lossy: false,
    }),
  };
  if (id === '@/utils/workspaceFilePreview') return {
    isSameWorkspacePreviewPath: (left, right) => left === right,
    // 多文件 HTML 目录预览：本用例不验换票，统一回退 srcdoc（等价于票据不可用）
    isWorkspaceHtmlPreview: name => /\.html?$/i.test(String(name || '')),
    requestWorkspaceServeTicket: async () => null,
    computeServeRenewalDelay: () => 0,
    shouldAttachWorkspaceSourcePath: () => true,
    openWorkspaceFileInCanvas: async options => options.onOpen({ type: 'html', title: options.name, content: '<p>x</p>' })
  };
  return require(id);
};
""",
    )

    assert result == {
        "visible": True,
        "pinned": False,
        "fromWorkspace": True,
    }


def test_saved_report_shared_helpers_keep_parameter_and_error_behavior():
    result = _run_typescript(
        "frontend/src/composables/chat/useSavedReportWorkflow.ts",
        """
return {
  dateParams: api.buildSavedReportRunParams(
    { params_schema: [{ name: 'date_range', type: 'date_range' }] },
    { dateRange: 'custom_range', startDate: '2026-07-01', endDate: '2026-07-15', monthRange: '', startMonth: '', endMonth: '' }
  ),
  monthParams: api.buildSavedReportRunParams(
    { params_schema: [{ name: 'month_range', type: 'month_range' }] },
    { dateRange: '', startDate: '', endDate: '', monthRange: 'custom_month_range', startMonth: '2026-01', endMonth: '2026-06' }
  ),
  tags: api.parseSavedReportTags('经营, 异常，经营 重点'),
  permissionError: api.extractSavedReportExecuteErrorMessage({ response: { status: 403 } }),
  markdown: api.renderSavedReportDataToMarkdown({ rows: [{ name: 'A|B', value: 3 }] })
};
""",
    )

    assert result["dateParams"] == {
        "date_range": "custom_range",
        "start_date": "2026-07-01",
        "end_date": "2026-07-15",
    }
    assert result["monthParams"] == {
        "month_range": "custom_month_range",
        "start_month": "2026-01",
        "end_month": "2026-06",
    }
    assert result["tags"] == ["经营", "异常", "重点"]
    assert "暂无该报表所需数据权限" in result["permissionError"]
    assert "A\\|B" in result["markdown"]


def test_saved_report_shared_helpers_keep_custom_runtime_parameters():
    result = _run_typescript(
        "frontend/src/composables/chat/useSavedReportWorkflow.ts",
        """
return api.buildSavedReportRunParams(
  { params_schema: [
    { name: 'department', type: 'text' },
    { name: 'min_amount', type: 'number' },
    { name: 'region', type: 'select', options: ['华东', '华南'] }
  ] },
  { dateRange: '', startDate: '', endDate: '', monthRange: '', startMonth: '', endMonth: '', customParams: { department: '研发部', min_amount: 100, region: '华东' } }
);
""",
    )

    assert result == {"department": "研发部", "min_amount": 100, "region": "华东"}


def test_history_date_grouping_keeps_existing_boundaries_and_order():
    result = _run_typescript(
        "frontend/src/composables/chat/useChatHistoryGroups.ts",
        """
const now = new Date('2026-07-15T12:00:00');
const items = [
  { id: 'today', created_at: '2026-07-15T10:00:00' },
  { id: 'yesterday', created_at: '2026-07-14T10:00:00' },
  { id: 'three', created_at: '2026-07-12T10:00:00' },
  { id: 'older', created_at: null }
];
return api.groupChatHistoryByDate(items, now).map(group => ({
  id: group.id,
  itemIds: group.items.map(item => item.id)
}));
""",
    )

    assert result == [
        {"id": "today", "itemIds": ["today"]},
        {"id": "yesterday", "itemIds": ["yesterday"]},
        {"id": "threeDays", "itemIds": ["three"]},
        {"id": "older", "itemIds": ["older"]},
    ]


def test_stream_normalizers_keep_top_level_trace_and_dedupe_citations():
    """trace_id 归一化：顶层优先，且子代理的嵌套 trace 不能覆盖主轮次。

    旧实现让 `data.data.trace_id`（子智能体）覆盖顶层值，于是嵌套委派一旦发生，
    这条消息的 trace 就变成子代理的：产物归集、断线重放、取消都对不上真正那一轮。
    """
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const message = { content: '', citations: [{ chunk_id: '1', content: 'old', doc_name: 'a' }] };
// 顶层与嵌套同时出现：顶层赢
api.applyStreamTraceId(message, { trace_id: 'outer', data: { trace_id: 42 } });

// 主轮次 UUID 已确定后，子代理的非 UUID trace 不得覆盖它
const nested = { content: '' };
api.applyStreamTraceId(nested, { trace_id: '3f8a1c2e-5b7d-4a91-8c33-2d4e5f607182' });
api.applyStreamTraceId(nested, { trace_id: 'subagent_alice_1' });

api.mergeStreamCitations(message, {
  type: 'citation',
  data: [
    { chunk_id: '1', content: 'duplicate', doc_name: 'b' },
    { chunk_id: '2', content: 'new', doc_name: 'b' },
    { chunk_id: '3', content: 'new', doc_name: 'b' }
  ]
});
return { traceId: message.trace_id, nestedTraceId: nested.trace_id, citations: message.citations };
""",
    )

    assert result["traceId"] == "outer", "顶层 trace_id 必须优先于嵌套的 data.data.trace_id"
    assert result["nestedTraceId"] == "3f8a1c2e-5b7d-4a91-8c33-2d4e5f607182", (
        "子代理的嵌套 trace 不能覆盖主轮次 UUID"
    )
    assert [citation["chunk_id"] for citation in result["citations"]] == ["1", "2"]


def test_tool_permission_display_summarizes_read_only_bash_as_low_risk():
    result = _run_typescript(
        "frontend/src/utils/toolPermissionDisplay.ts",
        """
const display = api.getToolPermissionDisplay({
  toolName: 'Bash',
  args: {
    command: 'uptime; nproc; free -h; df -h | grep -v tmpfs; ps aux --sort=-%cpu | head -11'
  },
  details: '参数: {...}',
});
return display;
""",
    )

    assert result["displayTitle"] == "读取服务器状态"
    assert result["summary"] == "读取当前运行环境的 CPU、内存、磁盘和进程信息"
    assert result["riskLabel"] == "低风险 · 只读"
    assert result["scopeLabel"] == "当前运行环境"
    assert result["commandCount"] == 5
    assert result["isReadOnly"] is True


def test_tool_permission_display_is_conservative_for_unknown_tools():
    result = _run_typescript(
        "frontend/src/utils/toolPermissionDisplay.ts",
        """
return api.getToolPermissionDisplay({
  toolName: 'send_message',
  args: { message: 'hello' },
  details: '参数: {"message":"hello"}',
});
""",
    )

    assert result["displayTitle"] == "执行 send_message"
    assert result["summary"] == "将调用该工具，并根据工具参数执行对应操作"
    assert result["riskLabel"] == "需要确认"
    assert result["isReadOnly"] is False
    assert '"message": "hello"' in result["parameterText"]


def test_tool_permission_display_does_not_count_echo_separators_as_checks():
    result = _run_typescript(
        "frontend/src/utils/toolPermissionDisplay.ts",
        """
return api.getToolPermissionDisplay({
  toolName: 'Bash',
  args: {
    command: 'echo "负载"; uptime; echo "CPU"; nproc; echo "内存"; free -h; echo "磁盘"; df -h | grep -v tmpfs; echo "进程"; ps aux --sort=-%cpu | head -11'
  },
});
""",
    )

    assert result["commandCount"] == 5


def test_tool_permission_display_compacts_safe_proc_inspection_without_lowering_risk():
    result = _run_typescript(
        "frontend/src/utils/toolPermissionDisplay.ts",
        """
return api.getToolPermissionDisplay({
  toolName: 'Bash',
  args: { command: 'cat /proc/meminfo' },
});
""",
    )

    assert result["isCompact"] is True
    assert result["riskLabel"] == "需要确认"


def test_tool_permission_display_keeps_sensitive_cat_path_in_full_layout():
    result = _run_typescript(
        "frontend/src/utils/toolPermissionDisplay.ts",
        """
return api.getToolPermissionDisplay({
  toolName: 'Bash',
  args: { command: 'cat /etc/shadow' },
});
""",
    )

    assert result["isCompact"] is False


def test_collapse_secondary_folds_preserves_thought_expanded_when_timeline_pending():
    result = _run_typescript(
        "frontend/src/utils/agentscopeSseHandlers.ts",
        """
const pendingMsg = {
  isProcessNarrationExpanded: true,
  isReasoningExpanded: true,
  isThoughtExpanded: true,
  processTimeline: [{ id: 'step-1', kind: 'log', title: 'Bash', status: 'pending' }]
};
api.collapseSecondaryFoldsOnBody(pendingMsg);

const completedMsg = {
  isProcessNarrationExpanded: true,
  isReasoningExpanded: true,
  isThoughtExpanded: true,
  processTimeline: [{ id: 'step-1', kind: 'log', title: 'Bash', status: 'success' }]
};
api.collapseSecondaryFoldsOnBody(completedMsg);

return {
  pendingThought: pendingMsg.isThoughtExpanded,
  pendingProcess: pendingMsg.isProcessNarrationExpanded,
  completedThought: completedMsg.isThoughtExpanded,
};
""",
    )

    assert result["pendingThought"] is True
    assert result["pendingProcess"] is False
    assert result["completedThought"] is False


def test_chat_execution_timeline_watch_and_meta_guard_premature_fold():
    timeline_code = (ROOT / "frontend/src/components/chat/ChatExecutionTimeline.vue").read_text(encoding="utf-8")
    embed_code = (ROOT / "frontend/src/views/EmbedChat.vue").read_text(encoding="utf-8")
    debug_code = (ROOT / "frontend/src/views/AgentDebug.vue").read_text(encoding="utf-8")

    # ChatExecutionTimeline: 折叠决策收敛到纯函数 resolveTimelineExpanded（可被真跑单测），
    # 组件只负责把状态喂进去。两条规则顺序不能换——
    # ① 生成完（有正文且无 pending）一律折叠，与开关无关；
    # ② 生成中才听「思考过程」开关，没设置则默认展开看进度。
    util_code = (ROOT / "frontend/src/utils/processTimeline.ts").read_text(encoding="utf-8")
    assert "[hasPending, () => props.hasAnswer, () => props.expandThoughts]" in timeline_code
    assert "resolveTimelineExpanded({" in timeline_code
    assert "export function resolveTimelineExpanded(" in util_code
    assert "if (input.hasAnswer && !input.hasPending) return false;" in util_code
    assert "if (input.expandThoughts !== undefined) return Boolean(input.expandThoughts);" in util_code
    # 生成完的折叠必须排在「听设置」之前，否则开关一开就永远不折
    assert util_code.index("if (input.hasAnswer && !input.hasPending) return false;") < util_code.index(
        "if (input.expandThoughts !== undefined) return Boolean(input.expandThoughts);"
    )

    # 用户手动切换过（ChatThinkingHeader 的 userToggle）就停止自动决策：
    # 决策点只有一处，所以守卫也只有一处
    assert "userToggled: userToggledExpanded.value" in timeline_code
    assert "if (input.userToggled) return null;" in util_code
    assert "if (next !== null) expanded.value = next;" in timeline_code
    assert '@user-toggle="userToggledExpanded = true"' in timeline_code
    assert 'emit("userToggle")' in (ROOT / "frontend/src/components/chat/ChatThinkingHeader.vue").read_text(encoding="utf-8")

    # EmbedChat: 把界面设置传给组件。开关只管生成中是否展开，正文首字那处
    # 折叠不再让位给设置——回答落地后一律收起来。
    assert ':expand-thoughts="config.expandThoughts"' in embed_code
    assert "&& !config.expandThoughts" not in embed_code

    # EmbedChat: meta 事件不因非 data_query 强制将 isThoughtExpanded 抹杀为 false（发送流已抽至 useEmbedSendMessage）
    embed_send = (ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts").read_text(encoding="utf-8")
    assert "useEmbedSendMessage(" in embed_code
    assert "if (data.thought_expanded_default === true) {" in embed_send
    assert "agentMsg.value.isThoughtExpanded = true;" in embed_send
    assert "!timelineHasPending(agentMsg.value.processTimeline)" in embed_send

    # AgentDebug: 包含 pending 守卫
    assert "!timelineHasPending(agentMsg.value.processTimeline)" in debug_code


def test_preparation_parent_children_expand_by_default():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const root = api.PREPARATION_TIMELINE_PARENT_ID;
return {
  preparationExpanded: api.defaultChildrenExpandedForLog(root),
  ordinaryExpanded: api.defaultChildrenExpandedForLog('route:target_config'),
  root,
};
""",
    )

    assert result["root"] == "preparation:auth_context_capability"
    # 准备父节点默认展开：准备阶段的 pending 子项（能力目录 / 工作区准备）是用户此刻
    # 唯一能看到的进展；「完成后收起」由 ChatExecutionTimeline 的 collapse watch 负责，
    # 所以历史消息仍然只占一行（该收起行为由 test_execution_stage_card_contract 覆盖）。
    assert result["preparationExpanded"] is True
    assert result["ordinaryExpanded"] is True


def test_workspace_prewarm_pending_and_stage_progression():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const pending = { id: 'workspace:sandbox', status: 'pending' };
const done = { id: 'workspace:sandbox', status: 'success' };
const bashPending = { id: 'workspace:sandbox:tool_call_bash_001', status: 'pending' };
const bashDone = { id: 'workspace:sandbox:tool_call_bash_001', status: 'success' };
const other = { id: 'preparation:auth_context_capability', status: 'pending' };
return {
  id: api.WORKSPACE_PREWARM_LOG_ID,
  pendingIsPrewarming: api.isWorkspacePrewarmPending(pending),
  doneIsPrewarming: api.isWorkspacePrewarmPending(done),
  bashPendingIsPrewarming: api.isWorkspacePrewarmPending(bashPending),
  bashDoneIsPrewarming: api.isWorkspacePrewarmPending(bashDone),
  otherIsPrewarming: api.isWorkspacePrewarmPending(other),
  emptyIsPrewarming: api.isWorkspacePrewarmPending(undefined),
  stageEarly: api.workspacePrewarmStageLabel(0),
  stageMid: api.workspacePrewarmStageLabel(6000),
  stageLong: api.workspacePrewarmStageLabel(20000),
  stageNegative: api.workspacePrewarmStageLabel(-100),
  secs0: api.workspacePrewarmElapsedSeconds(0),
  secsNeg: api.workspacePrewarmElapsedSeconds(-300),
  secs3: api.workspacePrewarmElapsedSeconds(3500),
};
""",
    )

    assert result["id"] == "workspace:sandbox"
    assert result["pendingIsPrewarming"] is True
    assert result["doneIsPrewarming"] is False
    assert result["bashPendingIsPrewarming"] is True
    assert result["bashDoneIsPrewarming"] is False
    assert result["otherIsPrewarming"] is False
    assert result["emptyIsPrewarming"] is False
    assert "首次创建沙箱" in result["stageEarly"]
    assert "申请" in result["stageEarly"]
    assert "初始化沙箱工作区" in result["stageMid"]
    assert "Pod" not in result["stageMid"]
    assert "启动运行环境" in result["stageMid"]
    assert "60 秒" in result["stageLong"]
    assert result["stageNegative"] == "首次创建沙箱，正在申请隔离资源配置…"
    assert result["secs0"] == 0
    assert result["secsNeg"] == 0
    assert result["secs3"] == 3


def test_execution_timeline_renders_workspace_prewarm_progress():
    timeline = (ROOT / "frontend/src/components/chat/ChatExecutionTimeline.vue").read_text(encoding="utf-8")

    # prewarm 感知对时间线树做泛型递归：Bash 卡片挂在 narration(text) 下时，
    # prewarm 占位日志是其三层的子项，必须能被递归命中，否则预热 tick 不启动。
    assert "const walk = (node: ProcessTimelineItem): boolean => {" in timeline
    assert "if (walk(child)) return true;" in timeline
    assert "void tickNow.value" in timeline

    # 5 处（顶层 item / child / 两处 subStep / nestedStep）统一改为组件调用
    assert timeline.count("<TimelinePendingHint") == 5
    # 挂起文案必须拿到真实时间戳：tickNow 只是 500ms 递增的渲染触发器（计数器），
    # 把计数器当 now 传进去会让 elapsedMs 恒为 0，文案永远不显示。
    assert timeline.count(':now="nowMs"') == 5
    assert ':now="tickNow"' not in timeline
    assert "const nowMs = computed" in timeline
    # 注意断言必须带 v-if=" 前缀：findWorkspacePrewarmPending 的 walk 里仍要调用
    # isWorkspacePrewarmPending，用裸函数名做断言会永远失败。
    assert 'v-if="isWorkspacePrewarmPending(' not in timeline
    # 旧的三个 prewarm 计算属性与连带死代码必须删净，避免留下无人读写的状态
    assert "prewarmStageLabel" not in timeline
    assert "prewarmElapsedSeconds" not in timeline
    assert "prewarmStartedAtMs" not in timeline
    # 动效条样式已随组件搬走，父组件不得再留一份
    assert ".workspace-prewarm-bar {" not in timeline

    hint = (ROOT / "frontend/src/components/chat/TimelinePendingHint.vue").read_text(encoding="utf-8")
    assert ".workspace-prewarm-bar {" in hint
    assert "@keyframes workspace-prewarm-slide" in hint
    assert "已等待" in hint
    assert "showElapsed" in hint

    process = (ROOT / "frontend/src/utils/processTimeline.ts").read_text(encoding="utf-8")
    assert "WORKSPACE_PREWARM_LOG_ID" in process
    assert "workspace:sandbox" in process
    assert "isSandbox ? PREWARM_STAGE_LABELS" in process, "沙箱文案必须是引用而非复制"


def test_process_timeline_keeps_tool_args_when_tool_output_overwrites_details():
    """工具完成事件会覆盖 details（工具输出），但不能连带冲掉入参（Bash 命令）。"""
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.upsertTimelineLog(target, {
  id: 'bash-1',
  title: '调用工具: Bash',
  details: '',
  tool_args: 'npm run build',
  status: 'pending',
  category: 'tool',
});
api.upsertTimelineLog(target, {
  id: 'bash-1',
  title: '工具完成: Bash (1200ms)',
  details: 'build ok',
  status: 'success',
  category: 'tool',
});
const item = target.processTimeline[0];
return { toolArgs: item.tool_args, details: item.details, status: item.status };
""",
    )

    assert result["toolArgs"] == "npm run build"
    assert result["details"] == "build ok"
    assert result["status"] == "success"


def test_process_timeline_omits_tool_args_key_for_tools_without_arguments():
    """没有入参的工具不应凭空多出 tool_args 字段，保持时间线项结构稳定。"""
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.upsertTimelineLog(target, {
  id: 'tool-1',
  title: '模型调用: DeepSeek',
  details: '',
  status: 'success',
  category: 'model',
});
return target.processTimeline[0];
""",
    )

    assert "tool_args" not in result


def test_merge_timeline_logs_keeps_tool_args_from_live_logs():
    """实时 logs 合并进 timeline 时，命令不能只留在 logs 一侧而丢失。"""
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const timeline = [
  { kind: 'log', id: 'bash-1', title: '工具完成: Bash', details: '', status: 'success', category: 'tool' }
];
api.mergeTimelineLogs(timeline, [
  { id: 'bash-1', title: '工具完成: Bash', details: 'ok', tool_args: 'npm run build', status: 'success', category: 'tool' }
]);
return timeline[0];
""",
    )

    assert result["tool_args"] == "npm run build"
    assert result["details"] == "ok"


def test_hydrate_history_process_timeline_keeps_persisted_tool_args():
    """历史回放要能看到当时跑的命令。"""
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
return api.hydrateHistoryProcessTimeline([
  { kind: 'log', id: 'bash-1', title: '工具完成: Bash (1200ms)', details: 'ok', tool_args: 'npm run build', status: 'success', category: 'tool' }
]);
""",
    )

    assert result[0]["tool_args"] == "npm run build"


def test_process_timeline_keeps_tool_call_model_and_result_state():
    """工具卡片要保留后端已上报的模型、温度与框架侧结果状态。"""
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.upsertTimelineLog(target, {
  id: 'bash-1',
  title: '工具完成: Bash (1200ms)',
  details: 'ok',
  status: 'success',
  category: 'tool',
  model: 'DeepSeek-V3.2',
  temperature: 0.2,
  tool_result_state: 'timeout',
});
const item = target.processTimeline[0];
return { model: item.model, temperature: item.temperature, state: item.tool_result_state };
""",
    )

    assert result["model"] == "DeepSeek-V3.2"
    assert result["temperature"] == 0.2
    assert result["state"] == "timeout"


def test_merge_timeline_logs_keeps_tool_call_metadata():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const timeline = [
  { kind: 'log', id: 'bash-1', title: '工具完成: Bash', details: '', status: 'success', category: 'tool' }
];
api.mergeTimelineLogs(timeline, [
  { id: 'bash-1', title: '工具完成: Bash', details: 'ok', status: 'success', category: 'tool',
    model: 'Qwen3', temperature: 0.7, tool_result_state: 'denied' }
]);
return timeline[0];
""",
    )

    assert result["model"] == "Qwen3"
    assert result["temperature"] == 0.7
    assert result["tool_result_state"] == "denied"


def test_walker_duration_holds_a_constant_speed_across_lane_widths():
    """小人速度必须与跑道宽度无关：宽度翻倍，时长也翻倍。

    用户实测反馈「移动端还行，电脑端跑太快」——根因是时长写死 9s，速度随
    宽度线性放大（375px 时约 42px/s，1100px 时约 122px/s，快了近 3 倍）。
    """
    result = _run_typescript(
        "frontend/src/utils/generatingWalkerSpeed.ts",
        """
return {
  mobile: api.walkerDurationSeconds(375),
  desktop: api.walkerDurationSeconds(1100),
  speed: api.WALKER_PIXELS_PER_SECOND
};
""",
    )

    assert result["speed"] == 45
    assert result["mobile"] == pytest.approx(375 / 45, abs=0.01)
    assert result["desktop"] == pytest.approx(1100 / 45, abs=0.01)
    # 两档的隐含速度必须一致，这才是「自适应」的定义。
    assert result["mobile"] / 375 == pytest.approx(result["desktop"] / 1100, rel=1e-6)


def test_walker_duration_clamps_degenerate_widths():
    """宽度为 0 / 负数 / 超大时必须落在可用区间，不能算出 0 或无穷时长。"""
    result = _run_typescript(
        "frontend/src/utils/generatingWalkerSpeed.ts",
        """
return {
  zero: api.walkerDurationSeconds(0),
  negative: api.walkerDurationSeconds(-500),
  huge: api.walkerDurationSeconds(99999)
};
""",
    )

    assert result["zero"] == 3
    assert result["negative"] == 3
    assert result["huge"] == 30


def test_format_timeline_title_drops_legacy_tool_duration():
    """工具完成标题不再自带耗时；老会话里已存的 `(NNNNms)` 也要在渲染时剥掉。

    耗时统一由右侧的 execution_time_ms / 实时秒表承载，标题里再显示一遍会与它
    并排成两个口径不同的数字（后端精确值 vs 前端按 started_at 反算）。
    """
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
return {
  legacy: api.formatTimelineTitle('工具完成: Read (490ms)'),
  clean: api.formatTimelineTitle('工具完成: Read'),
  spaced: api.formatTimelineTitle('工具完成: Bash (16571ms)'),
  untouched: api.formatTimelineTitle('模型调用: DeepSeek (1234ms)'),
};
""",
    )

    assert result["legacy"] == "工具完成 · Read"
    assert result["clean"] == "工具完成 · Read"
    assert result["spaced"] == "工具完成 · Bash"
    # 只清理工具完成标题，不误伤其它标题里合法的括号内容
    assert result["untouched"] == "模型调用 · DeepSeek (1234ms)"


def test_timeline_log_keeps_tool_summary_from_model_description():
    """模型给 Bash 写的意图摘要要能落到时间线项上，并在完成事件里不被抹掉。"""
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const target = {};
api.upsertTimelineLog(target, {
  id: 'bash-1',
  title: '调用工具: Bash',
  details: '',
  tool_args: 'pytest tests/frontend -q',
  tool_summary: '前端契约全量回归',
  status: 'pending',
  category: 'tool',
});
api.upsertTimelineLog(target, {
  id: 'bash-1',
  title: '工具完成: Bash',
  details: '1227 passed',
  status: 'success',
});
const item = target.processTimeline[0];
return { summary: item.tool_summary ?? null, status: item.status, args: item.tool_args ?? null };
""",
    )

    assert result["summary"] == "前端契约全量回归"
    assert result["status"] == "success"
    assert result["args"] == "pytest tests/frontend -q"


def test_timeline_title_appends_tool_summary_only_when_present():
    """摘要缺失时不能凭空多出一个「·」，行标题要保持原文。"""
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
return {
  withSummary: api.appendToolSummary('工具完成 · Bash', '前端契约全量回归'),
  trimmed: api.appendToolSummary('工具完成 · Bash', '  查看容器状态  '),
  blank: api.appendToolSummary('工具完成 · Bash', '   '),
  missing: api.appendToolSummary('工具完成 · Bash', undefined),
};
""",
    )

    assert result["withSummary"] == "工具完成 · Bash · 前端契约全量回归"
    assert result["trimmed"] == "工具完成 · Bash · 查看容器状态"
    assert result["blank"] == "工具完成 · Bash"
    assert result["missing"] == "工具完成 · Bash"


def test_pending_hint_shows_indicator_only_until_thirty_seconds():
    """非沙箱项前 30 秒只转圈、不写字，30 秒后才补唯一一句「仍在处理中…」。

    行标题本身已经说明「正在做什么」（调用工具 · Bash / 模型调用 · X），
    再叠一句「正在执行该步骤…」是噪音；只有真的等久了才需要一句解释。
    """
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const t = 1000000;
const at = (ms) => t + ms;
const model = { id: 'model_call_1', category: 'model', status: 'pending', started_at: t };
return {
  threshold: api.PENDING_HINT_LABEL_AFTER_MS,
  atZero: api.resolvePendingHint(model, at(0), true),
  justBelow: api.resolvePendingHint(model, at(29999), true),
  atThreshold: api.resolvePendingHint(model, at(30000), true),
  farLong: api.resolvePendingHint(model, at(600000), true),
};
""",
    )

    assert result["threshold"] == 30000
    assert result["atZero"]["label"] == "", "未到阈值不写字，只留转圈"
    assert result["atZero"]["indicator"] == "spinner"
    assert result["atZero"]["showElapsed"] is False, "没有文案时「已等待 Ns ·」也无处可放"
    assert result["justBelow"]["label"] == "", "29999ms 仍属静默期"
    assert result["atThreshold"]["label"] == "仍在处理中…", "30 秒才开口，且只陈述事实"
    assert result["farLong"]["label"] == result["atThreshold"]["label"], "只有一档，超过后不再变化"


def test_pending_hint_uses_one_shared_label_for_every_non_sandbox_category():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const t = 1000000;
const at = (ms) => t + ms;
const mk = (category, extra) => Object.assign(
  { id: 'x', category, status: 'pending', started_at: t }, extra || {}
);
const late = (category) => api.resolvePendingHint(mk(category), at(30000), true).label;
const early = (category) => api.resolvePendingHint(mk(category), at(29999), true).label;
return {
  model: late('model'),
  knowledge: late('knowledge'),
  tool: late('tool'),
  sql: late('sql'),
  noCategory: late(undefined),
  earlyModel: early('model'),
  earlyTool: early('tool'),
  earlyNoCategory: early(undefined),
  permission: api.resolvePendingHint(mk('permission'), at(60000), true),
  external: api.resolvePendingHint(mk('external'), at(60000), true),
  agent: api.resolvePendingHint(mk('agent'), at(60000), true),
  success: api.resolvePendingHint({ id: 'x', category: 'model', status: 'success', started_at: t }, at(60000), true),
  noStartedAt: api.resolvePendingHint({ id: 'x', category: 'model', status: 'pending' }, at(60000), true),
  undefinedItem: api.resolvePendingHint(undefined, at(60000), true),
};
""",
    )

    expected = "仍在处理中…"
    for key in ("model", "knowledge", "tool", "sql", "noCategory"):
        assert result[key] == expected, f"{key} 不再有专属短档文案，30 秒后统一一句"
    for key in ("earlyModel", "earlyTool", "earlyNoCategory"):
        assert result[key] == "", f"{key} 30 秒内不得出现任何文案"
    assert result["permission"] is None, "等待用户确认时机器没在跑，不得显示「正在…」"
    assert result["external"] is None, "等待外部执行时机器没在跑，不得显示「正在…」"
    assert result["agent"] is None, "主专家/智能体阶段行标题已自解释，不再叠加「正在处理…」"
    assert result["success"] is None
    assert result["noStartedAt"] is None
    assert result["undefinedItem"] is None


def test_pending_hint_keeps_sandbox_immediate_and_marks_redundant_elapsed_prefix():
    result = _run_typescript(
        "frontend/src/utils/processTimeline.ts",
        """
const t = 1000000;
const at = (ms) => t + ms;
const sandbox = { id: 'workspace:sandbox', status: 'pending', started_at: t };
const model = { id: 'm', category: 'model', status: 'pending', started_at: t };
// 非沙箱项取 40s（已过 30s 阈值）才有文案，才能观测前缀与秒表的互斥
const timer = api.resolvePendingHint(model, at(40000), true);
const legacy = api.resolvePendingHint(model, at(40000), false);
// 时钟回拨用沙箱项观测：非沙箱项回拨后未满阈值、只有转圈，看不出 elapsedSeconds
const rewind = api.resolvePendingHint(sandbox, at(-5000), false);
return {
  sandboxImmediate: api.resolvePendingHint(sandbox, at(0), true).label,
  sandboxMid: api.resolvePendingHint(sandbox, at(4000), true).label,
  sandboxLong: api.resolvePendingHint(sandbox, at(10000), true).label,
  exportedMid: api.workspacePrewarmStageLabel(4000),
  exportedLong: api.workspacePrewarmStageLabel(10000),
  sandboxIndicator: api.resolvePendingHint(sandbox, at(0), true).indicator,
  modelIndicator: timer.indicator,
  knowledgeIndicator: api.resolvePendingHint(
    { id: 'k', category: 'knowledge', status: 'pending', started_at: t }, at(9000), true).indicator,
  timerShowElapsed: timer.showElapsed,
  timerSeconds: timer.elapsedSeconds,
  legacyShowElapsed: legacy.showElapsed,
  rewindSeconds: rewind.elapsedSeconds,
  rewindShowElapsed: rewind.showElapsed,
};
""",
    )

    assert "首次创建沙箱" in result["sandboxImmediate"], "沙箱保持 0 秒立即显示，不受通用档位约束"
    assert result["sandboxMid"] == result["exportedMid"], "沙箱文案必须与既有导出函数同源，不得复制第二份"
    assert result["sandboxLong"] == result["exportedLong"]
    assert result["timerShowElapsed"] is False, "正在走右侧秒表的行不再重复显示「已等待 Ns」"
    assert result["timerSeconds"] == 40
    assert result["legacyShowElapsed"] is True, "无秒表的历史挂起行仍要显示已等待时长"
    assert result["rewindSeconds"] == 0, "时钟回拨不得出现负数"
    assert result["rewindShowElapsed"] is True
    assert result["sandboxIndicator"] == "bar", "沙箱仍用既有的横向进度条（它的专属签名）"
    assert result["modelIndicator"] == "spinner", "通用步骤改用转圈，与沙箱的横条在形状与颜色上都区分开"
    assert result["knowledgeIndicator"] == "spinner"


def test_timeline_pending_hint_component_owns_label_and_indicator_style():
    """动效条样式必须与组件同址：父组件是 scoped 样式，抽出的子组件内部元素
    不会带父 scope id，样式若留在父组件里，动效条会静默失效。"""
    hint = (ROOT / "frontend/src/components/chat/TimelinePendingHint.vue").read_text(encoding="utf-8")

    assert "resolvePendingHint" in hint, "文案规则必须来自纯函数，不得在组件里重写一份"
    assert "workspace-prewarm-bar" in hint
    assert 'aria-live="polite"' in hint
    assert 'aria-busy="true"' in hint
    assert "showElapsed" in hint, "「已等待 Ns」前缀必须由 showElapsed 条件化"
    assert "已等待" in hint
    assert 'v-if="hint.label"' in hint, "前 30 秒 label 为空串：只渲染转圈，不得渲染空文字节点"
    # 样式随组件走：缺了这两条，动效条会没有宽度与动画
    assert ".workspace-prewarm-bar {" in hint
    assert "@keyframes workspace-prewarm-slide" in hint
    # 指示器按纯函数给出的 indicator 切换：沙箱保留横条，其余走转圈
    assert "hint.indicator === 'bar'" in hint, "指示器类型必须来自纯函数，不在组件里重写判断"
    assert "pending-hint-spinner" in hint
    assert ".pending-hint-spinner {" in hint
    assert "@keyframes pending-hint-spin" in hint
    assert "pending-hint-wave" not in hint, "波形已替换为转圈，不得残留旧指示器"
    assert "text-slate-400 dark:text-slate-500" in hint, "转圈用石板灰，避开沙箱进度条的亮蓝"
    assert "text-slate-500 dark:text-slate-400" in hint, "安抚文案也用浅灰，不再用 sky 强调色抢状态语义"
    assert "text-sky-600" not in hint, "文案已改浅灰，不得回退到强调蓝"
    assert "border-top-color: transparent" in hint, "缺口圆环靠透明上边框形成"
    assert "border-top-color: currentColor" in hint, "减弱动效时补成完整圆环，避免停在「坏掉的圆」"


def test_workspace_canvas_html_preview_attaches_directory_serve_url():
    """`.html` 走目录预览：换票成功带上 serveUrl，失败则不带并静默回退 srcdoc。

    这是「多文件 HTML」的接线契约：`serveUrl` 缺省时画布仍按 srcdoc 单文件渲染，
    所以换票失败**不能**弹错、也不能阻断预览。
    """
    result = _run_typescript(
        "frontend/src/composables/chat/useWorkspaceCanvas.ts",
        """
const toasts = [];
const canvas = api.useWorkspaceCanvas({
  getConversationId: () => 'conv-1',
  resolveFileUrl: value => value,
  showToast: message => toasts.push(message)
});
await canvas.handleOpenCanvas({
  type: 'html',
  title: 'index.html',
  content: 'canvas://file?path=' + encodeURIComponent('/workspace/demo/index.html')
});
const withTicket = {
  visible: canvas.canvasVisible.value,
  serveUrl: canvas.canvasData.value.serveUrl || null,
  sourcePath: canvas.canvasData.value.sourcePath || null
};
canvas.closeCanvas();
await canvas.handleOpenCanvas({
  type: 'html',
  title: 'plain.html',
  content: 'canvas://file?path=' + encodeURIComponent('/workspace/plain.html')
});
const withoutTicket = {
  visible: canvas.canvasVisible.value,
  serveUrl: canvas.canvasData.value.serveUrl || null,
  title: canvas.canvasData.value.title
};
return { withTicket, withoutTicket, toasts };
""",
        """
const ref = initial => {
  let current = initial;
  const target = { watchers: [] };
  Object.defineProperty(target, 'value', {
    get: () => current,
    set: value => { current = value; target.watchers.forEach(watcher => watcher(value)); }
  });
  return target;
};
const requireModule = id => {
  if (id === 'vue') return { ref, watch: (target, callback) => target.watchers.push(callback), onUnmounted: () => {} };
  if (id === '@/utils/axios') return { default: { get: async () => ({ data: '' }) } };
  if (id === '@/utils/generatedFilePreview') return { openGeneratedFileInCanvas: async () => true };
  if (id === '@/utils/httpErrorDetail') return { readErrorDetail: async () => undefined };
  if (id === '@/utils/textEncoding') return {
    decodeAxiosTextData: () => ({ text: '<!doctype html><title>x</title>', encoding: 'utf-8', lossy: false }),
  };
  if (id === '@/utils/workspaceFilePreview') return {
    isSameWorkspacePreviewPath: (left, right) => left === right,
    shouldAttachWorkspaceSourcePath: () => true,
    shouldDownloadInsteadOfPreview: () => false,
    downloadWorkspaceFile: async () => {},
    resolveWorkspaceScriptLanguage: () => null,
    resolveWorkspaceCanvasType: name => (/\\.html?$/i.test(String(name || '')) ? 'html' : 'code'),
    resolveDocumentViewerMime: () => undefined,
    getWorkspaceFileExtension: name => {
      const parts = name.split('.');
      return parts.length < 2 ? '' : '.' + parts.pop().toLowerCase();
    },
    OFFICE_PREVIEW_EXTENSIONS: new Set(['.docx', '.xlsx']),
    isWorkspaceHtmlPreview: name => /\\.html?$/i.test(String(name || '')),
    // 只有 demo 目录拿得到票据；plain.html 模拟换票失败（后端未上线 / 无权限）
    computeServeRenewalDelay: () => 0,
    requestWorkspaceServeTicket: async options =>
      String(options.path).includes('/demo/')
        ? {
            entryUrl: '/api/v1/chat/fs/serve/sig123/1765596600/agent_workspaces/u1/demo/index.html',
            baseUrl: '/api/v1/chat/fs/serve/sig123/1765596600/agent_workspaces/u1/demo',
            prefix: 'agent_workspaces/u1/demo',
            expiresAt: 1765596600
          }
        : null,
    openWorkspaceFileInCanvas: async options => options.onOpen({ type: 'html', title: options.name, content: '<p>x</p>' })
  };
  return require(id);
};
""",
    )

    assert result["withTicket"] == {
        "visible": True,
        "serveUrl": "/api/v1/chat/fs/serve/sig123/1765596600/agent_workspaces/u1/demo/index.html",
        "sourcePath": "/workspace/demo/index.html",
    }
    # 换票失败：仍然打开、只是不带 serveUrl（回退 srcdoc）
    assert result["withoutTicket"]["visible"] is True
    assert result["withoutTicket"]["serveUrl"] is None
    assert result["toasts"] == []


def test_serve_renewal_delay_is_scheduled_before_expiry():
    """目录预览票据续签排期：过期/无效不排，临期排队至少 10s，正常情况留 2 分钟余量。"""
    result = _run_typescript(
        "frontend/src/utils/workspaceFilePreview.ts",
        """
return {
  expired: api.computeServeRenewalDelay(100, 1_000_000),
  zero: api.computeServeRenewalDelay(0, 1_000_000),
  nearExpiry: api.computeServeRenewalDelay(1060, 1_000_000),
  normal: api.computeServeRenewalDelay(1600, 1_000_000),
};
""",
        """
const requireModule = id => {
  if (id === '@/utils/axios') return { default: { get: async () => ({ data: '' }), post: async () => ({ data: {} }) } };
  if (id === './clipboard') return { copyToClipboard: async () => true };
  if (id === './workspaceDownloadUrl') return { buildWorkspaceDownloadUrl: () => '' };
  if (id === './httpErrorDetail') return { readErrorDetail: async () => undefined };
  if (id === './textEncoding') return { decodeAxiosTextData: () => ({ text: '', encoding: 'utf-8', lossy: false }) };
  // 只为让模块可加载：本用例只调纯函数 computeServeRenewalDelay
  if (id === './documentPreviewFormats') return {};
  return require(id);
};
""",
    )

    assert result == {
        "expired": 0,
        "zero": 0,
        # ttl=60s，扣掉 2 分钟余量为负 → 走 10s 下限，不能排 0ms 忙循环
        "nearExpiry": 10_000,
        # ttl=600s → 480s 后（到期前 2 分钟）续签
        "normal": 480_000,
    }
