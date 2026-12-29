"""ChatBI tool result handlers — extracted from DataAgentRunner."""

from __future__ import annotations

import json
import re
from typing import Any

from app.services.ai.runtime.agentscope.stream_reconcile import truncate_for_display
from app.services.ai.runners.chatbi.constants import (
    _SQL_RESULT_DISPLAY_MAX_ROWS,
    _SQL_RESULT_ROW_KEYS,
    _SQL_TOOL_ERROR_DELIMITER,
    _SQL_TOOL_RESULT_DELIMITER,
)
from app.services.ai.runners.chatbi.run_state import DataRunState
from app.services.ai.runners.chatbi.schema_stale_correction import (
    build_stale_correction,
    build_stale_repair_hint,
    is_stale_driver_error,
)
from app.services.ai.runners.chatbi.sql_gates import normalize_query_role
from app.services.ai.time_range_gate import TIME_RANGE_GATE_PREFIX


def format_sql_result_for_display(runner: Any, output: Any, *, max_rows: int = _SQL_RESULT_DISPLAY_MAX_ROWS) -> str:
    parsed = runner._try_parse_json_output(output)
    if isinstance(parsed, dict) and runner._is_structured_sql_result(parsed):
        display: dict[str, Any] = dict(parsed)
        notice = display.get("permission_notice")
        if isinstance(notice, dict) and "executed_sql" in notice:
            display["permission_notice"] = {
                key: value for key, value in notice.items() if key != "executed_sql"
            }
            if not display["permission_notice"]:
                display.pop("permission_notice", None)
        for key in _SQL_RESULT_ROW_KEYS:
            rows = display.get(key)
            if isinstance(rows, list) and len(rows) > max_rows:
                display[key] = rows[:max_rows]
                display["_display_note"] = f"仅展示前 {max_rows} 行，共 {len(rows)} 行"
                break
        try:
            return json.dumps(display, ensure_ascii=False, indent=2)
        except Exception:
            return str(output or "")
    if isinstance(parsed, list):
        if len(parsed) > max_rows:
            payload = {
                "_display_note": f"仅展示前 {max_rows} 行，共 {len(parsed)} 行",
                "rows": parsed[:max_rows],
            }
        else:
            payload = parsed
        try:
            return json.dumps(payload, ensure_ascii=False, indent=2)
        except Exception:
            return str(output or "")
    return str(output or "")


def resolve_executed_sql_for_tool_log(
    parsed: Any,
    tool_args: dict[str, Any] | None,
) -> str | None:
    if isinstance(parsed, dict):
        notice = parsed.get("permission_notice")
        if isinstance(notice, dict):
            executed_sql = notice.get("executed_sql")
            if isinstance(executed_sql, str) and executed_sql.strip():
                return executed_sql.strip()
    if not tool_args:
        return None
    raw_sql = tool_args.get("sql") or tool_args.get("query")
    if isinstance(raw_sql, str) and raw_sql.strip():
        return raw_sql.strip()
    return None


def build_sql_error_tool_details(runner: Any, output: Any, tool_args: dict[str, Any] | None) -> str:
    text = str(output or "")
    marker = "[Executed SQL]:"
    if marker in text:
        error_part, sql_part = text.split(marker, 1)
        error_part = error_part.strip()
        sql_part = sql_part.strip()
    else:
        error_part = text.strip()
        sql_part = ""
        if tool_args:
            raw_sql = tool_args.get("sql") or tool_args.get("query")
            if isinstance(raw_sql, str) and raw_sql.strip():
                sql_part = raw_sql.strip()
    error_display = truncate_for_display(error_part, max_len=1000)
    if sql_part:
        return f"[Executed SQL]:\n{sql_part}\n\n{_SQL_TOOL_ERROR_DELIMITER}\n{error_display}"
    return error_display

def format_tool_details(
    runner: Any,
    tool_name: str,
    output: Any,
    state: DataRunState,
    tool_args: dict[str, Any] | None = None,
) -> str:
    if tool_name == "execute_sql_query" and not runner._is_schema_gate_block(output):
        parsed = runner._try_parse_json_output(output)
        if runner._is_structured_sql_result(parsed):
            result_text = runner._format_sql_result_for_display(output)
            result_details = truncate_for_display(result_text, max_len=1000)
            details = result_details
            output_text = str(output or "")
            if "[Executed SQL]:" not in output_text and tool_args:
                executed_sql = resolve_executed_sql_for_tool_log(parsed, tool_args)
                if executed_sql:
                    details = (
                        f"[Executed SQL]:\n{executed_sql}\n\n"
                        f"{_SQL_TOOL_RESULT_DELIMITER}\n{result_details}"
                    )
        elif runner._is_failed_sql_repeat_gate_block(output):
            details = truncate_for_display(str(output or ""), max_len=1000)
        elif runner._is_sql_sandbox_gate_block(output):
            details = runner._build_sql_error_tool_details(output, tool_args)
        elif state.sql_error:
            details = runner._build_sql_error_tool_details(output, tool_args)
        else:
            result_text = runner._format_sql_result_for_display(output)
            details = truncate_for_display(result_text, max_len=1000)
            output_text = str(output or "")
            if "[Executed SQL]:" not in output_text and tool_args:
                executed_sql = resolve_executed_sql_for_tool_log(parsed, tool_args)
                if executed_sql:
                    details = (
                        f"[Executed SQL]:\n{executed_sql}\n\n"
                        f"{_SQL_TOOL_RESULT_DELIMITER}\n{details}"
                    )
    else:
            details = truncate_for_display(str(output or ""), max_len=1000)
    if tool_name == "get_dataset_schema":
        from app.services.schema_chunk_format import format_schema_hit_summary
        from app.core.context import get_current_agent_context
        from app.services.ai.runners.chatbi.federated_upgrade import extract_schema_dataset_names

        keywords = (
            runner._schema_keywords_from_args(tool_args)
            or state.last_schema_tool_keywords
            or state.last_applied_schema_retry_keywords
            or state.last_schema_keywords
        )
        prefix_lines: list[str] = []
        if keywords:
            prefix_lines.append(f"[检索关键词] {keywords}")
        ctx = get_current_agent_context()
        scope_debug = getattr(ctx, "metadata_dataset_scope_debug", {}) if ctx else {}
        if scope_debug:
            def labels(items: Any) -> str:
                values = [
                    f"{item.get('id')}({item.get('name') or item.get('display_name')})"
                    for item in (items or [])
                    if isinstance(item, dict) and item.get("id")
                ]
                return "、".join(values) or "无"

            source_label = {
                "turn": "本轮限定",
                "session": "会话限定",
                "user_question": "提问轮继承",
                "user": "用户可访问范围",
            }.get(scope_debug.get("source"), "用户可访问范围")
            actual_names = extract_schema_dataset_names(str(output or ""))
            actual_names.update(
                match.strip()
                for match in re.findall(r"\bdataset=([^\s]+)", str(output or ""))
                if match.strip()
            )
            actual = "、".join(sorted(actual_names)) or "无"
            prefix_lines.append(
                "[数据集范围] "
                f"{source_label}\n"
                f"用户可访问：{labels(scope_debug.get('authorized'))}\n"
                f"会话固定：{labels(scope_debug.get('session'))}\n"
                f"本轮请求：{'、'.join(scope_debug.get('request_ids') or []) or '无'}\n"
                f"最终生效：{labels(scope_debug.get('effective'))}\n"
                f"检索模式：{scope_debug.get('provider') or 'local'}\n"
                f"实际命中：{actual}"
            )
        summary = format_schema_hit_summary(output)
        if summary:
            prefix_lines.append(summary)
        if prefix_lines:
            details = "\n\n".join(prefix_lines) + "\n\n" + details
    if tool_name == "execute_sql_query" and runner._is_schema_gate_block(output):
        details = f"{details}\n\n[系统检测] 已拦截：未先获取数据集定义，SQL 未执行。"
    if tool_name == "execute_sql_query" and runner._is_failed_sql_repeat_gate_block(output):
        details = f"{details}\n\n[系统检测] 已拦截：禁止原样重复执行已失败的 SQL，请修正后再试。"
    if tool_name == "execute_sql_query" and runner._is_sql_repeat_gate_block(output):
        details = f"{details}\n\n[系统检测] 已有成功非空查数结果，已拦截重复 SQL 执行。"
    if tool_name == "execute_sql_query" and runner._is_sql_static_gate_block(output):
        details = f"{details}\n\n[系统检测] SQL 存在高风险执行特征，已拦截执行。"
    if tool_name == "execute_sql_query" and runner._is_time_range_gate_block(output):
        details = f"{details}\n\n[系统检测] SQL 时间范围与相对时间锚点不一致，已拦截执行。"
    if tool_name == "execute_sql_query" and runner._is_sql_sandbox_gate_block(output):
        details = f"{details}\n\n[系统检测] SQL 存在性能安全风险（超限或笛卡尔积），已被沙箱网关拦截。"
    if tool_name == "execute_sql_query" and runner._is_sql_plan_gate_block(output):
        details = f"{details}\n\n[系统检测] 高风险 SQL 缺少结构化 SQL Plan，已拦截执行。"
    if (
        tool_name == "execute_sql_query"
        and state.sql_plan_auto_generated
        and state.sql_plan_payload
    ):
        plan_text = json.dumps(state.sql_plan_payload, ensure_ascii=False, indent=2)
        details = f"{details}\n\n[平台自动 SQL Plan]\n{plan_text}"
    if tool_name == "execute_sql_query" and state.empty_sql_reason:
        details = f"{details}\n\n[系统检测] {state.empty_sql_reason}"
        if state.empty_filter_diagnostic_summary:
            details = f"{details}\n\n{state.empty_filter_diagnostic_summary}"
    if tool_name == "execute_sql_query" and state.duration_anomaly_reason:
        details = f"{details}\n\n[系统检测] {state.duration_anomaly_reason}"
    if tool_name == "execute_sql_query" and state.sql_error_message:
        error_message = str(state.sql_error_message or "")
        if "[Executed SQL]:" in error_message:
            error_message = error_message.split("[Executed SQL]:", 1)[0].strip()
        details = f"{details}\n\n[系统检测] SQL 执行异常: {error_message[:500]}"
    if tool_name == "get_dataset_schema" and state.schema_miss:
        details = f"{details}\n\n[系统检测] 未命中相关数据集定义。"
    if tool_name == "get_dataset_schema" and state.last_applied_schema_retry_keywords:
        details = (
            f"{details}\n\n[系统检测] 本次重试使用受控重试关键词："
            f"{state.last_applied_schema_retry_keywords}"
        )
    if tool_name == "get_dataset_schema" and state.schema_needs_refinement:
        threshold = runner._schema_similarity_threshold or 0.2
        strong = runner._schema_strong_confidence_threshold(threshold)
        details = (
            f"{details}\n\n[系统检测] Schema 检索结果相关性不足（最高置信度低于 {strong:.2f}，"
            f"检索阈值 ragflow_similarity_threshold={threshold:.2f}），将换关键词重试。"
        )
    if tool_name == "get_dataset_schema" and state.schema_ambiguous:
        details = f"{details}\n\n[系统检测] Schema 检索结果存在歧义，需要用户确认后再查数。"
    if tool_name == "get_dataset_schema" and state.no_authorized_schema:
        details = f"{details}\n\n[系统检测] 当前用户没有可用授权数据集，已终止查数流程。"
    if tool_name == "get_dataset_schema" and state.schema_service_unavailable:
        details = f"{details}\n\n[系统检测] 元数据服务不可用，已终止查数流程。"
    if tool_name == "get_dataset_schema" and state.rag_not_synced:
        details = f"{details}\n\n[系统检测] 元数据未同步到知识库，已终止查数流程。"
    if state.tool_loop_fuse_triggered and state.tool_loop_fuse_reason:
        details = f"{details}\n\n[系统检测] {state.tool_loop_fuse_reason}"
    return details

def apply_schema_tool_result(runner: Any, state: DataRunState, output: Any) -> None:
    threshold = runner._schema_similarity_threshold or 0.2
    state.schema_service_unavailable = runner._is_schema_service_unavailable(output)
    state.no_authorized_schema = runner._is_no_authorized_schema(output)
    state.rag_not_synced = runner._is_rag_not_synced(output)
    state.schema_miss = runner._is_no_relevant_schema(output)
    state.schema_needs_refinement = runner._schema_needs_refinement(output, similarity_threshold=threshold)
    state.schema_ambiguous, state.schema_ambiguous_reason = runner._detect_schema_ambiguity(output)
    state.schema_ambiguity_candidates = (
        runner._extract_schema_ambiguity_candidates(output)
        if state.schema_ambiguous
        else []
    )
    weak_or_miss = state.schema_miss or state.schema_needs_refinement
    if weak_or_miss:
        state.schema_miss_count += 1
    elif not (
        state.schema_service_unavailable
        or state.no_authorized_schema
        or state.rag_not_synced
        or state.schema_ambiguous
        or not str(output or "").strip()
    ):
        state.schema_miss_count = 0
    if (
        runner._is_schema_fatal(state)
        or state.schema_miss
        or state.schema_needs_refinement
        or state.schema_ambiguous
        or not str(output or "").strip()
    ):
        state.schema_completed = False
        state.sql_before_schema = False
        state.schema_output = ""
        state.table_bindings = {}
        state.schema_table_columns = {}
        return
    state.schema_completed = True
    state.sql_before_schema = False
    from app.services.ai.chatbi_sql_query_binding import (
        bindings_to_table_columns,
        extract_schema_table_bindings,
        merge_schema_output,
        merge_schema_table_bindings,
    )

    incoming_output = str(output or "")
    incoming_bindings = extract_schema_table_bindings(incoming_output)
    # 多表 JOIN 常分多次检索 Schema，每次只回 top_k 个表：按表合并而不是整体覆盖，
    # 否则前一轮查到的表会从本轮可见 Schema 里消失，预检把真实存在的列判成无效标识符。
    state.schema_output = merge_schema_output(state.schema_output, incoming_output)
    state.table_bindings = merge_schema_table_bindings(state.table_bindings, incoming_bindings)
    state.schema_table_columns = bindings_to_table_columns(state.table_bindings)
    if state.schema_refresh_required:
        state.schema_refreshed_after_sql_error = True

def apply_sql_tool_result(
    runner: Any,
    state: DataRunState,
    *,
    tool_args: dict[str, Any],
    output: Any,
) -> tuple[Any, bool]:
    if runner._is_sql_repeat_gate_block(output):
        state.sql_repeat_gate_block = True
        state.sql_completed = True
        normalized_sql = ""
        if isinstance(tool_args, dict):
            normalized_sql = runner._normalize_sql_text(
                str(tool_args.get("sql") or tool_args.get("query") or "")
            )
        cached_full = state.successful_sqls.get(normalized_sql) if normalized_sql else None
        if cached_full is not None:
            state.last_successful_sql_output = cached_full
            parsed = runner._try_parse_json_output(cached_full)
            return parsed, False
        text = str(output or "")
        cached_text = text
        if "\n\n" in text:
            parts = text.split("\n\n", 1)
            cached_text = parts[1]
        state.last_successful_sql_output = cached_text
        parsed = runner._try_parse_json_output(cached_text)
        return parsed, False
    if runner._is_sql_static_gate_block(output):
        state.sql_static_risk = True
        state.sql_error = False
        state.sql_error_message = ""
        return output, False
    if runner._is_time_range_gate_block(output):
        state.time_range_anomaly = True
        if not state.time_range_anomaly_reason:
            text = str(output or "").replace(TIME_RANGE_GATE_PREFIX, "").strip()
            state.time_range_anomaly_reason = text[:800]
        state.sql_error = False
        state.sql_error_message = ""
        return output, False
    if runner._is_sql_sandbox_gate_block(output):
        state.sql_sandbox_blocked = True
        state.sql_sandbox_blocked_reason = str(output or "").replace("[Performance Blocked]", "").strip()
        state.sql_error = False
        state.sql_error_message = ""
        return output, False
    if runner._is_sql_plan_gate_block(output):
        state.sql_plan_missing = True
        state.sql_error = False
        state.sql_error_message = ""
        state.sql_completed = True
        return output, False
    if runner._is_failed_sql_repeat_gate_block(output):
        original_error = (
            runner._extract_failed_repeat_original_error(output)
            or state.last_sql_error_summary
            or state.sql_error_message
            or ""
        )
        if runner._is_failed_sql_repeat_gate_block(original_error):
            original_error = runner._extract_failed_repeat_original_error(original_error)
        original_error = str(original_error or "").strip()
        state.failed_sql_repeat_gate_block = True
        state.sql_error = True
        if original_error:
            state.sql_error_message = original_error[:1000]
            state.last_sql_error_summary = original_error[:800]
        state.sql_completed = True
        return output, False
    if runner._is_schema_gate_block(output):
        if state.schema_refresh_required and not state.schema_refreshed_after_sql_error:
            state.sql_error = True
            state.sql_error_message = str(output or "")[:1000]
            state.last_sql_error_summary = state.sql_error_message
            state.sql_completed = True
            return output, False
        state.sql_before_schema = True
        return output, False
    if not state.schema_completed:
        state.sql_before_schema = True
        return output, False

    state.sql_completed = True

    parsed_output = runner._try_parse_json_output(output)
    empty_reason = runner._detect_empty_result(parsed_output) or ""
    sql_text = ""
    if isinstance(tool_args, dict):
        sql_text = str(tool_args.get("sql") or tool_args.get("query") or "")
    # 只用模型显式声明的 query_role 做硬门禁，不再用 SQL 文本形态猜意图。
    # 缺省按 final 放行；但显式传入 probe 必须始终按 probe 处理，修复轮也不能
    # 被 next_sql_is_final_business_query 静默升格（否则错误路径仍能“洗白”）。
    query_role = normalize_query_role(
        tool_args.get("query_role") if isinstance(tool_args, dict) else None
    )
    is_diag = query_role == "probe"

    state.sql_error, state.sql_error_message = runner._detect_sql_error(output)
    if state.sql_error and runner._is_sql_fatal_error(state.sql_error_message):
        state.sql_fatal_error = True
        state.sql_fatal_message = state.sql_error_message
    if state.sql_error:
        normalized_sql = runner._normalize_sql_text(sql_text)
        if normalized_sql:
            state.failed_sql_signatures[normalized_sql] = (
                state.failed_sql_signatures.get(normalized_sql, 0) + 1
            )
            state.last_failed_sql_normalized = normalized_sql
        state.last_failed_sql_text = sql_text or state.last_failed_sql_text or ""
        state.last_sql_error_summary = str(state.sql_error_message or "")[:800]
        state.where_condition_diagnostics = []
        state.where_condition_diagnostic_summary = ""
        if runner._is_sql_schema_preflight_error(output):
            if normalized_sql:
                state.preflight_fail_signatures[normalized_sql] = (
                    state.preflight_fail_signatures.get(normalized_sql, 0) + 1
                )
                if state.preflight_fail_signatures[normalized_sql] >= 2:
                    state.schema_refresh_required = True
                    state.schema_refreshed_after_sql_error = False
        elif (
            runner._is_schema_reference_sql_error(state.sql_error_message)
            and not runner._is_sql_schema_preflight_error(output)
        ):
            # 方案 A：数据库报错确认某 schema 已声明列不存在 → 以数据库为准剔除过时列，
            # 让下一轮基于纠正后的 Schema 重写 SQL（database wins）。
            if (
                sql_text
                and not state.stale_correction_applied
                and not state.corrected_schema_output
            ):
                stale = build_stale_correction(
                    state.sql_error_message,
                    table_bindings=state.table_bindings,
                    schema_table_columns=state.schema_table_columns,
                    sql=sql_text,
                )
                if stale.usable:
                    state.stale_columns_dropped = [
                        {"field_name": c.field_name, "table_key": c.table_key}
                        for c in stale.stale_columns
                        if c.safe_to_drop
                    ]
                    state.corrected_schema_output = stale.corrected_schema_output
                    state.corrected_table_columns = stale.remaining_table_columns
                    # 同步更新内存态有效列，使本地 Preflight 网关与 where 探针在当轮即可拦截已剔除失效列
                    state.schema_table_columns = stale.remaining_table_columns
                    state.stale_correction_applied = True
                    state.stale_repair_hint = build_stale_repair_hint(stale)
                    # 不再空转等待可能依旧过时的 get_dataset_schema 重查，直接进入纠正修复。
                    state.schema_refresh_required = False
                    state.schema_refreshed_after_sql_error = False

                    # 闭环反哺元数据：按表分组后异步静默记录（同一张表多列只回查一次物理库）
                    grouped_columns: dict[str, list[str]] = {}
                    for c in stale.stale_columns:
                        if c.safe_to_drop and c.table_key:
                            grouped_columns.setdefault(c.table_key, []).append(c.field_name)
                    for table_key, field_names in grouped_columns.items():
                        binding = (state.table_bindings or {}).get(table_key)
                        ds_name = str(getattr(binding, "dataset_name", "") or "")
                        # 物理库回查/落库用原始物理表名（保留大小写与 schema 限定）
                        physical_table = (
                            str(getattr(binding, "physical_name", "") or "") or table_key
                        )
                        try:
                            import asyncio
                            from app.services.metadata_drift_service import MetadataDriftService

                            loop = asyncio.get_running_loop()
                            task = loop.create_task(
                                MetadataDriftService.record_runtime_stale_alerts(
                                    dataset_name=ds_name,
                                    table_name=physical_table,
                                    column_names=field_names,
                                    error_sample=state.sql_error_message,
                                )
                            )
                            if hasattr(state, "_drift_tasks"):
                                state._drift_tasks.append(task)
                            else:
                                setattr(state, "_drift_tasks", [task])
                        except (RuntimeError, Exception):
                            pass
                else:
                    # 判为模型编造/未知列（schema 未声明）：走既有重查 + invalid-identifier 纠错。
                    state.schema_refresh_required = True
                    state.schema_refreshed_after_sql_error = False
            else:
                state.schema_refresh_required = True
                state.schema_refreshed_after_sql_error = False
        return parsed_output, False

    if empty_reason:
        if state.expecting_final_sql_after_diagnostic and not is_diag:
            from app.services.ai.empty_result_filter_diagnostic import (
                should_escalate_empty_after_value_correction,
            )

            if should_escalate_empty_after_value_correction(state.empty_filter_diagnostics):
                state.empty_sql_reason = "修正筛选值后仍为空，疑似 WHERE 筛选字段选错"
                state.empty_sql_result = True
                state.empty_sql_text = sql_text or state.empty_sql_text or ""
                state.expecting_final_sql_after_diagnostic = False
                state.diagnostic_sql_pending_final = False
                if state.empty_filter_diagnostic_summary:
                    state.empty_filter_diagnostic_summary = (
                        f"{state.empty_filter_diagnostic_summary}\n\n"
                        "【二次空结果】已按候选值修正后仍无数据，请优先核对 WHERE 是否使用了错误的维度字段，"
                        "必要时重新调用 get_dataset_schema 确认 term/physical_name 映射。"
                    )
                return parsed_output, False
            state.empty_sql_reason = ""
            state.empty_sql_result = False
            state.empty_sql_from_probe = False
            state.last_successful_sql_output = output
            state.expecting_final_sql_after_diagnostic = False
            state.diagnostic_sql_pending_final = False
            state.next_sql_is_final_business_query = False
            state.probe_result_unfinalized = False
            state.last_probe_sql_output = None
            state.last_probe_sql_args = {}
            return parsed_output, True
        if runner._is_trusted_empty_result(sql_text, state, query_role=query_role):
            state.empty_sql_reason = ""
            state.empty_sql_result = False
            state.empty_sql_from_probe = False
            state.last_successful_sql_output = output
            state.diagnostic_sql_pending_final = False
            state.probe_result_unfinalized = False
            state.last_probe_sql_output = None
            state.last_probe_sql_args = {}
        else:
            state.empty_sql_reason = empty_reason
            state.empty_sql_result = True
            state.empty_sql_text = sql_text or ""
            state.empty_sql_from_probe = bool(is_diag)
        return parsed_output, False

    state.empty_sql_reason = ""
    state.empty_sql_result = False
    state.empty_sql_from_probe = False
    if is_diag:
        if runner._result_has_data_rows(parsed_output):
            # Diagnostic SQL only samples candidate values; never treat it as the final answer.
            state.last_probe_sql_output = output
            state.last_probe_sql_args = dict(tool_args) if isinstance(tool_args, dict) else {}
            state.diagnostic_sql_pending_final = True
            state.expecting_final_sql_after_diagnostic = True
            state.probe_result_unfinalized = True
            return parsed_output, False
        # Empty diagnostic probe: keep exploring instead of marking business SQL complete.
        # 上方已默认置 sql_completed=True，无数据行的探查必须复位，避免 ready_to_answer 误放行。
        state.sql_completed = False
        return parsed_output, False

    state.expecting_final_sql_after_diagnostic = False
    state.diagnostic_sql_pending_final = False
    state.probe_result_unfinalized = False
    state.last_probe_sql_output = None
    state.last_probe_sql_args = {}
    state.sql_static_risk = False
    state.sql_static_risk_reason = ""
    state.time_range_anomaly = False
    state.time_range_anomaly_reason = ""
    state.sql_repeat_gate_block = False
    state.failed_sql_repeat_gate_block = False
    normalized_sql = runner._normalize_sql_text(sql_text)
    if normalized_sql:
        state.failed_sql_signatures.pop(normalized_sql, None)
        if state.last_failed_sql_normalized == normalized_sql:
            state.last_failed_sql_normalized = ""
    state.schema_refresh_required = False
    state.schema_refreshed_after_sql_error = False
    state.last_sql_error_summary = ""
    state.last_failed_sql_text = ""
    state.where_condition_diagnostics = []
    state.where_condition_diagnostic_summary = ""
    state.last_successful_sql_output = output
    duration_anomaly, duration_reason = runner._detect_duration_anomaly(parsed_output)
    if duration_anomaly:
        # Soft tip + repair：保留结果可供回答，不硬拒存。
        state.duration_anomaly = True
        state.duration_anomaly_reason = duration_reason
    else:
        state.duration_anomaly = False
        state.duration_anomaly_reason = ""
    state.next_sql_is_final_business_query = False
    state.empty_filter_diagnostics = []
    state.empty_filter_diagnostic_summary = ""
    return parsed_output, True
