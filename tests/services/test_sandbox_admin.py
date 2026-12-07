"""管理员沙箱实例巡检与运维服务（sandbox_admin）单元测试。

覆盖核心安全边界与运维契约：
1. 非沙箱容器/Pod（缺少 ``agentscope.workspace=true``）一律拒绝（403），绝不误删平台主服务；
2. Docker/K8s 列表准确归类为 managed / orphan / zombie，并计算空闲剩余时间；
3. ``include_stats=True`` 正确解析 Docker stats（CPU/内存/PIDs）且单台超时不拖垮列表；
4. 详情接口返回脱敏日志；
5. Kill 同步逐出进程内缓存、删除实体并回收孤儿技能目录；
6. Restart 对 Docker 与 K8s 均统一逐出缓存并删除旧实体（避免 Docker 原地 restart 杀掉 Gateway），下次使用自动拉起全新健康沙箱；
7. 一键清理（cleanup_stale）只清理 zombie +（可选）orphan，跳过 Terminating，绝不触碰 managed 活跃沙箱；
8. 阻断非法/路径穿越 target_id，Paused 容器不触发 exec/stats，且支持 bytes 日志与 gateway.log 读取。
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.ai.runtime.agentscope import sandbox_admin as admin
from app.services.ai.runtime.agentscope import workspace as ws

pytestmark = pytest.mark.no_infrastructure


@pytest.fixture(autouse=True)
def _clean_workspace_caches():
    ws.clear_workspace_cache()
    yield
    ws.clear_workspace_cache()


class _FakeDockerContainer:
    def __init__(
        self,
        *,
        cid: str,
        name: str,
        workspace_id: str | None,
        is_sandbox: bool = True,
        state: str = "running",
        status_text: str = "Up 10 minutes",
        created: float | None = None,
        init_enabled: bool = True,
        logs: list[str] | None = None,
        stats_payload: dict | None = None,
        fail_restart: bool = False,
        mounts: list[dict] | None = None,
    ) -> None:
        self.id = cid
        self.name = name
        self.deleted = False
        self.restarted = False
        self.fail_restart = fail_restart
        self._logs = logs if logs is not None else ["line1\n", "line2\n"]
        self._stats = stats_payload
        labels: dict[str, str] = {}
        if is_sandbox:
            labels["agentscope.workspace"] = "true"
        if workspace_id is not None:
            labels["agentscope.workspace.id"] = workspace_id
        self._labels = labels
        self._state = state
        self._init_enabled = init_enabled
        #: 挂载表：默认只带 /workspace，需要覆盖技能挂载的用例可显式传入。
        self._mounts = (
            mounts
            if mounts is not None
            else [
                {
                    "Source": "/app/data/agent_workspaces/u1",
                    "Destination": "/workspace",
                    "RW": True,
                }
            ]
        )
        self._container = {
            "Id": cid,
            "Names": [f"/{name}"],
            "Image": "agentscope-workspace:test",
            "State": state,
            "Status": status_text,
            "Created": created if created is not None else time.time() - 600,
            "Labels": labels,
            "Mounts": list(self._mounts),
        }

    async def show(self) -> dict:
        return {
            "Id": self.id,
            "Name": f"/{self.name}",
            "Created": "2026-11-28T12:00:00Z",
            "Config": {"Image": "agentscope-workspace:test", "Labels": dict(self._labels)},
            "HostConfig": {"Init": self._init_enabled, "Memory": 2 * 1024**3, "PidsLimit": 512},
            "State": {
                "Status": self._state,
                "Running": self._state in ("running", "paused"),
                "Paused": self._state == "paused",
                "Dead": self._state == "dead",
                "OOMKilled": self._state == "exited",
                "ExitCode": 137 if self._state == "exited" else 0,
                "StartedAt": "2026-11-28T12:00:01Z",
            },
            "Mounts": list(self._mounts),
        }

    async def delete(self, force: bool = False) -> None:
        self.deleted = True

    async def restart(self, *, t: int | None = None) -> None:
        if self.fail_restart:
            raise RuntimeError("daemon restart failed")
        self.restarted = True

    async def log(self, **kwargs):
        return list(self._logs)

    async def stats(self, *, stream: bool = False):
        if self._stats is None:
            return []
        return [self._stats]


class _FakeDockerClient:
    def __init__(self, containers: list[_FakeDockerContainer]) -> None:
        self._by_key: dict[str, _FakeDockerContainer] = {}
        self._all = list(containers)
        for c in containers:
            self._by_key[c.id] = c
            self._by_key[c.name] = c
        self.closed = False
        self.containers = SimpleNamespace(list=self._list, get=self._get)

    async def _list(self, all: bool = True, filters: dict | None = None):
        assert filters == {"label": ["agentscope.workspace=true"]}
        return [
            c
            for c in self._all
            if c._labels.get("agentscope.workspace") == "true"
        ]

    async def _get(self, tid: str):
        if tid in self._by_key:
            return self._by_key[tid]
        exc = RuntimeError(f"no such container {tid}")
        exc.status = 404  # type: ignore[attr-defined]
        raise exc

    async def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_list_docker_admin_sandboxes_classifies_and_enriches_stats(monkeypatch):
    now = time.time()
    managed_id = "alice__1-aaaaaaaaaaaa"
    c_managed = _FakeDockerContainer(
        cid="111111111111aaaa",
        name=f"as_ws_{managed_id}",
        workspace_id=managed_id,
        state="running",
        created=now - 300,
        stats_payload={
            "cpu_stats": {
                "cpu_usage": {"total_usage": 300_000_000},
                "system_cpu_usage": 2_000_000_000,
                "online_cpus": 2,
            },
            "precpu_stats": {
                "cpu_usage": {"total_usage": 200_000_000},
                "system_cpu_usage": 1_000_000_000,
            },
            "memory_stats": {
                "usage": 220 * 1024 * 1024,
                "limit": 2 * 1024**3,
                "stats": {"inactive_file": 20 * 1024 * 1024},
            },
            "pids_stats": {"current": 12, "limit": 512},
        },
    )
    c_orphan = _FakeDockerContainer(
        cid="222222222222bbbb",
        name="as_ws_bob__2-bbbbbbbbbbbb",
        workspace_id="bob__2-bbbbbbbbbbbb",
        state="running",
        created=now - 7200,
    )
    c_zombie = _FakeDockerContainer(
        cid="333333333333cccc",
        name="as_ws_carl__3-cccccccccccc",
        workspace_id="carl__3-cccccccccccc",
        state="exited",
        status_text="Exited (137) 1 hour ago",
        created=now - 3600,
    )
    c_platform = _FakeDockerContainer(
        cid="999999999999ffff",
        name="nanzi-ai-agent",
        workspace_id=None,
        is_sandbox=False,
        state="running",
    )

    cache_key = "/data::alice__1::aaaaaaaaaaaa::docker"
    ws._docker_workspace_cache[cache_key] = SimpleNamespace(
        _platform_workspace_id=managed_id,
        _platform_container_id=c_managed.id,
    )
    ws._docker_workspace_last_used[cache_key] = time.monotonic() - 120
    ws._docker_workspace_refcounts[cache_key] = 0

    fake = _FakeDockerClient([c_managed, c_orphan, c_zombie, c_platform])
    import aiodocker

    monkeypatch.setattr(aiodocker, "Docker", lambda *a, **k: fake)
    monkeypatch.setattr(
        ws, "resolve_effective_sandbox_idle_seconds", AsyncMock(return_value=900.0)
    )

    data = await admin.list_admin_sandboxes(backend="docker", include_stats=True)
    assert data["available"] is True
    assert data["summary"] == {"all": 3, "managed": 1, "orphan": 1, "zombie": 1}
    # 排序：zombie -> orphan -> managed
    assert [it["category"] for it in data["items"]] == ["zombie", "orphan", "managed"]
    managed_item = data["items"][2]
    assert managed_item["user_key"] == "alice__1"
    assert managed_item["skill_token"] == "aaaaaaaaaaaa"
    assert managed_item["cpu_percent"] == 20.0
    assert managed_item["memory_usage_bytes"] == 200 * 1024 * 1024
    assert managed_item["pids_current"] == 12
    assert managed_item["idle_seconds_left"] is not None
    assert 700 <= managed_item["idle_seconds_left"] <= 800
    # 未被引用时阈值就是配置值本身；页面据此说明「没有放宽」
    assert managed_item["idle_seconds"] == 900
    assert managed_item["idle_multiplier"] == 1.0


@pytest.mark.asyncio
async def test_admin_rejects_non_sandbox_docker_container(monkeypatch):
    """★ 安全边界：非沙箱容器（缺少 agentscope.workspace=true）必须被拒绝。"""
    c_platform = _FakeDockerContainer(
        cid="platform-001",
        name="nanzi-ai-agent",
        workspace_id=None,
        is_sandbox=False,
    )
    fake = _FakeDockerClient([c_platform])
    import aiodocker

    monkeypatch.setattr(aiodocker, "Docker", lambda *a, **k: fake)

    with pytest.raises(admin.SandboxAdminTargetError) as exc_info:
        await admin.get_admin_sandbox_detail(backend="docker", target_id="platform-001")
    assert exc_info.value.status_code == 403

    kill_res = await admin.kill_admin_sandboxes(
        backend="docker", target_ids=["platform-001"]
    )
    assert kill_res["succeeded"] == 0
    assert kill_res["failed"] == 1
    assert c_platform.deleted is False


@pytest.mark.asyncio
async def test_docker_restart_evicts_cache_and_removes_container_for_clean_gateway_rebuild(monkeypatch):
    """★ Docker 重置不原地 container.restart()（避免杀掉 Gateway 只剩 sleep），而是逐出缓存并删除旧容器。"""
    wid_ok = "u1-aaaaaaaaaaaa"
    c_ok = _FakeDockerContainer(
        cid="ok-1",
        name=f"as_ws_{wid_ok}",
        workspace_id=wid_ok,
        state="running",
    )
    c_dead = _FakeDockerContainer(
        cid="dead-1",
        name="as_ws_u2-bbbbbbbbbbbb",
        workspace_id="u2-bbbbbbbbbbbb",
        state="dead",
    )
    cache_key = f"/data::u1::aaaaaaaaaaaa::docker"
    ws._docker_workspace_cache[cache_key] = SimpleNamespace(
        _platform_workspace_id=wid_ok, _platform_container_id="ok-1"
    )
    ws._docker_workspace_locks[cache_key] = asyncio.Lock()
    ws._docker_workspace_last_used[cache_key] = time.monotonic()

    fake = _FakeDockerClient([c_ok, c_dead])
    import aiodocker

    monkeypatch.setattr(aiodocker, "Docker", lambda *a, **k: fake)
    monkeypatch.setattr(
        ws, "_reclaim_orphan_sandbox_skills_dir_for_workspace_id", AsyncMock(return_value=None)
    )

    res = await admin.restart_admin_sandboxes(
        backend="docker", target_ids=["ok-1", "dead-1"]
    )
    assert res["succeeded"] == 2
    assert c_ok.restarted is False, "禁止原地 restart 留下无 Gateway 的假活容器"
    assert c_ok.deleted is True
    assert cache_key not in ws._docker_workspace_cache
    assert c_dead.deleted is True
    actions = {r["id"]: r["action"] for r in res["results"]}
    assert actions["ok-1"] == "reset_for_recreate"
    assert actions["dead-1"] == "reset_for_recreate"


@pytest.mark.asyncio
async def test_cleanup_stale_never_touches_managed_sandboxes(monkeypatch):
    """★ 一键清理只删 orphan + zombie，绝不触碰进程受管的活跃沙箱。"""
    managed_id = "u1-111111111111"
    c_managed = _FakeDockerContainer(
        cid="m1", name=f"as_ws_{managed_id}", workspace_id=managed_id, state="running"
    )
    c_orphan = _FakeDockerContainer(
        cid="o1", name="as_ws_u2-222222222222", workspace_id="u2-222222222222", state="running"
    )
    c_zombie = _FakeDockerContainer(
        cid="z1", name="as_ws_u3-333333333333", workspace_id="u3-333333333333", state="exited"
    )
    cache_key = "/data::u1::111111111111::docker"
    ws._docker_workspace_cache[cache_key] = SimpleNamespace(
        _platform_workspace_id=managed_id, _platform_container_id="m1"
    )
    ws._docker_workspace_locks[cache_key] = asyncio.Lock()
    ws._docker_workspace_last_used[cache_key] = time.monotonic()

    fake = _FakeDockerClient([c_managed, c_orphan, c_zombie])
    import aiodocker

    monkeypatch.setattr(aiodocker, "Docker", lambda *a, **k: fake)
    monkeypatch.setattr(
        ws, "resolve_effective_sandbox_idle_seconds", AsyncMock(return_value=900.0)
    )
    monkeypatch.setattr(
        ws, "_reclaim_orphan_sandbox_skills_dir_for_workspace_id", AsyncMock(return_value=None)
    )

    res = await admin.cleanup_stale_admin_sandboxes(
        backend="docker", include_running_orphans=True
    )
    assert res["succeeded"] == 2
    assert c_managed.deleted is False
    assert c_orphan.deleted is True
    assert c_zombie.deleted is True
    assert cache_key in ws._docker_workspace_cache


@pytest.mark.asyncio
async def test_k8s_admin_list_rejects_non_sandbox_and_deletes_with_uid(monkeypatch):
    k8s_client = pytest.importorskip("kubernetes_asyncio.client")
    k8s_config = pytest.importorskip("kubernetes_asyncio.config")
    from app.services.ai.runtime.agentscope import k8s_workspace as kws

    now_dt = datetime.now(timezone.utc)
    sandbox_pod = SimpleNamespace(
        metadata=SimpleNamespace(
            name="as-ws-alice--1-aaaaaaaaaaaa",
            uid="uid-sandbox-1",
            labels={
                "agentscope.workspace": "true",
                "agentscope.workspace.id": "alice__1-aaaaaaaaaaaa",
            },
            creation_timestamp=now_dt - timedelta(hours=2),
            deletion_timestamp=None,
        ),
        spec=SimpleNamespace(
            node_name="worker-1",
            containers=[
                SimpleNamespace(
                    name="workspace",
                    image="nanzi-sandbox-k8s:1.0.0",
                    resources=SimpleNamespace(limits={"cpu": "1", "memory": "1Gi"}),
                    volume_mounts=[],
                )
            ],
            volumes=[],
        ),
        status=SimpleNamespace(
            phase="Running",
            reason=None,
            pod_ip="10.244.0.10",
            container_statuses=[SimpleNamespace(ready=True, state=None)],
        ),
    )
    platform_pod = SimpleNamespace(
        metadata=SimpleNamespace(
            name="nanzi-ai-agent-deploy-xyz",
            uid="uid-platform-1",
            labels={"app": "nanzi-ai-agent"},
            creation_timestamp=now_dt - timedelta(days=5),
            deletion_timestamp=None,
        ),
        spec=SimpleNamespace(node_name="worker-1", containers=[], volumes=[]),
        status=SimpleNamespace(phase="Running", reason=None, pod_ip="10.244.0.2", container_statuses=[]),
    )
    deleted_calls: list[dict] = []

    class _FakeCoreV1:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def list_namespaced_pod(self, namespace=None, label_selector=None):
            return SimpleNamespace(items=[sandbox_pod])

        async def read_namespaced_pod(self, name=None, namespace=None):
            if name == sandbox_pod.metadata.name:
                return sandbox_pod
            if name == platform_pod.metadata.name:
                return platform_pod
            exc = RuntimeError("not found")
            exc.status = 404  # type: ignore[attr-defined]
            raise exc

        async def delete_namespaced_pod(self, name=None, namespace=None, body=None):
            deleted_calls.append({"name": name, "namespace": namespace, "body": body})

    class _FakeApiClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(k8s_client, "ApiClient", _FakeApiClient)
    monkeypatch.setattr(k8s_client, "CoreV1Api", _FakeCoreV1)
    monkeypatch.setattr(k8s_config, "load_incluster_config", lambda: None)
    monkeypatch.setattr(kws, "resolve_sandbox_namespace", lambda _: "nanzi-ai-agent")
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get", AsyncMock(return_value="nanzi-ai-agent")
    )
    monkeypatch.setattr(
        ws, "resolve_effective_sandbox_idle_seconds", AsyncMock(return_value=900.0)
    )
    monkeypatch.setattr(
        ws, "_reclaim_orphan_sandbox_skills_dir_for_workspace_id", AsyncMock(return_value=None)
    )

    listing = await admin.list_admin_sandboxes(backend="k8s", include_stats=False)
    assert listing["available"] is True
    assert listing["summary"]["orphan"] == 1

    res = await admin.kill_admin_sandboxes(
        backend="k8s",
        target_ids=[sandbox_pod.metadata.name, platform_pod.metadata.name],
    )
    assert res["succeeded"] == 1
    assert res["failed"] == 1
    assert len(deleted_calls) == 1
    assert deleted_calls[0]["name"] == sandbox_pod.metadata.name
    assert deleted_calls[0]["body"].preconditions.uid == "uid-sandbox-1"


@pytest.mark.asyncio
async def test_rejects_path_traversal_target_id_and_paused_container_skips_exec_stats(monkeypatch):
    """★ 安全与边界：阻断路径穿越 target_id；Paused 容器（Running=True, Paused=True）跳过 exec 与 stats。"""
    exec_called = False
    stats_called = False

    class _PausedContainer(_FakeDockerContainer):
        async def exec(self, **kwargs):
            nonlocal exec_called
            exec_called = True
            raise AssertionError("Paused 容器不应发起 exec")

        async def stats(self, *, stream: bool = False):
            nonlocal stats_called
            stats_called = True
            raise AssertionError("Paused 容器不应拉取 stats")

    c_paused = _PausedContainer(
        cid="444444444444dddd",
        name="as_ws_paused__9-dddddddddddd",
        workspace_id="paused__9-dddddddddddd",
        state="paused",
        logs=[b"byte-line-1\n", b"byte-line-2\n"],
    )
    fake = _FakeDockerClient([c_paused])
    import aiodocker

    monkeypatch.setattr(aiodocker, "Docker", lambda *a, **k: fake)

    with pytest.raises(admin.SandboxAdminTargetError) as bad_exc:
        await admin.get_admin_sandbox_detail(backend="docker", target_id="../images/json")
    assert bad_exc.value.status_code == 400

    detail = await admin.get_admin_sandbox_detail(
        backend="docker", target_id="444444444444dddd"
    )
    assert exec_called is False
    assert stats_called is False
    assert "byte-line-1" in detail["logs"]
    assert "b'" not in detail["logs"]

    with pytest.raises(admin.SandboxAdminTargetError) as over_limit:
        await admin.kill_admin_sandboxes(
            backend="docker", target_ids=[f"c-{i}" for i in range(admin.ADMIN_BATCH_MAX_TARGETS + 1)]
        )
    assert over_limit.value.status_code == 400

    # 无 Docker socket 时 aiodocker.Docker() 抛 AssertionError，必须转为 503 而非 500
    def _raise_assertion(*_a, **_k):
        raise AssertionError

    monkeypatch.setattr(aiodocker, "Docker", _raise_assertion)
    with pytest.raises(admin.SandboxAdminTargetError) as no_sock:
        await admin.get_admin_sandbox_detail(backend="docker", target_id="444444444444dddd")
    assert no_sock.value.status_code == 503


@pytest.mark.asyncio
async def test_k8s_cleanup_skips_terminating_and_tolerates_409_412(monkeypatch):
    """★ K8s 一键清理跳过 Terminating Pod，且并发 409/412 按幂等成功处理。"""
    k8s_client = pytest.importorskip("kubernetes_asyncio.client")
    k8s_config = pytest.importorskip("kubernetes_asyncio.config")
    from app.services.ai.runtime.agentscope import k8s_workspace as kws

    now_dt = datetime.now(timezone.utc)
    terminating_pod = SimpleNamespace(
        metadata=SimpleNamespace(
            name="as-ws-term-111111111111",
            uid="uid-term-1",
            labels={"agentscope.workspace": "true", "agentscope.workspace.id": "term-111111111111"},
            creation_timestamp=now_dt - timedelta(hours=1),
            deletion_timestamp=now_dt,
        ),
        spec=SimpleNamespace(node_name="w1", containers=[], volumes=[]),
        status=SimpleNamespace(phase="Running", reason=None, pod_ip="10.0.0.1", container_statuses=[]),
    )
    zombie_pod = SimpleNamespace(
        metadata=SimpleNamespace(
            name="as-ws-zomb-222222222222",
            uid="uid-zomb-2",
            labels={"agentscope.workspace": "true", "agentscope.workspace.id": "zomb-222222222222"},
            creation_timestamp=now_dt - timedelta(hours=3),
            deletion_timestamp=None,
        ),
        spec=SimpleNamespace(node_name="w1", containers=[], volumes=[]),
        status=SimpleNamespace(phase="Failed", reason="OOMKilled", pod_ip="", container_statuses=[]),
    )
    deleted_names: list[str] = []

    class _FakeCoreV1:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def list_namespaced_pod(self, namespace=None, label_selector=None):
            return SimpleNamespace(items=[terminating_pod, zombie_pod])

        async def read_namespaced_pod(self, name=None, namespace=None):
            return zombie_pod if name == zombie_pod.metadata.name else terminating_pod

        async def delete_namespaced_pod(self, name=None, namespace=None, body=None):
            deleted_names.append(name)
            exc = RuntimeError("precondition failed")
            exc.status = 412  # type: ignore[attr-defined]
            raise exc

    class _FakeApiClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(k8s_client, "ApiClient", _FakeApiClient)
    monkeypatch.setattr(k8s_client, "CoreV1Api", _FakeCoreV1)
    monkeypatch.setattr(k8s_config, "load_incluster_config", lambda: None)
    monkeypatch.setattr(kws, "resolve_sandbox_namespace", lambda _: "nanzi-ai-agent")
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get", AsyncMock(return_value="nanzi-ai-agent")
    )
    monkeypatch.setattr(
        ws, "resolve_effective_sandbox_idle_seconds", AsyncMock(return_value=900.0)
    )
    monkeypatch.setattr(
        ws, "_reclaim_orphan_sandbox_skills_dir_for_workspace_id", AsyncMock(return_value=None)
    )

    res = await admin.cleanup_stale_admin_sandboxes(
        backend="k8s", include_running_orphans=True
    )
    assert deleted_names == [zombie_pod.metadata.name]
    assert res["succeeded"] == 1
    assert res["failed"] == 0


def test_idle_multiplier_widens_only_while_a_session_holds_the_reference():
    """引用态放宽（当前 2 倍）：页面显示的剩余时间与回收器判定必须来自同一个倍数。

    用户疑问：配置 sandbox_idle_time=15 分钟，沙箱实例面板显示的回收时间比配置值大。
    多出来的那部分是 refcount > 0 时的倍数放宽（演进：4 倍 → 2 倍 → 1.2 倍；4 倍时默认 30 分钟
    要等 ~2 小时，2 倍时用户反馈「写 30 分钟、实际一小时才收」）。这里把倍数与剩余时间的
    换算钉死，防止将来只改回收器、不改展示（或反过来）造成「显示 30 实际 15」的口径分裂。
    """
    from app.services.ai.runtime.agentscope import sandbox_admin as admin
    from app.services.ai.runtime.agentscope import workspace as ws

    mult = ws.DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER
    # 页面文案已改成读 effective_idle_seconds / idle_multiplier（显示「阈值 36 分（会话
    # 引用 ×1.2）」），不再内部写死数字；这里只钉住常量值本身，防止误改成「等于没放宽」
    # 或又回到 2 倍以上的旧值。
    assert mult == 1.2, "放宽倍数调整时确认前端展示口径仍走 effective_idle_seconds"
    assert admin._idle_multiplier_for(0) == 1.0
    assert admin._idle_multiplier_for(1) == mult
    assert admin._idle_multiplier_for(7) == mult

    # 15 分钟（900 秒）基础阈值：未引用 900 秒、引用中 900 × 倍数
    assert admin._compute_idle_seconds_left(
        last_used=0.0, refcount=0, idle_seconds=900.0, now_monotonic=0.0
    ) == 900
    assert admin._compute_idle_seconds_left(
        last_used=0.0, refcount=1, idle_seconds=900.0, now_monotonic=0.0
    ) == int(900 * mult)
    # 已空闲超过基础阈值但未到放宽阈值时，仍有余量而不是 0
    assert admin._compute_idle_seconds_left(
        last_used=0.0, refcount=1, idle_seconds=900.0, now_monotonic=1000.0
    ) == int(900 * mult - 1000)


# ---------------------------------------------------------------------------
# 技能集合列：管理员据此判断「切了智能体到底换没换台沙箱」
#
# 沙箱身份 = 用户 + 技能集合令牌，令牌由「入选的技能目录集合」算出。直挂模式下每个允许
# 的公共技能对应一条只读挂载（Docker bind mount / K8s subPath），所以**挂载表本身就是
# 容器里真实可用的技能清单**，不必进容器 ls，也跨进程/跨重启都准。
# ---------------------------------------------------------------------------


def test_skill_ids_from_mount_paths_filters_sort_and_dedupes():
    """只认 skills_root 下一层且非点开头的目录名，其余（父目录/更深/隐藏）都不算技能。"""
    paths = [
        "/workspace/skills",
        "/workspace/skills/skill-b",
        "/workspace/skills/skill-a",
        "/workspace/skills/skill-a",  # 重复
        "/workspace/skills/.tmp-1234",  # 隐藏目录：发布过程中的临时目录，不是技能
        "/workspace/skills/nested/deeper",  # 更深一层，不是技能根
        "/workspace/personal-skills",
        "",
    ]
    assert admin._skill_ids_from_mount_paths(
        paths, skills_root="/workspace/skills"
    ) == ["skill-a", "skill-b"]


def test_admin_sandbox_skill_fields_marks_enumerable_and_personal():
    fields = admin._admin_sandbox_skill_fields(
        ["/workspace", "/workspace/skills/skill-a", "/workspace/personal-skills"],
        skills_root="/workspace/skills",
        personal_skills_root="/workspace/personal-skills",
        limit=1,
    )
    assert fields["skill_ids"] == ["skill-a"]
    assert fields["skill_count"] == 1
    assert fields["skills_truncated"] is False
    assert fields["skills_enumerable"] is True
    assert fields["personal_skills_mounted"] is True


def test_admin_sandbox_skill_fields_reports_unenumerable_for_seed_layout():
    """回退布局只挂一个技能目录（无逐技能挂载点）→ 名单不可枚举，只能看令牌。"""
    fields = admin._admin_sandbox_skill_fields(
        ["/workspace"],
        skills_root="/workspace/skills",
        personal_skills_root="/workspace/personal-skills",
    )
    assert fields["skill_ids"] == []
    assert fields["skill_count"] == 0
    assert fields["skills_enumerable"] is False
    assert fields["personal_skills_mounted"] is False


@pytest.mark.asyncio
async def test_docker_admin_listing_and_detail_expose_skill_ids(monkeypatch):
    """列表与详情都要带技能集合；列表按 ADMIN_SKILL_IDS_IN_LIST 截断但仍给全量计数。"""
    workspace_id = "alice__1-aaaaaaaaaaaa"
    skill_mounts = [
        {"Source": "/app/data/agent_workspaces/u1", "Destination": "/workspace", "RW": True},
        {
            "Source": "/app/data/skills/skill-a",
            "Destination": "/workspace/skills/skill-a",
            "RW": False,
        },
        {
            "Source": "/app/data/skills/skill-b",
            "Destination": "/workspace/skills/skill-b",
            "RW": False,
        },
        {
            "Source": "/app/data/agent_workspaces/u1/sandbox/personal-skills",
            "Destination": "/workspace/personal-skills",
            "RW": False,
        },
    ]
    container = _FakeDockerContainer(
        cid="111111111111aaaa",
        name=f"as_ws_{workspace_id}",
        workspace_id=workspace_id,
        state="running",
        mounts=skill_mounts,
    )
    fake = _FakeDockerClient([container])
    import aiodocker

    monkeypatch.setattr(aiodocker, "Docker", lambda *a, **k: fake)
    monkeypatch.setattr(
        ws, "resolve_effective_sandbox_idle_seconds", AsyncMock(return_value=900.0)
    )

    listing = await admin.list_admin_sandboxes(backend="docker", include_stats=False)
    item = listing["items"][0]
    assert item["skill_ids"] == ["skill-a", "skill-b"]
    assert item["skill_count"] == 2
    assert item["skills_enumerable"] is True
    assert item["personal_skills_mounted"] is True
    # 令牌只由公共技能集合派生，个人技能整目录挂载不进列表也不改令牌
    assert "skill-a" not in item["skill_token"]

    detail = await admin.get_admin_sandbox_detail(
        backend="docker", target_id=container.id, tail=10
    )
    assert detail["skill_ids"] == ["skill-a", "skill-b"]
    assert detail["skill_count"] == 2


@pytest.mark.asyncio
async def test_k8s_admin_listing_exposes_skill_ids_from_volume_mounts(monkeypatch):
    """K8s 侧同口径：直挂模式的逐技能 subPath 挂载即技能清单。"""
    k8s_client = pytest.importorskip("kubernetes_asyncio.client")
    k8s_config = pytest.importorskip("kubernetes_asyncio.config")

    now_dt = datetime.now(timezone.utc)
    pod = SimpleNamespace(
        metadata=SimpleNamespace(
            name="as-ws-alice--1-aaaaaaaaaaaa",
            uid="uid-skill-1",
            labels={
                "agentscope.workspace": "true",
                "agentscope.workspace.id": "alice__1-aaaaaaaaaaaa",
            },
            creation_timestamp=now_dt - timedelta(minutes=5),
            deletion_timestamp=None,
        ),
        spec=SimpleNamespace(
            node_name="worker-1",
            containers=[
                SimpleNamespace(
                    name="workspace",
                    image="nanzi-sandbox-k8s:1.0.0",
                    resources=SimpleNamespace(limits={}),
                    volume_mounts=[
                        SimpleNamespace(mount_path="/workspace", sub_path="u1/u1", read_only=False),
                        SimpleNamespace(
                            mount_path="/workspace/skills", sub_path="", read_only=False
                        ),
                        SimpleNamespace(
                            mount_path="/workspace/skills/skill-a",
                            sub_path="sandbox/skills-aaaaaaaaaaaa/skill-a",
                            read_only=True,
                        ),
                        SimpleNamespace(
                            mount_path="/workspace/personal-skills",
                            sub_path="u1/u1/skills",
                            read_only=True,
                        ),
                    ],
                )
            ],
            volumes=[],
        ),
        status=SimpleNamespace(
            phase="Running",
            reason=None,
            pod_ip="10.244.0.10",
            container_statuses=[SimpleNamespace(ready=True, state=None)],
        ),
    )

    class _FakeCoreV1:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def list_namespaced_pod(self, namespace=None, label_selector=None):
            return SimpleNamespace(items=[pod])

    class _FakeApiClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(k8s_client, "ApiClient", _FakeApiClient)
    monkeypatch.setattr(k8s_client, "CoreV1Api", _FakeCoreV1)
    monkeypatch.setattr(k8s_config, "load_incluster_config", lambda: None)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.resolve_sandbox_namespace",
        lambda _: "nanzi-ai-agent",
    )
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get", AsyncMock(return_value="nanzi-ai-agent")
    )
    monkeypatch.setattr(
        ws, "resolve_effective_sandbox_idle_seconds", AsyncMock(return_value=900.0)
    )

    listing = await admin.list_admin_sandboxes(backend="k8s", include_stats=False)
    item = listing["items"][0]
    assert item["skill_ids"] == ["skill-a"]
    assert item["skill_count"] == 1
    assert item["skills_enumerable"] is True
    assert item["personal_skills_mounted"] is True
