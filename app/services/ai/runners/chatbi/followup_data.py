"""ChatBI follow-up data result persistence."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _result_status(value: Any) -> str:
    from app.services.ai.grounding.ledger import classify_evidence_result

    return classify_evidence_result(value).value


async def _resolve_bound_dataset_allowed_names() -> Optional[set[str]]:
    """智能体强绑定时返回允许复用缓存的数据集名称集合（小写）；未绑定返回 None。"""
    from app.services.ai.metadata_dataset_scope import resolve_bound_dataset_scope_ids

    bound_ids = resolve_bound_dataset_scope_ids()
    if not bound_ids:
        return None
    wanted = [int(item) for item in bound_ids if item.isdigit()]
    if not wanted:
        return set()
    try:
        from sqlalchemy import select
        from app.core.orm import AsyncSessionLocal
        from app.models.metadata import MetaDataset

        async with AsyncSessionLocal() as session:
            rows = (
                await session.execute(
                    select(MetaDataset.name, MetaDataset.display_name).where(
                        MetaDataset.id.in_(wanted),
                        MetaDataset.status == 1,
                    )
                )
            ).all()
        allowed: set[str] = set()
        for name, display_name in rows:
            if name:
                allowed.add(str(name).strip().casefold())
            if display_name:
                allowed.add(str(display_name).strip().casefold())
        return allowed
    except Exception as exc:  # noqa: BLE001 - 强绑定解析失败按 fail-closed 拒绝跨数据集复用
        logger.warning("[DataAgentRunner] 解析智能体绑定数据集名称失败，跳过跨轮缓存复用: %s", exc)
        return set()


async def load_last_data_result(
    runner: Any,
    *,
    preferred_result_id: str | None = None,
) -> Optional[Dict[str, Any]]:
    if not runner.conversation_id:
        return None
    user_id = runner._current_user_id()
    if not user_id:
        return None
    try:
        from app.services.ai.memory_service import memory_service
        from app.services.ai.reusable_result import (
            is_reusable_result_candidate,
            normalize_legacy_data_result,
        )

        # 强隔离边界：智能体绑定了数据集时，禁止复用同会话内此前来自其他数据集的缓存结果
        # （例如同会话切换智能体、或主助手调用其他未绑定专家留下的结果栈）。
        bound_allowed_names = await _resolve_bound_dataset_allowed_names()
        if bound_allowed_names is not None and not bound_allowed_names:
            return None

        reusable = await memory_service.get_reusable_result(user_id, runner.conversation_id)
        preferred_id = str(preferred_result_id or "").strip()
        stack = None

        def normalize_candidate(candidate: Any) -> Optional[Dict[str, Any]]:
            if not isinstance(candidate, dict):
                return None
            candidate = normalize_legacy_data_result(candidate)
            if not (
                candidate
                and str(candidate.get("result_type") or "").lower() == "data"
                and is_reusable_result_candidate(candidate)
            ):
                return None
            if bound_allowed_names is not None:
                ds_name = str(
                    candidate.get("dataset_name")
                    or (candidate.get("tool_args") or {}).get("dataset_name")
                    or ""
                ).strip().casefold()
                if not ds_name or ds_name not in bound_allowed_names:
                    return None
            # 统一结果保留 canonical 字段，同时补出 ChatBI 旧路径需要的 rows。
            if "rows" not in candidate:
                structured = candidate.get("structured")
                if isinstance(structured, dict) and "rows" in structured:
                    candidate = {**candidate, "rows": structured}
                elif structured is not None:
                    candidate = {**candidate, "rows": structured}
            return candidate

        if preferred_id:
            stack = await memory_service.get_reusable_result_stack(
                user_id,
                runner.conversation_id,
            )
            for candidate in [reusable] + list(reversed(stack or [])):
                normalized = normalize_candidate(candidate)
                if (
                    normalized
                    and str(normalized.get("result_id") or "").strip() == preferred_id
                    and str(normalized.get("result_type") or "").lower() == "data"
                ):
                    return normalized
            legacy = await memory_service.get_last_data_result(
                user_id,
                runner.conversation_id,
            )
            normalized_legacy = normalize_candidate(legacy)
            if (
                normalized_legacy
                and str(normalized_legacy.get("result_id") or "").strip() == preferred_id
                and str(normalized_legacy.get("result_type") or "").lower() == "data"
            ):
                return normalized_legacy
            # 指定结果失效或不存在时，不能静默使用 current/其他 stack 结果。
            return None
        candidate = normalize_candidate(reusable)
        if candidate:
            return candidate
        stack = await memory_service.get_reusable_result_stack(
            user_id,
            runner.conversation_id,
        )
        for candidate in reversed(stack or []):
            normalized = normalize_candidate(candidate)
            if normalized:
                return normalized
        # 统一 stack 已在上面独立读取；这里直接读取旧 last_data_result，避免旧 stack
        # 中的失败条目遮蔽仍然有效的兼容缓存。
        legacy = await memory_service.get_last_data_result(user_id, runner.conversation_id)
        return normalize_candidate(legacy)
    except Exception as e:
        logger.warning("[DataAgentRunner] Failed to load last data result: %s", e)
        return None


async def load_last_data_result_with_retry(
    runner: Any,
    *,
    attempts: int = 3,
    delay_seconds: float = 0.15,
    preferred_result_id: str | None = None,
) -> Optional[Dict[str, Any]]:
    for attempt in range(attempts):
        result = await load_last_data_result(
            runner,
            preferred_result_id=preferred_result_id,
        )
        if result:
            return result
        if attempt < attempts - 1:
            await asyncio.sleep(delay_seconds)
    return None


def normalize_rows_for_followup_save(parsed_tool_output: Any) -> Any:
    if isinstance(parsed_tool_output, list):
        return parsed_tool_output
    if isinstance(parsed_tool_output, dict):
        return parsed_tool_output
    return None


def latest_data_assistant_excerpt(
    history: List[Dict[str, str]],
    *,
    max_chars: int = 12000,
) -> str:
    for msg in reversed(history[:-1] or history):
        if msg.get("role") != "assistant":
            continue
        content = str(msg.get("content") or "").strip()
        if not content:
            continue
        if len(content) > max_chars:
            return content[:max_chars] + "\n... [对话展示过长已截断]"
        return content
    return ""


async def save_last_data_result_for_followups(
    runner: Any,
    tool_args: Dict[str, Any],
    parsed_tool_output: Any,
) -> Optional[Dict[str, Any]]:
    normalized = normalize_rows_for_followup_save(parsed_tool_output)
    if not runner.conversation_id or normalized is None:
        return
    from app.services.ai.grounding.ledger import _is_non_empty_success_result

    # 空查询结果只用于本轮说明“没有数据”，不能覆盖可复用结果；后续快捷操作应回退原查询链路。
    if not _is_non_empty_success_result(normalized):
        return
    user_id = runner._current_user_id()
    if not user_id:
        return
    observed_at = datetime.now(timezone.utc).isoformat()
    data_as_of = (
        normalized.get("data_as_of") or normalized.get("as_of")
        if isinstance(normalized, dict)
        else None
    )
    source_ref = (
        f"dataset://{tool_args.get('dataset_name')}"
        if tool_args.get("dataset_name")
        else None
    )
    from app.services.ai.chatbi_result_stack import ChatBIAnalysisContext
    from app.services.ai.data_query_semantic_intent import semantic_intent_to_dict

    semantic = semantic_intent_to_dict(getattr(runner, "_semantic_intent", None))
    analysis_context = ChatBIAnalysisContext(
        metrics=list(semantic.get("metrics") or []),
        dimensions=list(semantic.get("dimensions") or []),
        filters=list(semantic.get("filters") or []),
        time_range={"expression": semantic.get("time_range")} if semantic.get("time_range") else {},
        time_grain=str(semantic.get("grain") or ""),
    )
    standalone_query = str(getattr(runner, "_standalone_query", "") or "")
    payload = {
        "sql": tool_args.get("sql") or tool_args.get("query"),
        "data_source": tool_args.get("data_source"),
        "dataset_name": tool_args.get("dataset_name"),
        "rows": normalized,
        "saved_at": datetime.now().isoformat(),
        "observed_at": observed_at,
        "freshness": "dynamic",
        "source_ref": source_ref,
        "data_as_of": data_as_of,
        "result_status": _result_status(normalized),
        "trace_id": runner.trace_id,
        # 追问继承直接读统一结果栈；analysis_context 必须同时存在于兼容 payload
        # 与统一栈，否则“换成按月/只看华东”会丢失上一轮的口径。
        "analysis_context": asdict(analysis_context),
        "question": standalone_query,
    }
    try:
        from app.services.ai.memory_service import memory_service
        from app.services.ai.chatbi_result_stack import ChatBIResultRef

        await memory_service.set_last_data_result(user_id, runner.conversation_id, payload)
        stack = await memory_service.get_data_result_stack(user_id, runner.conversation_id)
        parent_result_id = str(stack[-1].get("result_id") or "") if stack else None
        result_ref = ChatBIResultRef(
            parent_result_id=parent_result_id or None,
            question=standalone_query,
            dataset_name=str(tool_args.get("dataset_name") or ""),
            data_source=str(tool_args.get("data_source") or ""),
            sql=str(tool_args.get("sql") or tool_args.get("query") or ""),
            rows=normalized,
            analysis_context=analysis_context,
            trace_id=str(runner.trace_id or ""),
            observed_at=observed_at,
            data_as_of=data_as_of,
            freshness="dynamic",
            source_ref=source_ref,
            result_status=payload["result_status"],
        )
        from app.services.ai.reusable_result import (
            build_reusable_result,
            build_reusable_result_client_summary,
        )

        reusable_payload = build_reusable_result(
            tool_name="execute_sql_query",
            tool_output=normalized,
            source_type="system",
            tool_args=tool_args,
            user_question=standalone_query,
            trace_id=str(runner.trace_id or ""),
            origin_type="tool",
        )
        # payload 只补充 ChatBI 专属字段；canonical 字段不能被旧 payload 覆盖。
        reusable_payload = {**payload, **reusable_payload}
        reusable_payload["result_id"] = result_ref.result_id
        reusable_payload["result_type"] = "data"
        unified_saved = await memory_service.push_reusable_result(
            user_id,
            runner.conversation_id,
            reusable_payload,
        )
        if not unified_saved:
            logger.warning("[DataAgentRunner] Unified reusable result was not persisted")
            return None
        await memory_service.push_data_result_ref(
            user_id,
            runner.conversation_id,
            result_ref.to_dict(),
        )
        state = runner._last_run_state
        if state is not None:
            state.followup_data_saved = True
            state.current_result_id = result_ref.result_id
        return build_reusable_result_client_summary(reusable_payload, is_current=True)
    except Exception as e:
        logger.warning("[DataAgentRunner] Failed to save last data result: %s", e)
    return None
