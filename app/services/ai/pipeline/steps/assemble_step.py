"""
AssembleStep: 负责流式对话生命周期的系统提示词分层组装、能力目录日志发布、
安全与防幻觉边界注入，以及调试选项覆盖。
"""
from typing import Any, AsyncGenerator, Dict, List, Optional
import asyncio
import logging

from app.services.ai.pipeline.base import BasePipelineStep
from app.services.ai.pipeline.context import PipelineContext
from app.services.ai.agent_service import (
    _build_capability_catalog_failed_log,
    _build_capability_catalog_log,
    _build_capability_catalog_pending_log,
    _build_prompt_assembly_log,
    _build_preparation_parent_log,
    _count_skill_injection_blocks,
    build_chat_history_boundary_prompt,
)
from app.services.ai.prompt_assembler import (
    PromptAssemblyInput,
    assemble_system_prompt,
    resolve_prompt_assembler_flags,
    resolve_prompt_layout_config,
    should_use_prompt_cache_layout,
)
from app.services.ai.business_context import sanitize_injected_context
from app.services.ai.agent_prompts import AgentServicePrompts
from app.services.ai.skills.catalog import build_skill_catalog_render
from app.core.config import settings

logger = logging.getLogger(__name__)


#: 沙箱工作区准备日志的固定 id（占位与最终行共用，前端按 id merge 更新）
_WORKSPACE_LOG_ID = "workspace:sandbox"
_WORKSPACE_PARENT_ID = "preparation:auth_context_capability"


async def _effective_sandbox_policy() -> Optional[str]:
    """当前有效沙箱策略；读取失败返回 ``None``（提示词按保守的无团队挂载处理）。"""
    try:
        from app.services.ai.runtime.agentscope.workspace import SANDBOX_POLICY_LOCAL
        from app.services.config_service import (
            ConfigService,
            resolve_effective_sandbox_policy,
        )

        return resolve_effective_sandbox_policy(
            await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
            SANDBOX_POLICY_LOCAL,
        )
    except Exception:
        return None


async def _effective_policy_is_sandbox() -> bool:
    """当前有效沙箱策略是否为真正的沙箱（会初始化隔离 Pod/容器）。"""
    policy = await _effective_sandbox_policy()
    return str(policy or "").strip().lower() in {"docker", "k8s", "e2b", "ssh"}


def _build_workspace_placeholder_log() -> Dict[str, Any]:
    """准备阶段先发一条“创建中”占位日志，预热完成后由同 id 最终日志覆盖更新。"""
    return {
        "type": "log",
        "id": _WORKSPACE_LOG_ID,
        "parent_id": _WORKSPACE_PARENT_ID,
        "title": "沙箱工作区准备",
        "details": "沙箱工作区创建中（正在拉起隔离容器/Pod），请稍候…",
        "status": "pending",
        "category": "system",
    }


class AssembleStep(BasePipelineStep):
    """管道第四阶段：系统提示词分层组装、能力目录与安全边界注入"""

    def __init__(self, agent_service: Any = None):
        self.agent_service = agent_service

    @staticmethod
    def _should_forbid_quick_suggestions(user_info: Optional[Dict[str, Any]]) -> bool:
        if not user_info:
            return False

        def enabled(value: Any) -> bool:
            if isinstance(value, bool):
                return value
            return str(value or "").strip().lower() in {"1", "true", "yes", "on"}

        return any(
            enabled(user_info.get(key))
            for key in (
                "quick_suggestions_forbidden",
                "is_scheduled_task",
                "is_subscription_task",
            )
        )

    async def run(self, context: PipelineContext) -> AsyncGenerator[Dict[str, Any], None]:
        shared_state = context.shared_state
        execution_options = context.execution_options or {}
        user_info = context.user_info
        trace_id = context.trace_id

        agent_config = shared_state.get("agent_config") or getattr(context, "agent_config", None)
        preflight_ctx = shared_state.get("preflight_ctx")

        if agent_config:
            from app.services.ai.context_manager import AgentContextManager
            from app.services.ai.knowledge_utils import (
                collect_current_turn_knowledge_dataset_ids_from_messages,
                merge_dataset_id_sources,
                merge_request_knowledge_dataset_ids,
            )

            request_knowledge_dataset_ids = merge_request_knowledge_dataset_ids(
                context.knowledge_dataset_ids,
                context.messages,
            )
            current_turn_knowledge_dataset_ids = merge_dataset_id_sources(
                context.knowledge_dataset_ids,
                collect_current_turn_knowledge_dataset_ids_from_messages(context.messages or []),
            )
            engine_cfg = getattr(agent_config, "engine_config", None) or {}
            configured_agent_dataset_ids = list(
                engine_cfg.get("dataset_ids") or []
            )
            shared_state["request_knowledge_dataset_ids"] = request_knowledge_dataset_ids
            shared_state["configured_agent_dataset_ids"] = configured_agent_dataset_ids

            # 用户手选 / 会话固定的数据集会被「工具级绑定」覆盖（见 registry 的
            # _configure_runtime_tool_spec），但之前只写了一条 logger.warning：
            # 用户看到自己选了数据集、结果查的却是另一批，完全无从判断。
            # 这里提前算好差异，交给 execution_step 随 meta 事件推到前端展示。
            from app.services.ai.metadata_dataset_scope import (
                extract_bound_metadata_dataset_ids,
            )

            _bound_metadata_ids = extract_bound_metadata_dataset_ids(
                getattr(agent_config, "tools", None)
            )
            _mounted_metadata_ids = [
                str(item).strip() for item in (context.metadata_dataset_ids or []) if str(item).strip()
            ]
            if _bound_metadata_ids and _mounted_metadata_ids and set(_bound_metadata_ids) != set(_mounted_metadata_ids):
                shared_state["metadata_scope_override"] = {
                    "mounted": _mounted_metadata_ids,
                    "bound": _bound_metadata_ids,
                }

            runtime_model_info = shared_state.get("runtime_model_info")
            runtime_context_metadata = None
            if self.agent_service and hasattr(self.agent_service, "_runtime_context_metadata"):
                runtime_context_metadata = await self.agent_service._runtime_context_metadata(
                    runtime_model_info,
                    history_budget=shared_state.get("context_history_budget"),
                    synthesis_runtime_model_info=shared_state.get("synthesis_runtime_model_info"),
                )
            elif runtime_model_info:
                runtime_context_metadata = runtime_model_info.public_dict()

            authorized_paths = []
            current_turn_paths = []
            if self.agent_service and hasattr(self.agent_service, "_authorized_attachment_paths"):
                source_history = shared_state.get("context_source_history") or []
                # 合并已经 ContextStep 清洗过的全量会话历史，防止长会话窗口裁剪误杀早期合法图片附件（review M3）
                combined_messages = (
                    list(source_history) + list(context.messages or [])
                    if isinstance(source_history, list)
                    else list(context.messages or [])
                )
                authorized_paths = self.agent_service._authorized_attachment_paths(combined_messages)
            if self.agent_service and hasattr(self.agent_service, "_current_turn_attachment_paths"):
                current_turn_paths = self.agent_service._current_turn_attachment_paths(context.messages)

            context_setup_kwargs = dict(
                config=agent_config,
                execution_options=execution_options,
                user_info=user_info,
                api_key=context.api_key,
                conversation_id=context.conversation_id,
                knowledge_dataset_ids=request_knowledge_dataset_ids,
                current_turn_knowledge_dataset_ids=current_turn_knowledge_dataset_ids,
                agent_dataset_ids=configured_agent_dataset_ids,
                metadata_dataset_ids=context.metadata_dataset_ids,
                bound_metadata_dataset_ids=_bound_metadata_ids,
                authorized_attachment_paths=authorized_paths,
                current_turn_attachment_paths=current_turn_paths,
                trace_buffer=context.trace_buffer,
                runtime_model_info=runtime_context_metadata,
                published_download_urls=shared_state.get("published_download_urls", []),
                agent_max_toolcall_timeout_seconds=getattr(context, "agent_max_toolcall_timeout_seconds", None),
            )
            await AgentContextManager.setup_context(**context_setup_kwargs)
            if context.performance_tracker is not None:
                context.performance_tracker.mark("context_setup")

            turn_decision = context.turn_decision or shared_state.get("turn_decision")
            if turn_decision is not None and turn_decision.turn_kind == "knowledge":
                agent_config = await AgentContextManager.enrich_for_knowledge_turn(
                    agent_config,
                    user_query=str(context.user_query or shared_state.get("user_query") or ""),
                )
                context.agent_config = agent_config
                shared_state["agent_config"] = agent_config
                await AgentContextManager.setup_context(
                    **{
                        **context_setup_kwargs,
                        "config": agent_config,
                        "require_explicit_dataset": True,
                    }
                )
                if context.performance_tracker is not None:
                    context.performance_tracker.mark("knowledge_context_setup")

            if not preflight_ctx and self.agent_service and hasattr(self.agent_service, "_gather_turn_preflight_context"):
                # 占位卡必须赶在 await 之前 yield：7 路预取由最慢的一路决定完成时刻，
                # 期间没有任何子项事件；等 gather 返回再推卡，整段准备就是静默的。
                # 完成后的 success 卡用同一 id 覆盖本卡（见 _build_capability_catalog_log）。
                yield _build_capability_catalog_pending_log()
                turn_decision = shared_state.get("turn_decision")
                route_details = shared_state.get("route_details")
                if not turn_decision and route_details:
                    turn_decision = getattr(route_details, "turn_decision", None)
                try:
                    preflight_ctx = await self.agent_service._gather_turn_preflight_context(
                        agent_config=agent_config,
                        user_info=user_info,
                        user_query=str(context.user_query or shared_state.get("user_query") or ""),
                        turn_decision=turn_decision,
                        messages=context.messages,
                        execution_options=execution_options,
                        conversation_id=context.conversation_id,
                        request_observability=context.request_observability,
                        performance_tracker=context.performance_tracker,
                    )
                except Exception:
                    # 预取中断也要收口占位卡，否则时间线会留一条永远转圈的卡
                    yield _build_capability_catalog_failed_log()
                    raise
                shared_state["preflight_ctx"] = preflight_ctx
                if context.performance_tracker is not None:
                    context.performance_tracker.mark("preflight_concurrency_load")

            if preflight_ctx is not None:
                context.ltm_profile = getattr(preflight_ctx, "ltm_profile", None)
                context.ltm_loaded_data = getattr(preflight_ctx, "ltm_loaded_data", None)
                if getattr(preflight_ctx, "roster_loaded", False):
                    from app.core.context import get_current_agent_context, snapshot_delegable_agent

                    _active_ctx = get_current_agent_context()
                    if _active_ctx is not None:
                        try:
                            _active_ctx.delegable_agents_snapshot = [
                                snapshot_delegable_agent(agent)
                                for agent in (getattr(preflight_ctx, "delegable_agents", None) or [])
                            ]
                        except Exception:
                            logger.debug(
                                "[AssembleStep] Snapshot delegable agents failed; runner will fallback to DB",
                                exc_info=True,
                            )
                            _active_ctx.delegable_agents_snapshot = None

        skills_injection = getattr(preflight_ctx, "skills_injection", []) if preflight_ctx else []
        effective_prompt_tool_names = (
            getattr(preflight_ctx, "effective_prompt_tool_names", []) if preflight_ctx else []
        )
        delegable_agent_count = (
            getattr(preflight_ctx, "delegable_agent_count", 0) if preflight_ctx else 0
        )
        roster_loaded = getattr(preflight_ctx, "roster_loaded", False) if preflight_ctx else False
        agent_system_prompt = (
            getattr(preflight_ctx, "agent_system_prompt", None)
            or (getattr(agent_config, "system_prompt", None) if agent_config else "")
            or ""
        )
        sub_agents_context = (
            getattr(preflight_ctx, "sub_agents_context", None) if preflight_ctx else None
        )
        memory_recall_hint = (
            getattr(preflight_ctx, "memory_recall_hint", None) if preflight_ctx else None
        )
        preloaded_memories_text = (
            getattr(preflight_ctx, "preloaded_memories_text", None) if preflight_ctx else None
        )
        user_profile = getattr(preflight_ctx, "user_profile", None) if preflight_ctx else None
        accessible_resources = (
            getattr(preflight_ctx, "accessible_resources", None) if preflight_ctx else None
        )

        if (
            preflight_ctx is not None
            and self.agent_service is not None
            and hasattr(self.agent_service, "_build_skill_log_chunk")
        ):
            for skill_id, skill_name, details_msg in getattr(
                preflight_ctx, "matched_skills_to_log", []
            ):
                yield self.agent_service._build_skill_log_chunk(
                    skill_id,
                    skill_name,
                    details_msg,
                )

        request_knowledge_dataset_ids = shared_state.get("request_knowledge_dataset_ids") or []
        configured_agent_dataset_ids = shared_state.get("configured_agent_dataset_ids") or []
        metadata_dataset_ids = context.metadata_dataset_ids or []
        request_observability = context.request_observability or {}
        ltm_profile = context.ltm_profile
        turn_decision = context.turn_decision or shared_state.get("turn_decision")

        session_scope = (execution_options or {}).get("resource_scope") or {}
        authorized_scope = (request_observability or {}).get("authorized_resource_scope") or {}

        # 每轮常驻的可用技能目录：仅 LOCAL 引擎有平台本地 read_skill_instruction 工具；
        # 远端托管引擎（RAGFLOW / OPENCLAW）与 attach_skill_catalog_to_config 保持同一口径，跳过构建。
        # 构造失败不能让整轮请求挂掉——空串会回退到旧的 Skill Discovery Hint。
        # 同时把 total 记到能力目录日志，避免日志里 "Skill 0 个" 与 prompt 里已有目录矛盾。
        user_info = user_info or {}
        engine_type = (
            str(getattr(agent_config, "engine_type", None) or "LOCAL").strip().upper()
            if agent_config
            else "LOCAL"
        )
        if engine_type == "LOCAL":
            try:
                skill_catalog_render = await build_skill_catalog_render(user_info, agent_config)
                skill_catalog_block = skill_catalog_render.text
                available_skill_count = skill_catalog_render.total
            except Exception:
                logger.warning("[AssembleStep] build skill catalog block failed", exc_info=True)
                skill_catalog_block = ""
                # 用 -1 区分「目录构建失败 / 未知」和「确实 0 个可用技能」。
                available_skill_count = -1
        else:
            skill_catalog_block = ""
            available_skill_count = None

        # 1. 产出能力目录日志
        yield _build_capability_catalog_log(
            knowledge_dataset_count=len({
                str(item).strip()
                for item in (request_knowledge_dataset_ids or [])
                if str(item).strip()
            }),
            configured_dataset_count=len({
                str(item).strip()
                for item in configured_agent_dataset_ids
                if str(item).strip()
            }),
            skill_count=_count_skill_injection_blocks(skills_injection),
            available_skill_count=available_skill_count,
            delegable_agent_count=delegable_agent_count,
            roster_loaded=roster_loaded,
            runtime_tool_count=len(effective_prompt_tool_names),
            metadata_dataset_count=len({
                str(item).strip()
                for item in (metadata_dataset_ids or [])
                if str(item).strip()
            }),
            session_dataset_count=len(session_scope.get("datasets", []) or []),
            session_knowledge_base_count=len(session_scope.get("knowledge_bases", []) or []),
            authorized_dataset_count=authorized_scope.get("datasets"),
            authorized_knowledge_base_count=authorized_scope.get("knowledge_bases"),
        )

        # 1.1 产出沙箱工作区准备日志（如果存在）
        workspace_warmup_log = getattr(preflight_ctx, "workspace_warmup_log", None)
        if workspace_warmup_log:
            yield workspace_warmup_log

        # 2. 分层 Prompt 组装
        cache_boundary_enabled, cache_reorder_enabled = await resolve_prompt_assembler_flags()
        layout_config = await resolve_prompt_layout_config()
        effective_layout_mode = "legacy"
        if layout_config.mode == "observe":
            effective_layout_mode = "observe"
        elif layout_config.mode == "enabled":
            if should_use_prompt_cache_layout(
                "enabled",
                layout_config.rollout_percent,
                context.conversation_id,
            ):
                effective_layout_mode = "enabled"
            else:
                effective_layout_mode = "legacy"

        shared_state["prompt_layout_mode"] = layout_config.mode
        shared_state["effective_prompt_layout_mode"] = effective_layout_mode

        from app.core.context import get_current_agent_context

        current_ctx = get_current_agent_context()
        if current_ctx is not None:
            if getattr(current_ctx, "runtime_model_info", None) is None:
                current_ctx.runtime_model_info = {}
            if isinstance(current_ctx.runtime_model_info, dict):
                current_ctx.runtime_model_info["prompt_layout_mode"] = effective_layout_mode

        forbid_quick_suggestions = self._should_forbid_quick_suggestions(user_info)
        # 任务约束由调度器写入 user_info（仅在非空时写键）；上面已做空安全归一化。
        task_constraints = str(user_info.get("task_constraints") or "").strip()
        # 团队只读挂载只存在于 Docker/K8s；提示词需要据此决定是否给出
        # /workspace/.team 与沙箱草稿流程（local/e2b/ssh 必须走宿主路径）。
        sandbox_policy = await _effective_sandbox_policy()

        assembly_input = PromptAssemblyInput(
            agent_system_prompt=agent_system_prompt,
            agent_config=agent_config,
            engine_type=engine_type,
            skills_injection=skills_injection,
            skills_already_loaded=bool(skills_injection),
            skills_dir=getattr(settings, "SKILLS_DIR", "skills"),
            skill_catalog_block=skill_catalog_block,
            ltm_profile=ltm_profile,
            memory_recall_hint=memory_recall_hint,
            preloaded_memories=preloaded_memories_text,
            user_profile=user_profile,
            accessible_resources=accessible_resources,
            cache_boundary_enabled=cache_boundary_enabled,
            cache_reorder_enabled=cache_reorder_enabled,
            sub_agents_context=sub_agents_context,
            quick_suggestions_forbidden=forbid_quick_suggestions,
            runtime_tool_names=effective_prompt_tool_names,
            sandbox_policy=sandbox_policy,
            user_info=user_info,
            turn_decision=turn_decision,
            prompt_layout_mode=effective_layout_mode,
            task_constraints=task_constraints,
        )
        assembled_prompt = assemble_system_prompt(assembly_input)

        if agent_config:
            agent_config.system_prompt = assembled_prompt.full_text

        # 性能打点
        performance_tracker = context.performance_tracker or shared_state.get("performance_tracker")
        if performance_tracker and hasattr(performance_tracker, "mark"):
            performance_tracker.mark("prompt_assembly")

        if execution_options and execution_options.get("return_raw_prompt"):
            execution_options.setdefault("prompt_assembler_meta", {})
            execution_options["prompt_assembler_meta"] = {
                "stable_chars": len(assembled_prompt.stable_prefix),
                "dynamic_chars": len(assembled_prompt.dynamic_suffix),
                "cache_boundary_enabled": assembled_prompt.cache_boundary_enabled,
                "cache_reorder_enabled": assembled_prompt.cache_reorder_enabled,
                "prompt_layout_mode": layout_config.mode,
                "effective_prompt_layout_mode": effective_layout_mode,
                "prompt_cache_rollout_percent": layout_config.rollout_percent,
                "section_names": list(assembled_prompt.section_names),
                "section_char_counts": assembled_prompt.section_char_counts or {},
            }

        # 3. 调试覆盖 Debug Overrides
        if execution_options:
            if execution_options.get("system_prompt_override"):
                logger.info(f"[Debug] Overriding System Prompt for Trace {trace_id}")
                if agent_config:
                    agent_config.system_prompt = execution_options["system_prompt_override"]
                yield {
                    "type": "log",
                    "title": "Debug: Prompt Override",
                    "details": "System Prompt 已被调试配置临时覆盖",
                    "status": "success",
                    "isDebug": True,
                }

            if execution_options.get("injected_context"):
                context_data = sanitize_injected_context(execution_options["injected_context"])
                logger.info(f"[Debug] Injecting Context: {context_data}")
                ctx_lines = []
                for k, v in context_data.items():
                    if k not in ["device_type", "display_hint", "business_context"]:
                        ctx_lines.append(f"- **{k}**: {v}")
                business_context = context_data.get("business_context")
                if isinstance(business_context, dict):
                    for k, v in business_context.items():
                        ctx_lines.append(f"- **business_context.{k}**: {v}")
                device_type = context_data.get("device_type", "Unknown")
                ui_instr = ""
                if "移动端" in device_type or "小屏幕" in device_type:
                    ui_instr = AgentServicePrompts.MOBILE_UI_RULES
                elif "桌面端" in device_type or "大屏幕" in device_type:
                    ui_instr = AgentServicePrompts.DESKTOP_UI_RULES

                context_str = "\n".join(ctx_lines)
                injection_msg = {
                    "role": "system",
                    "content": AgentServicePrompts.session_runtime_context(
                        context_str, device_type, ui_instr
                    ),
                }
                if context.messages and len(context.messages) >= 2:
                    context.messages.insert(1, injection_msg)
                else:
                    context.messages.append(injection_msg)

        # 4. 注入历史背景与本轮当前请求边界提示词
        final_system_prompt = (
            getattr(agent_config, "system_prompt", None) if agent_config else agent_system_prompt
        )
        bounded_prompt = build_chat_history_boundary_prompt(final_system_prompt)
        if agent_config:
            agent_config.system_prompt = bounded_prompt

        # 5. 发布组装完成与准备阶段日志
        yield _build_prompt_assembly_log(
            assembled_prompt,
            runtime_tool_count=len(effective_prompt_tool_names),
            final_prompt_chars=len(bounded_prompt or ""),
        )

        shared_state["preparation_ready"] = True

        try:
            now = asyncio.get_running_loop().time()
        except RuntimeError:
            import time
            now = time.time()

        raw_started_at = shared_state.get("preparation_started_at") or getattr(context, "start_time", None)
        preparation_started_at = float(raw_started_at) if raw_started_at is not None else now

        yield _build_preparation_parent_log(
            status="success",
            execution_time_ms=max(1.0, (now - preparation_started_at) * 1000),
        )

        if execution_options.get("return_raw_prompt"):
            yield {
                "type": "debug",
                "subtype": "raw_prompt",
                "data": list(context.messages),
                # 组装完成时的全量系统级提示词（平台全局守则 + Agent 基础指令 +
                # 技能/能力/安全边界 + 历史边界），供调试前端预览真实 system prompt。
                "system_prompt": bounded_prompt or final_system_prompt or "",
            }
