from __future__ import annotations

import asyncio
import os
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.context import AgentContext, set_agent_context
from app.services.ai.runtime.agentscope.workspace import (
    LazySandboxBashNativeTool,
    LazySandboxWorkspaceProxy,
    SANDBOX_POLICY_DOCKER,
    SANDBOX_POLICY_K8S,
    bind_configured_tools_to_workspace,
    clear_workspace_cache,
    ensure_docker_workspace,
    ensure_k8s_workspace,
    get_local_workspace,
    _docker_workspace_cache,
    _docker_workspace_verified_at,
    _k8s_workspace_cache,
)
from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _cleanup_workspace():
    clear_workspace_cache()
    _docker_workspace_cache.clear()
    _k8s_workspace_cache.clear()
    yield
    clear_workspace_cache()
    _docker_workspace_cache.clear()
    _k8s_workspace_cache.clear()


@pytest.mark.asyncio
async def test_lazy_sandbox_proxy_not_started_when_no_bash(tmp_path, monkeypatch):
    """当 lazy_sandbox=True 且没有调用 Bash 时，沙箱绝不启动。"""
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        AsyncMock(return_value=str(tmp_path)),
    )

    acquire_mock = AsyncMock()
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._acquire_docker_workspace",
        acquire_mock,
    )

    pair = await get_local_workspace(
        user_id="101",
        conversation_id="conv_lazy_test",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=True,
    )
    assert pair is not None
    sandbox_ws, local_ws = pair
    assert isinstance(sandbox_ws, LazySandboxWorkspaceProxy)
    assert not sandbox_ws.is_alive
    acquire_mock.assert_not_called()

    # 绑定只读工具（无 Bash）
    file_spec = RuntimeToolSpec(
        name="Read",
        description="Read file",
        parameters_schema={"type": "object", "properties": {"path": {"type": "string"}}},
        source_type="system",
        callable=AsyncMock(return_value="file content"),
    )
    bound = await bind_configured_tools_to_workspace(
        (sandbox_ws, local_ws),
        [file_spec],
        user_info={"user_id": 101, "user_name": "tester"},
    )
    assert len(bound) == 1
    # 沙箱仍未被拉起
    acquire_mock.assert_not_called()
    assert not sandbox_ws.is_alive


@pytest.mark.asyncio
async def test_lazy_workspace_does_not_wait_for_inflight_eager_build(tmp_path, monkeypatch):
    """★ lazy 调用遇到「正在真建容器」的 inflight 时必须立刻返回代理，不能 join。

    真实场景：打开会话时前端自动预热（`ensure`，``lazy_sandbox=False``）已经在建容器；
    用户随即发消息，preflight 预热与构建段都是 ``lazy_sandbox=True``——它们要的是
    「调用 Bash 时才拉起」的代理，等容器建完毫无意义，用户却要白等十几秒才开始推理
    （线上实测表现为「沙箱工作区准备 预热 10.0s 未完成」那张卡）。

    lazy 的语义就是「我现在不需要容器」，因此不能参与别人的「建容器」单飞；容器就绪后
    由缓存接管，后续调用自然命中真实对象。
    """
    from app.services.ai.runtime.agentscope import workspace as ws_module

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        AsyncMock(return_value=str(tmp_path)),
    )

    build_started = asyncio.Event()
    release_build = asyncio.Event()

    async def slow_acquire(**kwargs):
        build_started.set()
        await release_build.wait()  # 容器还没建完
        fake = MagicMock()
        fake.is_alive = True
        fake._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
        return fake, "docker-sandbox-key-lazy"

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._acquire_docker_workspace",
        slow_acquire,
    )

    common = dict(
        user_id="101",
        conversation_id="conv_lazy_inflight",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
    )

    eager = asyncio.ensure_future(get_local_workspace(lazy_sandbox=False, **common))
    await asyncio.wait_for(build_started.wait(), timeout=2.0)

    started = time.monotonic()
    # 加超时保护：若 lazy 去 join 那次构建，它会一直等（release_build 尚未 set），
    # 直接 await 会让整个用例挂死，失败信号也读不出来。
    pair = await asyncio.wait_for(
        get_local_workspace(lazy_sandbox=True, **common), timeout=2.0
    )
    elapsed = time.monotonic() - started

    assert elapsed < 0.5, f"lazy 调用被别人的建容器拖住了（{elapsed:.2f}s）"
    sandbox_ws, _ = pair
    assert isinstance(sandbox_ws, LazySandboxWorkspaceProxy)
    assert not sandbox_ws.is_alive

    # 不污染别人的单飞任务：容器仍由那次 eager 构建独占负责
    inflight = list(ws_module._workspace_inflight.values())
    assert len(inflight) == 1 and not inflight[0].done()

    release_build.set()
    real_pair = await asyncio.wait_for(eager, timeout=5.0)
    real_sandbox, _ = real_pair
    assert not isinstance(real_sandbox, LazySandboxWorkspaceProxy)
    assert real_sandbox.is_alive

    # 容器就绪后由缓存接管：后续 lazy 调用拿到的是真实沙箱，不是代理
    pair2 = await get_local_workspace(lazy_sandbox=True, **common)
    assert not isinstance(pair2[0], LazySandboxWorkspaceProxy)
    assert pair2[0].is_alive


@pytest.mark.asyncio
async def test_lazy_sandbox_bash_call_triggers_startup_and_sse(tmp_path, monkeypatch):
    """当真正调用 Bash 工具时按需拉起沙箱，并通过 event_queue 推送 pending/success 日志。"""
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        AsyncMock(return_value=str(tmp_path)),
    )

    # 构造模拟的真实沙箱
    fake_real_ws = MagicMock()
    fake_real_ws.is_alive = True
    fake_real_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER

    # 模拟真实 Bash 工具
    mock_bash = AsyncMock(return_value="hello from sandbox")
    mock_bash.name = "Bash"

    fake_mcp_client = MagicMock()
    fake_mcp_client.name = "sandbox"
    fake_mcp_client.is_connected = True
    fake_mcp_client.get_tool.return_value = mock_bash
    fake_real_ws.list_mcps.return_value = [fake_mcp_client]

    acquire_mock = AsyncMock(return_value=(fake_real_ws, "fake_cache_key"))
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._acquire_docker_workspace",
        acquire_mock,
    )

    # 准备 AgentContext 与 event_queue
    event_queue = asyncio.Queue()
    ctx = AgentContext(
        agent_id="test_agent",
        agent_name="Tester",
        user_id=101,
        conversation_id="conv_lazy_test",
        event_queue=event_queue,
    )
    set_agent_context(ctx)

    pair = await get_local_workspace(
        user_id="101",
        conversation_id="conv_lazy_test",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=True,
    )
    sandbox_ws, local_ws = pair
    assert isinstance(sandbox_ws, LazySandboxWorkspaceProxy)

    bash_spec = RuntimeToolSpec(
        name="Bash",
        description="Run bash command",
        parameters_schema={"type": "object", "properties": {"command": {"type": "string"}}},
        source_type="system",
        callable=AsyncMock(),
    )
    bound = await bind_configured_tools_to_workspace(
        (sandbox_ws, local_ws),
        [bash_spec],
        user_info={"user_id": 101, "user_name": "tester"},
    )
    assert len(bound) == 1
    bound_bash_spec = bound[0]
    # 此时依然未拉起沙箱
    acquire_mock.assert_not_called()

    # 模拟触发调用 Bash 工具
    res = await bound_bash_spec.callable(command="echo 'hello'")
    assert "hello from sandbox" in str(res)

    # 验证沙箱被成功拉起
    acquire_mock.assert_called_once()
    assert sandbox_ws.is_alive

    # 验证 SSE 队列中收到了 pending 和 success 日志
    events = []
    while not event_queue.empty():
        events.append(await event_queue.get())

    assert len(events) >= 2
    assert events[0]["id"] == "workspace:sandbox"
    assert events[0]["status"] == "pending"
    assert events[1]["id"] == "workspace:sandbox"
    assert events[1]["status"] == "success"


@pytest.mark.asyncio
async def test_lazy_sandbox_reuses_already_alive_sandbox(tmp_path, monkeypatch):
    """当沙箱在缓存中已存活时，直接复用不进入 lazy 状态。"""
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        AsyncMock(return_value=str(tmp_path)),
    )

    fake_alive_ws = MagicMock()
    fake_alive_ws.is_alive = True
    fake_alive_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER

    acquire_mock = AsyncMock(return_value=(fake_alive_ws, "alive_key"))
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._acquire_docker_workspace",
        acquire_mock,
    )

    # 预先放入缓存。键必须用与 _acquire_docker_workspace 相同的算键函数：
    # 手写键格式（此前少了技能集合令牌）会恒不命中，于是"已存活就直接复用"永远走不到，
    # 一律退化成 lazy 代理——连"建会话即持有引用"的语义都丢了。
    from app.services.ai.runtime.agentscope.workspace import (
        _docker_workspace_cache_key,
        _resolve_sandbox_user_key,
    )

    user_key = _resolve_sandbox_user_key(user_id="101", user_name="tester", user_info={"user_id": 101, "user_name": "tester"})
    wanted_skills = ["/s/only-a"]
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.discover_platform_skill_paths",
        lambda **kwargs: list(wanted_skills),
    )
    docker_key = _docker_workspace_cache_key(str(tmp_path), user_key, wanted_skills)
    _docker_workspace_cache[docker_key] = fake_alive_ws
    # 「刚确认活着」是直接复用的前提：只有存活探测窗口内的条目才会走 eager。
    # 只剩 is_alive=True 的旧条目（容器可能早被空闲回收）一律交惰性代理，否则会在
    # 首 token 之前当场重建一台容器——那正是「工作区准备十几秒」的来源。
    _docker_workspace_verified_at[docker_key] = time.monotonic()

    pair = await get_local_workspace(
        user_id="101",
        conversation_id="conv_already_alive",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=True,
    )
    sandbox_ws, _local_ws = pair
    # 直接返回已有沙箱对象，而不是 Proxy
    assert not isinstance(sandbox_ws, LazySandboxWorkspaceProxy)
    assert sandbox_ws == fake_alive_ws


@pytest.mark.asyncio
async def test_ensure_endpoints_always_eager(tmp_path, monkeypatch):
    """ensure 端点始终立即拉起沙箱，不返回未就绪 Proxy。"""
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        AsyncMock(return_value=str(tmp_path)),
    )

    fake_real_ws = MagicMock()
    fake_real_ws.is_alive = True
    fake_real_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER

    acquire_mock = AsyncMock(return_value=(fake_real_ws, "fake_cache_key"))
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._acquire_docker_workspace",
        acquire_mock,
    )

    sandbox_ws = await ensure_docker_workspace(
        user_id="101",
        conversation_id="conv_ensure_test",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
    )
    assert not isinstance(sandbox_ws, LazySandboxWorkspaceProxy)
    assert sandbox_ws == fake_real_ws
    acquire_mock.assert_called_once()


@pytest.mark.asyncio
async def test_lazy_sandbox_bash_check_permissions_never_returns_none():
    """验证 LazySandboxBashNativeTool 和外层适配器在沙箱未拉起时 check_permissions 决不返回 None。"""
    from agentscope.permission import PermissionBehavior
    from app.services.ai.runtime.agentscope.tools import AgentScopeNativeApprovalTool

    lazy_bash = LazySandboxBashNativeTool(
        proxy=MagicMock(),
        local_ws=MagicMock(),
        name="Bash",
    )
    # 1. 原始 lazy bash 工具权限检查
    decision = await lazy_bash.check_permissions({}, None)
    assert decision is not None
    assert hasattr(decision, "behavior")
    assert decision.behavior == PermissionBehavior.ALLOW

    # 2. 外层 AgentScopeNativeApprovalTool 包装后权限检查
    adapter = AgentScopeNativeApprovalTool(
        lazy_bash,
    )
    adapter_decision = await adapter.check_permissions({}, None)
    assert adapter_decision is not None
    assert hasattr(adapter_decision, "behavior")
    assert adapter_decision.behavior == PermissionBehavior.ALLOW


@pytest.mark.asyncio
async def test_bash_lazy_tool_forwards_bash_node_parent_to_ensure_ready(tmp_path):
    """Bash 触发拉起时，把 Bash 卡片节点 id 透传给 ensure_ready 作为 parent_id，并用独立 log_id。"""
    from app.services.ai.runtime.agentscope.workspace import (
        current_bash_tool_parent_id,
    )

    captured = {}

    async def _fake_ensure_ready(**kwargs):
        captured.update(kwargs)
        empty = MagicMock()

        async def _fake_acquire():
            return empty, "k"

        empty._acquire_impl = None
        # 复用现有 mcp 解析路径：模拟真实 WS + Bash MCP
        mock_bash = AsyncMock(return_value="res")
        mock_bash.name = "Bash"
        fake_mcp = MagicMock()
        fake_mcp.name = "sandbox"
        fake_mcp.is_connected = True
        fake_mcp.get_tool.return_value = mock_bash
        empty.is_alive = True
        empty._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
        empty.list_mcps.return_value = [fake_mcp]
        return empty

    fake_proxy = MagicMock()
    fake_proxy.ensure_ready = _fake_ensure_ready

    lazy_bash = LazySandboxBashNativeTool(
        proxy=fake_proxy,
        local_ws=MagicMock(),
        name="Bash",
    )

    bash_id = "toolcall_bash_001"
    reset = current_bash_tool_parent_id.set(bash_id)
    try:
        res = await lazy_bash(command="echo hi")
        assert str(res) == "res"
    finally:
        current_bash_tool_parent_id.reset(reset)

    # 调用方转发：parent_id 用 Bash 卡片 id；log_id 独立（区别于 prep 占位符 workspace:sandbox）
    assert captured.get("parent_id") == bash_id
    assert captured.get("log_id") == f"workspace:sandbox:{bash_id}"


@pytest.mark.asyncio
async def test_bash_lazy_tool_falls_back_to_preparation_without_contextvar():
    """未 seed Bash 节点 id（文件工具 / 预检等）时，ensure_ready 保持 preparation 默认。"""
    captured = {}

    async def _fake_ensure_ready(**kwargs):
        captured.update(kwargs)
        empty = MagicMock()
        mock_bash = AsyncMock(return_value="fallback")
        mock_bash.name = "Bash"
        fake_mcp = MagicMock()
        fake_mcp.name = "sandbox"
        fake_mcp.is_connected = True
        fake_mcp.get_tool.return_value = mock_bash
        empty.is_alive = True
        empty._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
        empty.list_mcps.return_value = [fake_mcp]
        return empty

    fake_proxy = MagicMock()
    fake_proxy.ensure_ready = _fake_ensure_ready

    lazy_bash = LazySandboxBashNativeTool(
        proxy=fake_proxy,
        local_ws=MagicMock(),
        name="Bash",
    )
    res = await lazy_bash(command="echo x")
    assert str(res) == "fallback"

    # parent_id 缺省传给 None，log_id 缺省为 None —— ensure_ready 内部回退 preparation
    assert captured.get("parent_id") is None
    assert captured.get("log_id") is None


@pytest.mark.asyncio
async def test_bash_sandbox_parent_link_middleware_seeds_only_bash():
    """BashSandboxParentLinkMiddleware 只对 Bash 工具 seed 节点 id，非 Bash 保持不写入。"""
    from app.services.ai.runtime.agentscope.middleware import (
        BashSandboxParentLinkMiddleware,
    )
    from app.services.ai.runtime.agentscope.workspace import (
        current_bash_tool_parent_id,
    )

    def _tool(name: str):
        t = MagicMock()
        t.name = name
        return t

    def _make_tool_call(node_id: str, name: str):
        return {"id": node_id, "name": name}

    entered = []

    async def _next_handler(**kwargs):
        entered.append(kwargs)
        return "decision"

    mw = BashSandboxParentLinkMiddleware()
    # 重置 ContextVar 到确定状态
    reset = current_bash_tool_parent_id.set("")
    try:
        # 非 Bash 工具：不写入
        await mw.on_check_permission(
            agent=None,
            input_kwargs={"tool": _tool("Read"), "tool_call": _make_tool_call("foo", "Read")},
            next_handler=_next_handler,
        )
        assert current_bash_tool_parent_id.get() == ""

        # Bash 工具：写入 tool_call.id
        await mw.on_check_permission(
            agent=None,
            input_kwargs={"tool": _tool("Bash"), "tool_call": _make_tool_call("toolcall_bash_002", "Bash")},
            next_handler=_next_handler,
        )
        assert current_bash_tool_parent_id.get() == "toolcall_bash_002"
    finally:
        current_bash_tool_parent_id.reset(reset)



@pytest.mark.asyncio
async def test_lazy_k8s_bash_gets_session_cwd_wrapper(tmp_path, monkeypatch):
    """K8s 懒加载 Bash 必须与 Docker 一样套上「会话 cwd」包装。

    历史问题：该包装（以及 ``bind_configured_tools_to_workspace`` 里取宿主根的总开关）
    只判 ``policy == docker``，于是 K8s 沙箱里 Bash 的默认 cwd 停在 ``/workspace``，
    而提示词承诺的是当前会话目录；相对路径写入会落到工作区根。
    """
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_K8S),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        AsyncMock(return_value=str(tmp_path)),
    )

    fake_real_ws = MagicMock()
    fake_real_ws.is_alive = True
    fake_real_ws._platform_sandbox_policy = SANDBOX_POLICY_K8S

    mock_bash = AsyncMock(return_value="hello from k8s sandbox")
    mock_bash.name = "Bash"
    fake_mcp_client = MagicMock()
    fake_mcp_client.name = "sandbox"
    fake_mcp_client.is_connected = True
    fake_mcp_client.get_tool.return_value = mock_bash
    fake_real_ws.list_mcps.return_value = [fake_mcp_client]

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._acquire_k8s_workspace",
        AsyncMock(return_value=(fake_real_ws, "fake_k8s_cache_key")),
    )

    event_queue = asyncio.Queue()
    set_agent_context(
        AgentContext(
            agent_id="test_agent",
            agent_name="Tester",
            user_id=101,
            conversation_id="conv_k8s_lazy",
            event_queue=event_queue,
        )
    )

    pair = await get_local_workspace(
        user_id="101",
        conversation_id="conv_k8s_lazy",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=True,
    )
    sandbox_ws, local_ws = pair
    assert isinstance(sandbox_ws, LazySandboxWorkspaceProxy)
    # K8s 也必须解析出宿主根，否则包装条件永远不成立（对应 total switch 的放开）
    assert getattr(local_ws, "workspace_user_root", None)

    bash_spec = RuntimeToolSpec(
        name="Bash",
        description="Run bash command",
        parameters_schema={"type": "object", "properties": {"command": {"type": "string"}}},
        source_type="system",
        callable=AsyncMock(),
    )
    bound = await bind_configured_tools_to_workspace(
        (sandbox_ws, local_ws),
        [bash_spec],
        user_info={"user_id": 101, "user_name": "tester"},
    )
    res = await bound[0].callable(command="echo hi")
    assert "hello from k8s sandbox" in str(res)

    from app.services.ai.runtime.agentscope.workspace import (
        _SandboxSessionBashNativeTool,
        _ScriptCredentialBashNativeTool,
    )

    proxy_bash = bound[0].native_tool
    # 最外层是凭据注入包装，剥掉它才看得到 cwd 包装链。
    assert isinstance(proxy_bash, _ScriptCredentialBashNativeTool)
    proxy_bash = proxy_bash._native_tool
    assert isinstance(proxy_bash, LazySandboxBashNativeTool)
    assert isinstance(proxy_bash._real_tool, _SandboxSessionBashNativeTool), (
        "K8s 懒加载 Bash 必须套上会话 cwd 包装，否则默认 cwd 停在 /workspace"
    )
    expected_rel = os.path.relpath(local_ws.workdir, local_ws.workspace_user_root)
    # 未显式指定 cwd 时，默认落到当前会话目录
    assert proxy_bash._real_tool._default_cwd() == expected_rel
    assert proxy_bash._real_tool._map_cwd("") == expected_rel
    # 显式传入沙箱逻辑根 /workspace 时映射为沙箱根相对路径 "."
    assert proxy_bash._real_tool._map_cwd("/workspace") == "."


@pytest.mark.asyncio
async def test_bind_configured_tools_wraps_k8s_sandbox_bash(tmp_path, monkeypatch):
    """K8s（非懒加载）下 Bash 也必须走宿主路径包装。

    覆盖 ``bind_configured_tools_to_workspace`` 里取宿主根的总开关：只判 docker 时，
    K8s 会丢两件事——Bash 默认 cwd 停在 ``/workspace``（而不是当前会话目录），以及绝对
    ``Glob.pattern`` 不被翻译（只有 ``_SandboxLogicalWorkspaceNativeTool`` 会改 pattern，
    ``_WorkspaceFileAccessNativeTool`` 只改 path）。
    """
    from app.services.ai.runtime.agentscope.workspace import (
        _SandboxSessionBashNativeTool,
    )
    from app.services.ai.tools.registry import ToolRegistry

    # 用真实 LocalWorkspace 提供 Read/Write/Glob/Grep，再手动补上只有沙箱策略才会
    # 设置的 workspace_user_root（对应 workspace.py 里放开到 K8s 的那处赋值）
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value="local"),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        AsyncMock(return_value=str(tmp_path)),
    )
    _, local_ws = await get_local_workspace(
        user_id=101,
        conversation_id="conv_k8s_eager",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
    )
    user_root = tmp_path / "tester__101"
    local_ws.workspace_user_root = str(user_root)

    fake_k8s_ws = MagicMock()
    fake_k8s_ws.is_alive = True
    fake_k8s_ws._platform_sandbox_policy = SANDBOX_POLICY_K8S
    fake_k8s_ws._platform_sandbox_file_tool_mount_mappings = {}

    mock_bash = AsyncMock(return_value="ok from k8s")
    mock_bash.name = "Bash"
    mock_client = MagicMock()
    mock_client.name = "sandbox"
    mock_client.is_connected = True
    mock_client.get_tool.return_value = mock_bash
    fake_k8s_ws.list_mcps.return_value = [mock_client]

    specs = await ToolRegistry.get_runtime_tools(["exec_command"])
    bound = await bind_configured_tools_to_workspace(
        (fake_k8s_ws, local_ws),
        specs,
        user_info={"user_id": 101, "user_name": "tester"},
    )
    by_name = {spec.name: spec for spec in bound}

    from app.services.ai.runtime.agentscope.workspace import (
        _ScriptCredentialBashNativeTool,
    )

    outer_bash = by_name["Bash"].native_tool
    # 最外层是凭据注入包装；剥掉后必须是会话 cwd 包装。
    assert isinstance(outer_bash, _ScriptCredentialBashNativeTool)
    inner_bash = outer_bash._native_tool
    assert isinstance(inner_bash, _SandboxSessionBashNativeTool), (
        "K8s 非懒加载 Bash 必须套上会话 cwd 包装"
    )
    assert inner_bash._default_cwd() == os.path.relpath(
        local_ws.workdir, str(user_root)
    )


# ---------------------------------------------------------------------------
# Bash 前状态核对：命令内容拦不住，但"这台沙箱还在不在"必须拦
# ---------------------------------------------------------------------------


def _evicted_bash_tool(*, policy: str = SANDBOX_POLICY_DOCKER, registered: bool):
    """构造一个「已解析好真实工具」的懒加载 Bash，沙箱键按需登记。"""
    from app.services.ai.runtime.agentscope import workspace as ws_module

    proxy = LazySandboxWorkspaceProxy(
        policy=policy,
        root="/data",
        user_key="u1",
        skill_paths=["/s/alpha"],
    )
    tool = LazySandboxBashNativeTool(proxy)
    tool._real_tool = AsyncMock(return_value="ran")  # 绕过 ensure_ready，直接测核对点
    if policy == SANDBOX_POLICY_DOCKER:
        key = ws_module._docker_workspace_cache_key("/data", "u1", ["/s/alpha"])
        cache = ws_module._docker_workspace_cache
    else:
        key = ws_module._k8s_workspace_cache_key("/data", "u1", ["/s/alpha"])
        cache = ws_module._k8s_workspace_cache
    proxy._sandbox_cache_key = key
    if registered:
        cache[key] = MagicMock()
        ws_module._docker_workspace_last_used[key] = 0.0
    return tool, key


@pytest.mark.asyncio
async def test_bash_refuses_after_sandbox_evicted():
    """★ 沙箱被逐出（技能权限变更 / 手动停止）后，本次 Bash 必须拒绝而不是打空容器。"""
    from app.services.ai.runtime.agentscope.workspace import DockerSandboxUnavailableError

    tool, key = _evicted_bash_tool(registered=False)
    with pytest.raises(DockerSandboxUnavailableError) as excinfo:
        await tool(command="echo hi")
    assert excinfo.value.reason_code == "docker_sandbox_evicted"
    assert "未执行" in (excinfo.value.user_message or "")
    assert key not in _docker_workspace_cache


@pytest.mark.asyncio
async def test_bash_refuses_after_k8s_sandbox_evicted():
    """K8s 同理，且抛的是 K8s 专用异常（前端提示与降级路径不同）。"""
    from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError

    tool, _key = _evicted_bash_tool(policy=SANDBOX_POLICY_K8S, registered=False)
    with pytest.raises(K8sSandboxUnavailableError) as excinfo:
        await tool(command="echo hi")
    assert excinfo.value.reason_code == "k8s_sandbox_evicted"


@pytest.mark.asyncio
async def test_bash_allows_and_touches_registered_sandbox():
    """沙箱仍在注册表里：放行，并刷新 last_used（长时间连续 Bash 不被误回收）。"""
    from app.services.ai.runtime.agentscope.workspace import _docker_workspace_last_used

    tool, key = _evicted_bash_tool(registered=True)
    _docker_workspace_last_used[key] = 0.0
    try:
        assert await tool(command="echo hi") == "ran"
        assert _docker_workspace_last_used[key] > 0.0, "每次 Bash 都应 touch，避免长任务被 reaper 回收"
    finally:
        _docker_workspace_cache.pop(key, None)
        _docker_workspace_last_used.pop(key, None)


@pytest.mark.asyncio
async def test_bash_tolerates_unknown_cache_key_shape():
    """测试替身/异常形态的键不参与核对（无从判断是否被逐出时放行，避免误杀）。"""
    proxy = LazySandboxWorkspaceProxy(
        policy=SANDBOX_POLICY_DOCKER, root="/data", user_key="u1", skill_paths=["/s/alpha"]
    )
    tool = LazySandboxBashNativeTool(proxy)
    tool._real_tool = AsyncMock(return_value="ran")
    proxy._sandbox_cache_key = "fake_cache_key"
    assert await tool(command="echo hi") == "ran"


@pytest.mark.asyncio
async def test_ensure_docker_workspace_forwards_skills_scope(monkeypatch, tmp_path):
    """★ 预热（ensure）必须把会话的技能范围传给 get_local_workspace。

    沙箱身份 = 用户 + 技能集合令牌，预热漏了这两项就会按全量技能另建一台容器：用户
    看到「沙箱已经 warm 起来了」却仍然在「工作区准备 → 沙箱获取」等十几秒，而预热那台
    空占到空闲回收。
    """
    from app.services.ai.runtime.agentscope import workspace as _ws

    seen: dict = {}

    async def fake_get_local_workspace(**kwargs):
        seen.update(kwargs)

        class _Bound:
            _platform_sandbox_policy = "docker"

        return (_Bound(), object())

    monkeypatch.setattr(_ws, "get_local_workspace", fake_get_local_workspace)
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get", AsyncMock(return_value="docker")
    )
    monkeypatch.setattr(
        "app.services.config_service.resolve_effective_sandbox_policy",
        lambda value, default: "docker",
    )

    await _ws.ensure_docker_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="conv-123",
        skills_custom=True,
        allowed_global_skills=["skill-alpha"],
    )

    assert seen["skills_custom"] is True
    assert seen["allowed_global_skills"] == ["skill-alpha"]
    assert seen["lazy_sandbox"] is False, "预热就是要当场把容器拉起来"


@pytest.mark.asyncio
async def test_lazy_sandbox_proxy_preserves_file_tool_mount_mappings(tmp_path, monkeypatch):
    """★ 懒加载代理必须立即具备子挂载映射，首轮文件工具不丢只读/container-only 保护。"""
    from app.services.ai.runtime.agentscope import workspace as _ws

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        AsyncMock(return_value=str(tmp_path)),
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._resolve_docker_public_docs_source",
        lambda: str(tmp_path / "public_docs"),
    )

    pair = await get_local_workspace(
        user_id="101",
        conversation_id="conv_lazy_mount_map",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=True,
    )
    sandbox_ws, _local_ws = pair
    assert isinstance(sandbox_ws, LazySandboxWorkspaceProxy)
    mappings = getattr(sandbox_ws, "_platform_sandbox_file_tool_mount_mappings", None)
    assert mappings is not None
    prefixes = {prefix: (backend, mode) for prefix, backend, mode in mappings}
    assert _ws.DOCKER_WORKSPACE_PUBLIC_DOCS_PATH in prefixes
    assert prefixes[_ws.DOCKER_WORKSPACE_PUBLIC_DOCS_PATH][1] == "ro"
    assert prefixes[_ws.DOCKER_WORKSPACE_PUBLIC_DOCS_PATH][0] is not None
    assert _ws.DOCKER_WORKSPACE_PERSONAL_SKILLS_PATH in prefixes
    assert prefixes[_ws.DOCKER_WORKSPACE_PERSONAL_SKILLS_PATH][1] == "ro"
    # /workspace/skills 对宿主文件工具是 container-only（backend=None）
    assert prefixes[_ws.DOCKER_WORKSPACE_SKILLS_PATH] == (None, "ro")


@pytest.mark.asyncio
async def test_non_lazy_sandbox_bash_runs_heartbeat_timeout_align_and_registration_check(
    tmp_path, monkeypatch
):
    """★ 复用已存活沙箱（非 lazy 路径）的 Bash 也必须走注册复核、超时对齐与心跳。"""
    from app.services.ai.runtime.agentscope import workspace as _ws

    cache_key = f"{tmp_path}::tester__101::noskills::docker"
    fake_real_ws = MagicMock()
    fake_real_ws.is_alive = True
    fake_real_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
    fake_real_ws._platform_sandbox_cache_key = cache_key

    seen_active_count: list[int] = []

    async def fake_bash(**kwargs):
        seen_active_count.append(_ws._sandbox_active_exec_counts.get(cache_key, 0))
        return "ok"

    fake_bash.name = "Bash"
    fake_mcp = MagicMock()
    fake_mcp.name = "sandbox"
    fake_mcp.is_connected = True
    fake_mcp.get_tool.return_value = fake_bash
    fake_real_ws.list_mcps.return_value = [fake_mcp]

    _ws._docker_workspace_cache[cache_key] = fake_real_ws
    _ws._docker_workspace_last_used[cache_key] = 1.0

    aligned: list[Any] = []
    monkeypatch.setattr(
        _ws,
        "_align_gateway_timeout_for_active_tool",
        lambda ws: aligned.append(ws),
    )

    local_ws = MagicMock()
    local_ws.workdir = str(tmp_path / "tester__101" / "sessions" / "conv1")
    local_ws.workspace_user_root = str(tmp_path / "tester__101")
    local_ws.conversation_id = "conv1"
    local_ws.list_tools.return_value = []

    bash_spec = RuntimeToolSpec(
        name="Bash",
        description="Run bash",
        parameters_schema={"type": "object", "properties": {"command": {"type": "string"}}},
        source_type="system",
        callable=AsyncMock(),
    )
    bound = await bind_configured_tools_to_workspace(
        (fake_real_ws, local_ws),
        [bash_spec],
        user_info={"user_id": 101, "user_name": "tester"},
    )
    result = await bound[0].callable(command="echo hi")
    assert result == "ok"
    assert seen_active_count == [1], "非 lazy Bash 执行期间应递增 _sandbox_active_exec_counts"
    assert _ws._sandbox_active_exec_counts.get(cache_key, 0) == 0, "执行结束后计数应归零"
    assert aligned == [fake_real_ws], "非 lazy Bash 也应同步对齐 gateway 超时"

    # 若缓存里已被另一台新容器替换，必须拒绝把命令打向已销毁旧容器
    _ws._docker_workspace_cache[cache_key] = MagicMock()
    with pytest.raises(_ws.DockerSandboxUnavailableError) as exc_info:
        await bound[0].callable(command="echo stale")
    assert exc_info.value.reason_code == "docker_sandbox_evicted"


@pytest.mark.asyncio
async def test_lazy_bash_detects_replaced_sandbox_instance_and_recovers_on_retry(
    tmp_path, monkeypatch
):
    """★ 注册表校验必须判实例而非仅判键，且逐出/替换后清空旧缓存支持同轮重试自愈。"""
    from app.services.ai.runtime.agentscope import workspace as _ws

    cache_key = f"{tmp_path}::tester__101::noskills::docker"
    ws1 = MagicMock()
    ws1.is_alive = True
    ws1._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
    ws2 = MagicMock()
    ws2.is_alive = True
    ws2._platform_sandbox_policy = SANDBOX_POLICY_DOCKER

    calls: list[str] = []

    async def bash_v1(**kwargs):
        calls.append("v1")
        return "v1"

    async def bash_v2(**kwargs):
        calls.append("v2")
        return "v2"

    bash_v1.name = "Bash"
    bash_v2.name = "Bash"
    mcp1 = MagicMock(name="sandbox", is_connected=True)
    mcp1.name = "sandbox"
    mcp1.get_tool.return_value = bash_v1
    ws1.list_mcps.return_value = [mcp1]

    mcp2 = MagicMock(name="sandbox", is_connected=True)
    mcp2.name = "sandbox"
    mcp2.get_tool.return_value = bash_v2
    ws2.list_mcps.return_value = [mcp2]

    acquire_seq = [(ws1, cache_key), (ws2, cache_key)]

    async def fake_acquire(**kwargs):
        ws, key = acquire_seq.pop(0)
        _ws._docker_workspace_cache[key] = ws
        return ws, key

    monkeypatch.setattr(_ws, "_acquire_docker_workspace", fake_acquire)
    monkeypatch.setattr(
        "app.services.ai.runtime.sandbox_degradation.clear_sandbox_degraded",
        AsyncMock(),
    )

    proxy = LazySandboxWorkspaceProxy(
        policy=SANDBOX_POLICY_DOCKER,
        root=str(tmp_path),
        user_key="tester__101",
        skill_paths=[],
    )
    tool = LazySandboxBashNativeTool(proxy=proxy)

    # 第 1 次拉起 ws1 成功执行
    assert await tool(command="echo 1") == "v1"
    assert calls == ["v1"]

    # 模拟并发方用同 cache_key 重建了新实例（键仍在字典中，但对象已变）
    _ws._docker_workspace_cache[cache_key] = MagicMock()
    with pytest.raises(_ws.DockerSandboxUnavailableError) as exc_info:
        await tool(command="echo 2")
    assert exc_info.value.reason_code == "docker_sandbox_evicted"
    assert tool._real_tool is None
    assert proxy._real_sandbox_ws is None

    # 同轮重试：应自动重新 acquire 到 ws2 并成功执行，不再循环报错
    assert await tool(command="echo 3") == "v2"
    assert calls == ["v1", "v2"]


@pytest.mark.asyncio
async def test_k8s_stale_snapshot_eviction_reads_k8s_last_used_dict(tmp_path, monkeypatch):
    """★ K8s 技能快照过期逐出时，expected_last_used 必须读 _k8s_workspace_last_used。"""
    from app.services.ai.runtime.agentscope import workspace as _ws

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_K8S),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        AsyncMock(return_value=str(tmp_path)),
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(_ws, "_k8s_uses_shared_pvc", AsyncMock(return_value=False))

    workdir = _ws.resolve_session_workdir(
        root=str(tmp_path),
        user_id="101",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        conversation_id="conv_k8s_stale",
    )
    ws_cache_key = f"{workdir}::all::{SANDBOX_POLICY_K8S}"
    k8s_key = f"{tmp_path}::tester__101::noskills::{SANDBOX_POLICY_K8S}"
    _ws._workspace_cache[ws_cache_key] = (MagicMock(), MagicMock())
    _ws._workspace_sandbox_refs[ws_cache_key] = k8s_key
    _ws._k8s_workspace_last_used[k8s_key] = 12345.6

    monkeypatch.setattr(
        _ws, "_sandbox_skills_snapshot_is_current", AsyncMock(return_value=False)
    )
    seen_expected: list[float | None] = []

    async def fake_evict(cache_key, *, reason, expected_last_used=None):
        seen_expected.append(expected_last_used)
        _ws._workspace_cache.pop(ws_cache_key, None)
        _ws._workspace_sandbox_refs.pop(ws_cache_key, None)
        return 1

    monkeypatch.setattr(_ws, "_evict_sandbox_cache_entry", fake_evict)

    pair = await get_local_workspace(
        user_id="101",
        conversation_id="conv_k8s_stale",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=True,
    )
    assert isinstance(pair[0], LazySandboxWorkspaceProxy)
    assert seen_expected == [12345.6]


@pytest.mark.asyncio
async def test_lazy_call_joins_inflight_lazy_build_instead_of_duplicating(tmp_path, monkeypatch):
    """★ 两个并发 lazy 调用（如 preflight 与构建段）必须共享同一次单飞构建，不重复建工作区。"""
    from app.services.ai.runtime.agentscope import workspace as _ws
    from agentscope.workspace import LocalWorkspace

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(_ws, "resolve_workspace_root", AsyncMock(return_value=str(tmp_path)))
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=[]),
    )

    init_started = asyncio.Event()
    release_init = asyncio.Event()
    init_count = 0
    orig_init = LocalWorkspace.initialize

    async def slow_local_init(self):
        nonlocal init_count
        init_count += 1
        init_started.set()
        await release_init.wait()
        return await orig_init(self)

    monkeypatch.setattr(LocalWorkspace, "initialize", slow_local_init)

    common = dict(
        user_id="101",
        conversation_id="conv_lazy_singleflight",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=True,
    )
    first = asyncio.ensure_future(get_local_workspace(**common))
    await asyncio.wait_for(init_started.wait(), timeout=2.0)

    second = asyncio.ensure_future(get_local_workspace(**common))
    await asyncio.sleep(0.05)
    release_init.set()

    pair1, pair2 = await asyncio.gather(first, second)
    assert init_count == 1, "并发 lazy 调用应单飞复用，不应绕过单飞重复初始化 LocalWorkspace"
    assert pair1[0] is pair2[0]


@pytest.mark.asyncio
async def test_lazy_proxy_ensure_ready_does_not_resurrect_deleted_session_or_leak_refcount(
    tmp_path, monkeypatch
):
    """★ ensure_ready 写回缓存时：已删除会话不复活；并发 eager 已写入时退还多余 refcount。"""
    from app.services.ai.runtime.agentscope import workspace as _ws

    s_key = f"{tmp_path}::tester__101::noskills::docker"
    ws_cache_key = f"{tmp_path}/conv::all::docker"
    fake_ws = MagicMock()
    fake_ws.is_alive = True
    fake_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER

    async def fake_acquire(**kwargs):
        _ws._docker_workspace_cache[s_key] = fake_ws
        _ws._docker_workspace_refcounts[s_key] = (
            _ws._docker_workspace_refcounts.get(s_key, 0) + 1
        )
        return fake_ws, s_key

    released: list[str] = []

    async def fake_release(cache_key, *, reason):
        released.append(cache_key)
        _ws._docker_workspace_refcounts[cache_key] = max(
            0, _ws._docker_workspace_refcounts.get(cache_key, 1) - 1
        )

    monkeypatch.setattr(_ws, "_acquire_docker_workspace", fake_acquire)
    monkeypatch.setattr(_ws, "_release_sandbox_workspace", fake_release)
    monkeypatch.setattr(
        "app.services.ai.runtime.sandbox_degradation.clear_sandbox_degraded",
        AsyncMock(),
    )

    # 场景 1：会话已被删除（不在 _workspace_cache 中），ensure_ready 不应把已删会话写回缓存
    proxy_deleted = LazySandboxWorkspaceProxy(
        policy=SANDBOX_POLICY_DOCKER,
        root=str(tmp_path),
        user_key="tester__101",
        skill_paths=[],
        cache_key=ws_cache_key,
    )
    await proxy_deleted.ensure_ready()
    assert ws_cache_key not in _ws._workspace_cache
    assert ws_cache_key not in _ws._workspace_sandbox_refs

    # 场景 2：并发 eager 已把真实沙箱写入 _workspace_cache（refcount=1）
    _ws._docker_workspace_refcounts[s_key] = 1
    existing_local = MagicMock()
    _ws._workspace_cache[ws_cache_key] = (fake_ws, existing_local)
    _ws._workspace_sandbox_refs[ws_cache_key] = s_key

    proxy_raced = LazySandboxWorkspaceProxy(
        policy=SANDBOX_POLICY_DOCKER,
        root=str(tmp_path),
        user_key="tester__101",
        skill_paths=[],
        local_ws=MagicMock(),
        cache_key=ws_cache_key,
    )
    await proxy_raced.ensure_ready()
    # 不覆写并发方已写入的 local_ws，且退还多余的 refcount（回到 1）
    assert _ws._workspace_cache[ws_cache_key] == (fake_ws, existing_local)
    assert released == [s_key]
    assert _ws._docker_workspace_refcounts[s_key] == 1
    assert proxy_raced._owns_sandbox_ref is False


@pytest.mark.asyncio
async def test_lazy_sandbox_does_not_eagerly_rebuild_when_confirmed_alive_but_snapshot_stale(
    tmp_path, monkeypatch
):
    """★ 30s 存活窗口内但技能快照已过期时，lazy_sandbox=True 必须返回代理，不在首 token 前重建。"""
    import time as _time
    from app.services.ai.runtime.agentscope import workspace as _ws

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(_ws, "resolve_workspace_root", AsyncMock(return_value=str(tmp_path)))
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=[]),
    )

    d_key = _ws._docker_workspace_cache_key(str(tmp_path), "tester__101", [])
    fake_ws = MagicMock()
    fake_ws.is_alive = True
    _ws._docker_workspace_cache[d_key] = fake_ws
    _ws._docker_workspace_verified_at[d_key] = _time.monotonic()

    monkeypatch.setattr(
        _ws, "_sandbox_skills_snapshot_is_current", AsyncMock(return_value=False)
    )
    acquire_mock = AsyncMock()
    monkeypatch.setattr(_ws, "_acquire_docker_workspace", acquire_mock)

    pair = await get_local_workspace(
        user_id="101",
        conversation_id="conv_stale_in_ttl",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=True,
    )
    assert isinstance(pair[0], LazySandboxWorkspaceProxy)
    acquire_mock.assert_not_called()


@pytest.mark.asyncio
async def test_script_tool_heartbeat_resolves_real_sandbox_platform_cache_key(
    tmp_path, monkeypatch
):
    """★ 复用真实沙箱（非 proxy）执行脚本工具时，心跳必须读取 _platform_sandbox_cache_key。"""
    from contextlib import asynccontextmanager
    from app.services.ai.tools.script_tool_runtime import (
        ScriptToolConfig,
        ScriptToolRunner,
    )
    from app.services.ai.runtime.agentscope import workspace as _ws

    user_root = tmp_path / "tester__101"
    session_dir = user_root / "sessions" / "conv1"
    session_dir.mkdir(parents=True)

    real_ws = MagicMock(spec=["_platform_sandbox_policy", "_platform_sandbox_cache_key"])
    real_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
    real_ws._platform_sandbox_cache_key = f"{tmp_path}::tester__101::noskills::docker"

    seen_keys: list[str | None] = []

    @asynccontextmanager
    async def fake_heartbeat(*, cache_key=None, **kwargs):
        seen_keys.append(cache_key)
        yield

    monkeypatch.setattr(_ws, "_sandbox_activity_heartbeat", fake_heartbeat)
    monkeypatch.setattr(
        _ws,
        "resolve_sandbox_bash_tool",
        AsyncMock(return_value=AsyncMock(return_value="ok")),
    )

    cfg = ScriptToolConfig(
        name="demo_bash",
        code="echo hi",
        language="bash",
        timeout_seconds=10,
    )
    runner = ScriptToolRunner(
        cfg,
        workdir=session_dir,
        sandbox_ws=real_ws,
        sandbox_root=str(user_root),
        conversation_id="conv1",
    )
    await runner._run_sandbox("echo hi", timeout_seconds=10.0)
    assert seen_keys == [real_ws._platform_sandbox_cache_key]


@pytest.mark.asyncio
async def test_workspace_cache_hit_probes_liveness_after_ttl_and_recovers(tmp_path, monkeypatch):
    """★ _workspace_cache 命中但超过 30s TTL 时必须触发存活探测：判死后 lazy 退回代理、eager 立即重建。"""
    import time as _time
    from app.services.ai.runtime.agentscope import workspace as _ws

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(_ws, "resolve_workspace_root", AsyncMock(return_value=str(tmp_path)))
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=[]),
    )

    workdir = _ws.resolve_session_workdir(
        root=str(tmp_path),
        user_id="101",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        conversation_id="conv_cached_dead",
    )
    ws_cache_key = f"{workdir}::all::{SANDBOX_POLICY_DOCKER}"
    d_key = _ws._docker_workspace_cache_key(str(tmp_path), "tester__101", [])

    dead_ws = MagicMock()
    dead_ws.is_alive = True
    dead_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
    dead_ws.close = AsyncMock()
    old_local = MagicMock()
    old_local.close = AsyncMock()

    _ws._docker_workspace_cache[d_key] = dead_ws
    _ws._docker_workspace_verified_at[d_key] = _time.monotonic() - 120.0
    _ws._workspace_cache[ws_cache_key] = (dead_ws, old_local)
    _ws._workspace_sandbox_refs[ws_cache_key] = d_key

    monkeypatch.setattr(_ws, "_docker_workspace_container_alive", AsyncMock(return_value=False))
    monkeypatch.setattr(_ws, "_sandbox_skills_snapshot_is_current", AsyncMock(return_value=True))
    acquire_mock = AsyncMock()
    monkeypatch.setattr(_ws, "_acquire_docker_workspace", acquire_mock)

    # 1. lazy_sandbox=True：探测判死后摘除死缓存，返回 LazySandboxWorkspaceProxy，不在首 token 前重建
    pair_lazy = await get_local_workspace(
        user_id="101",
        conversation_id="conv_cached_dead",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=True,
    )
    assert isinstance(pair_lazy[0], LazySandboxWorkspaceProxy)
    acquire_mock.assert_not_called()
    dead_ws.close.assert_awaited_once()
    assert d_key not in _ws._docker_workspace_cache

    # 2. 再次模拟死缓存命中，但走 lazy_sandbox=False（如 /ensure）：探测判死后应立即重建新容器
    dead_ws2 = MagicMock()
    dead_ws2.is_alive = True
    dead_ws2._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
    dead_ws2.close = AsyncMock()
    new_ws = MagicMock()
    new_ws.is_alive = True
    new_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER

    _ws._docker_workspace_cache[d_key] = dead_ws2
    _ws._docker_workspace_verified_at[d_key] = _time.monotonic() - 120.0
    _ws._workspace_cache[ws_cache_key] = (dead_ws2, MagicMock(close=AsyncMock()))
    _ws._workspace_sandbox_refs[ws_cache_key] = d_key

    acquire_rebuild = AsyncMock(return_value=(new_ws, d_key))
    monkeypatch.setattr(_ws, "_acquire_docker_workspace", acquire_rebuild)

    pair_eager = await get_local_workspace(
        user_id="101",
        conversation_id="conv_cached_dead",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=False,
    )
    assert pair_eager[0] is new_ws
    acquire_rebuild.assert_awaited_once()


@pytest.mark.asyncio
async def test_acquire_k8s_closes_dead_pod_before_creating_replacement_and_never_recloses_old_pod(
    tmp_path, monkeypatch
):
    """★ K8s 探测判死重建时，必须先关旧 Pod 再建同名新 Pod，且锁外不得对旧 Pod 二次 close。"""
    import time as _time
    from app.services.ai.runtime.agentscope import workspace as _ws

    k_key = _ws._k8s_workspace_cache_key(str(tmp_path), "tester__101", [])
    events: list[str] = []

    old_pod_ws = MagicMock()
    old_pod_ws.is_alive = True
    old_pod_ws._pod_name = "as-ws-same-name"

    async def old_pod_close():
        events.append("close_old_pod")

    old_pod_ws.close = old_pod_close

    old_local_ws = MagicMock()

    async def old_local_close():
        events.append("close_old_local")

    old_local_ws.close = old_local_close

    new_pod_ws = MagicMock()
    new_pod_ws.is_alive = True
    new_pod_ws._pod_name = "as-ws-same-name"

    async def fake_policy_k8s(*args, **kwargs):
        events.append("create_new_pod")
        return new_pod_ws

    _ws._k8s_workspace_cache[k_key] = old_pod_ws
    _ws._k8s_workspace_verified_at[k_key] = _time.monotonic() - 120.0
    _ws._workspace_cache["sess_k8s_1"] = (old_pod_ws, old_local_ws)
    _ws._workspace_sandbox_refs["sess_k8s_1"] = k_key

    monkeypatch.setattr(_ws, "_sandbox_skills_snapshot_is_current", AsyncMock(return_value=True))
    monkeypatch.setattr(_ws, "_k8s_workspace_pod_alive", AsyncMock(return_value=False))
    monkeypatch.setattr(_ws, "_policy_k8s_workspace", fake_policy_k8s)

    ws, key = await _ws._acquire_k8s_workspace(
        root=str(tmp_path),
        user_key="tester__101",
        skill_paths=[],
    )
    assert ws is new_pod_ws
    assert key == k_key
    assert events == ["close_old_pod", "create_new_pod", "close_old_local"]


@pytest.mark.asyncio
async def test_restart_docker_and_k8s_workspace_forward_skills_scope(monkeypatch):
    """★ restart_docker_workspace 与 restart_k8s_workspace 必须透传技能白名单范围。"""
    from app.services.ai.runtime.agentscope import workspace as _ws

    # 1. Docker restart
    docker_seen: dict[str, Any] = {}

    async def fake_ensure_docker(**kwargs):
        docker_seen.update(kwargs)
        ws = MagicMock()
        ws.is_alive = True
        ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
        ws._platform_execution_backend = SANDBOX_POLICY_DOCKER
        ws._platform_workspace_id = "tester__101-tok"
        ws._platform_container_id = "cid-1"
        ws._platform_started_at = "2026-12-05T00:00:00+00:00"
        return ws

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(
        "app.services.config_service.resolve_effective_sandbox_policy",
        lambda value, default: value,
    )
    monkeypatch.setattr(_ws, "_evict_all_workspaces_for_user", AsyncMock())
    monkeypatch.setattr(_ws, "_docker_sandbox_container_names", AsyncMock(return_value=[]))
    monkeypatch.setattr(_ws, "ensure_docker_workspace", fake_ensure_docker)

    await _ws.restart_docker_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="conv-restart-1",
        skills_custom=True,
        allowed_global_skills=["skill-a"],
    )
    assert docker_seen["skills_custom"] is True
    assert docker_seen["allowed_global_skills"] == ["skill-a"]

    # 2. K8s restart
    k8s_seen: dict[str, Any] = {}

    async def fake_get_local_ws(**kwargs):
        k8s_seen.update(kwargs)
        ws = MagicMock()
        ws._platform_sandbox_policy = SANDBOX_POLICY_K8S
        ws._pod_name = "pod-k8s-1"
        return (ws, object())

    monkeypatch.setattr(_ws, "_k8s_runtime_guard", AsyncMock(return_value="alice__1"))
    monkeypatch.setattr(_ws, "_evict_all_k8s_workspaces_for_user", AsyncMock())
    monkeypatch.setattr(_ws, "_delete_k8s_sandbox_pods_for_user", AsyncMock(return_value=[]))
    monkeypatch.setattr(_ws, "get_local_workspace", fake_get_local_ws)

    await _ws.restart_k8s_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="conv-restart-2",
        skills_custom=True,
        allowed_global_skills=["skill-b"],
    )
    assert k8s_seen["skills_custom"] is True
    assert k8s_seen["allowed_global_skills"] == ["skill-b"]
    assert k8s_seen["lazy_sandbox"] is False


@pytest.mark.asyncio
async def test_get_local_workspace_eager_unwraps_lazy_proxy_from_cache_and_inflight(
    tmp_path, monkeypatch
):
    """★ lazy_sandbox=False 命中缓存里的 proxy 或 join 并发 lazy inflight 时，必须返回解包后的真实沙箱。"""
    from app.services.ai.runtime.agentscope import workspace as _ws
    from agentscope.workspace import LocalWorkspace

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(_ws, "resolve_workspace_root", AsyncMock(return_value=str(tmp_path)))
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.sandbox_degradation.clear_sandbox_degraded",
        AsyncMock(),
    )

    real_ws = MagicMock()
    real_ws.is_alive = True
    real_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
    s_key = _ws._docker_workspace_cache_key(str(tmp_path), "tester__101", [])

    async def fake_acquire(**kwargs):
        _ws._docker_workspace_cache[s_key] = real_ws
        return real_ws, s_key

    monkeypatch.setattr(_ws, "_acquire_docker_workspace", fake_acquire)

    # 场景 1：先 lazy 放 proxy 进缓存，再 eager 命中缓存，返回必须已解包为 real_ws
    pair_lazy = await get_local_workspace(
        user_id="101",
        conversation_id="conv_unwrap_cache",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=True,
    )
    assert isinstance(pair_lazy[0], LazySandboxWorkspaceProxy)

    pair_eager = await get_local_workspace(
        user_id="101",
        conversation_id="conv_unwrap_cache",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        lazy_sandbox=False,
    )
    assert pair_eager[0] is real_ws

    # 场景 2：lazy 正在跑 inflight，eager 并发 join，最终也必须解包为 real_ws
    init_started = asyncio.Event()
    release_init = asyncio.Event()
    orig_init = LocalWorkspace.initialize

    async def slow_init(self):
        init_started.set()
        await release_init.wait()
        return await orig_init(self)

    monkeypatch.setattr(LocalWorkspace, "initialize", slow_init)

    t_lazy = asyncio.ensure_future(
        get_local_workspace(
            user_id="101",
            conversation_id="conv_unwrap_inflight",
            user_name="tester",
            user_info={"user_id": 101, "user_name": "tester"},
            lazy_sandbox=True,
        )
    )
    await asyncio.wait_for(init_started.wait(), timeout=2.0)

    t_eager = asyncio.ensure_future(
        get_local_workspace(
            user_id="101",
            conversation_id="conv_unwrap_inflight",
            user_name="tester",
            user_info={"user_id": 101, "user_name": "tester"},
            lazy_sandbox=False,
        )
    )
    await asyncio.sleep(0.05)
    release_init.set()

    res_lazy, res_eager = await asyncio.gather(t_lazy, t_eager)
    assert isinstance(res_lazy[0], LazySandboxWorkspaceProxy)
    assert res_eager[0] is real_ws


@pytest.mark.asyncio
async def test_reap_idle_workspaces_skips_active_exec_sandbox(tmp_path):
    """★ 正在执行命令（_sandbox_active_exec_counts > 0）的沙箱绝不能被空闲回收器误杀。"""
    from app.services.ai.runtime.agentscope import workspace as _ws

    dk_key = f"{tmp_path}::tester__101::noskills::docker"
    k8s_key = f"{tmp_path}::tester__101::noskills::k8s"

    dk_ws = MagicMock()
    dk_ws.close = AsyncMock()
    _ws._docker_workspace_cache[dk_key] = dk_ws
    _ws._docker_workspace_locks[dk_key] = asyncio.Lock()
    _ws._docker_workspace_last_used[dk_key] = 1.0
    _ws._docker_workspace_refcounts[dk_key] = 0
    _ws._sandbox_active_exec_counts[dk_key] = 1

    k8s_ws = MagicMock()
    k8s_ws.close = AsyncMock()
    _ws._k8s_workspace_cache[k8s_key] = k8s_ws
    _ws._k8s_workspace_locks[k8s_key] = asyncio.Lock()
    _ws._k8s_workspace_last_used[k8s_key] = 1.0
    _ws._k8s_workspace_refcounts[k8s_key] = 0
    _ws._sandbox_active_exec_counts[k8s_key] = 1

    reaped_dk = await _ws.reap_idle_docker_workspaces(idle_seconds=10.0, now=99999.0)
    reaped_k8s = await _ws.reap_idle_k8s_workspaces(idle_seconds=10.0, now=99999.0)

    assert reaped_dk == 0
    assert reaped_k8s == 0
    assert dk_key in _ws._docker_workspace_cache
    assert k8s_key in _ws._k8s_workspace_cache
    dk_ws.close.assert_not_called()
    k8s_ws.close.assert_not_called()


@pytest.mark.asyncio
async def test_streaming_sandbox_bash_keeps_heartbeat_active_until_stream_exhausted(
    tmp_path, monkeypatch
):
    """★ 流式 Bash（async generator）在整段迭代期间都必须维持心跳与活跃计数，直至消费完毕。"""
    from app.services.ai.runtime.agentscope import workspace as _ws

    cache_key = f"{tmp_path}::tester__101::noskills::docker"
    real_ws = MagicMock()
    real_ws.is_alive = True
    real_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
    real_ws._platform_sandbox_cache_key = cache_key
    _ws._docker_workspace_cache[cache_key] = real_ws
    _ws._docker_workspace_last_used[cache_key] = 1.0

    counts_during_stream: list[int] = []

    async def streaming_bash(**kwargs):
        counts_during_stream.append(_ws._sandbox_active_exec_counts.get(cache_key, 0))
        yield "chunk-1"
        counts_during_stream.append(_ws._sandbox_active_exec_counts.get(cache_key, 0))
        yield "chunk-2"

    streaming_bash.name = "Bash"

    # 1. 非 lazy 路径（_SandboxSessionBashNativeTool）
    session_tool = _ws._SandboxSessionBashNativeTool(
        streaming_bash,
        str(tmp_path / "tester__101"),
        str(tmp_path / "tester__101" / "sessions" / "conv1"),
        sandbox_ws=real_ws,
    )
    stream = await session_tool(command="echo stream")
    # 返回生成器时心跳必须仍在激活态，不可提前退出
    assert _ws._sandbox_active_exec_counts.get(cache_key, 0) == 1
    chunks = [chunk async for chunk in stream]
    assert chunks == ["chunk-1", "chunk-2"]
    assert counts_during_stream == [1, 1]
    assert _ws._sandbox_active_exec_counts.get(cache_key, 0) == 0

    # 2. lazy 路径（LazySandboxBashNativeTool）
    counts_during_stream.clear()
    fake_mcp = MagicMock()
    fake_mcp.name = "sandbox"
    fake_mcp.is_connected = True
    fake_mcp.get_tool.return_value = streaming_bash
    real_ws.list_mcps.return_value = [fake_mcp]
    monkeypatch.setattr(_ws, "_acquire_docker_workspace", AsyncMock(return_value=(real_ws, cache_key)))
    monkeypatch.setattr(
        "app.services.ai.runtime.sandbox_degradation.clear_sandbox_degraded",
        AsyncMock(),
    )

    proxy = LazySandboxWorkspaceProxy(
        policy=SANDBOX_POLICY_DOCKER,
        root=str(tmp_path),
        user_key="tester__101",
        skill_paths=[],
    )
    lazy_tool = LazySandboxBashNativeTool(proxy=proxy)
    lazy_stream = await lazy_tool(command="echo lazy-stream")
    assert _ws._sandbox_active_exec_counts.get(cache_key, 0) == 1
    lazy_chunks = [chunk async for chunk in lazy_stream]
    assert lazy_chunks == ["chunk-1", "chunk-2"]
    assert counts_during_stream == [1, 1]
    assert _ws._sandbox_active_exec_counts.get(cache_key, 0) == 0


@pytest.mark.asyncio
async def test_lazy_proxy_ensure_ready_takes_over_unstarted_other_proxy_slot(
    tmp_path, monkeypatch
):
    """★ 槽位中是另一个未启动的 proxy 时，先拉起的 proxy 接管槽位；后拉起的 proxy 去重退还 refcount。"""
    from app.services.ai.runtime.agentscope import workspace as _ws

    s_key = f"{tmp_path}::tester__101::noskills::docker"
    ws_cache_key = f"{tmp_path}/conv_two_proxies::all::docker"
    fake_ws = MagicMock()
    fake_ws.is_alive = True
    fake_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER

    async def fake_acquire(**kwargs):
        _ws._docker_workspace_cache[s_key] = fake_ws
        _ws._docker_workspace_refcounts[s_key] = (
            _ws._docker_workspace_refcounts.get(s_key, 0) + 1
        )
        return fake_ws, s_key

    async def fake_release(cache_key, *, reason):
        _ws._docker_workspace_refcounts[cache_key] = max(
            0, _ws._docker_workspace_refcounts.get(cache_key, 1) - 1
        )

    monkeypatch.setattr(_ws, "_acquire_docker_workspace", fake_acquire)
    monkeypatch.setattr(_ws, "_release_sandbox_workspace", fake_release)
    monkeypatch.setattr(
        "app.services.ai.runtime.sandbox_degradation.clear_sandbox_degraded",
        AsyncMock(),
    )

    other_proxy = LazySandboxWorkspaceProxy(
        policy=SANDBOX_POLICY_DOCKER,
        root=str(tmp_path),
        user_key="tester__101",
        skill_paths=[],
        local_ws=MagicMock(),
        cache_key=ws_cache_key,
    )
    _ws._workspace_cache[ws_cache_key] = (other_proxy, other_proxy.local_ws)

    proxy_a = LazySandboxWorkspaceProxy(
        policy=SANDBOX_POLICY_DOCKER,
        root=str(tmp_path),
        user_key="tester__101",
        skill_paths=[],
        local_ws=MagicMock(),
        cache_key=ws_cache_key,
    )
    await proxy_a.ensure_ready()
    # proxy_a 接管未启动的 other_proxy 槽位，refcount == 1
    assert _ws._workspace_cache[ws_cache_key] == (fake_ws, proxy_a.local_ws)
    assert _ws._workspace_sandbox_refs[ws_cache_key] == s_key
    assert _ws._docker_workspace_refcounts[s_key] == 1

    # 随后 other_proxy 也拉起：发现槽位已被真实沙箱占据，不覆写且退还多余 refcount（仍为 1）
    await other_proxy.ensure_ready()
    assert _ws._workspace_cache[ws_cache_key] == (fake_ws, proxy_a.local_ws)
    assert _ws._docker_workspace_refcounts[s_key] == 1
    assert other_proxy._owns_sandbox_ref is False


@pytest.mark.asyncio
async def test_lazy_fast_path_and_eager_overwrite_keep_refcount_balanced(
    tmp_path, monkeypatch
):
    """★ lazy_fast_path 瞬时命中已存活真实沙箱并被并发 eager 覆写时，多余 refcount 必须归还。"""
    import time as _time
    from app.services.ai.runtime.agentscope import workspace as _ws
    from agentscope.workspace import LocalWorkspace

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value=SANDBOX_POLICY_DOCKER),
    )
    monkeypatch.setattr(_ws, "resolve_workspace_root", AsyncMock(return_value=str(tmp_path)))
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(_ws, "_sandbox_skills_snapshot_is_current", AsyncMock(return_value=True))
    # 技能发现必须钉成空集：沙箱键里带技能集合令牌，不固定的话键会随**开发机上装了哪些
    # 平台技能**变化（本机有技能时令牌是 `6c8b9932a875`，与下面手算的 `noskills` 不同），
    # 于是 `is_already_alive` 恒为 False、lazy 调用一律退化成代理，本用例就变成
    # 「换个环境就红」的环境依赖测试。兄弟用例同样把这一步钉死。
    monkeypatch.setattr(_ws, "discover_platform_skill_paths", lambda **kwargs: [])

    s_key = _ws._docker_workspace_cache_key(str(tmp_path), "tester__101", [])
    real_ws = MagicMock()
    real_ws.is_alive = True
    real_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER

    eager_in_local_init = asyncio.Event()
    release_eager = asyncio.Event()
    orig_local_init = LocalWorkspace.initialize
    local_init_calls = 0

    async def fake_acquire(**kwargs):
        _ws._docker_workspace_cache[s_key] = real_ws
        _ws._docker_workspace_verified_at[s_key] = _time.monotonic()
        _ws._docker_workspace_refcounts[s_key] = (
            _ws._docker_workspace_refcounts.get(s_key, 0) + 1
        )
        return real_ws, s_key

    async def fake_release(cache_key, *, reason):
        _ws._docker_workspace_refcounts[cache_key] = max(
            0, _ws._docker_workspace_refcounts.get(cache_key, 1) - 1
        )

    async def paced_local_init(self):
        nonlocal local_init_calls
        local_init_calls += 1
        if local_init_calls == 1:
            # 第一次是 eager 构建：acquire 已把容器放进 _docker_workspace_cache，卡在写 _workspace_cache 前
            eager_in_local_init.set()
            await release_eager.wait()
        return await orig_local_init(self)

    monkeypatch.setattr(_ws, "_acquire_docker_workspace", fake_acquire)
    monkeypatch.setattr(_ws, "_release_sandbox_workspace", fake_release)
    monkeypatch.setattr(LocalWorkspace, "initialize", paced_local_init)

    common = dict(
        user_id="101",
        conversation_id="conv_fast_path_refcount",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
    )
    eager_task = asyncio.ensure_future(get_local_workspace(lazy_sandbox=False, **common))
    await asyncio.wait_for(eager_in_local_init.wait(), timeout=2.0)

    # 此时 eager 已把 real_ws 放进 _docker_workspace_cache（refcount=1），但还没写 _workspace_cache；
    # lazy_fast_path 看到 is_already_alive=True，也会 acquire 一次（refcount=2）并抢先写槽位。
    pair_fast = await get_local_workspace(lazy_sandbox=True, **common)
    assert pair_fast[0] is real_ws
    assert _ws._docker_workspace_refcounts[s_key] == 2

    # 放行 eager 覆盖槽位：应自动归还被覆盖的 1 个 refcount，最终守恒为 1
    release_eager.set()
    pair_eager = await eager_task
    assert pair_eager[0] is real_ws
    assert _ws._docker_workspace_refcounts[s_key] == 1



