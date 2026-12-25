"""ChatBI tool gate wrapper — wraps schema/SQL tools with platform gates."""

from __future__ import annotations

import inspect
from dataclasses import replace
from typing import Any

from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec
from app.services.ai.runners.chatbi.constants import (
    FAILED_SQL_REPEAT_GATE_PREFIX,
    SCHEMA_GATE_PREFIX,
    SQL_REPEAT_GATE_PREFIX,
    SQL_STATIC_GATE_PREFIX,
)
from app.services.ai.runners.chatbi.run_state import DataRunState
from app.services.ai.runners.chatbi.sql_gates import normalize_query_role
from app.services.ai.time_range_gate import build_time_range_gate_message, detect_time_range_mismatch


def wrap_tools_with_schema_gate(runner: Any, tools: list[RuntimeToolSpec], state: DataRunState) -> list[RuntimeToolSpec]:
    from app.core.context import get_current_agent_context

    resource_scope = (getattr(runner, "execution_options", {}) or {}).get("resource_scope", {}) or {}

    def _effective_metadata_dataset_ids() -> list[str] | None:
        from app.services.ai.metadata_dataset_scope import resolve_mounted_dataset_scope_ids

        scoped_ids = resolve_mounted_dataset_scope_ids()
        if scoped_ids:
            return scoped_ids
        mounted = [
            str(item.get("id")).strip()
            for item in (resource_scope.get("datasets", []) or [])
            if isinstance(item, dict) and str(item.get("id") or "").strip()
        ]
        return mounted or None

    effective_dataset_ids = _effective_metadata_dataset_ids()
    has_mounted_dataset_scope = bool(effective_dataset_ids) or bool(resource_scope.get("datasets"))
    if not state.requires_fresh_data and not has_mounted_dataset_scope:
        return tools

    def mounted_dataset_names() -> set[str] | None:
        scope_datasets = (
            ((getattr(runner, "execution_options", {}) or {}).get("resource_scope", {}) or {}).get("datasets", [])
            or []
        )
        if effective_dataset_ids:
            allowed = set(effective_dataset_ids)
            names = {
                str(item.get("dataset_name") or item.get("name") or item.get("id") or "").strip()
                for item in scope_datasets
                if isinstance(item, dict)
                and str(item.get("id") or "").strip() in allowed
                and str(item.get("dataset_name") or item.get("name") or item.get("id") or "").strip()
            }
            # 本轮仅有 ID、会话 scope 无对应条目时，优先从已获取的 Schema / table_bindings
            # 提取真实数据集名；若仅剩纯数字 ID 且无法映射到名称，返回 None 交给底层
            # data_api / execute_sql_query_core 按真实 DB ID 精确校验，避免把合法数据集名误判越界。
            if not names:
                from app.services.ai.runners.chatbi.federated_upgrade import extract_schema_dataset_names

                names = set(extract_schema_dataset_names(state.schema_output or ""))
            if not names and state.table_bindings:
                names = {
                    str(tb.dataset_name or "").strip()
                    for tb in state.table_bindings.values()
                    if str(tb.dataset_name or "").strip()
                }
            if not names:
                non_numeric = {item for item in effective_dataset_ids if not str(item).isdigit()}
                names = non_numeric
            return names or None
        names = {
            str(item.get("dataset_name") or item.get("name") or item.get("id") or "").strip()
            for item in scope_datasets
            if isinstance(item, dict)
            and str(item.get("dataset_name") or item.get("name") or item.get("id") or "").strip()
        }
        return names or None

    wrapped: list[RuntimeToolSpec] = []
    for spec in tools:
        if spec.name == "get_dataset_schema":
            original_callable = spec.callable

            async def invoke_schema_controlled(*, _original=original_callable, **kwargs: Any) -> Any:
                ids = _effective_metadata_dataset_ids()
                if ids:
                    kwargs["metadata_dataset_ids"] = ids
                controlled_keywords = str(state.controlled_schema_retry_keywords or "").strip()
                use_controlled = bool(
                    controlled_keywords and (state.pending_schema_retry or state.schema_miss)
                )
                if use_controlled:
                    kwargs["keywords"] = controlled_keywords
                    state.last_applied_schema_retry_keywords = controlled_keywords
                    state.pending_schema_retry = False
                else:
                    state.last_applied_schema_retry_keywords = ""
                applied_kw = kwargs.get("keywords") or kwargs.get("query")
                state.last_schema_tool_keywords = str(applied_kw or "").strip()
                result = _original(**kwargs)
                if inspect.isawaitable(result):
                    result = await result
                return result

            wrapped.append(replace(spec, callable=invoke_schema_controlled))
            continue
        if spec.name != "execute_sql_query":
            wrapped.append(spec)
            continue

        if not state.requires_fresh_data:
            if not has_mounted_dataset_scope:
                wrapped.append(spec)
                continue
            # 非查数轮次仍可能误调 SQL：至少强制项目会话数据集范围。
            original_callable = spec.callable

            async def invoke_sql_scope_only(*, _original=original_callable, **kwargs: Any) -> Any:
                current_sql = str(kwargs.get("sql") or kwargs.get("query") or "").strip()
                from app.services.ai.chatbi_sql_query_binding import (
                    build_sql_query_binding,
                    reset_current_sql_query_binding,
                    set_current_sql_query_binding,
                )
                from app.services.sql_query_execution_service import dialect_from_data_source

                dialect = dialect_from_data_source(str(kwargs.get("data_source") or ""))
                binding = build_sql_query_binding(
                    schema_output=state.schema_output,
                    sql=current_sql,
                    primary_dataset_name=str(kwargs.get("dataset_name") or ""),
                    table_bindings=state.table_bindings,
                    dialect=dialect,
                )
                preflight_error = await runner._resolve_sql_schema_preflight_error(
                    current_sql,
                    str(kwargs.get("data_source") or ""),
                    binding=binding,
                    schema_table_columns=state.schema_table_columns,
                    allowed_dataset_names=mounted_dataset_names(),
                )
                if preflight_error:
                    return preflight_error
                binding_token = set_current_sql_query_binding(binding)
                try:
                    result = _original(**kwargs)
                    if inspect.isawaitable(result):
                        result = await result
                    return result
                finally:
                    reset_current_sql_query_binding(binding_token)

            wrapped.append(replace(spec, callable=invoke_sql_scope_only))
            continue
        original_callable = spec.callable

        async def invoke_sql_gated(*, _original=original_callable, **kwargs: Any) -> Any:
            # probe 是探路查询：既不消费「同 SQL 已成功」缓存，也不往成功缓存里写。
            # 否则模型按提示用 query_role=final 重跑同一条 SQL 时会命中 repeat gate，
            # 而且 probe 结果会污染 last_successful_sql_output。
            is_probe = normalize_query_role(kwargs.get("query_role")) == "probe"
            if state.schema_ambiguous:
                return (
                    f"{SCHEMA_GATE_PREFIX} 当前 Schema 检索返回多个高置信度候选，"
                    "需要先请用户确认具体数据集或指标口径，禁止直接执行 SQL。"
                )
            if not state.schema_completed:
                return (
                    f"{SCHEMA_GATE_PREFIX} 为保证数据准确性，必须先调用 get_dataset_schema "
                    "获取数据集定义，再执行 execute_sql_query。"
                )
            if state.schema_refresh_required and not state.schema_refreshed_after_sql_error:
                return (
                    f"{SCHEMA_GATE_PREFIX} 上一轮 SQL 因字段/表引用错误失败，必须先重新调用 "
                    "get_dataset_schema 核对物理列名、表名与 JOIN 键，再修正并执行 SQL。"
                )
            current_sql = str(kwargs.get("sql") or kwargs.get("query") or "").strip()
            current_sql_normalized = runner._normalize_sql_text(current_sql)
            should_generate_sql_plan = state.requires_sql_plan and (
                not state.sql_plan_seen
                or (
                    state.sql_plan_auto_generated
                    and state.sql_plan_sql_normalized != current_sql_normalized
                )
            )
            if should_generate_sql_plan:
                from app.services.ai.runners.chatbi.sql_plan import build_platform_sql_plan

                state.sql_plan_payload = build_platform_sql_plan(
                    runner,
                    state,
                    sql=current_sql,
                    data_source=str(kwargs.get("data_source") or ""),
                    dataset_name=str(kwargs.get("dataset_name") or ""),
                )
                state.sql_plan_seen = True
                state.sql_plan_missing = False
                state.sql_plan_auto_generated = True
                state.sql_plan_sql_normalized = current_sql_normalized
            if current_sql_normalized:
                prior_failures = state.failed_sql_signatures.get(current_sql_normalized, 0)
                if prior_failures >= 1:
                    summary = str(state.last_sql_error_summary or "").strip()
                    summary_line = f"\n上次错误摘要：{summary[:400]}" if summary else ""
                    return (
                        f"{FAILED_SQL_REPEAT_GATE_PREFIX} 该 SQL 已在上一轮执行失败，"
                        "禁止原样重复提交。请根据错误信息修正字段名、表名、JOIN 条件、"
                        f"筛选条件或聚合逻辑后再调用 execute_sql_query。{summary_line}"
                    )
            from app.services.ai.chatbi_sql_query_binding import (
                build_sql_query_binding,
                reset_current_sql_query_binding,
                set_current_sql_query_binding,
            )
            from app.services.sql_query_execution_service import dialect_from_data_source

            dialect = dialect_from_data_source(str(kwargs.get("data_source") or ""))
            state.sql_query_binding = build_sql_query_binding(
                schema_output=state.schema_output,
                sql=current_sql,
                primary_dataset_name=str(kwargs.get("dataset_name") or ""),
                table_bindings=state.table_bindings,
                dialect=dialect,
            )
            preflight_error = await runner._resolve_sql_schema_preflight_error(
                current_sql,
                str(kwargs.get("data_source") or ""),
                binding=state.sql_query_binding,
                schema_table_columns=state.schema_table_columns,
                allowed_dataset_names=mounted_dataset_names(),
            )
            if preflight_error:
                return preflight_error
            time_range_risk = detect_time_range_mismatch(
                runner._standalone_query or "",
                current_sql,
                dialect=dialect,
            )
            if time_range_risk:
                state.time_range_anomaly = True
                state.time_range_anomaly_reason = time_range_risk
                return build_time_range_gate_message(time_range_risk)
            static_risk = ""
            if not (state.requires_sql_plan and not state.sql_plan_seen):
                static_risk = runner._detect_sql_static_risk(current_sql)
            if static_risk:
                state.sql_static_risk = True
                state.sql_static_risk_reason = static_risk
                return (
                    f"{SQL_STATIC_GATE_PREFIX} SQL 存在高风险执行特征，已阻止执行：{static_risk}\n"
                    "请收窄时间范围、补充 LIMIT，或修正 JOIN 条件后重新调用 execute_sql_query。"
                )
            if (
                not is_probe
                and current_sql_normalized
                and current_sql_normalized in state.successful_sqls
            ):
                from app.services.ai.runners.chatbi.sql_result_compact import (
                    build_model_result_scope,
                    compact_sql_result_for_model,
                )

                cached_output = state.successful_sqls[current_sql_normalized]
                state.last_successful_sql_output = cached_output
                state.pending_sql_tool_full_output = cached_output
                state.model_result_scope = build_model_result_scope(runner, cached_output)
                model_payload = compact_sql_result_for_model(runner, cached_output) or cached_output
                return (
                    f"{SQL_REPEAT_GATE_PREFIX} 本轮已成功执行过相同的 SQL 查询，禁止重复 execute_sql_query。\n"
                    "为保证正常输出，系统已自动为您加载该 SQL 上一次查询成功的缓存数据结果，"
                    "请直接基于此数据进行回答，无需再次调用查数工具：\n\n"
                    f"{model_payload}"
                )
            binding_token = set_current_sql_query_binding(state.sql_query_binding)
            try:
                result = _original(**kwargs)
                if inspect.isawaitable(result):
                    result = await result
                try:
                    if (
                        result
                        and not runner._is_schema_gate_block(result)
                        and not runner._is_sql_repeat_gate_block(result)
                        and not runner._is_sql_static_gate_block(result)
                        and not runner._is_time_range_gate_block(result)
                        and not runner._is_sql_plan_gate_block(result)
                        and not runner._is_sql_sandbox_gate_block(result)
                    ):
                        from app.services.ai.runners.chatbi.sql_result_compact import (
                            build_model_result_scope,
                            compact_sql_result_for_model,
                        )

                        parsed_output = runner._try_parse_json_output(result)
                        empty_reason = runner._detect_empty_result(parsed_output)
                        sql_error, _ = runner._detect_sql_error(result)
                        # Soft tip：时长疑似异常仍缓存结果，避免硬拦截导致无可用数据。
                        if not sql_error and not empty_reason:
                            state.pending_sql_tool_full_output = result
                            if not is_probe:
                                # probe 的 scope 不能留给后续 final（例如平台自动重试/可信空
                                # 结果这类不经过本成功分支的路径）的 insight_meta 复用。
                                state.model_result_scope = build_model_result_scope(runner, result)
                                if current_sql_normalized:
                                    state.successful_sqls[current_sql_normalized] = result
                                state.last_successful_sql_output = result
                            compacted = compact_sql_result_for_model(runner, result)
                            if compacted is not None:
                                return compacted
                except Exception:
                    pass
                return result
            finally:
                reset_current_sql_query_binding(binding_token)

        wrapped.append(replace(spec, callable=invoke_sql_gated))
    return wrapped
