"""误重建守卫：本轮审计发现的「不该重建却重建 / 不该删除却删除」路径的回归契约。

四个来源：

1. **禁用集合 fail-open 抖动**：`skill_paths` 按禁用集合过滤，令牌由它派生。权限服务抖
   动一次就 fail-open 成空集 → 令牌翻转 → 判「技能集合已变更」逐出重建；恢复后再来一次。
2. **只读入口（终端）拥有销毁权**：终端 stale 判定稍有偏差（权限作用域 / 个人技能口径
   不同）就 `_evict_sandbox_cache_entry`，把一台正确在用的沙箱删掉。
3. **K8s 优雅退出删 Pod**：`_ensure_pod` 的挂载签名标签复用逻辑本来就是为重启写的，
   退出时无条件删 Pod 等于让它永远走不到。
4. **停止/重启 scope 过宽**：卡片按钮是会话级操作，实现却按用户前缀删掉该用户**所有**
   技能集合的沙箱。
"""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.ai.runtime.agentscope import workspace as ws

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _clean_sandbox_state():
    """这些用例直接摆弄进程内缓存字典，前后都清干净，避免相互污染。"""
    ws.clear_workspace_cache()
    yield
    ws.clear_workspace_cache()


# ---------------------------------------------------------------------------
# 1. 禁用集合：沙箱身份派生必须沿用「上次成功值」，而普通判定保持 fail-open
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_stable_forbidden_falls_back_to_last_success(monkeypatch):
    """★ 查询失败（fail-open 空集）时，沙箱身份派生不能跟着变成空集。"""
    from app.services.ai.skills import policy as skill_policy

    skill_policy.clear_forbidden_skill_cache()
    skill_policy.remember_forbidden_skill_ids(42, {"skill-b"}, "agent-1")

    async def _failed(*_args, **_kwargs):
        # 真实实现查询失败时：返回空集，且**不写**同步读缓存（保持下次真实重试）。
        return set()

    monkeypatch.setattr(skill_policy, "get_forbidden_skill_ids", _failed)

    assert await skill_policy.get_forbidden_skill_ids_stable(42, "agent-1") == {"skill-b"}, (
        "抖动时必须沿用上次成功值，否则令牌翻转会让沙箱被逐出重建两次"
    )
    skill_policy.clear_forbidden_skill_cache()


@pytest.mark.asyncio
async def test_stable_forbidden_uses_fresh_value_when_resolution_succeeds(monkeypatch):
    """正常查询成功时用**新值**（不能退化成"永远用旧值"，否则禁用永远不生效）。"""
    from app.services.ai.skills import policy as skill_policy

    skill_policy.clear_forbidden_skill_cache()
    skill_policy.remember_forbidden_skill_ids(42, {"old"}, "agent-1")

    async def _ok(*_args, **_kwargs):
        skill_policy.remember_forbidden_skill_ids(42, {"new"}, "agent-1")
        return {"new"}

    monkeypatch.setattr(skill_policy, "get_forbidden_skill_ids", _ok)
    assert await skill_policy.get_forbidden_skill_ids_stable(42, "agent-1") == {"new"}
    skill_policy.clear_forbidden_skill_cache()


@pytest.mark.asyncio
async def test_plain_forbidden_keeps_fail_open_semantics(monkeypatch):
    """普通判定（是否允许读某个技能目录）必须保持 fail-open 空集，不能被"稳定版"污染。

    注入的是**底层权限查询真的抛异常**（不是替换本模块的公开函数）：只有走完整链路，
    "查询失败 → 空集且不写缓存 → 稳定版沿用上次成功值"这三件事才真的被验证到。
    """
    import app.core.orm as orm
    import app.services.permission_service as psmod
    from app.services.ai.skills import policy as skill_policy

    class _BrokenPermissionService:
        def __init__(self, *_args, **_kwargs) -> None:
            pass

        async def get_user_permissions(self, *_args, **_kwargs):
            raise RuntimeError("permission service down")

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    monkeypatch.setattr(psmod, "PermissionService", _BrokenPermissionService)
    monkeypatch.setattr(orm, "AsyncSessionLocal", lambda: _Session())
    skill_policy.clear_forbidden_skill_cache()

    # 1. 普通判定：查询失败 → fail-open 空集
    assert await skill_policy.get_forbidden_skill_ids(42, "agent-1") == set()
    # 2. 且**不写**缓存（写进去会把空集锁在 TTL 里，后面恢复也读不到）
    assert "42|agent-1" not in skill_policy._forbidden_skill_cache

    # 3. 稳定版：同样查询失败，但必须沿用上一次成功值（否则令牌翻转 → 反复重建）
    skill_policy.remember_forbidden_skill_ids(42, {"skill-b"}, "agent-1")
    assert await skill_policy.get_forbidden_skill_ids_stable(42, "agent-1") == {"skill-b"}
    skill_policy.clear_forbidden_skill_cache()


# ---------------------------------------------------------------------------
# 2. 终端（只读入口）不拥有销毁权
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_exec_docker_terminal_never_evicts_owned_stale_sandbox(tmp_path, monkeypatch):
    """★ 终端遇到「本会话自己的沙箱技能已过期」时只拒绝进入，绝不逐出/关闭。"""
    import aiodocker

    root = str(tmp_path)
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get", AsyncMock(return_value="docker")
    )
    monkeypatch.setattr(ws, "resolve_workspace_root", AsyncMock(return_value=root))

    user_key = ws._resolve_sandbox_user_key(user_id=1, user_name="alice", user_info=None)
    layout = "aaaaaaaaaaaa"
    wid = f"{user_key}-{layout}"
    name = ws._docker_container_name(wid)
    cache_key = f"{os.path.abspath(root)}::{user_key}::{layout}::docker"
    conv_workdir = ws._conversation_workdir(os.path.abspath(root), user_key, "conv-1")
    ref_key = f"{conv_workdir}::all::docker"

    closed: list[bool] = []

    class _FakeCachedWs:
        _platform_workspace_id = wid

        async def close(self) -> None:
            closed.append(True)

    ws._workspace_sandbox_refs[ref_key] = cache_key
    ws._docker_workspace_cache[cache_key] = _FakeCachedWs()

    evicted: list[str] = []

    async def _fake_evict(key, **_kwargs):
        evicted.append(key)
        return 1

    monkeypatch.setattr(ws, "_evict_sandbox_cache_entry", _fake_evict)
    monkeypatch.setattr(
        ws,
        "_conversation_stale_skills_snapshot",
        AsyncMock(return_value=(cache_key, ["/public/skills/alpha"])),
    )

    class _FakeContainer:
        id = "cnt-1"
        _container = {
            "Names": [f"/{name}"],
            "Labels": {"agentscope.workspace": "true", "agentscope.workspace.id": wid},
            "Created": 1000,
        }

        async def show(self):
            return {
                "State": {"Running": True, "StartedAt": "2026-12-03T00:00:00Z"},
                "Id": self.id,
                "Config": {"Labels": dict(self._container["Labels"])},
            }

        async def delete(self, force: bool = False) -> None:  # pragma: no cover - 不该被调用
            raise AssertionError("终端只读入口不得删除容器")

    fake_container = _FakeContainer()

    class _FakeDocker:
        def __init__(self) -> None:
            self.containers = SimpleNamespace(
                list=AsyncMock(return_value=[fake_container]),
                get=AsyncMock(return_value=fake_container),
            )

        async def close(self) -> None:
            return None

    monkeypatch.setattr(aiodocker, "Docker", _FakeDocker)

    with pytest.raises(ws.DockerSandboxUnavailableError) as exc_info:
        await ws.exec_docker_workspace_command(
            user_id=1,
            user_name="alice",
            conversation_id="conv-1",
            command="ls /workspace/skills",
        )

    assert exc_info.value.reason_code == "docker_sandbox_skills_stale"
    assert evicted == [], "只读入口不得逐出沙箱：判定链条稍有偏差就会把正确在用的沙箱删掉"
    assert closed == [], "更不得关闭沙箱对象"
    assert cache_key in ws._docker_workspace_cache, "缓存条目必须原样保留"


# ---------------------------------------------------------------------------
# 3. K8s 优雅退出保留 Pod（复用路径才有意义）
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_stop_k8s_reaper_keeps_pods_by_default(monkeypatch):
    """★ 退出时只摘进程内缓存、不删 Pod：复用判据（挂载签名标签）本来就是为重启写的。"""
    cache_key = "/tmp/root::user__1::111111111111::k8s"
    closed: list[bool] = []

    class _FakeK8sWs:
        _platform_workspace_id = "user__1-111111111111"

        async def close(self) -> None:
            closed.append(True)

    ws._k8s_workspace_cache[cache_key] = _FakeK8sWs()
    ws._k8s_workspace_last_used[cache_key] = 1.0
    ws._k8s_workspace_refcounts[cache_key] = 1

    await ws.stop_k8s_workspace_reaper()

    assert closed == [], "优雅退出默认不得删除 Pod"
    assert ws._k8s_workspace_cache == {}, "进程内缓存必须清空（进程要退出了）"
    assert ws._k8s_workspace_locks == {}


@pytest.mark.asyncio
async def test_stop_k8s_reaper_can_still_close_when_explicitly_requested(monkeypatch):
    """``close_cached=True`` 保留旧的「彻底清场」语义（供测试/特殊部署使用）。"""
    cache_key = "/tmp/root::user__1::111111111111::k8s"
    closed: list[bool] = []

    class _FakeK8sWs:
        _platform_workspace_id = "user__1-111111111111"

        async def close(self) -> None:
            closed.append(True)

    ws._k8s_workspace_cache[cache_key] = _FakeK8sWs()
    ws._k8s_workspace_last_used[cache_key] = 1.0
    ws._k8s_workspace_refcounts[cache_key] = 1
    ws._k8s_workspace_locks[cache_key] = asyncio.Lock()

    await ws.stop_k8s_workspace_reaper(close_cached=True)

    assert closed == [True]
    assert ws._k8s_workspace_cache == {}


# ---------------------------------------------------------------------------
# 4. 停止/重启只作用于本会话那一台沙箱
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_stop_docker_workspace_only_deletes_current_conversation_container(
    tmp_path, monkeypatch
):
    """★ 用户可能同时有多台沙箱（每个技能集合一台），会话级「停止」只删本会话那台。"""
    import aiodocker

    root = str(tmp_path)
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get", AsyncMock(return_value="docker")
    )
    monkeypatch.setattr(ws, "resolve_workspace_root", AsyncMock(return_value=root))

    user_key = ws._resolve_sandbox_user_key(user_id=1, user_name="alice", user_info=None)
    mine_layout, other_layout = "aaaaaaaaaaaa", "bbbbbbbbbbbb"
    mine_wid = f"{user_key}-{mine_layout}"
    mine_name = ws._docker_container_name(mine_wid)
    mine_cache_key = f"{os.path.abspath(root)}::{user_key}::{mine_layout}::docker"
    conv_workdir = ws._conversation_workdir(os.path.abspath(root), user_key, "conv-1")
    ws._workspace_sandbox_refs[f"{conv_workdir}::all::docker"] = mine_cache_key
    ws._docker_workspace_cache[mine_cache_key] = SimpleNamespace(
        _platform_workspace_id=mine_wid
    )
    ws._docker_workspace_locks[mine_cache_key] = asyncio.Lock()
    ws._docker_workspace_last_used[mine_cache_key] = 1.0

    deleted: list[str] = []

    class _FakeContainers:
        def __init__(self) -> None:
            async def _get(name):
                return SimpleNamespace(
                    id=name,
                    delete=AsyncMock(side_effect=lambda force=False: deleted.append(name)),
                )

            self.get = _get
            self.list = AsyncMock(return_value=[])

    class _FakeDocker:
        def __init__(self) -> None:
            self.containers = _FakeContainers()

        async def close(self) -> None:
            return None

    monkeypatch.setattr(aiodocker, "Docker", _FakeDocker)
    # 标签扫描会返回全用户的两台；收窄生效时根本不该走到它
    scan_calls: list[dict] = []

    async def _fake_names(client, *, user_key=None):
        scan_calls.append({"user_key": user_key})
        return [mine_name, ws._docker_container_name(f"{user_key}-{other_layout}")]

    monkeypatch.setattr(ws, "_docker_sandbox_container_names", _fake_names)

    result = await ws.stop_docker_workspace(
        user_id=1, user_name="alice", conversation_id="conv-1"
    )

    assert result["status"] == "stopped"
    assert scan_calls == [], "定位到本会话沙箱后不应再按标签扫描（会连带删别的沙箱）"
    assert deleted == [mine_name]
    assert mine_cache_key not in ws._docker_workspace_cache


# ---------------------------------------------------------------------------
# 5. 沙箱身份只跟「用户 + 用户权限」走：智能体白名单与 agent 作用域都不参与
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_sandbox_skill_paths_ignore_agent_whitelist_and_agent_scope(monkeypatch):
    """★ 同一用户在 A/B 两个智能体里必须指向同一台沙箱。

    沙箱身份 = 用户 + 技能集合令牌。令牌一旦掺进「智能体白名单」或「智能体级禁用」，
    面板预热 / 聊天构建 / 状态查询 / 终端四个入口就会各算一个令牌、各建一台容器——
    用户看到的就是「面板刚启动的沙箱，聊天说它不存在又建一台」。
    """
    from app.core import context as agent_ctx
    from app.services.ai.skills import policy as skill_policy

    seen: dict[str, object] = {}

    async def _stable(user_id=None, agent_id=None, **kwargs):
        seen["user_id"] = user_id
        seen["agent_id"] = agent_id
        seen["global_only"] = kwargs.get("global_only")
        return {"forbidden-skill"}

    def _discover(**kwargs):
        seen["skills_custom"] = kwargs.get("skills_custom")
        seen["allowed_global_skills"] = kwargs.get("allowed_global_skills")
        seen["forbidden_skill_ids"] = kwargs.get("forbidden_skill_ids")
        return ["/skills/pub-a", "/skills/pub-b"]

    monkeypatch.setattr(skill_policy, "get_forbidden_skill_ids_stable", _stable)
    monkeypatch.setattr(ws, "discover_platform_skill_paths", _discover)

    # 模拟聊天链路：contextvar 里当前 agent 是 agent-a
    token = agent_ctx.agent_context.set(SimpleNamespace(agent_id="agent-a"))
    try:
        first = await ws.resolve_sandbox_skill_paths(
            user_info={"user_id": 7}, policy=ws.SANDBOX_POLICY_DOCKER
        )
        # 切到另一个智能体（并且换了白名单入口参数）不得改变技能集合
        agent_ctx.agent_context.set(SimpleNamespace(agent_id="agent-b"))
        second = await ws.resolve_sandbox_skill_paths(
            user_info={"user_id": 7}, policy=ws.SANDBOX_POLICY_DOCKER
        )
    finally:
        agent_ctx.agent_context.reset(token)

    assert first == second, "换智能体不能让同一用户指向另一台沙箱"
    assert seen["skills_custom"] is False, "白名单不得参与沙箱身份"
    assert seen["allowed_global_skills"] is None
    # 只传 None 不够：resolve_agent_scope(None) 会回退到 contextvar 里的 agent，
    # 所以必须显式声明 global_only，否则聊天链路仍按「全局 ∪ 该智能体级」算令牌。
    assert seen["global_only"] is True, "必须显式要求纯用户口径，不能靠传 None"
    assert seen["agent_id"] is None
    assert seen["forbidden_skill_ids"] == {"forbidden-skill"}, "用户级权限必须仍然生效"
    assert ws._skill_paths_cache_token(first) == ws._skill_paths_cache_token(second)


def test_workspace_cache_key_not_split_by_whitelist():
    """进程缓存键的第二维必须是单一口径：否则同名容器的多条缓存会互相 create_or_replace。

    「白名单不影响技能集合」由上面的行为用例保证；这里只钉住缓存键这一维别再被拆开。
    """
    assert ws._workspace_cache_skills_fp() == "all"


@pytest.mark.asyncio
async def test_forbidden_global_only_ignores_context_agent(monkeypatch):
    """★ 「强制全局口径」必须真的绕开 contextvar 里的当前 agent。

    这是沙箱身份派生能否做到「只跟用户走」的底层开关：只传 ``None`` 不行，因为
    ``resolve_agent_scope`` 会回退到当前 agent，聊天链路里恰好有一个。
    """
    from app.core import context as agent_ctx
    from app.services.ai.skills import policy as skill_policy

    token = agent_ctx.agent_context.set(SimpleNamespace(agent_id="agent-a"))
    try:
        sentinel = skill_policy._GLOBAL_AGENT_SCOPE
        assert skill_policy._resolve_forbidden_agent_scope(None) == "agent-a"
        assert (
            skill_policy._resolve_forbidden_agent_scope(None, global_only=True) is sentinel
        ), "global_only 必须无视 ctx 里的 agent"
        assert (
            skill_policy._resolve_forbidden_agent_scope("agent-b", global_only=True)
            is sentinel
        ), "global_only 优先于显式 agent"
        assert skill_policy._resolve_forbidden_agent_scope("agent-b") == "agent-b"

        # ★ 关键：强制全局必须**落在全局缓存维**。只让查询返回空集是不够的——缓存键复用
        # 同一套 resolve_agent_scope，若把 None 传下去就会被重新解释成"跟随 ctx"，于是
        # 全局口径的结果写进 agent 维条目，同步读判定（fs_access / 工具禁用）随后读到它，
        # 智能体级禁用在 TTL 窗口内直接失效（漏禁）。
        assert skill_policy.resolve_agent_scope(sentinel) is None
        assert skill_policy._scoped_cache_key(7, sentinel) == "7|-"
        assert skill_policy._scoped_cache_key(7, None) == "7|agent-a", (
            "跟随 ctx 的 None 仍应落在 agent 维——哨兵不能改变既有语义"
        )
    finally:
        agent_ctx.agent_context.reset(token)


def test_c10_record_status_and_sandbox_helper_block_symlink_escape(tmp_path):
    """C10 回归：_record_status 与 sandbox_helper 写/删均必须拦截软链逃逸。"""
    from app.services.secrets import sandbox_helper

    workdir = tmp_path / "ws"
    workdir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "ticket"
    victim.write_text("victim-keep", encoding="utf-8")

    # 把 `.nanzi` 换成指向工作区外的软链
    (workdir / sandbox_helper.DIR_NAME).symlink_to(outside)

    # 1. workspace._record_status 不得写入外部目录也不抛崩溃
    injector = ws._ScriptCredentialBashNativeTool(
        SimpleNamespace(name="Bash"),
        workdir=str(workdir),
        host_root=str(workdir),
        sandboxed=False,
        user_info={"user_id": "1"},
        conversation_id="conv-1",
    )
    injector._record_status("test-reason")
    assert not (outside / "last-error.txt").exists()

    # 2. write_credential_helper 必须拒绝软链目录
    with pytest.raises(OSError):
        sandbox_helper.write_credential_helper(
            workdir, ticket="t-1", platform_url="http://127.0.0.1:8001"
        )
    assert not (outside / sandbox_helper.HELPER_FILENAME).exists()

    # 3. remove_ticket / remove_ticket_file / remove_helper_files 绝不能顺软链误删外部文件
    with pytest.raises(OSError):
        sandbox_helper.remove_ticket(workdir)
    assert victim.exists()
    with pytest.raises(OSError):
        sandbox_helper.remove_ticket_file(workdir / sandbox_helper.DIR_NAME / "ticket")
    assert victim.exists()


@pytest.mark.asyncio
async def test_c10_script_tool_runtime_blocks_symlink_stamp_and_unlink(tmp_path):
    """C10 回归：script_tool_runtime 写 stamp 与删除 secret_env 均不得沿软链逃逸。"""
    from app.services.ai.tools.script_tool_runtime import (
        LIBS_DIR_NAME,
        SCRIPT_DIR_NAME,
        STAMP_DIR_NAME,
        ScriptToolConfig,
        ScriptToolRunner,
        _safe_unlink_workdir_file,
    )

    workdir = tmp_path / "ws"
    workdir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_env = outside / "secret.env"
    outside_env.write_text("KEEP=1", encoding="utf-8")

    # `.script_tools` 为软链时，_safe_unlink_workdir_file 必须拒绝删除外部文件
    (workdir / SCRIPT_DIR_NAME).symlink_to(outside)
    _safe_unlink_workdir_file(workdir, tmp_path.__class__(SCRIPT_DIR_NAME) / "secret.env")
    assert outside_env.exists()

    # `.pylibs/.stamps` 为软链时，ensure_requirements 写 stamp 不得落到外部目录
    (workdir / LIBS_DIR_NAME).mkdir()
    (workdir / LIBS_DIR_NAME / STAMP_DIR_NAME).symlink_to(outside)
    runner = ScriptToolRunner(
        ScriptToolConfig(name="demo", code="print(1)", requirements=("fake-pkg",)),
        workdir=workdir,
    )

    async def _fake_shell(*_args, **_kwargs):
        from app.services.ai.tools.script_tool_runtime import ShellRunResult

        return ShellRunResult(exit_code=0, stdout="", stderr="")

    runner._run_shell = _fake_shell  # type: ignore[method-assign]
    req_file = tmp_path / "req.txt"
    req_file.write_text("fake-pkg\n", encoding="utf-8")
    err = await runner.ensure_requirements(req_file)
    assert err is None
    assert not any(p.name.startswith("demo.") for p in outside.iterdir())
