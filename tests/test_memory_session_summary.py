"""Session summary debounce and memory_search user isolation."""
import asyncio
import json
import time
from unittest.mock import AsyncMock, patch

import pytest

from app.services.ai.session_summary_service import SessionSummaryService

pytestmark = pytest.mark.no_infrastructure


@pytest.mark.asyncio
async def test_should_run_rejects_short_assistant():
    with patch(
        "app.services.ai.session_summary_service.MemoryConfigService.get_int",
        new_callable=AsyncMock,
        return_value=30,
    ):
        assert await SessionSummaryService.should_run("1", "c1", "hi") is False


@pytest.mark.asyncio
async def test_should_run_debounce_blocks_until_turns_or_time():
    redis = AsyncMock()
    redis.get = AsyncMock(
        return_value=json.dumps({"last_run": time.time(), "pending_turns": 0})
    )
    redis.set = AsyncMock()

    async def get_int(key, default=0):
        mapping = {
            "memory_summarize_min_assistant_chars": 10,
            "memory_summarize_debounce_seconds": 300,
            "memory_summarize_debounce_turns": 3,
        }
        return mapping.get(key, default)

    with patch(
        "app.services.ai.session_summary_service.MemoryConfigService.get_int",
        side_effect=get_int,
    ), patch(
        "app.services.ai.session_summary_service.get_redis",
        new_callable=AsyncMock,
        return_value=redis,
    ):
        ok = await SessionSummaryService.should_run("u1", "conv1", "a" * 50)
        assert ok is False
        assert redis.set.called
        state = json.loads(redis.set.call_args[0][1])
        assert state["pending_turns"] == 1


@pytest.mark.asyncio
async def test_should_run_after_enough_turns():
    redis = AsyncMock()
    redis.get = AsyncMock(
        return_value=json.dumps({"last_run": time.time(), "pending_turns": 2})
    )
    redis.set = AsyncMock()

    async def get_int(key, default=0):
        mapping = {
            "memory_summarize_min_assistant_chars": 10,
            "memory_summarize_debounce_seconds": 300,
            "memory_summarize_debounce_turns": 3,
        }
        return mapping.get(key, default)

    with patch(
        "app.services.ai.session_summary_service.MemoryConfigService.get_int",
        side_effect=get_int,
    ), patch(
        "app.services.ai.session_summary_service.get_redis",
        new_callable=AsyncMock,
        return_value=redis,
    ):
        ok = await SessionSummaryService.should_run("u1", "conv1", "assistant reply long enough")
        assert ok is True


class _FakeDebounceRedis:
    def __init__(self, data):
        self.data = dict(data)

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value, ex=None):
        self.data[key] = value
        return True


async def _summary_config_get_int(key, default=0):
    return {
        "memory_summarize_min_assistant_chars": 10,
        "memory_summarize_debounce_seconds": 300,
        "memory_summarize_debounce_turns": 3,
    }.get(key, default)


def _summary_merge_patches(redis):
    from contextlib import ExitStack

    stack = ExitStack()
    stack.enter_context(
        patch.object(
            SessionSummaryService, "is_enabled", new_callable=AsyncMock, return_value=True
        )
    )
    stack.enter_context(
        patch(
            "app.services.ai.session_summary_service.get_redis",
            new_callable=AsyncMock,
            return_value=redis,
        )
    )
    stack.enter_context(
        patch(
            "app.services.ai.session_summary_service.memory_service.get_history",
            new_callable=AsyncMock,
            return_value=[
                {"role": "user", "content": "q1", "seq": 1},
                {"role": "assistant", "content": "a1", "seq": 2},
            ],
        )
    )
    stack.enter_context(
        patch(
            "app.services.ai.session_summary_service.MemoryConfigService.get_int",
            side_effect=_summary_config_get_int,
        )
    )
    stack.enter_context(
        patch(
            "app.services.ai.session_summary_service.EmbeddingClient.embed_text",
            new_callable=AsyncMock,
            return_value=[0.1],
        )
    )
    stack.enter_context(
        patch(
            "app.services.ai.session_summary_service.MemoryIndexService.list_summaries",
            new_callable=AsyncMock,
            return_value=[],
        )
    )
    stack.enter_context(
        patch(
            "app.services.ai.session_summary_service.DailySummaryService.refresh_for_date",
            new_callable=AsyncMock,
        )
    )
    return stack


def _seed_debounce_redis():
    return _FakeDebounceRedis(
        {
            "memory:debounce:u:c": json.dumps(
                {"last_run": 0, "pending_turns": 2, "synced_len": 0, "synced_seq": 0}
            ),
            "conversation:u:c:seq_counter": "2",
            "conversation:u:c:context_revision": "0",
        }
    )


@pytest.mark.asyncio
async def test_stale_snapshot_rolls_back_debounce_trigger_for_next_turn():
    """摘要生成期间来新消息→旧快照被拒，不能把触发进度（last_run/pending）吞掉。"""
    redis = _seed_debounce_redis()

    async def _lose_race(_synthetic):
        redis.data["conversation:u:c:seq_counter"] = "3"
        return {"title": "t", "summary": "s", "memory_type": "general"}

    with _summary_merge_patches(redis):
        with patch.object(
            SessionSummaryService, "_schedule_summary_retry"
        ) as mock_schedule, patch(
            "app.services.ai.session_summary_service.ConversationSummarizer.summarize",
            new_callable=AsyncMock,
            side_effect=_lose_race,
        ), patch(
            "app.services.ai.session_summary_service.MemoryIndexService.upsert_summary",
            new_callable=AsyncMock,
        ) as mock_upsert:
            await SessionSummaryService.merge_session_summary("u", "c", "assistant reply long enough")

            assert mock_upsert.await_count == 0
            state = json.loads(redis.data["memory:debounce:u:c"])
            assert state["pending_turns"] == 2
            assert state["last_run"] == 0
            mock_schedule.assert_called_once()
            assert mock_schedule.call_args.args[:2] == ("u", "c")
            assert mock_schedule.call_args.args[3] == 300
            # 下一条消息到来时（pending 2→3）必须还能再次触发，而不是被吞掉。
            assert await SessionSummaryService.should_run("u", "c", "assistant reply long enough") is True


@pytest.mark.asyncio
async def test_summarize_exception_rolls_back_debounce_trigger():
    redis = _seed_debounce_redis()
    with _summary_merge_patches(redis):
        with patch.object(
            SessionSummaryService, "_schedule_summary_retry"
        ) as mock_schedule, patch(
            "app.services.ai.session_summary_service.ConversationSummarizer.summarize",
            new_callable=AsyncMock,
            side_effect=RuntimeError("model down"),
        ):
            await SessionSummaryService.merge_session_summary("u", "c", "assistant reply long enough")

    state = json.loads(redis.data["memory:debounce:u:c"])
    assert state["pending_turns"] == 2
    assert state["last_run"] == 0
    mock_schedule.assert_called_once()


@pytest.mark.asyncio
async def test_successful_summary_keeps_consumed_debounce_state():
    redis = _seed_debounce_redis()
    with _summary_merge_patches(redis):
        with patch.object(
            SessionSummaryService, "_cancel_summary_retry"
        ) as mock_cancel, patch(
            "app.services.ai.session_summary_service.ConversationSummarizer.summarize",
            new_callable=AsyncMock,
            return_value={"title": "t", "summary": "s", "memory_type": "general"},
        ), patch(
            "app.services.ai.session_summary_service.MemoryIndexService.upsert_summary",
            new_callable=AsyncMock,
            return_value=True,
        ):
            await SessionSummaryService.merge_session_summary("u", "c", "assistant reply long enough")

    state = json.loads(redis.data["memory:debounce:u:c"])
    assert state["pending_turns"] == 0
    assert state["last_run"] > 0
    assert state["synced_seq"] == 2
    mock_cancel.assert_called_once_with("u", "c")


@pytest.mark.asyncio
async def test_scheduled_summary_retry_runs_merge_after_delay():
    from app.services.ai import session_summary_service as summary_module

    with patch.object(
        SessionSummaryService, "merge_session_summary", new_callable=AsyncMock
    ) as mock_merge:
        SessionSummaryService._schedule_summary_retry("u-delay", "c-delay", "assistant reply", 0.05)
        assert ("u-delay", "c-delay") in summary_module._SUMMARY_RETRY_TASKS
        assert summary_module._SUMMARY_RETRY_ATTEMPTS[("u-delay", "c-delay")] == 1
        await asyncio.sleep(0.2)

        assert mock_merge.await_count == 1
        assert mock_merge.call_args.args[:2] == ("u-delay", "c-delay")
        assert ("u-delay", "c-delay") not in summary_module._SUMMARY_RETRY_TASKS
        summary_module._SUMMARY_RETRY_ATTEMPTS.pop(("u-delay", "c-delay"), None)


@pytest.mark.asyncio
async def test_summary_retry_backoff_and_attempt_limit():
    from app.services.ai import session_summary_service as summary_module

    key = ("u-backoff", "c-backoff")
    summary_module._SUMMARY_RETRY_ATTEMPTS[key] = 1
    try:
        with patch.object(
            SessionSummaryService, "merge_session_summary", new_callable=AsyncMock
        ) as mock_merge:
            SessionSummaryService._schedule_summary_retry(*key, "assistant reply", 0.02)
            assert summary_module._SUMMARY_RETRY_ATTEMPTS[key] == 2
            await asyncio.sleep(0.15)
            assert mock_merge.await_count == 1

            summary_module._SUMMARY_RETRY_ATTEMPTS[key] = summary_module._SUMMARY_RETRY_MAX_ATTEMPTS
            SessionSummaryService._schedule_summary_retry(*key, "assistant reply", 0.02)
            assert key not in summary_module._SUMMARY_RETRY_TASKS
    finally:
        summary_module._SUMMARY_RETRY_ATTEMPTS.pop(key, None)


@pytest.mark.asyncio
async def test_summary_written_then_stale_advances_cursor_and_retries():
    """摘要已 upsert 成功后快照才变旧：推进游标 + 回滚触发进度，下一轮只增量。"""
    redis = _seed_debounce_redis()
    with _summary_merge_patches(redis):
        with patch.object(
            SessionSummaryService, "_schedule_summary_retry"
        ) as mock_schedule, patch.object(
            SessionSummaryService, "_cancel_summary_retry"
        ) as mock_cancel, patch.object(
            SessionSummaryService,
            "_snapshot_is_current",
            new_callable=AsyncMock,
            side_effect=[True, True, False],
        ), patch(
            "app.services.ai.session_summary_service.ConversationSummarizer.summarize",
            new_callable=AsyncMock,
            return_value={"title": "t", "summary": "s", "memory_type": "general"},
        ), patch(
            "app.services.ai.session_summary_service.MemoryIndexService.upsert_summary",
            new_callable=AsyncMock,
        ) as mock_upsert:
            await SessionSummaryService.merge_session_summary("u", "c", "assistant reply long enough")
            assert mock_upsert.await_count == 1
            assert mock_schedule.call_count == 1
            assert mock_cancel.call_count == 0
            state = json.loads(redis.data["memory:debounce:u:c"])
            assert state["pending_turns"] == 2
            assert state["last_run"] == 0
            # 已写成的摘要覆盖到 seq=2，游标推进后重试不会重跑同一快照的 LLM。
            assert state["synced_seq"] == 2
            assert state["synced_len"] == 2


@pytest.mark.asyncio
async def test_zero_debounce_does_not_schedule_tight_retry_loop():
    from app.services.ai import session_summary_service as summary_module

    SessionSummaryService._schedule_summary_retry("u-zero", "c-zero", "assistant reply", 0)
    assert ("u-zero", "c-zero") not in summary_module._SUMMARY_RETRY_TASKS


@pytest.mark.asyncio
async def test_post_write_maintenance_failure_advances_cursor_and_retries():
    redis = _seed_debounce_redis()
    with _summary_merge_patches(redis):
        with patch.object(
            SessionSummaryService, "_schedule_summary_retry"
        ) as mock_schedule, patch.object(
            SessionSummaryService,
            "_snapshot_is_current",
            new_callable=AsyncMock,
            return_value=True,
        ), patch(
            "app.services.ai.session_summary_service.ConversationSummarizer.summarize",
            new_callable=AsyncMock,
            return_value={"title": "t", "summary": "s", "memory_type": "general"},
        ), patch(
            "app.services.ai.session_summary_service.MemoryIndexService.upsert_summary",
            new_callable=AsyncMock,
        ) as mock_upsert, patch(
            "app.services.ai.session_summary_service.DailySummaryService.refresh_for_date",
            new_callable=AsyncMock,
            side_effect=RuntimeError("daily down"),
        ):
            await SessionSummaryService.merge_session_summary("u", "c", "assistant reply long enough")
            assert mock_upsert.await_count == 1
            assert mock_schedule.call_count == 1
            state = json.loads(redis.data["memory:debounce:u:c"])
            assert state["pending_turns"] == 2
            assert state["synced_seq"] == 2


@pytest.mark.asyncio
async def test_rejected_conditional_summary_write_rolls_back_debounce_trigger():
    redis = _seed_debounce_redis()
    with _summary_merge_patches(redis):
        with patch.object(
            SessionSummaryService, "_schedule_summary_retry"
        ) as mock_schedule, patch(
            "app.services.ai.session_summary_service.ConversationSummarizer.summarize",
            new_callable=AsyncMock,
            return_value={"title": "t", "summary": "s", "memory_type": "general"},
        ), patch(
            "app.services.ai.session_summary_service.MemoryIndexService.upsert_summary",
            new_callable=AsyncMock,
            return_value=False,
        ):
            await SessionSummaryService.merge_session_summary("u", "c", "assistant reply long enough")

    state = json.loads(redis.data["memory:debounce:u:c"])
    assert state["pending_turns"] == 2
    mock_schedule.assert_called_once()
    assert state["last_run"] == 0


@pytest.mark.asyncio
async def test_prev_summary_reads_existing_summary_by_document_key():
    raw = {b"title": b"existing summary"}
    parsed = {"title": "existing summary"}

    with patch(
        "app.services.ai.session_summary_service.MemoryIndexService._hgetall_summary",
        new_callable=AsyncMock,
        return_value=raw,
    ) as mock_hgetall, patch(
        "app.services.ai.session_summary_service.MemoryIndexService._parse_hash",
        new_callable=AsyncMock,
        return_value=parsed,
    ) as mock_parse:
        result = await SessionSummaryService._prev_summary("u1", "conv1")

    assert result == parsed
    mock_hgetall.assert_awaited_once_with("memory:summary:u1:conv1")
    mock_parse.assert_awaited_once_with(raw)


@pytest.mark.asyncio
async def test_memory_search_uses_context_user_id():
    from app.core.context import AgentContext, set_agent_context
    from app.services.ai.tools import memory_search_tool

    ctx = AgentContext(
        agent_id="a1",
        agent_name="test",
        user_id=42,
        conversation_id="cid-1",
    )
    set_agent_context(ctx)

    with patch(
        "app.services.ai.tools.memory_search_tool.MemoryConfigService.get_bool",
        new_callable=AsyncMock,
        return_value=True,
    ), patch(
        "app.services.ai.tools.memory_search_tool.MemoryConfigService.get_int",
        new_callable=AsyncMock,
        return_value=3,
    ), patch(
        "app.services.ai.tools.memory_search_tool.SessionSummaryService.search_for_user",
        new_callable=AsyncMock,
        # 必须返回非空摘要：空结果会触发「关键词没命中就回退最近活跃」的兜底二次检索，
        # 那与本用例「只用 context 里的 user_id 查一次」的断言冲突（会被记成 2 次调用）。
        return_value={
            "summaries": [{"title": "测试摘要", "summary": "一次测试摘要"}],
            "history": [],
        },
    ) as mock_search:
        await memory_search_tool.memory_search.ainvoke({"scope": "summary", "query": "test"})
        mock_search.assert_awaited_once()
        assert mock_search.call_args.kwargs["user_id"] == "42"  # tool coerces to str


@pytest.mark.asyncio
async def test_merge_session_summary_stores_structured_fields_and_refreshes_daily():
    history = [
        {"role": "user", "content": "我们决定保留 conversation_id 粒度。"},
        {"role": "assistant", "content": "好的，同时增加 daily summary。"},
    ]
    meta = {
        "title": "记忆设计",
        "summary": "讨论了记忆管理的会话摘要和每日摘要设计。",
        "key_facts": ["一个会话对应一个 session summary"],
        "decisions": ["保留 conversation_id", "新增 daily summary"],
        "open_items": ["后续补管理 UI"],
        "entities": ["memory_search", "Redis"],
        "memory_type": "project",
    }

    with patch.object(
        SessionSummaryService, "is_enabled", new_callable=AsyncMock, return_value=True
    ), patch.object(
        SessionSummaryService, "should_run", new_callable=AsyncMock, return_value=True
    ), patch(
        "app.services.ai.session_summary_service.memory_service.get_history",
        new_callable=AsyncMock,
        return_value=history,
    ), patch(
        "app.services.ai.session_summary_service.ConversationSummarizer.summarize",
        new_callable=AsyncMock,
        return_value=meta,
    ), patch(
        "app.services.ai.session_summary_service.EmbeddingClient.embed_text",
        new_callable=AsyncMock,
        return_value=[0.1, 0.2],
    ) as mock_embed, patch(
        "app.services.ai.session_summary_service.MemoryIndexService.upsert_summary",
        new_callable=AsyncMock,
    ) as mock_upsert, patch(
        "app.services.ai.session_summary_service.MemoryIndexService.list_summaries",
        new_callable=AsyncMock,
        return_value=[],
    ), patch(
        "app.services.ai.session_summary_service.MemoryConfigService.get_int",
        new_callable=AsyncMock,
        return_value=50,
    ), patch(
        "app.services.ai.session_summary_service.DailySummaryService.refresh_for_date",
        new_callable=AsyncMock,
    ) as mock_daily:
        await SessionSummaryService.merge_session_summary("7", "conv-1", "assistant reply")

    mock_upsert.assert_awaited_once()
    kwargs = mock_upsert.await_args.kwargs
    assert kwargs["key_facts"] == meta["key_facts"]
    assert kwargs["decisions"] == meta["decisions"]
    assert kwargs["open_items"] == meta["open_items"]
    assert kwargs["entities"] == meta["entities"]
    assert kwargs["memory_type"] == "project"
    embed_text = mock_embed.await_args.args[0]
    assert "新增 daily summary" in embed_text
    assert "memory_search" in embed_text
    mock_daily.assert_awaited_once_with("7")


@pytest.mark.asyncio
async def test_prune_excess_summaries_skips_missing_and_keeps_current():
    items = [
        {"conversation_id": "keep-me", "last_active": 300},
        {"conversation_id": "old-1", "last_active": 200},
        {"title": "broken", "last_active": 100},  # missing conversation_id
        {"conversation_id": "old-2", "last_active": 50},
    ]

    with patch(
        "app.services.ai.session_summary_service.MemoryConfigService.get_int",
        new_callable=AsyncMock,
        return_value=2,
    ), patch(
        "app.services.ai.session_summary_service.MemoryIndexService.list_summaries",
        new_callable=AsyncMock,
        return_value=items,
    ), patch(
        "app.services.ai.session_summary_service.MemoryIndexService.delete_summary",
        new_callable=AsyncMock,
    ) as mock_delete:
        await SessionSummaryService._prune_excess_summaries("7", keep_conversation_id="keep-me")

    deleted = [call.args[1] for call in mock_delete.await_args_list]
    assert deleted == ["old-2"]
    assert "keep-me" not in deleted
