"""平台技能读/写工具的调用前权限缓存刷新契约。

长回合或跨 Worker 撤权/禁用后，同步工具自身无法 await；权限边界必须在
AgentScopeRuntimeTool 的异步入口（check_permissions 与绕过它的 __call__ 两条路径）
刷新禁用技能缓存与平台技能管理员缓存。
"""

from unittest.mock import AsyncMock

import pytest

pytestmark = pytest.mark.no_infrastructure


def _spec(
    name: str,
    scope: str = "read",
    *,
    sync: bool = False,
    timeout_seconds: float | None = None,
):
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    if sync:
        def dummy(**_kwargs):
            return "ok"
    else:
        async def dummy(**_kwargs):
            return "ok"

    return RuntimeToolSpec(
        name=name,
        description="cache refresh test",
        parameters_schema={"type": "object", "properties": {}},
        source_type="system",
        callable=dummy,
        permission_scope=scope,
        timeout_seconds=timeout_seconds,
    )


def _patch_cache_refreshers(monkeypatch):
    from app.services.ai.skills import platform_admin, policy
    from app.services.fs_share_access import refresh_acl_snapshot_if_stale

    prime = AsyncMock()
    admin = AsyncMock()
    acl = AsyncMock()
    monkeypatch.setattr(policy, "prime_forbidden_skill_cache", prime)
    monkeypatch.setattr(platform_admin, "ensure_platform_skill_admin_primed", admin)
    monkeypatch.setattr("app.services.fs_share_access.refresh_acl_snapshot_if_stale", acl)
    return prime, admin, acl


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "scope"),
    [
        ("read_file", "read"),
        ("search_text", "read"),
        ("directory_tree_navigator", "read"),
        ("create_skills", "write"),
        ("write_skill_file", "write"),
        ("import_skill_from_sandbox", "write"),
    ],
)
async def test_check_permissions_refreshes_skill_caches(monkeypatch, name, scope):
    from app.services.ai.runtime.agentscope.tools import AgentScopeRuntimeTool

    prime, admin, _acl = _patch_cache_refreshers(monkeypatch)
    tool = AgentScopeRuntimeTool(_spec(name, scope))

    await tool.check_permissions({}, None)

    prime.assert_awaited_once()
    admin.assert_awaited_once()


@pytest.mark.asyncio
async def test_call_path_also_refreshes_when_permission_phase_is_bypassed(monkeypatch):
    from app.services.ai.runtime.agentscope.tools import AgentScopeRuntimeTool

    prime, admin, _acl = _patch_cache_refreshers(monkeypatch)
    tool = AgentScopeRuntimeTool(_spec("read_file"))

    await tool()

    prime.assert_awaited_once()
    admin.assert_awaited_once()


@pytest.mark.asyncio
async def test_cache_refresh_failure_does_not_abort_the_tool(monkeypatch):
    from app.services.ai.runtime.agentscope.tools import AgentScopeRuntimeTool

    from app.services.ai.skills import platform_admin, policy

    monkeypatch.setattr(
        policy, "prime_forbidden_skill_cache", AsyncMock(side_effect=RuntimeError("db down"))
    )
    monkeypatch.setattr(
        platform_admin,
        "ensure_platform_skill_admin_primed",
        AsyncMock(side_effect=RuntimeError("db down")),
    )
    monkeypatch.setattr(
        "app.services.fs_share_access.refresh_acl_snapshot_if_stale", AsyncMock()
    )
    tool = AgentScopeRuntimeTool(_spec("read_file"))

    # 失败只记日志，工具本身返回正常结果；权限同步失败由工具内部同步判定兜底
    result = await tool()
    assert result.content[0].text == "ok"


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["create_skills", "write_skill_file", "import_skill_from_sandbox"])
async def test_skill_write_tool_awaits_global_discovery_invalidation(monkeypatch, name):
    from app.services.ai.runtime.agentscope.tools import AgentScopeRuntimeTool

    invalidate = AsyncMock()
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.invalidate_skill_discovery_cache_globally",
        invalidate,
    )
    _patch_cache_refreshers(monkeypatch)
    tool = AgentScopeRuntimeTool(_spec(name, "write"))

    await tool()

    invalidate.assert_awaited_once()
    assert name in str(invalidate.await_args.kwargs.get("reason"))


@pytest.mark.asyncio
async def test_read_tool_does_not_invalidate_skill_discovery(monkeypatch):
    from app.services.ai.runtime.agentscope.tools import AgentScopeRuntimeTool

    invalidate = AsyncMock()
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.invalidate_skill_discovery_cache_globally",
        invalidate,
    )
    _patch_cache_refreshers(monkeypatch)
    tool = AgentScopeRuntimeTool(_spec("read_file", "read"))

    await tool()

    invalidate.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["create_skills", "write_skill_file", "import_skill_from_sandbox"])
async def test_sync_skill_write_invalidates_after_timed_out_thread_finishes(monkeypatch, name):
    """同步写工具的线程超时后仍在落盘，失效必须在线程真正完成后补发。"""
    import asyncio
    import threading

    from app.services.ai.runtime.agentscope.errors import RuntimeTimeoutError
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def slow_write(**_kwargs):
        started.set()
        release.wait(2.0)
        finished.set()
        return "ok"

    invalidate = AsyncMock()
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.invalidate_skill_discovery_cache_globally",
        invalidate,
    )
    _patch_cache_refreshers(monkeypatch)
    spec = RuntimeToolSpec(
        name=name,
        description="sync write timeout test",
        parameters_schema={"type": "object", "properties": {}},
        source_type="system",
        callable=slow_write,
        permission_scope="write",
        timeout_seconds=0.05,
    )

    try:
        with pytest.raises(RuntimeTimeoutError):
            await spec.invoke({})
        assert started.is_set()
        assert not finished.is_set()
        invalidate.assert_not_awaited()

        release.set()
        for _ in range(100):
            await asyncio.sleep(0.01)
            if invalidate.await_count:
                break
        assert finished.is_set()
        invalidate.assert_awaited_once()
    finally:
        release.set()
