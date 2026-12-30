"""回归护栏：工具「查看完整输出」的两条链路（实时流 / 历史回放）都不能断字段。

这一批改动上线前经外部 review 发现四处断链，全部是「静默退化」类型——功能不报错，
只是按钮不见了、或者点开说「没能取到」。这类问题人工点一遍很难覆盖全，所以固化成契约：

1. 时间线里 details 有 5 个渲染分支，入口不能只加在顶层那一处；
2. 实时流（SSE 白名单 + upsert 的 existing 分支 + msg.logs 两条路径）必须透传
   ``details_truncated`` / ``details_full_chars``；
3. 历史回放的快照（``process_timeline_snapshot``）必须保留 ``tool_name`` 与截断标记，
   且二次截断要如实标记——否则刷新后按工具名回查审计轨迹永远匹配不到；
4. 审计里的字符串输出会被包成 ``{"raw": ...}``，前端必须解包；
5. 同一轮多次调用同名工具时按 ``tool_call_id`` 精确匹配，不能取「最长那条」。
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
TIMELINE = ROOT / "frontend" / "src" / "components" / "chat" / "ChatExecutionTimeline.vue"
LINK = ROOT / "frontend" / "src" / "components" / "chat" / "TimelineFullOutputLink.vue"
SSE = ROOT / "frontend" / "src" / "utils" / "agentscopeSseHandlers.ts"
TIMELINE_UTIL = ROOT / "frontend" / "src" / "utils" / "processTimeline.ts"
EMBED = ROOT / "frontend" / "src" / "views" / "EmbedChat.vue"
EMBED_CITATIONS = ROOT / "frontend" / "src" / "composables" / "embed" / "useEmbedCitationsAndPreview.ts"
SNAPSHOT = ROOT / "app" / "services" / "ai" / "runtime" / "agentscope" / "process_timeline_snapshot.py"
RUNNER = ROOT / "app" / "services" / "ai" / "runners" / "assistant_agent_runner.py"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_entry_rendered_on_every_details_branch():
    """5 个 details 渲染分支都要且只能各挂一次入口。

    只挂顶层 ``item.details`` 的话，带思考过程的轮次里工具卡归入 ``text.children``，
    按钮根本不出现；而在某一处误贴两份、另一处漏贴则会骗过单纯的 ``count == 5``。
    """
    timeline = _read(TIMELINE)
    assert timeline.count("<TimelineFullOutputLink") == 5, (
        "时间线有 5 处 details 渲染（item / child / subStep ×2 / nestedStep），"
        "入口漏一处就有整类轮次看不到按钮"
    )
    # 按每个入口实际绑定的变量精确校验（item×1, child×1, subStep×2, nestedStep×1）。
    # 不能直接数 ':item="item"'：文件里还有别的组件也绑 item，会把重贴掩盖过去。
    import re as _re

    bound = _re.findall(r"<TimelineFullOutputLink\b[^>]*?:item=\"(\w+)\"", timeline, _re.S)
    assert sorted(bound) == ["child", "item", "nestedStep", "subStep", "subStep"], (
        f"入口绑定分布不对：{bound}（正确应是 item/child/subStep×2/nestedStep 各一）"
    )
    assert "</TimelineFullOutputLink>" not in timeline  # 自闭合标签
    # 两处 subStep 入口分别位于「思考块内」和「顶层 log 子步骤内」，不能是同一处贴重
    substep_positions = [
        match.start()
        for match in _re.finditer(r'<TimelineFullOutputLink\b[^>]*?:item="subStep"', timeline, _re.S)
    ]
    assert len(substep_positions) == 2 and substep_positions[1] - substep_positions[0] > 1000, (
        "两处 subStep 的入口贴在了一起，疑似贴重且漏掉了顶层 subStep 分支"
    )
    # nestedStep 外层未包 isExpanded，按钮必须自带展开条件，否则折叠态会裸露按钮
    nested_match = _re.search(r'<TimelineFullOutputLink\b[^>]*?:item="nestedStep"', timeline, _re.S)
    assert nested_match and "nestedStep.isExpanded" in nested_match.group(0), (
        "nestedStep 分支的入口缺少 isExpanded 条件，折叠态会误显按钮"
    )


def test_entry_hidden_when_parent_cannot_handle_it():
    """父组件没监听事件时不渲染，避免「按钮能点、点了没反应」；同时支持从标题回退解析工具名。"""
    link = _read(LINK)
    assert "enabled" in link
    assert "props.enabled" in link
    # 文案兜底：历史数据没有 details_truncated 字段
    assert "[日志预览已截断]" in link
    # 老历史会话无 tool_name 字段，需从「工具完成: xxx / 调用工具: xxx」标题兜底解析
    assert "fallbackToolNameFromTitle" in link


def test_realtime_stream_passes_truncation_fields():
    sse = _read(SSE)
    assert "details_truncated" in sse and "details_full_chars" in sse, (
        "SSE 白名单是逐字段映射，漏了就进不了时间线条目"
    )


def test_upsert_updates_fields_on_existing_node():
    """工具卡必然先 pending 再更新，existing 分支与 mergeTimelineLogs 都必须同步截断字段。"""
    util = _read(TIMELINE_UTIL)
    head, _, tail = util.partition("if (existing) {")
    existing_branch, _, _ = tail.partition("\n  }\n")
    assert "details_truncated" in existing_branch
    assert "details_full_chars" in existing_branch
    merge_body = util.partition("export function mergeTimelineLogs")[2].partition("\n}\n")[0]
    assert "targetLog.details_truncated" in merge_body
    assert "targetLog.details_full_chars" in merge_body


def test_msg_logs_path_also_carries_fields():
    assert "useEmbedSendMessage(" in _read(EMBED)
    send = _read(ROOT / "frontend/src/composables/embed/useEmbedSendMessage.ts")
    assert send.count("details_truncated") >= 2, "msg.logs 的新建与更新两条路径都要写"


def test_snapshot_keeps_tool_name_and_marks_second_pass_truncation():
    snapshot = _read(SNAPSHOT)
    body_finalize = snapshot.partition("def _finalize_log")[2]
    assert '"tool_name"' in body_finalize or "'tool_name'" in body_finalize, (
        "快照丢了 tool_name，历史会话按工具名回查审计轨迹永远匹配不到"
    )
    assert "second_pass_truncated" in snapshot
    assert "details_full_chars" in body_finalize
    # 首次建节点（TOOL_CALL_START）和恢复合并（_merge_log_node）也必须写入这三个字段
    create_block = snapshot.partition('"children": [],')[2].partition("parent_id = chunk.get")[0]
    assert 'log["tool_name"]' in create_block
    assert 'log["details_truncated"]' in create_block
    assert 'log["details_full_chars"]' in create_block
    merge_block = snapshot.partition("def _merge_log_node")[2].partition("incoming_children =")[0]
    assert 'existing["tool_name"]' in merge_block
    assert 'existing["details_truncated"]' in merge_block
    assert 'existing["details_full_chars"]' in merge_block


def test_snapshot_budget_not_below_display_default():
    """快照上限不能低于会话展示上限，否则「配了 4000 刷新后仍是 2000」。"""
    import re

    snapshot = _read(SNAPSHOT)
    from app.services.ai.runtime.agentscope.tool_result_limits import DEFAULT_DISPLAY_MAX_CHARS

    value = int(re.search(r"DETAILS_MAX_CHARS = (\d+)", snapshot).group(1))
    assert value >= DEFAULT_DISPLAY_MAX_CHARS


def test_audit_payload_raw_is_unwrapped():
    """后端把字符串输出包成 {"raw": ...}，前端不解包就会显示转义后的 JSON。"""
    assert "useEmbedCitationsAndPreview(" in _read(EMBED)
    chat = _read(EMBED_CITATIONS)
    assert "out.raw" in chat
    assert "decodeAuditPreviewText" in chat
    assert "encodeURIComponent(traceId)" in chat


def test_same_name_tools_matched_by_call_id():
    runner = _read(RUNNER)
    assert '"tool_call_id"' in runner, "审计步骤必须落 tool_call_id，否则同名工具无法区分"
    assert '"tool_name": tool_name' in runner, "工具完成事件也必须携带 tool_name"
    assert "useEmbedCitationsAndPreview(" in _read(EMBED)
    chat = _read(EMBED_CITATIONS)
    assert "meta_info?.tool_call_id" in chat
    # 老数据没有 fullChars（0）时应按长度降序取最长，不能按 |len - 0| 升序挑出最短的
    assert "targetFullChars > 0" in chat
    assert "JSON.stringify(b.tool_output).length - JSON.stringify(a.tool_output).length" in chat
