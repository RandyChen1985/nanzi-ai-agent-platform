"""工作区准备（get_local_workspace）的分段测量、单飞与线程化 IO。

背景：`工作区准备` 是会话运行时构建里最长、最不稳定的一段（截图里出现过 61s），但
此前只有一个总耗时，慢在沙箱获取还是会话初始化全靠猜。这里的契约是：

1. **分段测量**：子阶段（config/skills/sandbox/preseed/session）与关键事实（策略、
   技能数、沙箱是新建还是复用）都要能被调用方拿到，并且慢的时候日志里能看出来；
   `preseed` 段在会话技能物化下线后恒为 0ms，保留只为分段结构不跳变；
2. **单飞**：preflight 预热用 10s/60s 超时包着同一个调用，超时只应结束「这一方不再
   等」，绝不能把已经完成一半的构建作废、让构建段从头再干一遍；
3. **不阻塞事件循环**：技能发现是同步磁盘 IO，必须在工作线程里跑；
4. **不为用不上的沙箱付首 token 延迟**：只有「刚确认活着」（存活探测窗口内）的
   docker 缓存条目才直接复用，否则一律给惰性代理，把建容器的十几秒推到真正需要
   Bash 的那一刻。
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from unittest.mock import AsyncMock

import pytest

from app.services.ai.runtime.agentscope import workspace as ws
from app.services.ai.runtime.agentscope.workspace import (
    SANDBOX_POLICY_DOCKER,
    SANDBOX_POLICY_LOCAL,
    WorkspacePrepareTrace,
    get_local_workspace,
)

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _clean_state():
    ws.clear_workspace_cache()
    yield
    ws.clear_workspace_cache()


def _patch_common(monkeypatch, tmp_path, *, policy: str = SANDBOX_POLICY_LOCAL) -> None:
    """把配置、技能库、权限全部就地替换，测试不碰 DB/Redis 与真实技能目录。"""
    from app.services.config_service import ConfigService

    monkeypatch.setattr(
        ConfigService, "get", AsyncMock(return_value=policy)
    )
    monkeypatch.setattr(
        ws, "resolve_workspace_root", AsyncMock(return_value=str(tmp_path))
    )
    monkeypatch.setattr(ws, "discover_platform_skill_paths", lambda **kwargs: [])
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=set()),
    )


async def _prepare(**kwargs):
    return await get_local_workspace(
        user_id="101",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        conversation_id="conv-trace",
        **kwargs,
    )


# ── 1. 分段测量 ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_prepare_trace_reports_stages_notes_and_summary(tmp_path, monkeypatch):
    _patch_common(monkeypatch, tmp_path)

    trace = WorkspacePrepareTrace()
    pair = await _prepare(prepare_trace=trace)

    assert pair is not None
    # 子阶段覆盖整条链路，顺序即真实执行顺序（preseed 段保留为 0ms 占位）
    assert [name for name, _ms in trace.stages] == [
        "config",
        # 权限禁用集合单独一格：它是一次权限查询（Redis 可能还要补明细聚合），
        # 与「逐个目录读 SKILL.md」的磁盘扫描是两个完全不同的开销来源。
        "forbidden",
        "skills",
        "sandbox",
        "preseed",
        "session",
    ]
    assert all(ms >= 0 for _name, ms in trace.stages)
    assert trace.notes["policy"] == SANDBOX_POLICY_LOCAL
    assert trace.notes["skills"] == 0
    # local 策略没有沙箱
    assert trace.notes["sandbox"] == "none"
    # 会话技能播种已移除：不再有「新播种 / 换版 / 清理」这类计数
    assert "copied" not in trace.notes
    assert "refreshed" not in trace.notes
    assert trace.total_ms >= 0

    summary = trace.summary()
    assert "策略=local" in summary
    assert "技能=0" in summary
    # notes 的中文展示名必须齐全：曾把 "sandbox": "沙箱" 误删，摘要退化成 "sandbox=…"
    assert "沙箱=无（宿主工作区）" in summary
    assert "新播种" not in summary

    # 新会话不再物化技能副本：LocalWorkspace.initialize 只会建出空的 .seed/
    workdir = ws.resolve_session_workdir(
        root=str(tmp_path),
        user_id="101",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        conversation_id="conv-trace",
    )
    seed = os.path.join(workdir, "skills", ".seed")
    assert os.path.isdir(seed), "LocalWorkspace.initialize 应当建出空的 .seed 目录"
    assert os.listdir(seed) == [], "会话技能副本不应再被物化"


@pytest.mark.asyncio
async def test_prepare_trace_records_lazy_sandbox_without_starting_it(tmp_path, monkeypatch):
    """docker 策略且沙箱未存活：只拿到惰性代理，摘要必须写「待按需拉起」。"""
    _patch_common(monkeypatch, tmp_path, policy=SANDBOX_POLICY_DOCKER)
    acquire = AsyncMock()
    monkeypatch.setattr(ws, "_acquire_docker_workspace", acquire)

    trace = WorkspacePrepareTrace()
    pair = await _prepare(lazy_sandbox=True, prepare_trace=trace)

    assert pair is not None
    acquire.assert_not_awaited()
    assert trace.notes["sandbox"] == "lazy"
    assert "沙箱=待按需拉起" in trace.summary()


@pytest.mark.asyncio
async def test_cache_hit_produces_no_sub_stage_measurement(tmp_path, monkeypatch):
    """缓存命中是几十毫秒的路径，不该凭空产出子阶段（否则时间线会误导人）。"""
    _patch_common(monkeypatch, tmp_path)

    await _prepare()
    second = WorkspacePrepareTrace()
    await _prepare(prepare_trace=second)

    assert second.stages == []
    assert second.total_ms == 0.0
    assert second.summary() == ""


@pytest.mark.asyncio
async def test_slow_prepare_is_logged_with_breakdown(tmp_path, monkeypatch, caplog):
    """超过阈值必须留一条带分解的 WARNING——否则线上只能靠猜。"""
    _patch_common(monkeypatch, tmp_path)
    monkeypatch.setattr(ws, "_WORKSPACE_PREPARE_SLOW_WARN_MS", 0.0)

    with caplog.at_level("WARNING", logger="app.services.ai.runtime.agentscope.workspace"):
        await _prepare()

    messages = [record.getMessage() for record in caplog.records if "工作区准备" in record.getMessage()]
    assert messages, "慢构建没有打出可追的日志"
    assert "策略=local" in messages[-1]


# ── 2. 单飞：预热超时不作废已做的工作 ──────────────────────────


@pytest.mark.asyncio
async def test_prewarm_timeout_does_not_discard_the_inflight_build(tmp_path, monkeypatch):
    """预热 10s 超时只结束「预热这一方」，构建段接续同一次工作、不重复初始化。"""
    _patch_common(monkeypatch, tmp_path)
    init_calls: list[int] = []

    async def _slow_initialize(self):
        await asyncio.sleep(0.4)
        init_calls.append(1)

    monkeypatch.setattr(
        "agentscope.workspace.LocalWorkspace.initialize", _slow_initialize
    )

    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(_prepare(prepare_trace=WorkspacePrepareTrace()), timeout=0.1)
    # 超时只是这一方退出：构建任务仍在跑，没被取消
    assert ws._workspace_inflight, "构建任务被预热超时取消掉了"

    trace = WorkspacePrepareTrace()
    pair = await _prepare(prepare_trace=trace)

    assert pair is not None
    assert len(init_calls) == 1, "构建段把预热已经干过的活重干了一遍"
    assert trace.joined_inflight is True
    assert "接续预热中的构建" in trace.summary()


@pytest.mark.asyncio
async def test_concurrent_prepare_builds_once(tmp_path, monkeypatch):
    """同一 cache_key 的并发调用只构建一次，两个调用方拿到同一对工作区。"""
    _patch_common(monkeypatch, tmp_path)
    init_calls: list[int] = []

    async def _count_initialize(self):
        init_calls.append(1)

    monkeypatch.setattr(
        "agentscope.workspace.LocalWorkspace.initialize", _count_initialize
    )

    first, second = await asyncio.gather(_prepare(), _prepare())

    assert first is not None and second is not None
    assert first is second
    assert len(init_calls) == 1


@pytest.mark.asyncio
async def test_failed_build_is_shared_and_retried_next_time(tmp_path, monkeypatch):
    """失败由所有等待者共享，且失败不会被单飞表粘住（下一次重新构建）。"""
    _patch_common(monkeypatch, tmp_path, policy=SANDBOX_POLICY_DOCKER)
    build_calls: list[int] = []

    async def _boom(**_kwargs):
        build_calls.append(1)
        await asyncio.sleep(0)
        raise RuntimeError("docker daemon unreachable")

    monkeypatch.setattr(ws, "_acquire_docker_workspace", _boom)

    results = await asyncio.gather(
        _prepare(lazy_sandbox=False), _prepare(lazy_sandbox=False), return_exceptions=True
    )

    assert all(isinstance(item, ws.DockerSandboxUnavailableError) for item in results), results
    assert len(build_calls) == 1, "两个等待者各自建了一遍"
    # 失败后单飞表不残留，下一次会重新尝试
    assert not ws._workspace_inflight
    with pytest.raises(ws.DockerSandboxUnavailableError):
        await _prepare(lazy_sandbox=False)
    assert len(build_calls) == 2


@pytest.mark.asyncio
async def test_cancelled_waiter_keeps_build_alive_for_later_callers(tmp_path, monkeypatch):
    """调用方被取消（客户端断开）时，构建不能被连带取消。"""
    _patch_common(monkeypatch, tmp_path)

    async def _slow_initialize(self):
        await asyncio.sleep(0.25)

    monkeypatch.setattr(
        "agentscope.workspace.LocalWorkspace.initialize", _slow_initialize
    )

    waiter = asyncio.ensure_future(_prepare())
    await asyncio.sleep(0.05)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter

    pair = await _prepare()
    assert pair is not None


# ── 2.5 只有「刚确认活着」的沙箱才在首 token 前付代价 ─────────


def _seed_stale_docker_entry(tmp_path, monkeypatch, *, verified_ago: float | None):
    """在缓存里放一条 docker 沙箱条目，可选地标记「多久之前验证过活着」."""
    from unittest.mock import MagicMock

    fake_ws = MagicMock()
    fake_ws.is_alive = True
    fake_ws._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
    user_key = ws._resolve_sandbox_user_key(
        user_id="101",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
    )
    docker_key = ws._docker_workspace_cache_key(str(tmp_path), user_key, [])
    ws._docker_workspace_cache[docker_key] = fake_ws
    if verified_ago is not None:
        ws._docker_workspace_verified_at[docker_key] = time.monotonic() - verified_ago
    return fake_ws, docker_key


@pytest.mark.asyncio
async def test_stale_cache_entry_does_not_rebuild_before_first_token(tmp_path, monkeypatch):
    """缓存里只剩一条 is_alive=True 的旧条目时不许 eager 探测/重建。

    这是「工作区准备 13 秒」的主因：容器早被空闲回收，``is_alive`` 仍是 True，
    eager 路径会当场重建一台容器，而这一轮往往压根不调用 Bash。
    """
    _patch_common(monkeypatch, tmp_path, policy=SANDBOX_POLICY_DOCKER)
    _seed_stale_docker_entry(tmp_path, monkeypatch, verified_ago=3600.0)
    acquire = AsyncMock()
    monkeypatch.setattr(ws, "_acquire_docker_workspace", acquire)

    trace = WorkspacePrepareTrace()
    pair = await _prepare(lazy_sandbox=True, prepare_trace=trace)

    assert isinstance(pair[0], ws.LazySandboxWorkspaceProxy)
    assert not acquire.await_count, "过期条目触发了 eager 探测/重建"
    assert trace.notes["sandbox"] == "lazy"
    assert "沙箱=待按需拉起" in trace.summary()


@pytest.mark.asyncio
async def test_entry_without_probe_record_is_treated_as_stale(tmp_path, monkeypatch):
    """连验证记录都没有（别的路径塞进来的条目）同样按「未确认」处理。"""
    _patch_common(monkeypatch, tmp_path, policy=SANDBOX_POLICY_DOCKER)
    _seed_stale_docker_entry(tmp_path, monkeypatch, verified_ago=None)
    acquire = AsyncMock()
    monkeypatch.setattr(ws, "_acquire_docker_workspace", acquire)

    pair = await _prepare(lazy_sandbox=True)

    assert isinstance(pair[0], ws.LazySandboxWorkspaceProxy)
    acquire.assert_not_awaited()


@pytest.mark.asyncio
async def test_recently_verified_entry_is_reused_eagerly(tmp_path, monkeypatch):
    """刚确认过活着的沙箱仍然直接复用（不走代理、不重建）。"""
    _patch_common(monkeypatch, tmp_path, policy=SANDBOX_POLICY_DOCKER)
    fake_ws, docker_key = _seed_stale_docker_entry(tmp_path, monkeypatch, verified_ago=1.0)
    acquire = AsyncMock(return_value=(fake_ws, docker_key))
    monkeypatch.setattr(ws, "_acquire_docker_workspace", acquire)

    trace = WorkspacePrepareTrace()
    pair = await _prepare(lazy_sandbox=True, prepare_trace=trace)

    assert pair[0] is fake_ws
    assert not isinstance(pair[0], ws.LazySandboxWorkspaceProxy)
    acquire.assert_awaited_once()
    assert trace.notes["sandbox"] == "reused"
    assert "沙箱=复用存活沙箱" in trace.summary()


@pytest.mark.asyncio
async def test_stale_entry_is_rebuilt_only_when_bash_actually_needs_it(tmp_path, monkeypatch):
    """代价被推迟到「真的要用沙箱」那一刻，而不是消失。"""
    _patch_common(monkeypatch, tmp_path, policy=SANDBOX_POLICY_DOCKER)
    fake_ws, docker_key = _seed_stale_docker_entry(tmp_path, monkeypatch, verified_ago=3600.0)
    acquire = AsyncMock(return_value=(fake_ws, docker_key))
    monkeypatch.setattr(ws, "_acquire_docker_workspace", acquire)

    pair = await _prepare(lazy_sandbox=True)
    proxy = pair[0]
    acquire.assert_not_awaited()

    # 首次真的需要沙箱（Bash / 脚本工具）时才拉起，并接到同一台容器上
    real = await proxy.ensure_ready()

    assert real is fake_ws
    acquire.assert_awaited_once()


# ── 3. 同步磁盘 IO 必须离开事件循环 ────────────────────────────


@pytest.mark.asyncio
async def test_skill_discovery_runs_off_the_event_loop_thread(tmp_path, monkeypatch):
    """技能发现仍是同步磁盘 IO，必须在工作线程里跑；会话不再物化技能副本。"""
    _patch_common(monkeypatch, tmp_path)
    loop_thread = threading.get_ident()
    seen: dict[str, int] = {}
    def _discover(**_kwargs):
        seen["discovery"] = threading.get_ident()
        return []

    monkeypatch.setattr(ws, "discover_platform_skill_paths", _discover)

    await _prepare()

    assert seen["discovery"] != loop_thread, "技能发现仍在事件循环线程里跑"
    # 会话技能副本已不再物化（播种链路整体下线）
    workdir = ws.resolve_session_workdir(
        root=str(tmp_path),
        user_id="101",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        conversation_id="conv-trace",
    )
    seed = os.path.join(workdir, "skills", ".seed")
    assert os.path.isdir(seed) and os.listdir(seed) == []


@pytest.mark.asyncio
async def test_host_only_degradation_no_longer_seeds_session_skills(tmp_path, monkeypatch):
    """降级路径同样不再播种/扫描：技能正文走 read_skill_instruction，会话副本没有读取方。"""
    import inspect

    _patch_common(monkeypatch, tmp_path)
    source = inspect.getsource(ws.build_host_only_workspace)
    assert "discover_platform_skill_paths(" not in source, "降级路径不应再扫描技能库"
    assert "get_forbidden_skill_ids(" not in source, "降级路径不应再查权限集合"
    assert "skill_paths=[]" in source, "仍必须传空 skill_paths（唯一防二次复制的闸门）"

    local_ws = await ws.build_host_only_workspace(
        user_id="101",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        conversation_id="conv-degrade",
    )

    assert local_ws is not None

    workdir = ws.resolve_session_workdir(
        root=str(tmp_path),
        user_id="101",
        user_name="tester",
        user_info={"user_id": 101, "user_name": "tester"},
        conversation_id="conv-degrade",
    )
    seed = os.path.join(workdir, "skills", ".seed")
    assert os.path.isdir(seed)
    assert os.listdir(seed) == []
