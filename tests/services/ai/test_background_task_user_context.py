"""跨用户后台任务不得继承触发请求的 ``current_user_info``。

``require_api_key`` 会把当前登录用户写进 contextvar；``asyncio.create_task`` 默认复制
当前上下文，因此全量向量重建 / 索引防抖同步这类替所有用户执行的后台任务如果不换
上下文，就会带着触发者（通常是管理员）的身份去展开模型自定义请求头里的
``{user.*}`` 占位符。这里用行为测试钉住四处任务入口的创建上下文。
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.utils.context import current_user_info

pytestmark = pytest.mark.no_infrastructure


TRIGGER_USER = {"user_id": "9", "user_name": "admin", "role": "admin"}


@pytest.mark.asyncio
async def test_background_task_context_helper_clears_user_info_and_keeps_parent():
    from app.core.dependencies import background_task_context_without_current_user
    from app.core.context import (
        agent_context,
        execution_options_context,
        get_current_agent_context,
        tool_runtime_override_context,
    )
    from app.services.ai.tools.user_placeholders import effective_user_variables
    from types import SimpleNamespace

    token = current_user_info.set(TRIGGER_USER)
    agent_token = agent_context.set(
        SimpleNamespace(user_dimensions={"user_id": "9", "email": "trigger@example.com"})
    )
    options_token = execution_options_context.set({"model": "trigger-model"})
    override_token = tool_runtime_override_context.set({"temperature": 0.1})
    try:
        async def _read() -> object:
            return (
                current_user_info.get(),
                get_current_agent_context(),
                execution_options_context.get(),
                tool_runtime_override_context.get(),
                effective_user_variables(None),
            )

        task = asyncio.create_task(
            _read(), context=background_task_context_without_current_user()
        )
        assert await task == (None, None, {}, None, {})
        # 清空只作用于新任务；触发请求自己的上下文不能被改写
        assert current_user_info.get() is TRIGGER_USER
        assert get_current_agent_context() is not None
        assert execution_options_context.get() == {"model": "trigger-model"}
        assert tool_runtime_override_context.get() == {"temperature": 0.1}
    finally:
        current_user_info.reset(token)
        agent_context.reset(agent_token)
        execution_options_context.reset(options_token)
        tool_runtime_override_context.reset(override_token)


class _FakeLock:
    async def acquire(self, owner: str) -> bool:
        return True

    async def release(self, owner: str) -> None:
        return None


@pytest.mark.asyncio
async def test_memory_vector_rebuild_task_clears_user_info(monkeypatch):
    from app.services.ai import memory_vector_rebuild as module

    seen: list[object] = []
    done = asyncio.Event()

    async def fake_run(task_id: str, r) -> None:
        seen.append(current_user_info.get())
        done.set()

    monkeypatch.setattr(module.settings, "REDIS_ENABLE", True)
    monkeypatch.setattr(module, "_client", AsyncMock(return_value=object()))
    monkeypatch.setattr(module, "memory_vectors_lock", lambda r: _FakeLock())
    monkeypatch.setattr(module.task_log_service, "create_task", AsyncMock())
    monkeypatch.setattr(module, "_run_memory_vector_rebuild", fake_run)

    token = current_user_info.set(TRIGGER_USER)
    try:
        task_id = await module.start_memory_vector_rebuild(trigger="manual")
        assert task_id
        await asyncio.wait_for(done.wait(), timeout=2)
    finally:
        current_user_info.reset(token)

    assert seen == [None]


@pytest.mark.asyncio
async def test_local_vector_rebuild_task_clears_user_info(monkeypatch):
    from app.services.ai import local_vector_rebuild as module

    seen: list[object] = []
    done = asyncio.Event()

    async def fake_run(task_id: str, trigger: str, r) -> None:
        seen.append(current_user_info.get())
        done.set()

    monkeypatch.setattr(module.settings, "REDIS_ENABLE", True)
    monkeypatch.setattr(module, "_client", AsyncMock(return_value=object()))
    monkeypatch.setattr(module, "local_vectors_lock", lambda r: _FakeLock())
    monkeypatch.setattr(module.task_log_service, "create_task", AsyncMock())
    monkeypatch.setattr(module, "_run_local_vector_rebuild", fake_run)

    token = current_user_info.set(TRIGGER_USER)
    try:
        task_id = await module.start_local_vector_rebuild(trigger="manual")
        assert task_id
        await asyncio.wait_for(done.wait(), timeout=2)
    finally:
        current_user_info.reset(token)

    assert seen == [None]


@pytest.mark.asyncio
async def test_metadata_debounced_sync_worker_clears_user_info(monkeypatch):
    from app.services.ai.metadata_index_service import MetadataIndexService

    seen: list[object] = []
    done = asyncio.Event()

    async def fake_run_sync(dataset_id: int, progress_cb=None) -> bool:
        seen.append(current_user_info.get())
        done.set()
        return True

    await MetadataIndexService.reset_sync_coordinator_state()
    monkeypatch.setattr(
        MetadataIndexService, "_run_sync_with_dirty_loop", fake_run_sync
    )
    token = current_user_info.set(TRIGGER_USER)
    try:
        await MetadataIndexService.sync_local_redis_vector(
            dataset_id=4242, debounce_seconds=0
        )
        await asyncio.wait_for(done.wait(), timeout=2)
    finally:
        current_user_info.reset(token)
        await MetadataIndexService.reset_sync_coordinator_state()

    assert seen == [None]


@pytest.mark.asyncio
async def test_example_background_sync_task_clears_user_info(monkeypatch):
    from app.core import orm
    from app.services.ai.example_index_service import ExampleIndexService

    seen: list[object] = []
    done = asyncio.Event()

    class _EmptyResult:
        def scalars(self):
            return self

        def all(self):
            return []

    class _FakeDb:
        async def execute(self, stmt):
            seen.append(current_user_info.get())
            done.set()
            return _EmptyResult()

    class _FakeSessionContext:
        async def __aenter__(self):
            return _FakeDb()

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(orm, "AsyncSessionLocal", lambda: _FakeSessionContext())

    token = current_user_info.set(TRIGGER_USER)
    try:
        await ExampleIndexService.sync_all_examples(wait=False)
        await asyncio.wait_for(done.wait(), timeout=2)
    finally:
        current_user_info.reset(token)

    assert seen == [None]
