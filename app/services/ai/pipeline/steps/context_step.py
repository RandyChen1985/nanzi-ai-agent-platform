"""
ContextStep: 负责流式对话生命周期的上下文提取、服务端会话历史读取、快照合并、Token 预算窗口裁剪、
溢出压缩（Compaction）与技能元数据富化。
"""
from typing import Any, AsyncGenerator, Dict, List, Optional
import logging

from app.services.ai.pipeline.base import BasePipelineStep
from app.services.ai.pipeline.context import PipelineContext
from app.services.ai.agent_service import (
    _regular_completion_history,
    _apply_context_snapshot,
    history_messages_for_llm,
    _window_for_context,
    _client_prefix_history_len,
    _build_context_history_log,
    _track_process_timeline,
)
from app.services.ai.memory_service import memory_service
from app.utils.skill_metadata import (
    enrich_messages_with_skill_meta,
    is_personal_skill_attachment,
    is_skill_enabled,
    sanitize_disabled_skill_context,
    sanitize_forbidden_skill_context,
    upgrade_legacy_skill_mount_hints,
)
from app.services.config_service import ConfigService

logger = logging.getLogger(__name__)


class ContextStep(BasePipelineStep):
    """管道第二阶段：会话上下文加载、滑动窗口裁剪与记忆富化"""

    def __init__(self, agent_service: Any = None):
        self.agent_service = agent_service

    async def run(self, context: PipelineContext) -> AsyncGenerator[Dict[str, Any], None]:
        messages = list(context.messages or [])

        conversation_id = context.conversation_id
        raw_lane_user_id = context.lane_user_id
        if raw_lane_user_id is None:
            raw_lane_user_id = (context.user_info or {}).get("user_id") or (
                context.user_info or {}
            ).get("id")
            context.lane_user_id = raw_lane_user_id
        lane_user_id = str(raw_lane_user_id or "")

        # 被禁技能的显式挂载必须在**抽出本轮问题、写入会话历史、重建技能提示之前**清洗：
        #   1. 下面的 memory_service.add_message 会把 content/files 原样落库，落库之后再改内存
        #      对象已经晚了——历史里会永久留下"绝对路径可直接读"的提示；
        #   2. enrich_messages_with_skill_meta 与 SkillInjector 都从 files 重建提示，先清 files 才拦得住；
        #   3. user_query 会参与路由与技能扫描，被禁技能的提示词不该混进去。
        from app.services.ai.skills.policy import get_forbidden_skill_ids

        # 必须显式带上智能体作用域：这里是 pipeline 的早期阶段，AgentContext 尚未建立
        # （它由运行时的 executor 设置），resolve_agent_scope() 拿不到值，会静默退化成
        # 全局口径——那样"只在该智能体被禁"的技能在本轮不会被清洗，挂载提示（含被禁
        # 技能 SKILL.md 的绝对路径）会被 add_message 原样写进会话历史，之后再也洗不掉。
        # PipelineContext 上已经有 agent_id（agent_service 构造时填入），直接用。
        forbidden_skill_ids = await get_forbidden_skill_ids(
            raw_lane_user_id, getattr(context, "agent_id", None)
        )
        if forbidden_skill_ids:
            sanitize_forbidden_skill_context(messages, forbidden_skill_ids)

        # 同样清洗已停用（enabled=false）技能的挂载附件与假预载提示，防止落库或误导模型以为已预载。
        try:
            from app.services.ai.skills.injector import SkillInjector

            disabled_mount_keys: set[tuple[str, str]] = set()
            for msg in messages:
                if not isinstance(msg, dict):
                    continue
                for item in msg.get("files") or []:
                    if not isinstance(item, dict) or item.get("type") != "skill":
                        continue
                    skill_id = str(item.get("url") or "").strip()
                    if not skill_id:
                        continue
                    meta = SkillInjector.resolve_mount_meta(
                        item, skill_id, context.user_info
                    )
                    if not is_skill_enabled(meta):
                        scope = (
                            "personal"
                            if is_personal_skill_attachment(item)
                            else "global"
                        )
                        disabled_mount_keys.add((scope, skill_id))
            if disabled_mount_keys:
                sanitize_disabled_skill_context(
                    messages, disabled_scoped_ids=disabled_mount_keys
                )
        except Exception as disabled_err:
            logger.debug("[Skills] Disabled skill mount sanitize skipped: %s", disabled_err)

        # Review C8 入口侧：附件 `url` 是前端自报字段，绝对路径可能是 `/etc/passwd`、
        # 他人工作区或其他用户不可读的资源。在拼提示词与落库之前摘掉非法条目，
        # 否则模型会读到一条"真实的绝对路径"并被引导去访问它。
        try:
            from app.services.ai.attachment_guard import sanitize_attachment_paths

            sanitize_attachment_paths(
                messages, context.user_info, source="context_step"
            )
        except Exception as attachment_err:
            logger.warning("[Attachments] 附件路径清洗失败（已跳过）: %s", attachment_err)

        # 老会话里"带 SKILL.md 死路径"的挂载提示就地升级成新文案（只改内存快照、不回写库）：
        # 那条路径对个人技能与 Docker/K8s 沙箱都不成立，模型每轮都可能照抄着读一次。
        # 必须排在禁用清洗**之后**——被禁技能的整块提示已被换成禁令，不能又被升级回正常文案。
        upgrade_legacy_skill_mount_hints(messages)

        user_msg = (
            messages[-1]
            if messages
            and isinstance(messages[-1], dict)
            and messages[-1].get("role") == "user"
            else None
        )
        context.shared_state["user_msg"] = user_msg
        user_query = str(user_msg.get("content") or "").strip() if user_msg else ""
        context.user_query = user_query
        context.shared_state["user_query"] = user_query

        agent_id = context.agent_id
        agent_name = (
            context.agent_name
            or context.shared_state.get("agent_name")
            or getattr(context.shared_state.get("agent_config"), "name", None)
        )
        version_id = context.shared_state.get("version_id")
        trace_id = context.trace_id

        context_source_history_count = 0
        context_selected_history_count = 0
        context_window_history_count = 0
        context_trimmed_history_count = 0
        context_history_budget: Optional[int] = None
        context_max_messages: Optional[int] = None
        context_compaction_applied = False
        context_request_history_count = _client_prefix_history_len(messages)

        if conversation_id:
            u_id = lane_user_id
            # 上一轮如果停在审批/外部执行、用户没点确认就直接发了新消息，那一轮已经
            # 结束，它的挂起快照不会再被使用。不清掉有两个后果：
            # 1) 旧快照的 AgentState 会在新轮次收尾时经 agent_state_store 写回，把
            #    新轮次的状态覆盖成几分钟前的旧状态（表现为模型"记住"了上上轮的工具
            #    结果、或者忘了刚才说过的话）；
            # 2) TTL 内有人提交旧 request_id 还能把那个中断轮恢复出来，带着过期上下文
            #    再回复一次。
            # 审批卡的恢复走独立的 /chat/permission/{id}/confirm 接口，不经过这条流水线，
            # 所以普通对话开头清理快照不会误伤正在等待的那张卡。
            #
            # 用 begin_new_turn 而不是 clear_conversation：它会先把「本会话新一轮开始」
            # 的水位写进 Redis，再尽力清理。清理靠会话索引，索引缺成员时（升级残留 /
            # SADD 失败 / 键被淘汰）SMEMBERS 只返回空而不报错，兜底 SCAN 不会触发；
            # 此时正确性由水位兜住——恢复入口会把 created_at 早于水位的快照判为上一轮
            # 残留并拒绝，用户点旧卡片不会再恢复出一轮过期上下文。
            if u_id is not None:
                try:
                    from app.services.ai.runtime.agentscope.confirmations import (
                        pending_agentscope_confirmations,
                    )

                    await pending_agentscope_confirmations.begin_new_turn(
                        u_id, conversation_id
                    )
                except Exception:
                    logger.warning(
                        "[ContextStep] 清理会话挂起快照失败 (conv=%s)",
                        conversation_id,
                        exc_info=True,
                    )
                try:
                    # 运行时审批覆盖只属于上一轮：epoch+1 使旧覆盖自动失效，同时记下
                    # 本轮真实的基准模式（请求体固化的值），供切换接口校验「只放宽」。
                    from app.services.ai.runtime.agentscope.runtime_approval_mode import (
                        normalize_runtime_approval_mode,
                        runtime_approval_modes,
                    )

                    permission_options = getattr(context, "permission_options", None) or {}
                    await runtime_approval_modes.begin_turn(
                        u_id,
                        conversation_id,
                        normalize_runtime_approval_mode(
                            permission_options.get("approval_mode")
                        ),
                    )
                except Exception:
                    logger.warning(
                        "[ContextStep] 重置运行时审批模式失败 (conv=%s)",
                        conversation_id,
                        exc_info=True,
                    )
            raw_history = await memory_service.get_history(u_id, conversation_id)
            server_history = _regular_completion_history(raw_history, messages)
            server_history = await _apply_context_snapshot(
                server_history, user_id=u_id, conversation_id=conversation_id
            )
            if forbidden_skill_ids:
                # 禁用**之前**写进历史的旧挂载提示同样会随窗口进模型：它带着被禁技能的
                # 绝对路径，等于每轮都在提醒模型"这个技能可以读"。这里只改内存快照，
                # 不改写已落库的历史（只在读取侧净化，避免为了安全去改用户的历史记录）。
                sanitize_forbidden_skill_context(server_history, forbidden_skill_ids)
            # 未被禁的老提示：把死路径那半句升级成"正文已预载 + 技能 ID"（同样只改内存快照）。
            upgrade_legacy_skill_mount_hints(server_history)
            # Review C8 历史二次清洗：撤权后的历史团队附件/非法路径不得每轮继续被读取或外发。
            try:
                from app.services.ai.attachment_guard import sanitize_attachment_paths

                sanitize_attachment_paths(
                    server_history,
                    context.user_info,
                    source="context_step_history",
                )
            except Exception as hist_attachment_err:
                logger.warning(
                    "[ContextStep] 服务端历史附件路径清洗失败（已跳过）: %s",
                    hist_attachment_err,
                )
            context_source_history_count = len(history_messages_for_llm(server_history))

            if self.agent_service and hasattr(self.agent_service, "_resolve_pre_route_context_budget"):
                runtime_max_tokens = await self.agent_service._resolve_pre_route_context_budget()
            else:
                runtime_max_tokens = 65536

            max_context_str = await ConfigService.get("agent_max_context_messages", "60")
            try:
                max_context = int(max_context_str)
            except (ValueError, TypeError):
                max_context = 60

            if self.agent_service and hasattr(self.agent_service, "_resolve_history_context_budget"):
                history_max_tokens = await self.agent_service._resolve_history_context_budget(
                    runtime_max_tokens
                )
            else:
                history_max_tokens = max(1000, runtime_max_tokens - 4000)

            context_history_budget = history_max_tokens
            context_max_messages = max_context

            context.shared_state["context_source_history"] = list(server_history or [])
            context.shared_state["context_history_budget"] = history_max_tokens

            if user_msg and user_msg.get("role") == "user":
                await memory_service.add_message(
                    u_id,
                    conversation_id,
                    "user",
                    user_msg["content"],
                    files=user_msg.get("files"),
                )
                # 独立副本保留写入 Redis 时的原始内容，避免后续 RouteStep 剥离 @mention
                # 时原地篡改引用，导致 FinalizeStep 孤儿用户消息回滚匹配失败。
                context.shared_state["context_user_message"] = dict(user_msg)

                window_hidden = _window_for_context(
                    server_history if server_history else [],
                    max_context,
                    history_max_tokens,
                )
                context_history = history_messages_for_llm(window_hidden)
                context_window_history_count = len(context_history)
                context_full_history = history_messages_for_llm(server_history)
                context_trimmed_history_count = max(
                    0,
                    context_source_history_count - context_window_history_count,
                )

                ctx_event: dict = {}
                if self.agent_service and hasattr(self.agent_service, "_maybe_compact_overflow"):
                    context_history = await self.agent_service._maybe_compact_overflow(
                        context_full_history,
                        context_history,
                        user_id=lane_user_id,
                        conversation_id=conversation_id,
                        agent_id=agent_id,
                        agent_name=agent_name,
                        version_id=version_id,
                        out=ctx_event,
                        token_budget=history_max_tokens,
                        enable_llm_summary=False,
                        physical_window=runtime_max_tokens,
                    )
                if ctx_event:
                    context_compaction_applied = True
                    ctx_event = dict(ctx_event)
                    ctx_event["type"] = "context_summarized"
                    # 标记阶段：pre-route 的压缩只是"为了让路由拿到一个不超窗的上下文"
                    # 而产生的中间态，其窗口随后会被路由后的阶段②按目标模型预算重算
                    # （窗口按"从最新往回取"，阶段②的窗口必然 ⊇ 阶段①的窗口），因此它
                    # 永远不会是最终状态。前端据此不把它计入"压缩次数"、也不渲染卡片，
                    # 否则同一轮会多出一张会被立刻修正的卡、计数翻倍。
                    ctx_event["stage"] = "pre_route"
                    if self.agent_service and hasattr(
                        self.agent_service, "_persist_context_compaction_event"
                    ):
                        await self.agent_service._persist_context_compaction_event(
                            ctx_event,
                            user_id=lane_user_id,
                            conversation_id=conversation_id,
                            trace_id=trace_id,
                            source="platform",
                            stage="pre_route",
                            agent_name=agent_name,
                        )
                    yield ctx_event
                messages = context_history + [user_msg]
                context_selected_history_count = len(context_history)
            else:
                context.shared_state["context_user_message"] = None
                window = history_messages_for_llm(
                    _window_for_context(
                        server_history if server_history else [],
                        max_context,
                        history_max_tokens,
                    )
                )
                context_window_history_count = len(window)
                context_trimmed_history_count = max(
                    0,
                    context_source_history_count - context_window_history_count,
                )

                ctx_event = {}
                if self.agent_service and hasattr(self.agent_service, "_maybe_compact_overflow"):
                    messages = await self.agent_service._maybe_compact_overflow(
                        history_messages_for_llm(server_history),
                        window,
                        user_id=lane_user_id,
                        conversation_id=conversation_id,
                        agent_id=agent_id,
                        agent_name=agent_name,
                        version_id=version_id,
                        out=ctx_event,
                        token_budget=history_max_tokens,
                        enable_llm_summary=False,
                        physical_window=runtime_max_tokens,
                    )
                else:
                    messages = window

                if ctx_event:
                    context_compaction_applied = True
                    ctx_event = dict(ctx_event)
                    ctx_event["type"] = "context_summarized"
                    # 标记阶段：pre-route 的压缩只是"为了让路由拿到一个不超窗的上下文"
                    # 而产生的中间态，其窗口随后会被路由后的阶段②按目标模型预算重算
                    # （窗口按"从最新往回取"，阶段②的窗口必然 ⊇ 阶段①的窗口），因此它
                    # 永远不会是最终状态。前端据此不把它计入"压缩次数"、也不渲染卡片，
                    # 否则同一轮会多出一张会被立刻修正的卡、计数翻倍。
                    ctx_event["stage"] = "pre_route"
                    if self.agent_service and hasattr(
                        self.agent_service, "_persist_context_compaction_event"
                    ):
                        await self.agent_service._persist_context_compaction_event(
                            ctx_event,
                            user_id=lane_user_id,
                            conversation_id=conversation_id,
                            trace_id=trace_id,
                            source="platform",
                            stage="pre_route",
                            agent_name=agent_name,
                        )
                    yield ctx_event
                context_selected_history_count = len(messages)
        else:
            context_selected_history_count = context_request_history_count

        context_history_log = _build_context_history_log(
            conversation_id=conversation_id,
            source_history_count=context_source_history_count,
            selected_history_count=context_selected_history_count,
            trimmed_history_count=context_trimmed_history_count,
            history_token_budget=context_history_budget,
            max_context_messages=context_max_messages,
            compaction_applied=context_compaction_applied,
            request_history_count=context_request_history_count,
        )
        if "process_timeline" in context.shared_state and isinstance(
            context.shared_state["process_timeline"], list
        ):
            _track_process_timeline(context.shared_state["process_timeline"], context_history_log)
        yield context_history_log

        enrich_messages_with_skill_meta(messages)
        context.messages = messages

        if context.user_question_cancelled:
            from app.services.ai.agent_service import _final_process_timeline
            import asyncio

            cancellation_message = "已取消本次提问，本次任务已停止。"
            context.full_response_content = cancellation_message
            context.execution_status = "cancelled"
            context.shared_state["execution_status"] = "cancelled"
            resolved_agent_name = "sys_question_cancel"
            resolved_display_name = "系统助手"
            if conversation_id:
                asyncio.create_task(
                    memory_service.add_message(
                        lane_user_id,
                        conversation_id,
                        "assistant",
                        cancellation_message,
                        trace_id=trace_id,
                        agent_name=resolved_agent_name,
                        agent_type="system",
                        agent_display_name=resolved_display_name,
                        process_timeline=_final_process_timeline(
                            context.shared_state.get("process_timeline")
                        ),
                    )
                )
            yield {
                "type": "meta",
                "agent_name": resolved_agent_name,
                "agent_display_name": resolved_display_name,
                "agent_type": "system",
            }
            yield {
                "content": cancellation_message,
                "status": "success",
                "trace_id": trace_id,
            }
            return
