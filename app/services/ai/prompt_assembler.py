from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from collections.abc import Mapping
from typing import Any, Dict, Iterable, List, Optional

from app.services.ai.agent_prompts import AgentServicePrompts
from app.services.ai.prompt_sections import PromptSection, render_prompt_sections
from app.services.ai.turn_decision import TurnDecision

NANZI_PROMPT_CACHE_BOUNDARY = "\n<!-- NANZI_CACHE_BOUNDARY -->\n"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PromptLayoutConfig:
    """System-prompt layout rollout settings resolved from system configuration."""

    mode: str = "enabled"
    rollout_percent: int = 100


@dataclass(frozen=True)
class PromptPlan:
    """A deterministic split between shareable and per-turn prompt sections."""

    stable_sections: tuple[PromptSection, ...] = ()
    dynamic_sections: tuple[PromptSection, ...] = ()

    def __post_init__(self) -> None:
        names: set[str] = set()
        duplicates: set[str] = set()
        for section in (*self.stable_sections, *self.dynamic_sections):
            if section.name in names:
                duplicates.add(section.name)
            names.add(section.name)
        if duplicates:
            raise ValueError(f"PromptPlan 中存在重复 section name: {', '.join(sorted(duplicates))}")

    @staticmethod
    def _filtered_sorted(sections: tuple[PromptSection, ...]) -> tuple[PromptSection, ...]:
        return tuple(
            section
            for section in sorted(sections, key=lambda section: (section.order, section.name))
            if section.enabled and section.text and section.text.strip()
        )

    @staticmethod
    def _render_ordered(sections: tuple[PromptSection, ...]) -> str:
        return "\n\n".join(section.text.strip() for section in sections)

    def render_stable(self) -> str:
        return self._render_ordered(self._filtered_sorted(self.stable_sections))

    def render_dynamic(self) -> str:
        return self._render_ordered(self._filtered_sorted(self.dynamic_sections))

    def render(self) -> str:
        return _join_blocks([self.render_stable(), self.render_dynamic()])

    def section_names(self) -> tuple[str, ...]:
        return tuple(
            section.name
            for section in (
                *self._filtered_sorted(self.stable_sections),
                *self._filtered_sorted(self.dynamic_sections),
            )
        )

    def section_char_counts(self) -> dict[str, int]:
        return {
            section.name: len(section.text.strip())
            for section in (
                *self._filtered_sorted(self.stable_sections),
                *self._filtered_sorted(self.dynamic_sections),
            )
        }


@dataclass(frozen=True)
class AssembledSystemPrompt:
    full_text: str
    stable_prefix: str
    dynamic_suffix: str
    cache_boundary_enabled: bool
    cache_reorder_enabled: bool
    section_names: tuple[str, ...] = ()
    section_char_counts: dict[str, int] | None = None


@dataclass
class PromptAssemblyInput:
    agent_system_prompt: Optional[str]
    agent_config: Any
    engine_type: str
    skills_injection: List[str]
    skills_already_loaded: bool
    skills_dir: str
    # 每轮常驻的可用技能目录（已按预算渲染好的文本）。为空时保持旧 DISCOVERY HINT 回退。
    skill_catalog_block: str = ""
    ltm_profile: Optional[str] = None
    memory_recall_hint: Optional[str] = None
    preloaded_memories: Optional[str] = None
    user_profile: Optional[str] = None
    accessible_resources: Optional[str] = None
    cache_boundary_enabled: bool = False
    cache_reorder_enabled: bool = False
    layout_mode: str = "legacy"
    prompt_layout_mode: Optional[str] = None
    sub_agents_context: Optional[str] = None
    quick_suggestions_forbidden: bool = False
    runtime_tool_names: Optional[Iterable[str]] = None
    # 本轮运行时的沙箱策略（local/docker/k8s/e2b/ssh）；用于按是否有团队只读挂载
    # 生成团队写入提示词。未传按「没有」保守处理。
    sandbox_policy: Optional[str] = None
    # 当前用户上下文（含 ACL 快照）；用于判断该用户在 K8s 上是否命中团队挂载失败熔断。
    user_info: Optional[Dict[str, Any]] = None
    turn_decision: Optional[TurnDecision] = None
    # 任务级约束原文：仅由本任务创建者设定，渲染为 system 末段的冲突裁决段。
    task_constraints: Optional[str] = None

    def __post_init__(self) -> None:
        if self.prompt_layout_mode is not None:
            self.layout_mode = self.prompt_layout_mode
        else:
            self.prompt_layout_mode = self.layout_mode


def resolve_effective_prompt_tool_names(
    agent_config: Any,
    *,
    current_user_query: str | None = None,
    turn_decision: TurnDecision | None = None,
) -> set[str]:
    """Build the tool inventory shown to the model for the current turn.

    The published tool configuration is the source of truth. Disabled tools
    are excluded so the model cannot call a name that AgentScope did not
    register. When the production current-turn boundary is available, apply
    the same gate used by the runtime so prompt inventory and executable tools
    cannot drift apart.
    """
    names: set[str] = set()
    for item in getattr(agent_config, "tools", None) or []:
        if isinstance(item, Mapping):
            if item.get("enabled", True) is False:
                continue
            name = item.get("name")
        elif isinstance(item, str):
            name = item
        else:
            if getattr(item, "enabled", True) is False:
                continue
            name = getattr(item, "name", "")
        normalized = str(name or "").strip()
        if normalized:
            names.add(normalized)

    try:
        from app.services.ai.tools.registry import ToolRegistry

        names.update(
            str(getattr(tool, "name", "") or "").strip()
            for tool in ToolRegistry.get_system_implicit_tools()
            if str(getattr(tool, "name", "") or "").strip()
        )
    except Exception:
        pass

    try:
        from app.services.ai.skill_resolver import is_main_general_agent

        if is_main_general_agent(agent_config):
            names.add("sub_agent_call")
            names.add("sub_agent_batch_call")
            names.add("todo_write")
    except Exception:
        pass

    # 两个委派工具在页面上是一个开关，能力表也必须成对：只勾 sub_agent_call 的版本
    # 若不补 batch，「并发汇总」那行提示就永远不出现，模型也就不知道能并行调。
    if names & {"sub_agent_call", "sub_agent_batch_call"}:
        names.update({"sub_agent_call", "sub_agent_batch_call"})

    # 调度白名单显式清空（delegable_agent_ids = []）时委派实际不可用：
    # 与运行时工具注册同源裁剪，避免能力表继续展示「必须调用 sub_agent_call」。
    try:
        from app.services.ai.tools.agent_delegate_tool import (
            is_delegation_explicitly_disabled,
        )

        if is_delegation_explicitly_disabled(getattr(agent_config, "tools", None)):
            names.discard("sub_agent_call")
            names.discard("sub_agent_batch_call")
    except Exception:
        pass

    return names


async def resolve_effective_prompt_tool_names_for_turn(
    agent_config: Any,
    *,
    current_user_query: str,
    turn_decision: TurnDecision,
    session_artifact: Optional[Dict[str, Any]] = None,
) -> set[str]:
    """Resolve prompt names for the turn directly from configured and implicit tools.

    裁剪条件必须与运行时的 :func:`filter_tools_for_reusable_result` **同源**：
    那个函数用 :func:`should_inject_session_artifact` 判定（覆盖「继续」「再查」
    点击旧回复等 6 种情况），而这里过去只看 ``reusable_result_mode == "reuse"``。
    两者一旦不同步，就会出现「提示词列着 sub_agent_call / memory_search，运行时
    却被裁掉」的假拦截 —— 模型照着清单调用，白名单判定为未注册。
    """
    names = resolve_effective_prompt_tool_names(agent_config)
    from app.services.ai.session_tool_artifact import reusable_result_removal_names

    force_reuse = (
        str(getattr(turn_decision, "reusable_result_mode", "none") or "none").strip().lower()
        == "reuse"
    )
    # 裁掉哪些工具必须与运行时 filter_tools_for_reusable_result 走**同一个函数**。
    # 过去这里对系统回执无条件豁免（一个都不裁），运行时却按 should_inject 把
    # sub_agent_call 一起拔掉——提示词列着、运行时没有，续聊必然失败。
    # 现在两边都由 reusable_result_removal_names 决定：回执裁事实获取工具、
    # 保留 sub_agent_call。
    names.difference_update(
        reusable_result_removal_names(
            str(current_user_query or ""),
            session_artifact,
            force_reuse=force_reuse,
        )
    )
    return names


def _prepend_block(current: str, block: Optional[str]) -> str:
    trimmed = (block or "").strip()
    if not trimmed:
        return current
    base = (current or "").strip()
    if base:
        return f"{trimmed}\n\n{base}"
    return trimmed


def _join_blocks(blocks: List[str]) -> str:
    return "\n\n".join(block.strip() for block in blocks if block and block.strip())


def _skills_or_discovery_block(
    *,
    skills_injection: List[str],
    skills_already_loaded: bool,
    skills_dir: str,
    skill_catalog_block: str = "",
) -> str:
    """拼出 ``skills`` 动态段。

    目录是「每轮常驻」的：即便本轮已经激活了技能，目录也仍然渲染，
    这样某个预载技能不适用时模型仍能看到别的候选。旧 discovery hint 只在
    目录为空（无可用技能 / 构建失败回退）时出现。
    """
    blocks: List[str] = []
    catalog = (skill_catalog_block or "").strip()
    if catalog:
        blocks.append(catalog)
    if skills_injection:
        blocks.append(AgentServicePrompts.skills_profile(skills_injection))
    elif not catalog and not skills_already_loaded:
        blocks.append(AgentServicePrompts.skill_discovery_hint(skills_dir))
    return "\n\n".join(blocks)


async def resolve_prompt_assembler_flags() -> tuple[bool, bool]:
    import asyncio

    from app.services.config_service import ConfigService

    boundary_raw, reorder_raw = await asyncio.gather(
        ConfigService.get("agent_prompt_cache_boundary_enabled", "false"),
        ConfigService.get("agent_prompt_cache_reorder_enabled", "false"),
    )

    def _enabled(raw: Optional[str]) -> bool:
        return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}

    return _enabled(boundary_raw), _enabled(reorder_raw)


def _normalize_prompt_layout_mode(value: Any) -> str:
    """规范化内部渲染布局态：支持 enabled / observe / legacy（灰度未命中回退态）。"""
    mode = str(value or "").strip().lower()
    return mode if mode in {"legacy", "observe", "enabled"} else "legacy"


def _normalize_configured_prompt_layout_mode(value: Any) -> str:
    """规范化系统配置中的布局策略：对外仅保留 enabled 与 observe。

    除 ``observe`` 外的任何取值（含已下线的 ``legacy``、空值与非法值）都按
    ``enabled`` 处理；灰度比例是否跟着抬到 100% 由
    :func:`resolve_prompt_layout_config` 按「是否显式保存过 enabled」判定。
    """
    mode = str(value or "").strip().lower()
    if mode == "observe":
        return "observe"
    return "enabled"


def _normalize_prompt_cache_rollout_percent(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        percent = value
    else:
        raw = str(value or "").strip()
        if not raw.isascii() or not raw.isdecimal():
            return 0
        percent = int(raw)
    return percent if 0 <= percent <= 100 else 0


async def resolve_prompt_layout_config() -> PromptLayoutConfig:
    """读取提示词布局与灰度比例配置，并对存量配置做无迁移兼容。

    布局策略**只有两个对外取值**：``enabled``（默认）与 ``observe``。``legacy``
    已在界面上整体下线，因此这里不再保留它的「传统布局」语义：

    - 历史存量的 ``legacy``（以及空值 / 非法值）一律按 ``enabled`` + ``100%``
      生效——旧环境曾经用 ``legacy`` 做回退，若继续把它的 rollout 原样保留，
      ``legacy + 20`` 这类残留配置会变成「20% 会话偷偷跑新布局」，比全量更难排查；
    - 只有**显式保存为 ``enabled``** 的配置才尊重
      ``agent_prompt_cache_rollout_percent``，其中显式拉回 ``0%`` 仍作为紧急熔断刹车；
    - ``observe`` 只观测不发新布局，rollout 仅随快照记录。
    """
    import asyncio

    from app.services.config_service import ConfigService

    mode_raw, rollout_raw = await asyncio.gather(
        ConfigService.get("agent_prompt_layout_mode", "enabled"),
        ConfigService.get("agent_prompt_cache_rollout_percent", "100"),
    )
    raw_mode_text = str(mode_raw or "").strip().lower()
    if raw_mode_text not in {"enabled", "observe"}:
        # legacy 已下线：不保留任何回退语义，统一兼容成全量启用。
        if raw_mode_text != "legacy":
            logger.warning(
                "[PromptLayout] 非法布局配置 mode=%r，按 enabled + 100%% 生效", mode_raw
            )
        return PromptLayoutConfig(mode="enabled", rollout_percent=100)
    return PromptLayoutConfig(
        mode=_normalize_configured_prompt_layout_mode(raw_mode_text),
        rollout_percent=_normalize_prompt_cache_rollout_percent(rollout_raw),
    )


def should_use_prompt_cache_layout(
    mode: str,
    rollout_percent: int | str,
    conversation_id: str | None,
) -> bool:
    """Choose the enabled layout deterministically for one conversation.

    When rollout is 100%, every request (including stateless / background turns
    without a conversation_id) uses the enabled layout. Partial rollouts still
    require a non-empty conversation_id so bucketing remains sticky.
    """
    if _normalize_prompt_layout_mode(mode) != "enabled":
        return False
    percent = _normalize_prompt_cache_rollout_percent(rollout_percent)
    if percent <= 0:
        return False
    if percent >= 100:
        return True
    conversation_key = str(conversation_id or "").strip()
    if not conversation_key:
        return False
    bucket = int.from_bytes(
        hashlib.sha256(conversation_key.encode("utf-8")).digest()[:8],
        byteorder="big",
    ) % 100
    return bucket < percent


def _build_stack_without_platform(params: PromptAssemblyInput) -> str:
    """Mirror AgentService prepend order: skills -> ltm -> recall -> preloaded -> user_profile."""
    prompt = (params.agent_system_prompt or "").strip()
    skills_block = _skills_or_discovery_block(
        skills_injection=params.skills_injection,
        skills_already_loaded=params.skills_already_loaded,
        skills_dir=params.skills_dir,
        skill_catalog_block=params.skill_catalog_block,
    )
    prompt = _prepend_block(prompt, skills_block)
    prompt = _prepend_block(prompt, params.ltm_profile)
    prompt = _prepend_block(prompt, params.memory_recall_hint)
    prompt = _prepend_block(prompt, params.preloaded_memories)
    prompt = _prepend_block(prompt, params.accessible_resources)
    prompt = _prepend_block(prompt, params.user_profile)
    prompt = _prepend_block(
        prompt,
        AgentServicePrompts.turn_decision_context(params.turn_decision),
    )
    return prompt


def _platform_global_only(params: PromptAssemblyInput) -> str:
    if (params.engine_type or "LOCAL") != "LOCAL":
        return ""
    return AgentServicePrompts.prepend_platform_global_system_prompt(
        None,
        agent_config=params.agent_config,
        quick_suggestions_forbidden=params.quick_suggestions_forbidden,
        runtime_tool_names=params.runtime_tool_names,
        sandbox_policy=params.sandbox_policy,
        user_info=params.user_info,
    ).strip()


def _enabled_prompt_plan(params: PromptAssemblyInput) -> PromptPlan:
    """Build the only enabled-layout rendering plan.

    Stable sections intentionally contain no user, resource, memory, skill or
    per-turn routing content.  Tool capability text is dynamic because the
    runtime registration is the authority for this specific request.
    """
    platform_fixed = ""
    platform_capabilities = ""
    if (params.engine_type or "LOCAL") == "LOCAL":
        platform_fixed = AgentServicePrompts.platform_fixed_system_prompt()
        platform_capabilities = AgentServicePrompts.platform_dynamic_capability_prompt(
            agent_config=params.agent_config,
            quick_suggestions_forbidden=params.quick_suggestions_forbidden,
            runtime_tool_names=params.runtime_tool_names,
            sandbox_policy=params.sandbox_policy,
            user_info=params.user_info,
        )

    skills_block = _skills_or_discovery_block(
        skills_injection=params.skills_injection,
        skills_already_loaded=params.skills_already_loaded,
        skills_dir=params.skills_dir,
        skill_catalog_block=params.skill_catalog_block,
    )
    return PromptPlan(
        stable_sections=(
            PromptSection("platform_fixed", 0, platform_fixed, stability="stable", source="platform"),
            PromptSection(
                "agent_system_prompt",
                10,
                params.agent_system_prompt or "",
                stability="stable",
                source="agent",
            ),
        ),
        dynamic_sections=(
            PromptSection(
                "platform_capabilities",
                0,
                platform_capabilities,
                stability="dynamic",
                source="runtime_tools",
            ),
            PromptSection(
                "turn_decision",
                10,
                AgentServicePrompts.turn_decision_context(params.turn_decision),
                stability="dynamic",
                source="router",
            ),
            PromptSection("user_profile", 20, params.user_profile or "", source="user_context"),
            PromptSection(
                "accessible_resources",
                30,
                params.accessible_resources or "",
                source="resource_catalog",
            ),
            PromptSection("preloaded_memories", 40, params.preloaded_memories or "", source="memory"),
            PromptSection("memory_recall", 50, params.memory_recall_hint or "", source="memory"),
            PromptSection("ltm_profile", 60, params.ltm_profile or "", source="memory"),
            PromptSection("skills", 70, skills_block, source="skill"),
            PromptSection("sub_agents_context", 80, params.sub_agents_context or "", source="sub_agents"),
            PromptSection(
                "task_constraints",
                90,
                AgentServicePrompts.task_constraints_block(params.task_constraints),
                stability="dynamic",
                source="task",
            ),
        ),
    )


def assemble_system_prompt(params: PromptAssemblyInput) -> AssembledSystemPrompt:
    if _normalize_prompt_layout_mode(params.layout_mode) == "enabled":
        plan = _enabled_prompt_plan(params)
        return AssembledSystemPrompt(
            full_text=plan.render(),
            stable_prefix=plan.render_stable(),
            dynamic_suffix=plan.render_dynamic(),
            cache_boundary_enabled=params.cache_boundary_enabled,
            cache_reorder_enabled=True,
            section_names=plan.section_names(),
            section_char_counts=plan.section_char_counts(),
        )

    stack_without_platform = _build_stack_without_platform(params)
    platform_global = _platform_global_only(params)
    sub_agents_ctx = (params.sub_agents_context or "").strip()
    agent_db = (params.agent_system_prompt or "").strip()

    dynamic_sections = [
        PromptSection(
            name=name,
            order=index,
            text=text,
            stability="dynamic",
            source="runtime",
        )
        for index, (name, text) in enumerate(
            (
                ("turn_decision", AgentServicePrompts.turn_decision_context(params.turn_decision)),
                ("accessible_resources", params.accessible_resources),
                ("preloaded_memories", params.preloaded_memories),
                ("memory_recall", params.memory_recall_hint),
                ("ltm_profile", params.ltm_profile),
                (
                    "skills",
                    _skills_or_discovery_block(
                        skills_injection=params.skills_injection,
                        skills_already_loaded=params.skills_already_loaded,
                        skills_dir=params.skills_dir,
                        skill_catalog_block=params.skill_catalog_block,
                    ),
                ),
                # 通讯录随团队/授权成员变化而变，必须落在 boundary 之后：放进稳定前缀
                # 会让任意一次成员调整都把整段可缓存前缀打穿（enabled 布局同样把它
                # 当作 dynamic section）。
                ("sub_agents_context", sub_agents_ctx),
                (
                    "task_constraints",
                    AgentServicePrompts.task_constraints_block(params.task_constraints),
                ),
            )
        )
        if text and text.strip()
    ]
    dynamic_suffix = render_prompt_sections(dynamic_sections)

    section_blocks = [
        PromptSection("platform_global", 0, platform_global, stability="stable", source="platform"),
        PromptSection(
            "turn_decision",
            10,
            AgentServicePrompts.turn_decision_context(params.turn_decision),
            source="router",
        ),
        PromptSection("user_profile", 20, params.user_profile, source="user_context"),
        PromptSection(
            "accessible_resources",
            25,
            params.accessible_resources,
            source="resource_catalog",
        ),
        PromptSection("preloaded_memories", 30, params.preloaded_memories, source="memory"),
        PromptSection("memory_recall", 40, params.memory_recall_hint, source="memory"),
        PromptSection("ltm_profile", 50, params.ltm_profile, source="memory"),
        PromptSection(
            "skills",
            60,
            _skills_or_discovery_block(
                skills_injection=params.skills_injection,
                skills_already_loaded=params.skills_already_loaded,
                skills_dir=params.skills_dir,
                skill_catalog_block=params.skill_catalog_block,
            ),
            source="skill",
        ),
        PromptSection("agent_system_prompt", 70, params.agent_system_prompt, stability="stable", source="agent"),
        PromptSection("sub_agents_context", 75, sub_agents_ctx, source="sub_agents"),
        PromptSection(
            "task_constraints",
            80,
            AgentServicePrompts.task_constraints_block(params.task_constraints),
            source="task",
        ),
    ]
    section_names = tuple(
        section.name
        for section in sorted(section_blocks, key=lambda item: (item.order, item.name))
        if section.enabled and section.text and section.text.strip()
    )
    section_char_counts = {
        section.name: len(section.text.strip())
        for section in section_blocks
        if section.enabled and section.text and section.text.strip()
    }

    if params.cache_reorder_enabled:
        stable_prefix = _join_blocks([part for part in [platform_global, params.user_profile, agent_db] if part])
        if params.cache_boundary_enabled and dynamic_suffix:
            full_text = f"{stable_prefix}{NANZI_PROMPT_CACHE_BOUNDARY}{dynamic_suffix}"
        elif params.cache_boundary_enabled:
            full_text = stable_prefix
        else:
            full_text = _join_blocks([stable_prefix, dynamic_suffix]) if dynamic_suffix else stable_prefix
        return AssembledSystemPrompt(
            full_text=full_text,
            stable_prefix=stable_prefix,
            dynamic_suffix=dynamic_suffix,
            cache_boundary_enabled=params.cache_boundary_enabled,
            cache_reorder_enabled=True,
            section_names=section_names,
            section_char_counts=section_char_counts,
        )

    if (params.engine_type or "LOCAL") == "LOCAL":
        if params.cache_boundary_enabled and platform_global and stack_without_platform:
            # 通讯录与 agent 提示词一样属于「会变的动态内容」，只能落在 boundary 之后。
            tail = _join_blocks([sub_agents_ctx, stack_without_platform])
            full_text = f"{platform_global}{NANZI_PROMPT_CACHE_BOUNDARY}{tail}"
        else:
            full_text = _join_blocks([platform_global, sub_agents_ctx, stack_without_platform])
    else:
        full_text = _join_blocks([sub_agents_ctx, stack_without_platform])

    # legacy 非重排分支的 full_text 不经过 dynamic_sections，必须在此单独追加任务约束。
    # 追加放在 if/else 之后，让 LOCAL 与非 LOCAL（RAGFlow / OpenClaw）引擎行为一致；
    # 否则同一个字段会因引擎类型而静默失效。
    # _join_blocks 会跳过空块，约束为空时 full_text 逐字节不变。
    full_text = _join_blocks(
        [full_text, AgentServicePrompts.task_constraints_block(params.task_constraints)]
    )

    stable_prefix = _join_blocks([part for part in [platform_global, params.user_profile, agent_db] if part])
    return AssembledSystemPrompt(
        full_text=full_text,
        stable_prefix=stable_prefix,
        dynamic_suffix=dynamic_suffix,
        cache_boundary_enabled=params.cache_boundary_enabled,
        cache_reorder_enabled=False,
        section_names=section_names,
        section_char_counts=section_char_counts,
    )
