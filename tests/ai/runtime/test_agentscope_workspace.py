import json
import os
import re
from unittest.mock import AsyncMock

import pytest

from app.services.ai.runtime.agentscope.workspace import (
    USER_SESSIONS_DIR_NAME,
    WORKSPACE_USER_KEY_SEP,
    USER_DOCS_DIR_NAME,
    clear_workspace_cache,
    delete_workspace_for_session,
    get_local_workspace_offloader,
    resolve_session_workdir,
    resolve_user_docs_dir,
    resolve_user_workspace_root,
    resolve_workspace_user_key,
)

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _local_policy_without_redis(monkeypatch):
    """避免真实 get_local_workspace 依赖 Redis 读取 sandbox_policy。

    这些测试标记了 no_infrastructure（不初始化 DB/Redis），而 get_local_workspace
    内部会 ConfigService.get("sandbox_policy", ...) 走 Redis。这里固定返回 local
    policy，使测试在零 Redis 环境下自足可跑，且不依赖测试执行顺序。
    """
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value="local"),
    )


def test_resolve_workspace_user_key_uses_name_and_id():
    key = resolve_workspace_user_key(user_id=1, user_name="chen.xl")
    assert key == f"chen_xl{WORKSPACE_USER_KEY_SEP}1"


def test_resolve_workspace_user_key_falls_back_to_id_only():
    key = resolve_workspace_user_key(user_id="user/1", user_name=None)
    assert key == "user_1"


def test_resolve_workspace_user_key_is_stable_for_cjk_only_name():
    """纯中文 user_name 清洗后为空，必须落**稳定**占位而不是随机后缀。

    随机兜底会让同一用户每个会话/定时任务都落到新的 ``user_<random>__<id>``
    目录：沙箱缓存键（含 workdir）永不命中、每次重建容器，磁盘上的技能副本与
    sessions 目录只增不减，用户自己也看不到上一轮的 docs/uploads。
    """
    first = resolve_workspace_user_key(user_id=42, user_name="张三")
    second = resolve_workspace_user_key(user_id=42, user_name="张三")

    assert first == second
    assert re.fullmatch(
        rf"user_[0-9a-f]{{8}}{WORKSPACE_USER_KEY_SEP}42", first
    ), first


def test_resolve_workspace_user_key_distinguishes_different_cjk_names():
    zhangsan = resolve_workspace_user_key(user_id=42, user_name="张三")
    lisi = resolve_workspace_user_key(user_id=43, user_name="李四")

    # 占位不能退化成常量：否则所有中文账号的目录前缀都一样，只剩 id 后缀可区分
    assert zhangsan.split(WORKSPACE_USER_KEY_SEP)[0] != lisi.split(
        WORKSPACE_USER_KEY_SEP
    )[0]


def test_resolve_workspace_user_key_keeps_ascii_part_when_mixed_with_cjk():
    # 清洗后还有合法字符就走原名（既有行为不变），不引入哈希
    key = resolve_workspace_user_key(user_id=42, user_name="张三丰abc")
    assert key == f"abc{WORKSPACE_USER_KEY_SEP}42"


def test_resolve_workspace_user_key_does_not_normalize_underscores():
    """下划线是名字的**合法内容**，不得被归一化/折叠。

    ``WORKSPACE_USER_KEY_SEP`` 恰好就是 ``"__"``，但全链路没有任何按它反向解析的
    代码——user_key 自始至终只当不透明字符串用（拼路径、拼缓存键、拼容器/Pod 名）。
    这条用例锁住「不做归一化」这个前提：若将来有人为了「让目录名好看」加一段
    ``strip("_")`` / ``re.sub("_+", "_")`` / 按 ``__`` 拆分的逻辑，``zhang__san``
    与 ``zhang_san`` 就会并成同一个键，两个人悄悄共用一个工作区。
    """
    doubled = resolve_workspace_user_key(user_id=42, user_name="zhang__san")
    single = resolve_workspace_user_key(user_id=42, user_name="zhang_san")

    assert doubled == f"zhang__san{WORKSPACE_USER_KEY_SEP}42"
    assert single == f"zhang_san{WORKSPACE_USER_KEY_SEP}42"
    assert doubled != single


@pytest.mark.asyncio
async def test_resolve_session_workdir_isolates_user_and_conversation(tmp_path, monkeypatch):
    async def _root():
        return str(tmp_path)

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        _root,
    )
    path = resolve_session_workdir(
        root=str(tmp_path),
        user_id=1,
        user_name="alice",
        conversation_id="conv:abc",
    )
    assert path.startswith(str(tmp_path))
    assert f"alice{WORKSPACE_USER_KEY_SEP}1" in path
    assert USER_SESSIONS_DIR_NAME in path
    assert "conv_abc" in path


def test_resolve_user_docs_dir_is_per_user_not_per_conversation(tmp_path):
    docs_a = resolve_user_docs_dir(
        root=str(tmp_path),
        user_id=1,
        user_name="alice",
    )
    docs_b = resolve_user_docs_dir(
        root=str(tmp_path),
        user_id=1,
        user_name="alice",
    )
    assert docs_a == docs_b
    assert docs_a.endswith(os.path.join(f"alice{WORKSPACE_USER_KEY_SEP}1", USER_DOCS_DIR_NAME))


@pytest.mark.asyncio
async def test_get_local_workspace_offloader_initializes_workdir(tmp_path, monkeypatch):
    clear_workspace_cache()

    async def _root():
        return str(tmp_path)

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        _root,
    )

    workspace = await get_local_workspace_offloader(
        user_id=1,
        user_name="bob",
        conversation_id="c1",
    )
    local_ws = workspace
    assert local_ws is not None
    assert local_ws.is_alive is True
    workdir = resolve_session_workdir(
        root=str(tmp_path),
        user_id=1,
        user_name="bob",
        conversation_id="c1",
    )
    assert os.path.isdir(workdir)
    assert os.path.isdir(os.path.join(workdir, "skills"))


def test_ssh_inline_server_is_valid_and_does_not_put_password_in_argv():
    from app.services.ai.runtime.agentscope.workspace_ssh import _SSH_INLINE_SERVER

    compile(_SSH_INLINE_SERVER, "<ssh-inline-server>", "exec")
    assert "StrictHostKeyChecking=yes" in _SSH_INLINE_SERVER
    assert "StrictHostKeyChecking=no" not in _SSH_INLINE_SERVER
    assert '["sshpass", "-d"' in _SSH_INLINE_SERVER
    assert '["sshpass", "-p"' not in _SSH_INLINE_SERVER


def test_ssh_command_uses_password_file_descriptor_and_known_hosts():
    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    workspace = SshWorkspace(
        host="remote.example.com",
        auth_type="password",
        password="do-not-leak",
    )

    args = workspace._ssh_args()
    assert "StrictHostKeyChecking=yes" in args
    assert "StrictHostKeyChecking=no" not in args
    assert "UserKnownHostsFile=/dev/null" not in args

    command = workspace._build_ssh_command(["echo", "ok"], password_fd=9)
    assert command[:3] == ["sshpass", "-d", "9"]
    assert "do-not-leak" not in command
    assert command[:2] != ["sshpass", "-p"]


def test_get_workspace_offloader_extracts_local_workspace_from_pair():
    from app.services.ai.runtime.agentscope.workspace import get_workspace_offloader

    sandbox = object()
    local = object()
    assert get_workspace_offloader((sandbox, local)) is local
    assert get_workspace_offloader(local) is local
    assert get_workspace_offloader(None) is None


@pytest.mark.asyncio
async def test_sandbox_bash_resolves_async_gateway_mcp_and_is_connected(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    class FakeClient:
        name = "sandbox"
        is_connected = True

        def __init__(self):
            self.connect_called = False

        async def connect(self):
            self.connect_called = True
            raise AssertionError("an already-connected gateway MCP must not reconnect")

        async def get_tool(self, name):
            assert name == "bash"
            return "docker-bash-tool"

    client = FakeClient()

    async def list_mcps():
        return [client]

    tool = await workspace_module._sandbox_bash_tool_from_mcps(list_mcps())

    assert tool == "docker-bash-tool"
    assert client.connect_called is False


@pytest.mark.asyncio
async def test_bind_docker_workspace_fails_closed_when_bash_mcp_missing():
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    class FakeSandbox:
        async def list_mcps(self):
            return []

    class FakeNativeBash:
        name = "Bash"

    async def fake_call(**kwargs):
        return kwargs

    spec = RuntimeToolSpec(
        name="Bash",
        description="bash",
        parameters_schema={"type": "object", "properties": {}},
        source_type="system",
        callable=fake_call,
        native_tool=FakeNativeBash(),
        permission_scope="ask",
    )

    with pytest.raises(
        workspace_module.DockerSandboxUnavailableError,
        match="Docker sandbox Bash MCP is unavailable",
    ):
        await workspace_module.bind_configured_tools_to_workspace(
            (FakeSandbox(), None),
            [spec],
        )


@pytest.mark.asyncio
async def test_bind_k8s_workspace_reports_k8s_bash_mcp_failure():
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    class FakeSandbox:
        _platform_sandbox_policy = "k8s"

        async def list_mcps(self):
            return []

    class FakeNativeBash:
        name = "Bash"

    async def fake_call(**kwargs):
        return kwargs

    spec = RuntimeToolSpec(
        name="Bash",
        description="bash",
        parameters_schema={"type": "object", "properties": {}},
        source_type="system",
        callable=fake_call,
        native_tool=FakeNativeBash(),
        permission_scope="ask",
    )

    with pytest.raises(K8sSandboxUnavailableError, match="Kubernetes sandbox Bash MCP is unavailable"):
        await workspace_module.bind_configured_tools_to_workspace(
            (FakeSandbox(), None),
            [spec],
        )


@pytest.mark.asyncio
async def test_bind_sandbox_mcp_bash_as_canonical_bash_tool_name():
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    class FakeMcpBash:
        name = "mcp__sandbox__bash"
        description = "sandbox bash"
        input_schema = {"type": "object", "properties": {"command": {"type": "string"}}}
        is_read_only = False

        async def __call__(self, **kwargs):
            return kwargs["command"]

    class FakeClient:
        name = "sandbox"
        is_connected = True

        async def get_tool(self, name):
            assert name == "bash"
            return FakeMcpBash()

    class FakeSandbox:
        async def list_mcps(self):
            return [FakeClient()]

    async def fake_call(**kwargs):
        return kwargs

    spec = RuntimeToolSpec(
        name="Bash",
        description="bash",
        parameters_schema={"type": "object", "properties": {}},
        source_type="system",
        callable=fake_call,
        native_tool=type("FakeNativeBash", (), {"name": "Bash"})(),
        permission_scope="ask",
    )

    bound = await workspace_module.bind_configured_tools_to_workspace(
        (FakeSandbox(), None),
        [spec],
    )

    assert bound[0].name == "Bash"
    assert bound[0].native_tool.name == "Bash"

    # 绑定出口会挂一层「按需取凭据」包装（`_ScriptCredentialBashNativeTool`）；它和
    # canonical 名称包装的先后不固定，这里沿 `_native_tool` 往里找。没传 user_info 时
    # 它签不出票据，因此不注入 helper 前缀，只把原因挂到 `$NANZI_CREDENTIAL_STATUS`
    # 上供脚本自查——命令本身必须原样执行。
    from app.services.ai.runtime.agentscope.workspace import (
        _ScriptCredentialBashNativeTool,
    )

    node = bound[0].native_tool
    while node is not None and not isinstance(node, _ScriptCredentialBashNativeTool):
        node = getattr(node, "_native_tool", None)
    assert node is not None, "Bash 绑定出口必须挂上脚本凭据注入包装"
    result = await bound[0].callable(command="hostname")
    assert result.startswith("export NANZI_CREDENTIAL_STATUS=no-user-info;")
    assert result.endswith("hostname")

    from app.services.ai.runtime.agentscope.tools import build_toolkit

    toolkit = build_toolkit(bound)
    schemas = await toolkit.get_tool_schemas()
    visible_names = {item["function"]["name"] for item in schemas}
    assert "Bash" in visible_names
    assert "mcp__sandbox__bash" not in visible_names


@pytest.mark.asyncio
async def test_host_grep_falls_back_when_ripgrep_is_unavailable(tmp_path, monkeypatch):
    from agentscope.message import TextBlock, ToolResultState
    from agentscope.tool import ToolChunk

    from app.services.ai.runtime.agentscope.workspace import (
        _WorkspaceFileAccessNativeTool,
    )

    base = tmp_path / "data"
    docs_root = base / "docs"
    own_root = base / "agent_workspaces" / "alice__1"
    other_root = base / "agent_workspaces" / "bob__2"
    docs_root.mkdir(parents=True)
    own_root.mkdir(parents=True)
    other_root.mkdir(parents=True)
    target = own_root / "notes.txt"
    target.write_text("first line\nneedle appears here\n", encoding="utf-8")

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(base / "agent_workspaces"),
    )

    class MissingRipgrep:
        name = "Grep"
        description = "Grep"
        input_schema = {"type": "object"}
        is_read_only = True

        async def __call__(self, **kwargs):
            return ToolChunk(
                content=[
                    TextBlock(
                        text="ripgrep error (code 127): [Errno 2] No such file or directory: 'rg'"
                    )
                ],
                state=ToolResultState.ERROR,
                is_last=True,
            )

    wrapped = _WorkspaceFileAccessNativeTool(
        MissingRipgrep(),
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        workspace_root=str(own_root),
    )

    result = await wrapped(
        pattern="needle",
        path=str(own_root),
        output_mode="content",
    )

    assert result.state == ToolResultState.SUCCESS
    assert "needle appears here" in result.content[0].text

    with pytest.raises(PermissionError, match="文件访问被拒绝"):
        await wrapped(pattern="needle", path=str(other_root), output_mode="content")


@pytest.mark.asyncio
async def test_workspace_path_denial_does_not_raise_from_read_only_fast_path(tmp_path):
    from agentscope.permission import PermissionBehavior

    from app.services.ai.runtime.agentscope.tools import AgentScopeNativeApprovalTool
    from app.services.ai.runtime.agentscope.workspace import (
        _WorkspaceFileAccessNativeTool,
    )

    class NativeGrep:
        name = "Grep"
        description = "Grep"
        input_schema = {"type": "object"}
        is_read_only = True

        async def __call__(self, **kwargs):
            raise AssertionError("denied workspace path must not invoke native Grep")

    workspace_root = tmp_path / "workspace"
    workspace_root.mkdir()
    wrapped = _WorkspaceFileAccessNativeTool(
        NativeGrep(),
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        workspace_root=str(workspace_root),
    )
    approval_tool = AgentScopeNativeApprovalTool(
        wrapped,
        approval_mode="allow",
        permission_scope="read",
    )
    denied_input = {"pattern": "needle", "path": "/", "output_mode": "content"}

    assert await wrapped.check_read_only(denied_input) is False
    decision = await approval_tool.check_permissions(denied_input, None)

    assert decision.behavior == PermissionBehavior.DENY
    assert decision.decision_reason == "workspace_path_access_denied"
    assert "文件访问被拒绝" in decision.message


@pytest.mark.asyncio
async def test_workspace_missing_file_tool_argument_reaches_tool_validation(tmp_path):
    from agentscope.permission import PermissionBehavior

    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.tools import AgentScopeNativeApprovalTool

    class NativeRead:
        name = "Read"
        description = "Read"
        input_schema = {"type": "object"}
        is_read_only = True
        called = False

        async def __call__(self, **kwargs):
            self.called = True
            return "unexpected"

    native = NativeRead()
    wrapped = workspace_module._WorkspaceFileAccessNativeTool(
        native,
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        workspace_root=str(tmp_path / "workspace"),
    )
    approval_tool = AgentScopeNativeApprovalTool(
        wrapped,
        approval_mode="allow",
        permission_scope="read",
    )

    wrapped.check_path_access({})
    decision = await approval_tool.check_permissions({}, None)
    result = await approval_tool()

    assert decision.behavior == PermissionBehavior.ALLOW
    assert result.state.name == "ERROR"
    assert "file_path" in result.content[0].text
    assert native.called is False


@pytest.mark.asyncio
async def test_host_file_tools_scan_only_direct_root_help_markdown(tmp_path, monkeypatch):
    from agentscope.message import ToolResultState

    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.workspace import _WorkspaceFileAccessNativeTool

    service_root = tmp_path / "service"
    module_path = service_root / "app" / "utils" / "fs_access.py"
    module_path.parent.mkdir(parents=True)
    help_file = service_root / "README.md"
    nested_secret = service_root / "config" / "secret.md"
    help_file.write_text("platform help needle", encoding="utf-8")
    nested_secret.parent.mkdir()
    nested_secret.write_text("private nested needle", encoding="utf-8")

    base = tmp_path / "data"
    own_root = base / "agent_workspaces" / "alice__1"
    base.mkdir()
    own_root.mkdir(parents=True)
    monkeypatch.setattr("app.utils.fs_access.__file__", str(module_path))
    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(base / "agent_workspaces"),
    )

    class NativeFileTool:
        is_read_only = True
        name = "Grep"

        async def __call__(self, **kwargs):
            raise AssertionError(f"native tool must not scan the service root: {kwargs}")

    wrapped = _WorkspaceFileAccessNativeTool(
        NativeFileTool(),
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        workspace_root=str(own_root),
    )

    result = await wrapped(
        pattern="needle",
        path=str(service_root),
        glob="*.md",
        output_mode="content",
    )
    assert result.state == ToolResultState.SUCCESS
    assert str(help_file) in result.content[0].text
    assert str(nested_secret) not in result.content[0].text

    result_without_glob = await wrapped(
        pattern="needle",
        path=str(service_root),
        output_mode="content",
    )
    assert str(help_file) in result_without_glob.content[0].text
    assert str(nested_secret) not in result_without_glob.content[0].text

    with pytest.raises(PermissionError, match="禁止递归扫描服务目录"):
        await wrapped(
            pattern="needle",
            path=str(service_root),
            glob="**/*.md",
            output_mode="content",
        )

    class NativeGlobTool:
        is_read_only = True
        name = "Glob"

        async def __call__(self, **kwargs):
            raise AssertionError(f"native tool must not scan the service root: {kwargs}")

    glob_wrapped = _WorkspaceFileAccessNativeTool(
        NativeGlobTool(),
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        workspace_root=str(own_root),
    )
    glob_result = await glob_wrapped(pattern="*.md", path=str(service_root))
    assert glob_result.state == ToolResultState.SUCCESS
    assert glob_result.content[0].text == str(help_file)

    with pytest.raises(PermissionError, match="禁止递归扫描服务目录"):
        await glob_wrapped(pattern="**/*.md", path=str(service_root))

    class NativeReadTool:
        is_read_only = True
        name = "Read"

        async def __call__(self, **kwargs):
            return help_file.read_text(encoding="utf-8")

    read_wrapped = _WorkspaceFileAccessNativeTool(
        NativeReadTool(),
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        workspace_root=str(own_root),
    )
    read_result = await read_wrapped(file_path=str(help_file))
    assert read_result == "platform help needle"

    class NativeWriteTool:
        is_read_only = False
        name = "Write"

        async def __call__(self, **kwargs):
            raise AssertionError("root help files must remain read-only")

    write_wrapped = _WorkspaceFileAccessNativeTool(
        NativeWriteTool(),
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        workspace_root=str(own_root),
    )
    with pytest.raises(PermissionError, match="文件访问被拒绝"):
        await write_wrapped(file_path=str(help_file), content="overwrite")

    assert workspace_module._is_public_runtime_help_scan(
        "Grep", {"path": str(service_root), "glob": "*.md"}
    )


def test_docker_workspace_path_mapping_uses_one_logical_root_and_rejects_escape():
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    host_root = "/srv/agent_workspaces/alice__1"

    mapped = workspace_module._map_docker_workspace_tool_input(
        "Read",
        {"file_path": "/workspace/sessions/conversation-1/report.md"},
        host_root,
    )
    assert mapped["file_path"] == (
        "/srv/agent_workspaces/alice__1/sessions/conversation-1/report.md"
    )

    relative = workspace_module._map_docker_workspace_tool_input(
        "Write",
        {"file_path": "docs/report.md"},
        host_root,
    )
    assert relative["file_path"] == "/srv/agent_workspaces/alice__1/docs/report.md"

    with pytest.raises(ValueError, match="escapes Docker workspace"):
        workspace_module._map_docker_workspace_tool_input(
            "Read",
            {"file_path": "/workspace/../other-user/secret.txt"},
            host_root,
        )


def test_docker_workspace_path_mapping_prefers_child_mounts():
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    host_root = "/srv/agent_workspaces/alice__1"
    backend_docs = "/app/data/docs"

    mapped = workspace_module._map_docker_workspace_path(
        "/workspace/public/docs/FAQ.md",
        host_root,
        mount_mappings=[
            ("/workspace", host_root, "rw"),
            ("/workspace/public/docs", backend_docs, "ro"),
        ],
    )

    assert mapped == "/app/data/docs/FAQ.md"


def test_docker_workspace_path_mapping_rejects_container_only_mount():
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    with pytest.raises(ValueError, match="container-only"):
        workspace_module._map_docker_workspace_path(
            "/workspace/skills/platform/SKILL.md",
            "/srv/agent_workspaces/alice__1",
            mount_mappings=[
                ("/workspace", "/srv/agent_workspaces/alice__1", "rw"),
                ("/workspace/skills", None, "rw"),
            ],
        )


def test_docker_workspace_path_rejects_daemon_host_physical_path_with_namespace_hint():
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    with pytest.raises(ValueError, match="只接受 /workspace"):
        workspace_module._map_docker_workspace_path(
            "/root/workspace/github/yunshu-ai-agent-platform/data/agent_workspaces/alice__1/docs/report.md",
            "/srv/agent_workspaces/alice__1",
        )


def test_docker_file_tool_mount_mapping_has_public_docs_before_user_root(
    tmp_path,
    monkeypatch,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    backend_data = tmp_path / "backend-data"
    backend_docs = backend_data / "docs"
    backend_skills = backend_data / "skills"
    backend_docs.mkdir(parents=True)
    backend_skills.mkdir(parents=True)
    monkeypatch.setattr(
        "app.utils.fs_paths.get_data_base_dir",
        lambda: str(backend_data),
    )
    monkeypatch.setattr(
        "app.utils.fs_access.get_platform_skills_root",
        lambda: str(backend_skills),
    )

    mappings = workspace_module._build_sandbox_file_tool_mount_mappings(
        str(tmp_path / "user")
    )

    assert mappings == [
        ("/workspace/public/docs", str(backend_docs), "ro"),
        ("/workspace/personal-skills", str(tmp_path / "user" / "skills"), "ro"),
        ("/workspace/skills", None, "ro"),
        ("/workspace", str(tmp_path / "user"), "rw"),
    ]


def test_docker_file_tool_mount_mapping_marks_unmounted_children_container_only(
    tmp_path,
    monkeypatch,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    backend_data = tmp_path / "backend-data"
    (backend_data / "docs").mkdir(parents=True)
    monkeypatch.setattr(
        "app.utils.fs_paths.get_data_base_dir",
        lambda: str(backend_data),
    )
    monkeypatch.setattr(
        "app.utils.fs_access.get_platform_skills_root",
        lambda: None,
    )

    mappings = workspace_module._build_sandbox_file_tool_mount_mappings(
        str(tmp_path / "user"),
        public_docs_mounted=False,
    )

    assert mappings == [
        ("/workspace/public/docs", None, "ro"),
        ("/workspace/personal-skills", str(tmp_path / "user" / "skills"), "ro"),
        ("/workspace/skills", None, "ro"),
        ("/workspace", str(tmp_path / "user"), "rw"),
    ]


def test_personal_skills_sandbox_path_maps_back_to_the_workspace_source(tmp_path):
    """沙箱里的 /workspace/personal-skills 就是宿主 skills/。

    Bash 里拿到的脚本路径必须能原样交给 Read/Grep（agent 两种工具混用时不再需要换算）。
    """
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    host_workdir = tmp_path / "alice__1"
    mappings = workspace_module._build_sandbox_file_tool_mount_mappings(str(host_workdir))

    resolved = workspace_module._map_docker_workspace_path(
        "/workspace/personal-skills/network-connectivity-checker/check_connectivity.sh",
        str(host_workdir),
        mount_mappings=mappings,
    )

    assert resolved == str(
        host_workdir
        / "skills"
        / "network-connectivity-checker"
        / "check_connectivity.sh"
    )


def test_runtime_skills_sandbox_path_stays_container_only(tmp_path):
    """合并副本 /workspace/skills 仍是容器专用：它不等于宿主的 skills/ 源目录，不能当真实路径用。"""
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    host_workdir = tmp_path / "alice__1"
    mappings = workspace_module._build_sandbox_file_tool_mount_mappings(str(host_workdir))

    with pytest.raises(ValueError, match="container-only"):
        workspace_module._map_docker_workspace_path(
            "/workspace/skills/.seed/demo/SKILL.md",
            str(host_workdir),
            mount_mappings=mappings,
        )


def _make_public_skill(root, dirname, *, name=None, body="v1"):
    """造一个最小公共技能（带合规 frontmatter），用于指纹与同步用例。"""
    skill_dir = root / dirname
    skill_dir.mkdir(parents=True, exist_ok=True)
    front = f"name: {name}\n" if name else ""
    (skill_dir / "SKILL.md").write_text(
        f"---\n{front}description: demo\n---\nbody {body}\n",
        encoding="utf-8",
    )
    return skill_dir


def test_public_skills_fingerprint_tracks_content_changes(tmp_path, monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    public = tmp_path / "public-skills"
    _make_public_skill(public, "alpha")
    monkeypatch.setattr(
        "app.utils.fs_access.get_platform_skills_root", lambda: str(public)
    )

    first = workspace_module._platform_public_skills_fingerprint()
    assert first
    assert workspace_module._platform_public_skills_fingerprint() == first

    # 同路径下内容变化（改 SKILL.md / 改脚本）也要被发现——这是最常见的更新形态
    (public / "alpha" / "SKILL.md").write_text(
        "---\ndescription: demo\n---\nbody v2 is longer\n",
        encoding="utf-8",
    )
    changed = workspace_module._platform_public_skills_fingerprint()
    assert changed != first

    # 技能自带脚本的变化同样要触发失效：沙箱里执行的就是这些文件
    scripts = public / "alpha" / "scripts"
    scripts.mkdir()
    (scripts / "run.sh").write_text("#!/bin/sh\necho v1\n", encoding="utf-8")
    with_script = workspace_module._platform_public_skills_fingerprint()
    assert with_script != changed

    (scripts / "run.sh").write_text("#!/bin/sh\necho v2 longer\n", encoding="utf-8")
    assert workspace_module._platform_public_skills_fingerprint() != with_script

    _make_public_skill(public, "beta")
    assert workspace_module._platform_public_skills_fingerprint() != with_script


def test_public_skills_fingerprint_is_none_without_a_skills_root(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)

    assert workspace_module._platform_public_skills_fingerprint() is None


def test_public_skill_directory_names_exclude_frontmatter_name(tmp_path, monkeypatch):
    """只认源目录 basename：frontmatter ``name`` 是 agent 自建技能的目录名。

    AgentScope 打包 seed 用 ``arcname=basename(abspath(path))``（``_setup_skills``），
    只有通过它自己的技能 API 新建的技能才按 frontmatter name 的 sanitize 结果命名。
    把 frontmatter name 当成「公共技能目录名」，会让同名自建技能在公共技能被删/被禁时
    被当作残留清理掉。
    """
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    public = tmp_path / "public-skills"
    _make_public_skill(public, "weather-query", name="天气查询与出行建议助手")
    monkeypatch.setattr(
        "app.utils.fs_access.get_platform_skills_root", lambda: str(public)
    )

    names = workspace_module._public_skill_directory_names()

    assert names == {"weather-query"}


def test_public_skill_directory_names_ignore_dirs_without_skill_md(
    tmp_path, monkeypatch
):
    """没有 SKILL.md 的目录不是技能：清理时不能据此判定残留。"""
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    public = tmp_path / "public-skills"
    _make_public_skill(public, "alpha")
    (public / "not-a-skill").mkdir()
    (public / ".hidden").mkdir()
    monkeypatch.setattr(
        "app.utils.fs_access.get_platform_skills_root", lambda: str(public)
    )

    assert workspace_module._public_skill_directory_names() == {"alpha"}


def test_stale_sandbox_skill_seed_is_invalidated_when_public_skills_change(
    tmp_path, monkeypatch
):
    """公共技能库变了就作废 seed 模板，让下一次 initialize 重新打包。"""
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    public = tmp_path / "public-skills"
    _make_public_skill(public, "alpha", name="alpha")
    monkeypatch.setattr(
        "app.utils.fs_access.get_platform_skills_root", lambda: str(public)
    )

    host_workdir = tmp_path / "alice__1"
    seed_dir = (
        host_workdir
        / "sandbox"
        / "skills"
        / workspace_module.SANDBOX_SKILL_SEED_DIR_NAME
    )
    (seed_dir / "alpha").mkdir(parents=True)
    (seed_dir / "alpha" / "SKILL.md").write_text("old", encoding="utf-8")

    # 没有指纹（老部署首次升级）同样算过期：历史快照一次性对齐当前技能库
    invalidated, fingerprint = workspace_module._invalidate_stale_sandbox_skill_seed(
        str(host_workdir)
    )
    assert invalidated is True
    assert fingerprint == workspace_module._platform_public_skills_fingerprint()
    assert not seed_dir.exists()

    # 只有 seed 真的非空才记指纹
    (seed_dir / "alpha").mkdir(parents=True)
    (seed_dir / "alpha" / "SKILL.md").write_text("new", encoding="utf-8")
    workspace_module._commit_sandbox_skills_fingerprint(str(host_workdir), fingerprint)
    assert (
        workspace_module._read_sandbox_skills_fingerprint(str(host_workdir))
        == fingerprint
    )

    assert (
        workspace_module._invalidate_stale_sandbox_skill_seed(str(host_workdir))[0]
        is False
    )
    assert seed_dir.exists()

    _make_public_skill(public, "beta", name="beta")
    assert (
        workspace_module._invalidate_stale_sandbox_skill_seed(str(host_workdir))[0]
        is True
    )
    assert not seed_dir.exists()


def test_seed_fingerprint_is_not_committed_when_the_seed_is_empty(
    tmp_path, monkeypatch
):
    """打包失败（seed 不存在/为空）时不能记指纹，否则会被当成「已是最新」永久跳过。"""
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    public = tmp_path / "public-skills"
    _make_public_skill(public, "alpha", name="alpha")
    monkeypatch.setattr(
        "app.utils.fs_access.get_platform_skills_root", lambda: str(public)
    )

    host_workdir = tmp_path / "alice__1"
    host_workdir.mkdir(parents=True)

    workspace_module._commit_sandbox_skills_fingerprint(
        str(host_workdir),
        workspace_module._platform_public_skills_fingerprint(),
    )

    assert workspace_module._read_sandbox_skills_fingerprint(str(host_workdir)) is None


def test_partition_sync_refreshes_public_skills_and_keeps_agent_own_skills(
    tmp_path, monkeypatch
):
    """已装备的分区跟着新 seed 走：公共技能覆盖、被禁用的残留清掉、agent 自建技能保留。"""
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    public = tmp_path / "public-skills"
    _make_public_skill(public, "alpha", name="alpha")
    _make_public_skill(public, "beta", name="beta")
    monkeypatch.setattr(
        "app.utils.fs_access.get_platform_skills_root", lambda: str(public)
    )

    host_workdir = tmp_path / "alice__1"
    skills_dir = host_workdir / "sandbox" / "skills"
    seed_dir = skills_dir / workspace_module.SANDBOX_SKILL_SEED_DIR_NAME
    partition = skills_dir / "default"
    # 新 seed 只有 alpha（beta 已被禁用/移出，不在包里）
    (seed_dir / "alpha").mkdir(parents=True)
    (seed_dir / "alpha" / "SKILL.md").write_text("alpha v2", encoding="utf-8")
    # 旧分区：alpha 旧副本 + beta 禁用残留 + agent 自建技能
    for name in ("alpha", "beta", "agent-own-skill"):
        (partition / name).mkdir(parents=True)
        (partition / name / "SKILL.md").write_text("old", encoding="utf-8")

    synced, failed = workspace_module._sync_public_skills_into_sandbox_partitions(
        str(host_workdir)
    )

    assert synced == 2  # alpha 覆盖 + beta 清理
    assert failed == []
    assert sorted(item.name for item in partition.iterdir()) == [
        "agent-own-skill",
        "alpha",
    ]
    assert (partition / "alpha" / "SKILL.md").read_text(encoding="utf-8") == "alpha v2"
    assert (
        partition / "agent-own-skill" / "SKILL.md"
    ).read_text(encoding="utf-8") == "old"


def test_partition_sync_is_a_noop_without_a_seed(tmp_path, monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    public = tmp_path / "public-skills"
    _make_public_skill(public, "alpha", name="alpha")
    monkeypatch.setattr(
        "app.utils.fs_access.get_platform_skills_root", lambda: str(public)
    )

    host_workdir = tmp_path / "alice__1"
    partition = host_workdir / "sandbox" / "skills" / "default"
    partition.mkdir(parents=True)

    assert workspace_module._sync_public_skills_into_sandbox_partitions(
        str(host_workdir)
    ) == (0, [])


def test_docker_file_tool_mapping_allows_authorized_public_doc_symlink(tmp_path):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    backend_docs = tmp_path / "data" / "docs"
    service_root = tmp_path / "service"
    backend_docs.mkdir(parents=True)
    service_root.mkdir()
    (service_root / "FAQ.md").write_text("help", encoding="utf-8")
    (backend_docs / "FAQ.md").symlink_to(service_root / "FAQ.md")

    mapped = workspace_module._map_docker_workspace_path(
        "/workspace/public/docs/FAQ.md",
        str(tmp_path / "user"),
        mount_mappings=[
            ("/workspace/public/docs", str(backend_docs), "ro"),
            ("/workspace", str(tmp_path / "user"), "rw"),
        ],
    )

    assert mapped == str(backend_docs / "FAQ.md")


def test_docker_glob_absolute_pattern_maps_to_child_mount(tmp_path):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    mapped = workspace_module._map_docker_workspace_tool_input(
        "Glob",
        {"pattern": "/workspace/public/docs/*.md"},
        str(tmp_path / "user"),
        mount_mappings=[
            ("/workspace/public/docs", str(tmp_path / "data" / "docs"), "ro"),
            ("/workspace", str(tmp_path / "user"), "rw"),
        ],
    )

    assert mapped["path"] == str(tmp_path / "data" / "docs")
    assert mapped["pattern"] == "*.md"


def test_docker_workspace_results_keep_real_user_workspace_paths():
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    host_root = "/srv/agent_workspaces/alice__1"
    result = f"saved: {host_root}/docs/report.md"

    assert workspace_module._logicalize_docker_workspace_result(result, host_root) == result


@pytest.mark.asyncio
async def test_docker_workspace_file_tools_translate_workspace_paths_to_user_root(
    monkeypatch,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: "/srv")
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: "/srv")
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: "/srv/agent_workspaces",
    )

    calls = []

    class FakeRead:
        name = "Read"
        description = "read"
        input_schema = {"type": "object", "properties": {}}
        is_read_only = True

        async def __call__(self, **kwargs):
            calls.append(kwargs)
            return "read-ok"

    class FakeLocalWorkspace:
        workdir = "/srv/agent_workspaces/alice__1/sessions/conversation-1"
        workspace_user_root = "/srv/agent_workspaces/alice__1"

        async def list_tools(self):
            return [FakeRead()]

    class FakeDockerSandbox:
        _platform_sandbox_policy = "docker"

    async def fake_call(**kwargs):
        return kwargs

    spec = RuntimeToolSpec(
        name="Read",
        description="read",
        parameters_schema={"type": "object", "properties": {}},
        source_type="system",
        callable=fake_call,
        native_tool=type("FakeNativeRead", (), {"name": "Read"})(),
        permission_scope="read",
    )

    bound = await workspace_module.bind_configured_tools_to_workspace(
        (FakeDockerSandbox(), FakeLocalWorkspace()),
        [spec],
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
    )

    assert await bound[0].callable(
        file_path="/workspace/sessions/conversation-1/report.md",
    ) == "read-ok"
    assert calls == [
        {
            "file_path": (
                "/srv/agent_workspaces/alice__1/sessions/conversation-1/report.md"
            ),
        },
    ]


@pytest.mark.asyncio
async def test_bound_docker_file_tool_maps_public_docs_to_backend_path(
    tmp_path,
    monkeypatch,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    base = tmp_path / "data"
    public_root = base / "docs"
    own_root = base / "agent_workspaces" / "alice__1"
    public_root.mkdir(parents=True)
    own_root.mkdir(parents=True)
    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(base / "agent_workspaces"),
    )

    calls = []

    class FakeRead:
        name = "Read"
        description = "read"
        input_schema = {"type": "object", "properties": {}}
        is_read_only = True

        async def __call__(self, **kwargs):
            calls.append(kwargs)
            return "read-ok"

    class FakeLocalWorkspace:
        workdir = str(own_root / "sessions" / "conversation-1")
        workspace_user_root = str(own_root)

        async def list_tools(self):
            return [FakeRead()]

    class FakeDockerSandbox:
        _platform_sandbox_policy = "docker"
        _platform_sandbox_file_tool_mount_mappings = [
            ("/workspace/public/docs", str(public_root), "ro"),
            ("/workspace", str(own_root), "rw"),
        ]

    spec = RuntimeToolSpec(
        name="Read",
        description="read",
        parameters_schema={"type": "object", "properties": {}},
        source_type="system",
        callable=lambda **kwargs: kwargs,
        permission_scope="read",
        native_tool=FakeRead(),
    )

    bound = await workspace_module.bind_configured_tools_to_workspace(
        (FakeDockerSandbox(), FakeLocalWorkspace()),
        [spec],
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
    )

    assert await bound[0].callable(
        file_path="/workspace/public/docs/FAQ.md",
    ) == "read-ok"
    assert calls == [{"file_path": str(public_root / "FAQ.md")}]


@pytest.mark.asyncio
async def test_host_file_tools_enforce_public_and_private_read_boundary(tmp_path, monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    base = tmp_path / "data"
    public_root = base / "docs"
    own_root = base / "agent_workspaces" / "alice__1"
    other_root = base / "agent_workspaces" / "bob__2"
    private_root = base / "private"
    external_workspace_root = tmp_path / "legacy" / "agent_workspaces" / "alice__1"
    for directory in (
        public_root,
        own_root,
        other_root,
        private_root,
        external_workspace_root,
    ):
        directory.mkdir(parents=True)

    project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
    for name in ("FAQ.md", "README.md"):
        os.symlink(os.path.join(project_root, name), public_root / name)
    os.symlink(
        os.path.join(project_root, "docker", "README.md"),
        public_root / "docker-readme.md",
    )

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(base / "agent_workspaces"),
    )

    calls: list[tuple[str, dict[str, str]]] = []

    class FakeFileTool:
        is_read_only = True

        def __init__(self, name: str):
            self.name = name
            self.description = name
            self.input_schema = {"type": "object", "properties": {}}

        async def __call__(self, **kwargs):
            calls.append((self.name, kwargs))
            return "ok"

    class FakeLocalWorkspace:
        workdir = str(own_root / "sessions" / "conversation-1")
        workspace_user_root = str(own_root)

        async def list_tools(self):
            return [FakeFileTool(name) for name in ("Read", "Glob", "Grep")]

    specs = [
        RuntimeToolSpec(
            name=name,
            description=name,
            parameters_schema={"type": "object", "properties": {}},
            source_type="system",
            callable=lambda **kwargs: kwargs,
            permission_scope="read",
            native_tool=FakeFileTool(name),
        )
        for name in ("Read", "Glob", "Grep")
    ]

    bound = await workspace_module.bind_configured_tools_to_workspace(
        (None, FakeLocalWorkspace()),
        specs,
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
    )
    by_name = {spec.name: spec for spec in bound}

    await by_name["Read"].callable(file_path=str(own_root / "own.txt"))
    await by_name["Read"].callable(file_path=str(public_root / "manual.md"))
    await by_name["Read"].callable(file_path=str(public_root / "FAQ.md"))
    await by_name["Glob"].callable(pattern="**/*", path=str(own_root))
    await by_name["Grep"].callable(pattern="secret", path=str(public_root))
    await by_name["Glob"].callable(pattern="**/*")
    await by_name["Grep"].callable(pattern="secret")

    for name, kwargs in (
        ("Read", {"file_path": str(other_root / "secret.txt")}),
        ("Glob", {"pattern": "**/*", "path": str(other_root)}),
        ("Grep", {"pattern": "secret", "path": str(private_root)}),
        ("Grep", {"pattern": "secret", "path": str(external_workspace_root)}),
        ("Read", {"file_path": str(public_root / "docker-readme.md")}),
    ):
        with pytest.raises(PermissionError, match="文件访问被拒绝"):
            await by_name[name].callable(**kwargs)

    assert [name for name, _kwargs in calls] == [
        "Read",
        "Read",
        "Read",
        "Glob",
        "Grep",
        "Glob",
        "Grep",
    ]
    assert calls[-2][1]["path"] == str(own_root)
    assert calls[-1][1]["path"] == str(own_root)


@pytest.mark.asyncio
async def test_host_file_tools_allow_writes_only_in_private_workspace(tmp_path, monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    base = tmp_path / "data"
    public_root = base / "docs"
    own_root = base / "agent_workspaces" / "alice__1"
    other_root = base / "agent_workspaces" / "bob__2"
    for directory in (public_root, own_root, other_root):
        directory.mkdir(parents=True)

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(base / "agent_workspaces"),
    )

    calls: list[tuple[str, dict[str, str]]] = []

    class FakeFileTool:
        is_read_only = False

        def __init__(self, name: str):
            self.name = name
            self.description = name
            self.input_schema = {"type": "object", "properties": {}}

        async def __call__(self, **kwargs):
            calls.append((self.name, kwargs))
            return "ok"

    class FakeLocalWorkspace:
        workdir = str(own_root / "sessions" / "conversation-1")
        workspace_user_root = str(own_root)

        async def list_tools(self):
            return [FakeFileTool(name) for name in ("Write", "Edit")]

    specs = [
        RuntimeToolSpec(
            name=name,
            description=name,
            parameters_schema={"type": "object", "properties": {}},
            source_type="system",
            callable=lambda **kwargs: kwargs,
            permission_scope="write",
            native_tool=FakeFileTool(name),
        )
        for name in ("Write", "Edit")
    ]
    user_info = {"user_id": 1, "user_name": "alice", "role": "user"}
    bound = await workspace_module.bind_configured_tools_to_workspace(
        (None, FakeLocalWorkspace()),
        specs,
        user_info=user_info,
    )
    by_name = {spec.name: spec for spec in bound}

    await by_name["Write"].callable(file_path=str(own_root / "new.txt"), content="ok")
    await by_name["Edit"].callable(
        file_path=str(own_root / "existing.txt"),
        old_string="old",
        new_string="new",
    )

    for name, kwargs in (
        (
            "Write",
            {"file_path": str(public_root / "manual.md"), "content": "bad"},
        ),
        (
            "Edit",
            {
                "file_path": str(other_root / "secret.txt"),
                "old_string": "old",
                "new_string": "new",
            },
        ),
    ):
        with pytest.raises(PermissionError, match="文件访问被拒绝"):
            await by_name[name].callable(**kwargs)

    assert [name for name, _kwargs in calls] == ["Write", "Edit"]


@pytest.mark.asyncio
async def test_docker_workspace_file_tools_authorize_after_logical_path_mapping(
    tmp_path,
    monkeypatch,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    base = tmp_path / "data"
    public_root = base / "docs"
    own_root = base / "agent_workspaces" / "alice__1"
    other_root = base / "agent_workspaces" / "bob__2"
    public_root.mkdir(parents=True)
    own_root.mkdir(parents=True)
    other_root.mkdir(parents=True)

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(base / "agent_workspaces"),
    )

    calls: list[dict[str, str]] = []

    class FakeRead:
        name = "Read"
        description = "Read"
        input_schema = {"type": "object", "properties": {}}
        is_read_only = True

        async def __call__(self, **kwargs):
            calls.append(kwargs)
            return "ok"

    class FakeLocalWorkspace:
        workdir = str(own_root / "sessions" / "conversation-1")
        workspace_user_root = str(own_root)

        async def list_tools(self):
            return [FakeRead()]

    class FakeDockerSandbox:
        _platform_sandbox_policy = "docker"

    spec = RuntimeToolSpec(
        name="Read",
        description="Read",
        parameters_schema={"type": "object", "properties": {}},
        source_type="system",
        callable=lambda **kwargs: kwargs,
        permission_scope="read",
        native_tool=FakeRead(),
    )
    bound = await workspace_module.bind_configured_tools_to_workspace(
        (FakeDockerSandbox(), FakeLocalWorkspace()),
        [spec],
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
    )

    await bound[0].callable(file_path="/workspace/sessions/conversation-1/report.md")
    await bound[0].callable(file_path=str(public_root / "manual.md"))
    with pytest.raises(PermissionError, match="文件访问被拒绝"):
        await bound[0].callable(
            file_path=str(other_root / "secret.txt"),
        )

    assert calls == [
        {
            "file_path": str(own_root / "sessions" / "conversation-1" / "report.md"),
        },
        {"file_path": str(public_root / "manual.md")},
    ]


@pytest.mark.asyncio
async def test_bind_file_tools_fails_closed_without_host_workspace():
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    spec = RuntimeToolSpec(
        name="Read",
        description="Read",
        parameters_schema={"type": "object", "properties": {}},
        source_type="system",
        callable=lambda **kwargs: kwargs,
        permission_scope="read",
        native_tool=type("FakeNativeRead", (), {"name": "Read"})(),
    )

    with pytest.raises(PermissionError, match="文件访问被拒绝"):
        await workspace_module.bind_configured_tools_to_workspace(
            (None, None),
            [spec],
            user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        )


@pytest.mark.asyncio
async def test_native_approval_cannot_override_public_write_denial(tmp_path, monkeypatch):
    from agentscope.permission import PermissionBehavior

    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.tools import AgentScopeNativeApprovalTool

    base = tmp_path / "data"
    public_root = base / "docs"
    own_root = base / "agent_workspaces" / "alice__1"
    public_root.mkdir(parents=True)
    own_root.mkdir(parents=True)

    monkeypatch.setattr("app.utils.fs_access.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(base))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.default_workspace_root",
        lambda: str(base / "agent_workspaces"),
    )

    class FakeWrite:
        name = "Write"
        description = "Write"
        input_schema = {"type": "object", "properties": {}}
        is_read_only = False

        def __init__(self):
            self.calls = 0

        async def __call__(self, **kwargs):
            self.calls += 1
            return "written"

    native = FakeWrite()
    wrapped = workspace_module._WorkspaceFileAccessNativeTool(
        native,
        user_info={"user_id": 1, "user_name": "alice", "role": "user"},
        workspace_root=str(own_root),
    )
    tool = AgentScopeNativeApprovalTool(
        wrapped,
        approval_mode="allow",
        permission_scope="write",
    )
    public_input = {
        "file_path": str(public_root / "manual.md"),
        "content": "must-not-write",
    }

    decision = await tool.check_permissions(public_input, None)
    assert decision.behavior == PermissionBehavior.DENY
    assert decision.bypass_immune is True

    with pytest.raises(PermissionError, match="文件访问被拒绝"):
        await tool(**public_input)
    assert native.calls == 0


@pytest.mark.asyncio
async def test_docker_bash_defaults_to_the_current_session_logical_directory():
    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope.tools import RuntimeToolSpec

    calls = []

    class FakeMcpBash:
        name = "mcp__sandbox__bash"
        description = "sandbox bash"
        input_schema = {"type": "object", "properties": {}}
        is_read_only = False

        async def __call__(self, **kwargs):
            calls.append(kwargs)
            return "pwd-ok"

    class FakeClient:
        name = "sandbox"
        is_connected = True

        async def get_tool(self, name):
            assert name == "bash"
            return FakeMcpBash()

    class FakeDockerSandbox:
        _platform_sandbox_policy = "docker"

        async def list_mcps(self):
            return [FakeClient()]

    class FakeLocalWorkspace:
        workdir = "/srv/agent_workspaces/alice__1/sessions/conversation-1"
        workspace_user_root = "/srv/agent_workspaces/alice__1"

        async def list_tools(self):
            return []

    spec = RuntimeToolSpec(
        name="Bash",
        description="bash",
        parameters_schema={"type": "object", "properties": {}},
        source_type="system",
        callable=lambda **kwargs: kwargs,
        native_tool=type("FakeNativeBash", (), {"name": "Bash"})(),
        permission_scope="ask",
    )

    bound = await workspace_module.bind_configured_tools_to_workspace(
        (FakeDockerSandbox(), FakeLocalWorkspace()),
        [spec],
    )

    assert await bound[0].callable(command="pwd") == "pwd-ok"
    assert len(calls) == 1
    # 会话 cwd 包装照旧生效；命令被外层凭据包装挂了诊断前缀，原命令保留在最后一行。
    assert calls[0]["cwd"] == "sessions/conversation-1"
    assert calls[0]["command"].startswith("export NANZI_CREDENTIAL_STATUS=no-user-info;")
    assert calls[0]["command"].endswith("\npwd")


@pytest.mark.asyncio
async def test_docker_workspace_is_reused_per_user_and_isolated_between_users(
    tmp_path,
    monkeypatch,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    workspace_module.clear_workspace_cache()

    async def fake_root():
        return str(tmp_path)

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        fake_root,
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.discover_platform_skill_paths",
        lambda **kwargs: [],
    )

    class FakeSandbox:
        def __init__(self):
            self.closed = False

        async def close(self):
            self.closed = True

    class FakeLocalWorkspace:
        def __init__(self, **kwargs):
            self.workdir = kwargs["workdir"]

        async def initialize(self):
            return None

        async def close(self):
            return None

    created: list[FakeSandbox] = []

    async def fake_policy(_skill_paths, **kwargs):
        sandbox = FakeSandbox()
        created.append(sandbox)
        return sandbox

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._policy_docker_workspace",
        fake_policy,
    )
    monkeypatch.setattr("agentscope.workspace.LocalWorkspace", FakeLocalWorkspace)

    async def fake_config_get(key, default=None):
        return "docker" if key == "sandbox_policy" else default

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_config_get,
    )

    first = await workspace_module.get_local_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="c1",
    )
    second = await workspace_module.get_local_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="c2",
    )
    other_user = await workspace_module.get_local_workspace(
        user_id=2,
        user_name="bob",
        conversation_id="c3",
    )

    assert first is not None and second is not None and other_user is not None
    assert first[0] is second[0]
    assert first[0] is not other_user[0]
    assert len(created) == 2


@pytest.mark.asyncio
async def test_docker_workspace_closes_only_after_last_user_conversation_is_deleted(
    tmp_path,
    monkeypatch,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    workspace_module.clear_workspace_cache()

    async def fake_root():
        return str(tmp_path)

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        fake_root,
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.discover_platform_skill_paths",
        lambda **kwargs: [],
    )

    class FakeSandbox:
        def __init__(self):
            self.closed = False

        async def close(self):
            self.closed = True

    class FakeLocalWorkspace:
        def __init__(self, **kwargs):
            self.workdir = kwargs["workdir"]

        async def initialize(self):
            return None

        async def close(self):
            return None

    sandbox = FakeSandbox()

    async def fake_policy(_skill_paths, **kwargs):
        return sandbox

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._policy_docker_workspace",
        fake_policy,
    )
    monkeypatch.setattr("agentscope.workspace.LocalWorkspace", FakeLocalWorkspace)

    async def fake_config_get(key, default=None):
        return "docker" if key == "sandbox_policy" else default

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_config_get,
    )

    await workspace_module.get_local_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="c1",
    )
    await workspace_module.get_local_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="c2",
    )

    await workspace_module.delete_workspace_for_session(1, "c1", user_name="alice")
    assert sandbox.closed is False

    await workspace_module.delete_workspace_for_session(1, "c2", user_name="alice")
    assert sandbox.closed is True


@pytest.mark.asyncio
async def test_policy_docker_uses_stable_user_workspace_id_and_isolated_mount(
    monkeypatch,
    tmp_path,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    class FakeDockerWorkspace:
        instances = []

        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.__class__.instances.append(self)

        async def initialize(self):
            return None

    async def fake_config_get(key, default=None):
        if key == "sandbox_docker_host_workdir":
            raise AssertionError("Docker must not read the configurable host workdir")
        return default

    mcp_kwargs = {}

    monkeypatch.setattr("agentscope.workspace.DockerWorkspace", FakeDockerWorkspace)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace_container_mcp.build_container_tool_mcp",
        lambda **kwargs: mcp_kwargs.update(kwargs) or object(),
    )
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_config_get,
    )

    result = await workspace_module._policy_docker_workspace(
        [],
        workspace_id="alice__1",
        sandbox_user_key="alice__1",
        workspace_root=str(tmp_path),
    )

    kwargs = result.kwargs
    assert isinstance(result, FakeDockerWorkspace)
    # workspace_id 由调用方（_acquire_*）带技能集合令牌传入，policy 原样透传
    assert kwargs["workspace_id"] == "alice__1"
    assert kwargs["host_workdir"] == str(tmp_path / "alice__1")
    # 技能目录按技能集合令牌分片：空集合 → noskills 分片，不再与历史单份布局混用
    assert result._nanzi_extra_bind_mounts[0] == (
        workspace_module._sandbox_skills_dir(
            str(tmp_path / "alice__1"), workspace_module._skill_paths_cache_token([])
        ),
        "/workspace/skills",
        "rw",
    )
    assert mcp_kwargs == {}


def test_docker_workspace_mount_layout_mounts_personal_skills_read_only(tmp_path):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    host_workdir = tmp_path / "alice__1"
    public_docs_source = tmp_path / "host-data" / "docs"

    mounts = workspace_module._build_docker_workspace_mounts(
        str(host_workdir),
        str(public_docs_source),
    )

    assert workspace_module._sandbox_skills_dir(str(host_workdir)) == str(
        host_workdir / "sandbox" / "skills"
    )
    assert workspace_module._personal_skills_dir(str(host_workdir)) == str(
        host_workdir / "skills"
    )
    # 合并后的运行时技能快照与个人技能源目录是两个独立挂载：
    # 前者在 /workspace/skills（rw，AgentScope .seed），后者只读挂在 /workspace/personal-skills，
    # 让沙箱里的 Bash 能直接执行个人技能自带脚本，不必等 .seed 重建、也不必先搬运。
    assert mounts == [
        (str(host_workdir), "/workspace", "rw"),
        (
            str(host_workdir / "sandbox" / "skills"),
            "/workspace/skills",
            "rw",
        ),
        (
            str(host_workdir / "skills"),
            "/workspace/personal-skills",
            "ro",
        ),
        (str(public_docs_source), "/workspace/public/docs", "ro"),
    ]


def test_docker_public_docs_source_maps_to_host_data_dir_in_dood(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    monkeypatch.setenv("HOST_DATA_DIR", "/srv/nanzi-data")

    assert workspace_module._resolve_docker_host_data_path(
        "/app/data/docs",
    ) == "/srv/nanzi-data/docs"


@pytest.mark.asyncio
async def test_docker_workspace_adapter_adds_child_bind_mounts(tmp_path):
    from app.services.ai.runtime.agentscope.docker_workspace import (
        build_docker_workspace_with_extra_binds,
    )

    captured: dict[str, object] = {}

    class FakeContainer:
        async def start(self):
            return None

    class FakeContainers:
        async def create_or_replace(self, *, name, config):
            captured["name"] = name
            captured["config"] = config
            return FakeContainer()

    class FakeClient:
        containers = FakeContainers()

    class FakeDockerWorkspace:
        def __init__(self, **kwargs):
            self._client = FakeClient()
            self._image_tag = "python:3.11-slim"
            self.workspace_id = kwargs["workspace_id"]
            self.host_workdir = kwargs["host_workdir"]
            self.env = {}

    source = tmp_path / "sandbox" / "skills"
    source.mkdir(parents=True)
    workspace = build_docker_workspace_with_extra_binds(
        FakeDockerWorkspace,
        workspace_id="alice__1",
        host_workdir=str(tmp_path / "alice__1"),
        extra_bind_mounts=[
            (str(source), "/workspace/skills", "rw"),
            (str(tmp_path / "docs"), "/workspace/public/docs", "ro"),
        ],
    )

    await workspace._create_and_start_container()

    assert captured["name"] == "as_ws_alice__1"
    assert captured["config"]["HostConfig"]["Binds"] == [
        f"{tmp_path / 'alice__1'}:/workspace:rw",
        f"{source}:/workspace/skills:rw",
        f"{tmp_path / 'docs'}:/workspace/public/docs:ro",
    ]


@pytest.mark.asyncio
async def test_docker_workspace_adapter_applies_cgroup_limits(tmp_path):
    """沙箱容器必须带 cgroups 上限：不设限时一次死循环/内存爆破就能拖垮宿主机。"""
    from app.services.ai.runtime.agentscope.docker_workspace import (
        build_docker_workspace_with_extra_binds,
    )

    captured: dict[str, object] = {}

    class FakeContainer:
        async def start(self):
            return None

    class FakeContainers:
        async def create_or_replace(self, *, name, config):
            captured["config"] = config
            return FakeContainer()

    class FakeClient:
        containers = FakeContainers()

    class FakeDockerWorkspace:
        def __init__(self, **kwargs):
            self._client = FakeClient()
            self._image_tag = "python:3.11-slim"
            self.workspace_id = kwargs["workspace_id"]
            self.host_workdir = kwargs["host_workdir"]
            self.env = {}

    workspace = build_docker_workspace_with_extra_binds(
        FakeDockerWorkspace,
        workspace_id="alice__1",
        host_workdir=str(tmp_path / "alice__1"),
        extra_bind_mounts=[],
        resource_limits={
            "memory_bytes": 2 * 1024 * 1024 * 1024,
            "nano_cpus": 2 * 10**9,
            "pids_limit": 512,
        },
    )

    await workspace._create_and_start_container()

    host_config = captured["config"]["HostConfig"]
    assert host_config["Init"] is True
    assert host_config["Memory"] == 2 * 1024 * 1024 * 1024
    # swap 上限与内存一致：否则内存打满后会继续吃宿主机 swap，整机卡死。
    assert host_config["MemorySwap"] == 2 * 1024 * 1024 * 1024
    assert host_config["NanoCPUs"] == 2 * 10**9
    assert host_config["PidsLimit"] == 512


@pytest.mark.asyncio
async def test_docker_workspace_adapter_omits_zero_limits(tmp_path):
    """填 0 = 该维度显式不限制：不下发对应 HostConfig 键。"""
    from app.services.ai.runtime.agentscope.docker_workspace import (
        build_docker_workspace_with_extra_binds,
    )

    captured: dict[str, object] = {}

    class FakeContainer:
        async def start(self):
            return None

    class FakeContainers:
        async def create_or_replace(self, *, name, config):
            captured["config"] = config
            return FakeContainer()

    class FakeClient:
        containers = FakeContainers()

    class FakeDockerWorkspace:
        def __init__(self, **kwargs):
            self._client = FakeClient()
            self._image_tag = "python:3.11-slim"
            self.workspace_id = kwargs["workspace_id"]
            self.host_workdir = kwargs["host_workdir"]
            self.env = {}

    workspace = build_docker_workspace_with_extra_binds(
        FakeDockerWorkspace,
        workspace_id="alice__1",
        host_workdir=str(tmp_path / "alice__1"),
        extra_bind_mounts=[],
        resource_limits={"memory_bytes": 0, "nano_cpus": 0, "pids_limit": 0},
    )

    await workspace._create_and_start_container()

    host_config = captured["config"]["HostConfig"]
    assert "Memory" not in host_config
    assert "MemorySwap" not in host_config
    assert "NanoCPUs" not in host_config
    assert "PidsLimit" not in host_config


@pytest.mark.asyncio
async def test_docker_sandbox_resource_limits_parse_config(monkeypatch):
    """配置解析：空 → 默认值；0 → 该维度不限；非法 → 回退默认。"""
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    async def _config_get(key, default=None):
        return {
            "sandbox_docker_memory_limit_mb": "",
            "sandbox_docker_cpu_limit": "0",
            "sandbox_docker_pids_limit": "not-a-number",
        }.get(key, default)

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get", _config_get
    )

    limits = await workspace_module._resolve_docker_sandbox_resource_limits()

    # 空 = 沿用默认（2048MB），绝不能读成「不限」
    assert limits["memory_bytes"] == 2048 * 1024 * 1024
    # 0 = 显式放开该维度
    assert "nano_cpus" not in limits
    # 非法值 = 回退默认（512），而不是悄悄关掉保护
    assert limits["pids_limit"] == 512


def test_container_tool_mcp_uses_logical_workspace_path():
    from app.services.ai.runtime.agentscope.workspace_container_mcp import (
        K8S_GATEWAY_VENV_PYTHON,
        build_container_tool_mcp,
    )

    spec = build_container_tool_mcp().model_dump(mode="json")

    assert spec["mcp_config"]["cwd"] == "/workspace"
    assert spec["mcp_config"]["env"]["SANDBOX_WORKDIR"] == "/workspace"
    # 默认解释器保持 PATH 解析的 ``python``（Docker/E2B 网关 venv 已在 PATH 首位），
    # 避免回归破坏现有沙箱的 Bash MCP 启动。
    assert spec["mcp_config"]["command"] == "python"

    # Kubernetes 沙箱镜像的系统 python:3.11-slim 不带 mcp，必须固定使用网关
    # 虚拟环境解释器，否则沙箱网关内 Bash MCP 注册失败（HTTP 500）。
    k8s_spec = build_container_tool_mcp(
        interpreter=K8S_GATEWAY_VENV_PYTHON
    ).model_dump(mode="json")
    assert k8s_spec["mcp_config"]["command"] == K8S_GATEWAY_VENV_PYTHON
    assert k8s_spec["mcp_config"]["args"] == spec["mcp_config"]["args"]


@pytest.mark.asyncio
async def test_idle_docker_workspace_is_reaped_and_recreated_on_next_request(
    tmp_path,
    monkeypatch,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    workspace_module.clear_workspace_cache()

    async def fake_root():
        return str(tmp_path)

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        fake_root,
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.discover_platform_skill_paths",
        lambda **kwargs: [],
    )

    class FakeSandbox:
        def __init__(self):
            self.closed = False

        async def close(self):
            self.closed = True

    class FakeLocalWorkspace:
        def __init__(self, **kwargs):
            self.workdir = kwargs["workdir"]
            self.closed = False

        async def initialize(self):
            return None

        async def close(self):
            self.closed = True

    created: list[FakeSandbox] = []

    async def fake_policy(_skill_paths, **kwargs):
        sandbox = FakeSandbox()
        created.append(sandbox)
        return sandbox

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._policy_docker_workspace",
        fake_policy,
    )
    monkeypatch.setattr("agentscope.workspace.LocalWorkspace", FakeLocalWorkspace)

    async def fake_config_get(key, default=None):
        return "docker" if key == "sandbox_policy" else default

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_config_get,
    )

    first = await workspace_module.get_local_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="c1",
    )
    assert first is not None
    cache_key = next(iter(workspace_module._docker_workspace_cache))
    workspace_module._docker_workspace_last_used[cache_key] = 0

    # 会话仍持有引用（refcount > 0）：阈值放宽到
    # DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER 倍，30 秒的空闲不该回收——
    # 心跳只覆盖工具执行期，Read/Grep/长思考期间活跃时间不动，按原阈值关容器会让
    # 正在跑的那次 Bash 直接吃 404。
    await workspace_module.reap_idle_docker_workspaces(
        idle_seconds=30,
        now=31,
    )

    assert created[0].closed is False
    assert workspace_module._docker_workspace_cache != {}

    # 超过放宽后的阈值才真正回收（兜底：避免「不删除会话就永不回收」的泄漏）。
    await workspace_module.reap_idle_docker_workspaces(
        idle_seconds=30,
        now=30 * workspace_module.DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER + 1,
    )

    assert created[0].closed is True
    assert workspace_module._docker_workspace_cache == {}
    assert workspace_module._workspace_cache == {}

    second = await workspace_module.get_local_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="c2",
    )
    assert second is not None
    assert second[0] is not first[0]
    assert len(created) == 2


@pytest.mark.asyncio
async def test_docker_workspace_reaper_can_start_and_stop():
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    workspace_module.clear_workspace_cache()
    task = workspace_module.start_docker_workspace_reaper(
        idle_seconds=30,
        interval_seconds=3600,
    )

    assert task.done() is False
    await workspace_module.stop_docker_workspace_reaper()
    assert task.done() is True


@pytest.mark.asyncio
async def test_ssh_close_closes_connected_mcps_and_removes_key(tmp_path):
    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    class FakeMcp:
        def __init__(self):
            self.closed = False

        async def close(self):
            self.closed = True

    workspace = SshWorkspace(host="remote.example.com")
    key_path = tmp_path / "ssh-key.pem"
    key_path.write_text("private-key", encoding="utf-8")
    workspace._local_key_path = str(key_path)
    password_path = tmp_path / "ssh-password"
    password_path.write_text("secret\n", encoding="utf-8")
    workspace._local_password_path = str(password_path)
    mcp = FakeMcp()
    workspace._mcps = [mcp]

    await workspace.close()

    assert mcp.closed is True
    assert workspace._mcps == []
    assert not key_path.exists()
    assert not password_path.exists()


@pytest.mark.asyncio
async def test_ssh_connect_test_executes_remote_probe_in_worker_thread(monkeypatch):
    from subprocess import CompletedProcess

    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    workspace = SshWorkspace(host="remote.example.com", auth_type="key")
    calls = []

    def fake_run(remote_args, *, timeout):
        calls.append((remote_args, timeout))
        return CompletedProcess(["ssh"], 0, b"dsh-ssh-ok\n", b"")

    monkeypatch.setattr(workspace, "_run_remote_sync", fake_run)

    assert await workspace._connect_test() == (True, "")
    assert calls == [((["echo", "dsh-ssh-ok"]), 45)]


@pytest.mark.asyncio
async def test_ssh_connect_test_reports_stderr_without_leaking_secrets(monkeypatch):
    """排查依据（host key / 认证被拒）必须回传，但凭据不得泄露。"""
    from subprocess import CompletedProcess

    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    workspace = SshWorkspace(host="remote.example.com", auth_type="key")

    def fake_run(remote_args, *, timeout):
        return CompletedProcess(
            ["ssh"],
            255,
            b"",
            b"Host key verification failed.\npassword=SuperSecret123",
        )

    monkeypatch.setattr(workspace, "_run_remote_sync", fake_run)

    reachable, reason = await workspace._connect_test()

    assert reachable is False
    assert "Host key verification failed" in reason
    assert "SuperSecret123" not in reason


@pytest.mark.asyncio
async def test_ssh_connect_test_reports_missing_cli(monkeypatch):
    """平台主机缺少 ssh/sshpass 时，必须指明缺的是哪个二进制而不是笼统报错。"""
    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    workspace = SshWorkspace(host="remote.example.com", auth_type="password")

    def fake_run(remote_args, *, timeout):
        raise FileNotFoundError(2, "No such file or directory", "sshpass")

    monkeypatch.setattr(workspace, "_run_remote_sync", fake_run)

    reachable, reason = await workspace._connect_test()

    assert reachable is False
    assert "sshpass" in reason
    assert "not available on the platform host" in reason


@pytest.mark.asyncio
async def test_ssh_initialize_error_carries_connect_failure_reason(monkeypatch):
    """initialize 的 RuntimeError 必须带上 ssh 的真实失败原因。"""
    from subprocess import CompletedProcess

    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    workspace = SshWorkspace(host="remote.example.com", auth_type="key")

    def fake_run(remote_args, *, timeout):
        return CompletedProcess(["ssh"], 255, b"", b"Permission denied (publickey).")

    monkeypatch.setattr(workspace, "_run_remote_sync", fake_run)

    with pytest.raises(RuntimeError) as excinfo:
        await workspace.initialize()

    message = str(excinfo.value)
    assert "cannot reach remote.example.com:22" in message
    assert "Permission denied (publickey)" in message


def test_ssh_remote_command_survives_a_real_shell_round_trip(tmp_path):
    """把引号化后的命令串交给真实 shell（等价远端 login shell）执行，载荷必须完整。

    回归锁：未经引号化时 ``ssh host python3 -c <多行程序>`` 会被远端 shell 按空白
    重新切分，python 只拿到 ``import`` 一个词，于是 ``SyntaxError: invalid syntax``
    （2026-09-22 线上 seed skills 全量失败即此因）。
    """
    import base64
    import subprocess as _subprocess

    from app.services.ai.runtime.agentscope.workspace_ssh import build_remote_command

    target = tmp_path / "sub dir" / "SKILL.md"
    py = (
        "import base64,sys,os;\n"
        f"p={str(target)!r};\n"
        "os.makedirs(os.path.dirname(p), exist_ok=True);\n"
        "open(p,'wb').write(base64.b64decode(sys.stdin.read()))\n"
    )
    payload = "# 技能\n含中文与 '引号' 和\n换行\n".encode()

    proc = _subprocess.run(
        ["bash", "-c", build_remote_command(["python3", "-c", py])],
        input=base64.b64encode(payload),
        capture_output=True,
    )

    assert proc.returncode == 0, proc.stderr
    assert target.read_bytes() == payload


def test_ssh_login_shell_snippet_keeps_working_directory(tmp_path):
    """``bash -lc`` 片段必须整体送达，``cd`` 才真正生效。

    回归锁：未经引号化时远端只把 ``cd`` 当作 ``-c`` 的实参，用户命令实际在远端
    HOME 目录执行（而不是 remote_workdir）。
    """
    import subprocess as _subprocess

    from app.services.ai.runtime.agentscope.workspace_ssh import build_remote_command

    snippet = f"cd {tmp_path} && pwd && echo 'a b'"
    proc = _subprocess.run(
        ["bash", "-c", build_remote_command(["bash", "-lc", snippet])],
        capture_output=True,
        text=True,
    )

    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == [str(tmp_path), "a b"]


@pytest.mark.asyncio
async def test_ssh_write_uses_one_connection_and_preserves_payload(monkeypatch):
    """``_write`` 只需一次 ssh 往返，且多行 python 程序必须作为单个参数送达。"""
    import base64
    import shlex as _shlex
    from subprocess import CompletedProcess

    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    workspace = SshWorkspace(host="remote.example.com", auth_type="key")
    calls = []

    def fake_run(remote_args, *, input_data=None, timeout=600):
        calls.append((remote_args, input_data))
        return CompletedProcess(["ssh"], 0, b"", b"")

    monkeypatch.setattr(workspace, "_run_remote_sync", fake_run)

    payload = "# 技能\n含中文与 '引号'\n".encode()
    await workspace._write("/workspace/skills/demo/SKILL.md", payload)

    assert len(calls) == 1, "不应再有额外的 mkdir 往返"
    remote_args, input_data = calls[0]
    assert remote_args[0] == "python3" and remote_args[1] == "-c"
    assert "os.makedirs" in remote_args[2] and "\n" in remote_args[2]
    # 远端 shell 拆分后仍是同一个参数（换行、引号不被破坏）
    assert _shlex.split(workspace._build_ssh_command(remote_args)[-1])[2] == remote_args[2]
    assert base64.b64decode(input_data.decode()).decode() == payload.decode()


@pytest.mark.asyncio
async def test_ssh_seed_skills_batches_all_skills_into_one_write(monkeypatch, tmp_path):
    """技能播种必须批量写入：每个技能一次 ssh 往返会击穿 60s prewarm 预算。"""
    import base64
    import json

    from subprocess import CompletedProcess

    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    skills = []
    for name in ("alpha", "beta"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "SKILL.md").write_text(f"# {name}\n", encoding="utf-8")
        skills.append(str(directory))

    workspace = SshWorkspace(host="remote.example.com", auth_type="key", skill_paths=skills)
    calls = []

    def fake_run(remote_args, *, input_data=None, timeout=600):
        calls.append((remote_args, input_data))
        if remote_args[0] == "bash":
            return CompletedProcess(["ssh"], 0, b"", b"")
        return CompletedProcess(["ssh"], 0, b'{"written": 2, "errors": {}}', b"")

    monkeypatch.setattr(workspace, "_run_remote_sync", fake_run)

    await workspace._seed_skills()

    assert len(calls) == 2, "应为 1 次目录探测 + 1 次批量写入"
    batch_args, batch_input = calls[1]
    assert batch_args[:2] == ["python3", "-c"]
    manifest = json.loads(batch_input.decode())
    assert sorted(manifest) == [
        "/workspace/skills/alpha/SKILL.md",
        "/workspace/skills/beta/SKILL.md",
    ]
    assert (
        base64.b64decode(manifest["/workspace/skills/alpha/SKILL.md"]).decode()
        == "# alpha\n"
    )


def _load_ssh_inline_server(monkeypatch, **env):
    """Exec 内联 MCP 服务源码（打桩服务端类），返回其全局命名空间。

    mcp 2.x 把 FastMCP 改名为 ``mcp.server.mcpserver.MCPServer``，且
    ``mcp.server.fastmcp`` 在 2.x 里是一 import 就抛 ModuleNotFoundError 的桩，
    所以这里只打桩 2.x 的名字；内联脚本本身对 1.x 走 except 分支。
    """
    import mcp.server.mcpserver as mcpserver_module

    from app.services.ai.runtime.agentscope import workspace_ssh as ssh_module

    class _FakeMCPServer:
        def __init__(self, *args, **kwargs):
            pass

        def tool(self):
            return lambda fn: fn

        def run(self, transport=None):
            pass

    monkeypatch.setattr(mcpserver_module, "MCPServer", _FakeMCPServer)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    namespace: dict = {}
    exec(
        compile(ssh_module._SSH_INLINE_SERVER, "<ssh-inline-server>", "exec"),
        namespace,
    )
    return namespace


def test_ssh_inline_mcp_server_quotes_remote_argv(monkeypatch):
    """内联 MCP 子进程（模型实际调用的 bash/read/write/glob）同样必须引号化。"""
    import shlex as _shlex
    import subprocess as _subprocess
    import types

    namespace = _load_ssh_inline_server(
        monkeypatch,
        SSH_HOST="remote.example.com",
        SSH_USER="test",
        SSH_PORT="3333",
        SSH_AUTH_TYPE="key",
        SSH_KEY_PATH="/tmp/id.pem",
    )

    captured = {}

    class _FakePopen:
        returncode = 0

        def __init__(self, cmd, **kwargs):
            captured["cmd"] = cmd

        def communicate(self, input=None, timeout=None):
            return ("", "")

    namespace["subprocess"] = types.SimpleNamespace(
        Popen=_FakePopen,
        TimeoutExpired=_subprocess.TimeoutExpired,
        CompletedProcess=_subprocess.CompletedProcess,
        DEVNULL=_subprocess.DEVNULL,
        PIPE=_subprocess.PIPE,
    )

    namespace["_call"](["bash", "-lc", "cd /workspace && ls -la"])

    cmd = captured["cmd"]
    assert cmd[-2] == "test@remote.example.com"
    assert _shlex.split(cmd[-1]) == ["bash", "-lc", "cd /workspace && ls -la"]


def _generate_ssh_key(tmp_path, *, passphrase: str = "", name: str = "id_ed25519") -> str:
    """生成一把真实私钥（测试结束即随 tmp_path 丢弃），返回私钥文本。"""
    import shutil as _shutil
    import subprocess as _subprocess

    if _shutil.which("ssh-keygen") is None:
        pytest.skip("ssh-keygen 不可用，跳过私钥探针测试")
    key_path = tmp_path / name
    _subprocess.run(
        [
            "ssh-keygen", "-t", "ed25519", "-N", passphrase, "-C", name,
            "-f", str(key_path), "-q",
        ],
        stdin=_subprocess.DEVNULL,
        capture_output=True,
        check=True,
    )
    return key_path.read_text(encoding="utf-8")


def test_ssh_private_key_probe_separates_encrypted_from_unauthorized(tmp_path):
    """``ssh`` 对「带 passphrase」和「未授权」报同一句话，必须靠本地探针区分。"""
    import subprocess as _subprocess

    from app.services.ai.runtime.agentscope.workspace_ssh import probe_private_key

    plain = _generate_ssh_key(tmp_path, name="plain")
    encrypted = _generate_ssh_key(tmp_path, passphrase="secret123", name="enc")
    (tmp_path / "plain").write_text(plain, encoding="utf-8")
    (tmp_path / "enc").write_text(encrypted, encoding="utf-8")

    ok = probe_private_key(str(tmp_path / "plain"))
    expected = _subprocess.run(
        ["ssh-keygen", "-l", "-f", str(tmp_path / "plain")],
        capture_output=True, text=True, check=True,
    ).stdout.split()[1]

    assert ok.status == "ok"
    assert ok.fingerprint == expected

    unusable = probe_private_key(str(tmp_path / "enc"))
    assert unusable.status == "encrypted"
    assert unusable.fingerprint == ""


@pytest.mark.asyncio
async def test_ssh_materialize_key_rejects_passphrase_protected_key(tmp_path):
    """带 passphrase 的私钥在 BatchMode=yes 下永远不可能成功，必须直接报错。"""
    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    private_key = _generate_ssh_key(tmp_path, passphrase="secret123", name="enc")
    workspace = SshWorkspace(host="remote.example.com", auth_type="key", private_key=private_key)

    with pytest.raises(RuntimeError) as excinfo:
        workspace._materialize_key()

    message = str(excinfo.value)
    assert "passphrase" in message
    assert "BatchMode" in message


@pytest.mark.asyncio
async def test_ssh_rejected_key_is_removed_from_disk(monkeypatch, tmp_path):
    """被判定不可用的私钥不能留在临时目录里（它可能带 passphrase）。"""
    from app.services.ai.runtime.agentscope import workspace_ssh as ssh_module
    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    private_key = _generate_ssh_key(tmp_path, passphrase="secret123", name="enc")
    created: list[str] = []
    real_mkstemp = ssh_module.tempfile.mkstemp

    def recording_mkstemp(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        created.append(path)
        return fd, path

    monkeypatch.setattr(ssh_module.tempfile, "mkstemp", recording_mkstemp)

    workspace = SshWorkspace(host="remote.example.com", auth_type="key", private_key=private_key)
    with pytest.raises(RuntimeError):
        workspace._materialize_key()

    assert created, "应创建过临时私钥文件"
    assert not any(os.path.exists(path) for path in created)
    assert workspace._local_key_path is None


@pytest.mark.asyncio
async def test_ssh_connect_failure_reports_key_fingerprint(tmp_path):
    """密钥认证失败时，错误里必须带上指纹，否则无法与远端 authorized_keys 比对。"""
    import subprocess as _subprocess
    from subprocess import CompletedProcess

    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    private_key = _generate_ssh_key(tmp_path, name="plain")
    (tmp_path / "plain").write_text(private_key, encoding="utf-8")
    fingerprint = _subprocess.run(
        ["ssh-keygen", "-l", "-f", str(tmp_path / "plain")],
        capture_output=True, text=True, check=True,
    ).stdout.split()[1]

    workspace = SshWorkspace(host="remote.example.com", auth_type="key", private_key=private_key)
    workspace._run_remote_sync = lambda remote_args, **kwargs: CompletedProcess(
        ["ssh"], 255, b"", b"test@remote.example.com: Permission denied (publickey,password)."
    )

    with pytest.raises(RuntimeError) as excinfo:
        await workspace.initialize()

    message = str(excinfo.value)
    assert "Permission denied (publickey,password)" in message
    assert fingerprint in message
    assert "authorized_keys" in message


@pytest.mark.asyncio
async def test_ssh_connect_failure_hints_missing_private_key(tmp_path):
    """auth_type=key 但没填私钥时会静默回退默认身份，必须在错误里点明。"""
    from subprocess import CompletedProcess

    from app.services.ai.runtime.agentscope.workspace_ssh import SshWorkspace

    workspace = SshWorkspace(host="remote.example.com", auth_type="key")
    workspace._run_remote_sync = lambda remote_args, **kwargs: CompletedProcess(
        ["ssh"], 255, b"", b"test@remote.example.com: Permission denied (publickey,password)."
    )

    with pytest.raises(RuntimeError) as excinfo:
        await workspace.initialize()

    assert "未提供私钥内容" in str(excinfo.value)


@pytest.mark.asyncio
async def test_ssh_policy_warns_when_key_auth_has_no_private_key(monkeypatch, caplog):
    """策略构建期就要提醒「未配置私钥 → 回退平台主机身份」。"""
    import logging

    from app.services.ai.runtime.agentscope import workspace as workspace_module
    from app.services.ai.runtime.agentscope import workspace_ssh as ssh_module

    class _FakeSshWorkspace:
        def __init__(self, **kwargs):
            self.host = kwargs.get("host")
            self.port = kwargs.get("port")
            self.user = kwargs.get("user", "")
            self.auth_type = kwargs.get("auth_type")
            self.remote_workdir = kwargs.get("remote_workdir")
            self.default_mcps = []
            self._local_key_path = None
            self._local_password_path = None

        def _materialize_key(self):
            pass

        def _materialize_password(self):
            pass

        async def initialize(self):
            self.is_alive = True

    class _FakeMcp:
        def __init__(self, **kwargs):
            pass

    monkeypatch.setattr(ssh_module, "SshWorkspace", _FakeSshWorkspace)
    monkeypatch.setattr(ssh_module, "build_ssh_tool_mcp", lambda **kwargs: _FakeMcp())

    overrides = {
        "sandbox_ssh_host": "remote.example.com",
        "sandbox_ssh_port": "22",
        "sandbox_ssh_user": "test",
        "sandbox_ssh_auth_type": "key",
        "sandbox_ssh_private_key": "",  # 关键：key 认证但没填私钥
        "sandbox_ssh_remote_workdir": "/workspace",
    }
    with caplog.at_level(logging.WARNING):
        await workspace_module._policy_ssh_workspace([], overrides)

    assert any(
        "sandbox_ssh_private_key is empty" in record.getMessage()
        for record in caplog.records
    )


def test_ssh_inline_mcp_python_argv_has_no_dashdash(monkeypatch):
    """``--`` 会被 CPython 当作普通参数，使 ``sys.argv[1]`` 变成 ``--``（路径错位）。"""
    import shlex as _shlex

    namespace = _load_ssh_inline_server(
        monkeypatch,
        SSH_HOST="remote.example.com",
        SSH_AUTH_TYPE="key",
        SSH_KEY_PATH="/tmp/id.pem",
    )

    command = namespace["_remote_python_command"](
        "import sys\nprint(sys.argv)",
        "/workspace/a b.txt",
    )

    assert _shlex.split(command) == [
        "python3",
        "-c",
        "import sys\nprint(sys.argv)",
        "/workspace/a b.txt",
    ]


def test_ssh_mcp_config_passes_password_file_path_not_secret(monkeypatch, tmp_path):
    from app.services.ai.runtime.agentscope import workspace_ssh as ssh_module

    captured = {}

    class FakeMcp:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(ssh_module, "MCPClient", FakeMcp)
    password_path = tmp_path / "ssh-password"

    ssh_module.build_ssh_tool_mcp(
        host="remote.example.com",
        auth_type="password",
        password_file_path=str(password_path),
    )

    env = captured["mcp_config"].env
    assert env["SSH_PASSWORD_FILE"] == str(password_path)
    assert "SSH_PASSWORD" not in env


@pytest.mark.asyncio
async def test_docker_workspace_closes_when_initialization_fails(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    class FakeDockerWorkspace:
        def __init__(self, **kwargs):
            self.closed = False

        async def initialize(self):
            raise RuntimeError("docker init failed")

        async def close(self):
            self.closed = True

    monkeypatch.setattr("agentscope.workspace.DockerWorkspace", FakeDockerWorkspace)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace_container_mcp.build_container_tool_mcp",
        lambda: object(),
    )

    async def fake_config_get(key, default=None):
        return default

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_config_get,
    )

    with pytest.raises(RuntimeError, match="docker init failed"):
        await workspace_module._policy_docker_workspace([])


@pytest.mark.asyncio
async def test_docker_workspace_retries_transient_initialize_once(monkeypatch, tmp_path):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    attempts = 0

    class FakeDockerWorkspace:
        instances = []

        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.is_alive = False
            self._container = type("Container", (), {"id": "container-1"})()
            self.__class__.instances.append(self)

        async def initialize(self):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise ConnectionError("temporary daemon connection reset")
            self.is_alive = True

        async def close(self):
            self.is_alive = False

    monkeypatch.setattr("agentscope.workspace.DockerWorkspace", FakeDockerWorkspace)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace_container_mcp.build_container_tool_mcp",
        lambda **_kwargs: object(),
    )
    monkeypatch.setattr(workspace_module.asyncio, "sleep", AsyncMock())

    async def fake_config_get(key, default=None):
        return default

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_config_get,
    )

    result = await workspace_module._policy_docker_workspace(
        [],
        workspace_id="alice__1",
        sandbox_user_key="alice__1",
        workspace_root=str(tmp_path),
    )

    assert result._platform_sandbox_policy == "docker"
    assert result._platform_execution_backend == "docker"
    assert result._platform_container_id == "container-1"
    assert attempts == 2


@pytest.mark.asyncio
async def test_docker_workspace_does_not_retry_permission_failure(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    attempts = 0

    class FakeDockerWorkspace:
        def __init__(self, **kwargs):
            self.is_alive = False

        async def initialize(self):
            nonlocal attempts
            attempts += 1
            raise PermissionError("docker socket denied")

        async def close(self):
            pass

    monkeypatch.setattr("agentscope.workspace.DockerWorkspace", FakeDockerWorkspace)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace_container_mcp.build_container_tool_mcp",
        lambda **_kwargs: object(),
    )

    async def fake_config_get(key, default=None):
        return default

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_config_get,
    )

    with pytest.raises(workspace_module.DockerSandboxUnavailableError) as exc_info:
        await workspace_module._policy_docker_workspace([])

    assert attempts == 1
    assert exc_info.value.reason_code == "docker_daemon_unavailable"


@pytest.mark.asyncio
async def test_get_local_workspace_docker_failure_is_not_silently_ignored(
    tmp_path,
    monkeypatch,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    workspace_module.clear_workspace_cache()

    async def fake_root():
        return str(tmp_path)

    async def fake_config_get(key, default=None):
        return "docker" if key == "sandbox_policy" else default

    async def fail_policy(_skill_paths, **kwargs):
        raise workspace_module.DockerSandboxUnavailableError(
            "docker daemon unavailable",
            reason_code="docker_daemon_unavailable",
            user_message="Docker 沙箱不可用，Bash 未执行。",
        )

    monkeypatch.setattr(workspace_module, "resolve_workspace_root", fake_root)
    monkeypatch.setattr(workspace_module, "discover_platform_skill_paths", lambda **kwargs: [])
    monkeypatch.setattr(workspace_module, "_policy_docker_workspace", fail_policy)
    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_config_get)

    with pytest.raises(workspace_module.DockerSandboxUnavailableError) as exc_info:
        await workspace_module.get_local_workspace(
            user_id=1,
            user_name="alice",
            conversation_id="conv-docker-failure",
        )

    assert exc_info.value.reason_code == "docker_daemon_unavailable"


@pytest.mark.asyncio
async def test_ensure_docker_workspace_reuses_bound_user_container(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    sandbox = type(
        "FakeSandbox",
        (),
        {"_platform_sandbox_policy": "docker"},
    )()
    get_workspace = AsyncMock(return_value=(sandbox, object()))

    async def fake_config_get(key, default=None):
        return "docker" if key == "sandbox_policy" else default

    monkeypatch.setattr(workspace_module, "get_local_workspace", get_workspace)
    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_config_get)

    result = await workspace_module.ensure_docker_workspace(
        user_id=1,
        user_name="alice",
        user_info={"user_id": 1, "user_name": "alice"},
        conversation_id="c1",
    )

    assert result is sandbox
    get_workspace.assert_awaited_once()


@pytest.mark.asyncio
async def test_docker_workspace_status_inspects_existing_container_without_initializing(
    monkeypatch,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    captured = {}

    class FakeContainer:
        id = "container-1"

        async def show(self):
            return {
                "Id": self.id,
                "State": {"Running": True},
            }

    class FakeContainers:
        async def get(self, name):
            captured["name"] = name
            return FakeContainer()

    class FakeDockerClient:
        def __init__(self):
            self.containers = FakeContainers()
            self.closed = False

        async def close(self):
            self.closed = True

    class FakeAioDocker:
        Docker = FakeDockerClient

    async def fake_config_get(key, default=None):
        return "docker" if key == "sandbox_policy" else default

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_config_get)
    monkeypatch.setitem(__import__("sys").modules, "aiodocker", FakeAioDocker)
    monkeypatch.setattr(
        workspace_module,
        "get_local_workspace",
        AsyncMock(side_effect=AssertionError("status must not initialize workspace")),
    )

    result = await workspace_module.docker_workspace_status(
        user_id=1,
        user_name="alice",
        user_info={"user_id": 1, "user_name": "alice"},
        conversation_id="c1",
    )

    assert result == {
        "status": "running",
        "execution_backend": "docker",
        "workspace_id": "alice__1",
        "container_id": "container-1",
        "started_at": None,
        "uptime_seconds": None,
    }
    assert captured["name"] == "as_ws_alice__1"


@pytest.mark.asyncio
async def test_ensure_docker_workspace_rejects_effective_local_without_initializing(
    monkeypatch,
):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    get_workspace = AsyncMock()

    async def fake_config_get(key, default=None):
        return "local" if key == "sandbox_policy" else default

    monkeypatch.setattr(workspace_module, "get_local_workspace", get_workspace)
    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_config_get)

    with pytest.raises(workspace_module.DockerSandboxUnavailableError) as exc_info:
        await workspace_module.ensure_docker_workspace(
            user_id=1,
            user_name="alice",
            conversation_id="c1",
        )

    assert exc_info.value.reason_code == "docker_policy_not_effective"
    get_workspace.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_local_workspace_docker_requires_conversation_id(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    async def fake_config_get(key, default=None):
        return "docker" if key == "sandbox_policy" else default

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_config_get)

    with pytest.raises(workspace_module.DockerSandboxUnavailableError) as exc_info:
        await workspace_module.get_local_workspace(
            user_id=1,
            user_name="alice",
            conversation_id=None,
        )

    assert exc_info.value.reason_code == "docker_workspace_start_failed"


@pytest.mark.asyncio
async def test_get_local_workspace_closes_sandbox_when_local_init_fails(tmp_path, monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    workspace_module.clear_workspace_cache()

    async def fake_root():
        return str(tmp_path)

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        fake_root,
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.discover_platform_skill_paths",
        lambda **kwargs: [],
    )

    class FakeSandbox:
        def __init__(self):
            self.closed = False

        async def close(self):
            self.closed = True

    sandbox = FakeSandbox()

    async def fake_policy(_skill_paths, **kwargs):
        return sandbox

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace._policy_docker_workspace",
        fake_policy,
    )

    class FailingLocalWorkspace:
        def __init__(self, **kwargs):
            pass

        async def initialize(self):
            raise RuntimeError("local init failed")

    monkeypatch.setattr("agentscope.workspace.LocalWorkspace", FailingLocalWorkspace)

    async def fake_config_get(key, default=None):
        return "docker" if key == "sandbox_policy" else default

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_config_get,
    )

    with pytest.raises(workspace_module.DockerSandboxUnavailableError) as exc_info:
        await workspace_module.get_local_workspace(
            user_id=1,
            user_name="alice",
            conversation_id="conv-cleanup",
        )

    assert exc_info.value.reason_code == "docker_workspace_start_failed"
    assert sandbox.closed is True


@pytest.mark.asyncio
async def test_delete_workspace_for_session_closes_cached_sandbox(tmp_path, monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    workspace_module.clear_workspace_cache()

    async def fake_root():
        return str(tmp_path)

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        fake_root,
    )

    class FakeSandbox:
        def __init__(self):
            self.closed = False

        async def close(self):
            self.closed = True

    sandbox = FakeSandbox()
    workdir = workspace_module.resolve_session_workdir(
        root=str(tmp_path),
        user_id=2,
        user_name="bob",
        conversation_id="conv-delete",
    )
    os.makedirs(workdir, exist_ok=True)
    workspace_module._workspace_cache[f"{workdir}::all::docker"] = (sandbox, object())

    await workspace_module.delete_workspace_for_session(
        2,
        "conv-delete",
        user_name="bob",
    )

    assert sandbox.closed is True
    assert not os.path.exists(workdir)


@pytest.mark.asyncio
async def test_delete_workspace_for_session_removes_files(tmp_path, monkeypatch):
    clear_workspace_cache()

    async def _root():
        return str(tmp_path)

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace.resolve_workspace_root",
        _root,
    )
    workspace = await get_local_workspace_offloader(
        user_id=2,
        user_name="carol",
        conversation_id="c2",
    )
    assert workspace is not None
    workdir = resolve_session_workdir(
        root=str(tmp_path),
        user_id=2,
        user_name="carol",
        conversation_id="c2",
    )
    marker = os.path.join(workdir, "marker.txt")
    with open(marker, "w", encoding="utf-8") as handle:
        handle.write("x")

    await delete_workspace_for_session(2, "c2", user_name="carol")
    assert not os.path.exists(workdir)


def test_resolve_user_workspace_root_returns_existing_directory(tmp_path):
    root = str(tmp_path)
    user_root = os.path.join(root, resolve_workspace_user_key(user_id=4, user_name="frank"))
    os.makedirs(user_root, exist_ok=True)

    resolved = resolve_user_workspace_root(root=root, user_id=4, user_name="frank")
    assert resolved is not None
    assert os.path.abspath(resolved) == os.path.abspath(user_root)


def test_resolve_user_workspace_root_missing_directory(tmp_path):
    resolved = resolve_user_workspace_root(
        root=str(tmp_path),
        user_id=4,
        user_name="frank",
    )
    assert resolved is None


@pytest.mark.asyncio
async def test_ssh_private_key_legacy_auth_value_is_normalized(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    config_values = {
        "sandbox_ssh_auth_type": "private_key",
        "sandbox_ssh_password": "",
        "sandbox_ssh_private_key": "PRIVATE KEY",
        "sandbox_ssh_remote_workdir": "/workspace",
        "sandbox_ssh_host": "remote.example.com",
        "sandbox_ssh_port": "22",
        "sandbox_ssh_user": "runner",
    }

    async def fake_config_get(key, default=None):
        return config_values.get(key, default)

    class FakeWorkspace:
        instances = []

        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            self._local_key_path = None
            self.default_mcps = []
            self.is_alive = False
            self.__class__.instances.append(self)

        def _materialize_key(self):
            self._local_key_path = "/tmp/normalized-key.pem"

        def _materialize_password(self):
            self._local_password_path = None

        async def initialize(self):
            self.is_alive = True

    captured_mcp_kwargs = {}

    def fake_build_ssh_tool_mcp(**kwargs):
        captured_mcp_kwargs.update(kwargs)
        return object()

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_config_get,
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace_ssh.SshWorkspace",
        FakeWorkspace,
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace_ssh.build_ssh_tool_mcp",
        fake_build_ssh_tool_mcp,
    )

    await workspace_module._policy_ssh_workspace(skill_paths=[])

    assert FakeWorkspace.instances[0].auth_type == "key"
    assert FakeWorkspace.instances[0].private_key == "PRIVATE KEY"
    assert captured_mcp_kwargs["auth_type"] == "key"


@pytest.mark.asyncio
async def test_e2b_workspace_uses_page_overrides_and_falls_back_for_masked_key(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as workspace_module

    async def fake_config_get(key, default=None):
        return {"sandbox_e2b_api_key": "saved-e2b-key"}.get(key, default)

    class FakeE2BWorkspace:
        instances = []

        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.__class__.instances.append(self)

        async def initialize(self):
            return None

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_config_get,
    )
    monkeypatch.setattr("agentscope.workspace.E2BWorkspace", FakeE2BWorkspace)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace_container_mcp.build_container_tool_mcp",
        lambda: object(),
    )

    await workspace_module._policy_e2b_workspace(
        skill_paths=[],
        config_overrides={
            "sandbox_e2b_api_key": "sav****-key",
            "sandbox_e2b_template": "custom-template",
            "sandbox_e2b_timeout_seconds": "45",
        },
    )

    kwargs = FakeE2BWorkspace.instances[0].kwargs
    assert kwargs["api_key"] == "saved-e2b-key"
    assert kwargs["template"] == "custom-template"
    assert kwargs["timeout_seconds"] == 45


def _write_session_skill(root, dirname, *, body="v1", name=None):
    """造一个最小技能源目录，用于会话预铺用例。"""
    skill_dir = root / dirname
    skill_dir.mkdir(parents=True, exist_ok=True)
    front = f"name: {name}\n" if name else ""
    (skill_dir / "SKILL.md").write_text(
        f"---\n{front}description: demo\n---\nbody {body}\n",
        encoding="utf-8",
    )
    return skill_dir


def _seed_session_skills(workdir, paths, **kwargs):
    from app.services.ai.runtime.agentscope.workspace import _preseed_session_skills

    _preseed_session_skills(str(workdir), [str(path) for path in paths], **kwargs)


def _seed_skill_dirs(workdir):
    """平台快照目录（``skills/.seed``）里的技能条目。"""
    seed_dir = workdir / "skills" / ".seed"
    if not seed_dir.is_dir():
        return []
    return sorted(
        path.name
        for path in seed_dir.iterdir()
        if path.is_dir() and not path.name.startswith(".")
    )


def _ledger(workdir):
    """平台账本（会话根，刻意不在 ``skills/`` 里）。"""
    path = workdir / ".session_skills.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


# ── 预铺之后 AgentScope 不得再把技能拷一遍 ──────────────────────────


def test_agentscope_initialize_double_copies_when_handed_skill_paths(tmp_path):
    """机制：把 ``skill_paths`` 交给宿主 ``LocalWorkspace.initialize()`` 就会拷第二遍。

    平台预铺只写自己的账本（会话根 ``.session_skills.json``），而 AgentScope 的 hash
    跳过读的是 ``skills/.seed/.index``——平台从不写它，于是它认为快照是空的；按
    frontmatter name 算出的目录名已被平台占着，只能改名 ``<name>_1`` 再完整复制一份
    （实测每会话 21 → 43 个技能目录、1.6MB → 3.2MB）。本用例钉住这个机制，配合下面的
    构造契约一起防回归。
    """
    import asyncio

    from agentscope.workspace import LocalWorkspace

    source = tmp_path / "public"
    skill = _write_session_skill(source, "brainstorming", name="头脑风暴")
    workdir = tmp_path / "session"
    _seed_session_skills(workdir, [skill])

    asyncio.run(
        LocalWorkspace(workdir=str(workdir), skill_paths=[str(skill)]).initialize()
    )

    assert _seed_skill_dirs(workdir) == ["头脑风暴", "头脑风暴_1"], (
        "传了 skill_paths 却只有一份：AgentScope 的跳过口径变了，"
        "需要重新核对平台侧为什么不再产生 <name>_1"
    )


def test_host_local_workspace_is_built_without_skill_paths():
    """契约：宿主 ``LocalWorkspace`` 一律用 ``skill_paths=[]`` 构造。

    技能已由 :func:`_preseed_session_skills` 真实复制进 ``skills/.seed``，再传路径只会
    多出上面那个用例演示的整份冗余拷贝。两个构造点（:func:`get_local_workspace` 与沙箱
    降级用的 host-only 路径）都必须守住这条，否则每个新会话的技能磁盘 IO 直接翻倍。
    """
    import inspect
    import re

    from app.services.ai.runtime.agentscope import workspace as ws_mod

    source = inspect.getsource(ws_mod)
    calls = re.findall(r"LocalWorkspace\((?:[^()]|\([^()]*\))*\)", source)
    assert calls, "没有找到 LocalWorkspace 构造点，正则或实现已变，需重新核对"
    for call in calls:
        assert "skill_paths=[]" in call, (
            f"宿主 LocalWorkspace 构造不得传入 skill_paths（会导致二次全量拷贝）: {call}"
        )


def test_preseed_parallel_copy_keeps_dedupe_and_name_conflict_rules(tmp_path):
    """并发落盘不得改变规划口径：同名技能各占一个目录、同内容技能只留一份。

    这一段原先是「串行循环边算边拷」，改成「串行规划 + 线程池落盘」后最容易出的错，是
    规划期没把本批次已占用的目录名/哈希算进影子集合——那样两个同名技能会抢同一个目标
    目录（后拷的覆盖先拷的），或同内容的第二个技能被再拷一份出来。
    """
    source = tmp_path / "public"
    first = _write_session_skill(source, "alpha", name="同名", body="v1")
    second = _write_session_skill(source, "beta", name="同名", body="v2")
    duplicate = _write_session_skill(source, "gamma", name="同名", body="v1")

    workdir = tmp_path / "session"
    _seed_session_skills(workdir, [first, second, duplicate])

    assert _seed_skill_dirs(workdir) == ["同名", "同名_1"]
    ledger = _ledger(workdir)["skills"]
    assert ledger["同名"]["skill_id"] == "alpha"
    assert ledger["同名_1"]["skill_id"] == "beta"
    assert ledger["同名_1"]["skill_name"] == "同名 (1)"


def test_materialize_skill_copies_isolates_single_task_failure(tmp_path):
    """线程池里一个技能失败不能连累同批次其它技能（等价于串行的 per-skill ``continue``）。"""
    from app.services.ai.runtime.agentscope.workspace import (
        _SkillCopyTask,
        _materialize_skill_copies,
    )

    source = tmp_path / "public"
    good = _write_session_skill(source, "good", name="好技能")
    bad = _write_session_skill(source, "bad", name="坏技能")

    seed = tmp_path / "seed"
    seed.mkdir()
    # 目标父路径被一个普通文件占着：copytree 必然失败，用来模拟"某一个技能拷不动"
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")

    tasks = [
        _SkillCopyTask("new", str(good), str(seed / "好技能"), "好技能", "h1", "good", "好技能"),
        _SkillCopyTask("new", str(bad), str(blocker / "坏技能"), "坏技能", "h2", "bad", "坏技能"),
    ]
    outcomes = _materialize_skill_copies(tasks)

    assert outcomes[0] is None
    assert isinstance(outcomes[1], str) and outcomes[1]
    assert (seed / "好技能" / "SKILL.md").is_file()


def _write_partition(workdir, name, *, partition="default"):
    """造一个 AgentScope 装备出来的分区（带它自己的 ``.index``）。"""
    part = workdir / "skills" / partition
    skill_dir = part / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text("partition copy", encoding="utf-8")
    (part / ".index").write_text("{}", encoding="utf-8")
    return part


def test_preseed_writes_seed_and_session_root_ledger(tmp_path):
    """快照落 ``.seed``（AgentScope 的 seed 模板），账本落会话根、不进 ``skills/``。"""
    source = tmp_path / "public"
    skill = _write_session_skill(source, "brainstorming", name="头脑风暴")
    workdir = tmp_path / "session"

    _seed_session_skills(workdir, [skill])

    assert _seed_skill_dirs(workdir) == ["头脑风暴"]
    assert not (workdir / "skills" / ".skills").exists()
    assert _ledger(workdir)["skills"]["头脑风暴"]["skill_id"] == "brainstorming"


def test_preseed_replaces_same_origin_skill_in_place(tmp_path):
    """技能改版就地替换：否则旧副本会以 <name>_1 留在快照里，模型同时看到两份。"""
    source = tmp_path / "public"
    skill = _write_session_skill(source, "brainstorming", name="头脑风暴")
    workdir = tmp_path / "session"

    _seed_session_skills(workdir, [skill])
    assert _seed_skill_dirs(workdir) == ["头脑风暴"]

    (skill / "SKILL.md").write_text(
        "---\nname: 头脑风暴\ndescription: demo\n---\nbody v2 is longer\n",
        encoding="utf-8",
    )
    _seed_session_skills(workdir, [skill])

    assert _seed_skill_dirs(workdir) == ["头脑风暴"]
    seeded_md = (workdir / "skills" / ".seed" / "头脑风暴" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "body v2 is longer" in seeded_md
    assert _ledger(workdir)["skills"]["头脑风暴"]["skill_id"] == "brainstorming"


def test_preseed_backfills_skill_id_for_unchanged_skill(tmp_path):
    """老账本没有 skill_id：内容未变时也要补上，否则以后改版仍会继续堆副本。"""
    source = tmp_path / "public"
    skill = _write_session_skill(source, "alpha", name="alpha")
    workdir = tmp_path / "session"
    _seed_session_skills(workdir, [skill])

    ledger_path = workdir / ".session_skills.json"
    blob = json.loads(ledger_path.read_text(encoding="utf-8"))
    blob["skills"]["alpha"]["skill_id"] = ""
    ledger_path.write_text(json.dumps(blob, ensure_ascii=False), encoding="utf-8")

    _seed_session_skills(workdir, [skill])

    blob = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert blob["skills"]["alpha"]["skill_id"] == "alpha"


def test_preseed_migrates_flat_layout_into_seed(tmp_path):
    """老会话是平铺布局：平台自己搬进 ``.seed`` 并清掉旧账本，AgentScope 就不必再迁移。

    这里故意用一条**对不上内容**的老账本（``hash`` 是编的）验证边界：搬移照常完成、不抛
    异常；因为既没命中哈希也拿不到 ``skill_id``，技能会多留一份 ``alpha_1`` 副本——这是
    "账本损坏只能重建"的已知代价。内容能对上的正常路径见
    ``test_preseed_migrates_flat_layout_with_real_legacy_ledger``。
    """
    workdir = tmp_path / "session"
    flat = workdir / "skills" / "alpha"
    flat.mkdir(parents=True)
    (flat / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: demo\n---\nbody\n", encoding="utf-8"
    )
    legacy_index = workdir / "skills" / ".skills"
    legacy_index.write_text(
        json.dumps({"skills": {"alpha": {"hash": "old", "skill_name": "alpha"}}}),
        encoding="utf-8",
    )

    source = tmp_path / "public"
    skill = _write_session_skill(source, "alpha", name="alpha")
    _seed_session_skills(workdir, [skill])

    assert not flat.exists()
    assert not legacy_index.exists()
    assert (workdir / "skills" / ".seed" / "alpha" / "SKILL.md").is_file()
    assert (workdir / "skills" / ".seed" / "alpha_1" / "SKILL.md").is_file()


def test_preseed_reads_legacy_ledger_for_unchanged_skill(tmp_path):
    """老账本还在 ``skills/.skills``：要读得回来，别把已铺技能当成新增再复制一份。"""
    source = tmp_path / "public"
    skill = _write_session_skill(source, "alpha", name="alpha")
    workdir = tmp_path / "session"
    _seed_session_skills(workdir, [skill])

    # 还原成老会话的样子：账本在 skills/.skills，技能内容不变
    ledger = json.loads((workdir / ".session_skills.json").read_text(encoding="utf-8"))
    (workdir / "skills" / ".skills").write_text(
        json.dumps(ledger, ensure_ascii=False), encoding="utf-8"
    )
    (workdir / ".session_skills.json").unlink()

    _seed_session_skills(workdir, [skill])

    assert _seed_skill_dirs(workdir) == ["alpha"]
    assert _ledger(workdir)["skills"]["alpha"]["skill_id"] == "alpha"


def test_preseed_drops_stale_partition_when_snapshot_changes(tmp_path):
    """分区是 ``.seed`` 的整份副本：快照一变它就过期，平台顺手删掉（当前无人读，只省磁盘）。"""
    source = tmp_path / "public"
    skill = _write_session_skill(source, "alpha", name="alpha")
    workdir = tmp_path / "session"
    _seed_session_skills(workdir, [skill])
    partition = _write_partition(workdir, "alpha")
    assert (partition / ".index").is_file()

    (skill / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: demo\n---\nbody v2\n", encoding="utf-8"
    )
    _seed_session_skills(workdir, [skill])

    assert not partition.exists()


def test_preseed_keeps_partition_when_nothing_changes(tmp_path):
    """没有任何变化时保持幂等：不重写账本，也不动 AgentScope 的分区。"""
    source = tmp_path / "public"
    skill = _write_session_skill(source, "alpha", name="alpha")
    workdir = tmp_path / "session"
    _seed_session_skills(workdir, [skill])
    partition = _write_partition(workdir, "alpha")
    ledger_path = workdir / ".session_skills.json"
    before = ledger_path.read_text(encoding="utf-8")

    _seed_session_skills(workdir, [skill])

    assert partition.exists()
    assert ledger_path.read_text(encoding="utf-8") == before



def test_preseed_migrates_flat_layout_with_real_legacy_ledger(tmp_path):
    """最真实的存量形态：平铺 + 老账本（hash 真实、缺 skill_id）。

    搬进 ``.seed`` 后差集应命中同一内容 → 回填 skill_id，且**不产生** ``<name>_1`` 副本。
    """
    import shutil

    source = tmp_path / "public"
    skill = _write_session_skill(source, "alpha", name="alpha")
    workdir = tmp_path / "session"
    _seed_session_skills(workdir, [skill])

    # 还原成老会话形态：.seed/alpha 挪回平铺，账本挪去 skills/.skills 并抹掉 skill_id
    shutil.move(
        str(workdir / "skills" / ".seed" / "alpha"),
        str(workdir / "skills" / "alpha"),
    )
    ledger = json.loads((workdir / ".session_skills.json").read_text(encoding="utf-8"))
    ledger["skills"]["alpha"]["skill_id"] = ""
    (workdir / "skills" / ".skills").write_text(
        json.dumps(ledger, ensure_ascii=False), encoding="utf-8"
    )
    (workdir / ".session_skills.json").unlink()

    _seed_session_skills(workdir, [skill])

    assert _seed_skill_dirs(workdir) == ["alpha"]
    assert not (workdir / "skills" / ".skills").exists()
    assert _ledger(workdir)["skills"]["alpha"]["skill_id"] == "alpha"


def test_preseed_avoids_collision_with_unindexed_seed_dir(tmp_path):
    """``.seed`` 里存在账本没记录的目录（账本损坏/被清）时不能硬往上写。

    直接复制会撞上 ``copytree`` 的 ``File exists``，技能静默不更新；应当顺延目录名，
    并把新目录登记进账本。
    """
    source = tmp_path / "public"
    skill = _write_session_skill(source, "alpha", name="alpha")
    workdir = tmp_path / "session"
    orphan = workdir / "skills" / ".seed" / "alpha"
    orphan.mkdir(parents=True)
    (orphan / "SKILL.md").write_text("orphan", encoding="utf-8")

    _seed_session_skills(workdir, [skill])

    assert (
        workdir / "skills" / ".seed" / "alpha" / "SKILL.md"
    ).read_text(encoding="utf-8") == "orphan"
    assert (workdir / "skills" / ".seed" / "alpha_1" / "SKILL.md").is_file()
    assert _ledger(workdir)["skills"]["alpha_1"]["skill_id"] == "alpha"
