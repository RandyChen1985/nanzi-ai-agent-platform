"""P1：旧 ``sandbox/skills-<令牌>`` 清理的边界修复。

三处缺陷：
1. Docker/K8s 的 ``skill_paths`` 已剔除个人技能，逐项清理分支会把旧 ``.seed`` 里
   仍合法的个人技能当成平台残留删掉；
2. 清理不在 ``_sandbox_host_prepare_lock`` 内，且只看本进程缓存，其他 Worker 正在
   用的旧 layout 会被误删；
3. DooD 下 ``host_workdir`` 是宿主机路径，平台容器内 ``os.listdir`` 静默为空 →
   清理永远不会发生。
"""

from pathlib import Path

import pytest

from app.services.ai.runtime.agentscope import workspace as ws

pytestmark = pytest.mark.no_infrastructure


def _skill(root: Path, skill_id: str, *, enabled: bool = True) -> Path:
    skill_dir = root / skill_id
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {skill_id}\nenabled: {str(enabled).lower()}\n---\n",
        encoding="utf-8",
    )
    return skill_dir


def _host(tmp_path: Path) -> Path:
    host = tmp_path / "workspaces" / "user-1"
    host.mkdir(parents=True)
    return host


def _seed(host: Path, layout: str, skill_id: str) -> Path:
    root = Path(ws._sandbox_skills_dir(str(host), layout))
    target = root / ws.SANDBOX_SKILL_SEED_DIR_NAME / skill_id
    target.mkdir(parents=True, exist_ok=True)
    (target / "SKILL.md").write_text(
        f"---\nname: {skill_id}\n---\n", encoding="utf-8"
    )
    return target


def test_allowed_ids_include_enabled_personal_skills(tmp_path):
    """allowed 必须包含仍启用的个人技能（调用方传入的公共 skill_paths 没有它们）。"""
    host = _host(tmp_path)
    _skill(host / "skills", "mine")
    _skill(host / "skills", "disabled-mine", enabled=False)
    public = tmp_path / "public" / "pub-a"
    public.mkdir(parents=True)

    allowed = ws._sandbox_cleanup_allowed_skill_ids([str(public)], str(host))

    assert "pub-a" in allowed
    assert "mine" in allowed
    assert "disabled-mine" not in allowed


def test_cleanup_keeps_personal_copy_when_allowed_ids_include_it(tmp_path, monkeypatch):
    """逐项清理：合法个人技能保留、被禁公共技能清掉，不能只拿公共路径当白名单。"""
    host = _host(tmp_path)
    _skill(host / "skills", "mine")
    personal = _seed(host, "old-layout", "mine")
    forbidden = _seed(host, "old-layout", "forbidden-pub")
    # 模拟 agent 自建技能（不在 seed/账本里）→ 走逐项清理分支，而不是整目录回收。
    self_built = (
        Path(ws._sandbox_skills_dir(str(host), "old-layout")) / "agent-1" / "self-built"
    )
    self_built.mkdir(parents=True)
    (self_built / "SKILL.md").write_text("---\nname: self\n---\n", encoding="utf-8")
    monkeypatch.setattr(ws, "_docker_workspace_cache", {})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})

    allowed = ws._sandbox_cleanup_allowed_skill_ids([], str(host))
    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host), current_layout="new-layout", allowed_skill_ids=allowed
    )

    assert removed == 1
    assert personal.is_dir()
    assert self_built.is_dir()
    assert not forbidden.exists()


def test_cleanup_skips_layout_reported_in_use_by_another_worker(tmp_path, monkeypatch):
    """容器/Pod 标签反查到的其他 Worker 活跃 layout 必须跳过。"""
    host = _host(tmp_path)
    old = ws._sandbox_skills_dir(str(host), "old-layout")
    _seed(host, "old-layout", "alpha")
    monkeypatch.setattr(ws, "_docker_workspace_cache", {})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})

    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host),
        current_layout="new-layout",
        allowed_skill_ids=set(),
        externally_in_use_layouts={"old-layout"},
    )

    assert removed == 0
    assert Path(old).is_dir()


def test_cleanup_skips_fresh_layout_until_min_age(tmp_path, monkeypatch):
    """刚建的目录可能属于其他 Worker 正在拉起、容器还没出现的沙箱。"""
    host = _host(tmp_path)
    old = ws._sandbox_skills_dir(str(host), "old-layout")
    _seed(host, "old-layout", "alpha")
    monkeypatch.setattr(ws, "_docker_workspace_cache", {})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})

    removed = ws._cleanup_stale_sandbox_skill_layouts(
        str(host),
        current_layout="new-layout",
        allowed_skill_ids=set(),
        min_age_seconds=600.0,
    )

    assert removed == 0
    assert Path(old).is_dir()


@pytest.mark.asyncio
async def test_cleanup_entry_skips_when_external_activity_unknown(tmp_path, monkeypatch):
    """查不到其他 Worker 活跃集合时保守跳过，不能按本进程缓存就删。"""
    host = _host(tmp_path)
    _seed(host, "old-layout", "alpha")
    monkeypatch.setattr(ws, "_docker_workspace_cache", {})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})
    monkeypatch.setattr(
        ws,
        "_externally_active_sandbox_skill_layouts",
        _AsyncReturn(None),
    )

    removed = await ws._run_stale_sandbox_skill_layout_cleanup(
        str(host),
        current_layout="new-layout",
        allowed_skill_ids=set(),
        sandbox_user_key="user-1",
        policy=ws.SANDBOX_POLICY_DOCKER,
    )

    assert removed == 0
    assert Path(ws._sandbox_skills_dir(str(host), "old-layout")).is_dir()


class _AsyncReturn:
    def __init__(self, value):
        self.value = value

    async def __call__(self, *args, **kwargs):
        return self.value


@pytest.mark.asyncio
async def test_cleanup_entry_runs_after_external_probe(tmp_path, monkeypatch):
    """外部活跃集合确认不含旧 layout 后，才真正执行清理。"""
    host = _host(tmp_path)
    _seed(host, "old-layout", "alpha")
    old_dir = Path(ws._sandbox_skills_dir(str(host), "old-layout"))
    import os
    import time

    aged = time.time() - 3600
    os.utime(old_dir, (aged, aged))
    monkeypatch.setattr(ws, "_docker_workspace_cache", {})
    monkeypatch.setattr(ws, "_k8s_workspace_cache", {})
    monkeypatch.setattr(
        ws, "_externally_active_sandbox_skill_layouts", _AsyncReturn(set())
    )

    removed = await ws._run_stale_sandbox_skill_layout_cleanup(
        str(host),
        current_layout="new-layout",
        allowed_skill_ids=set(),
        sandbox_user_key="user-1",
        policy=ws.SANDBOX_POLICY_DOCKER,
    )

    assert removed == 1
    assert not old_dir.exists()


@pytest.mark.asyncio
async def test_external_probe_recognizes_long_user_key_with_team_signature(monkeypatch):
    """长用户键 + 团队签名的 workspace_id 前缀长度与普通令牌不同，不能被漏判。"""
    from types import SimpleNamespace

    long_key = "u" * 80 + "__1"
    skill_paths = ["/s/a"]
    token = ws._skill_paths_cache_token(skill_paths)
    workspace_id = ws._sandbox_workspace_id(long_key, skill_paths, "a" * 12)

    class FakeContainers:
        async def list(self, **kwargs):
            return [
                SimpleNamespace(
                    _container={
                        "Labels": {"agentscope.workspace.id": workspace_id},
                    }
                )
            ]

    class FakeDocker:
        def __init__(self):
            self.containers = FakeContainers()

        async def close(self):
            return None

    monkeypatch.setattr("aiodocker.Docker", FakeDocker)

    layouts = await ws._externally_active_sandbox_skill_layouts(
        user_key=long_key, policy=ws.SANDBOX_POLICY_DOCKER
    )

    assert token in layouts


@pytest.mark.asyncio
async def test_docker_dood_cleanup_uses_container_visible_workdir(tmp_path, monkeypatch):
    """DooD 下 host_workdir 是宿主机路径；平台进程的本地治理必须用容器可见路径。"""
    workspace_root = tmp_path / "data"
    workspace_root.mkdir()
    service_workdir = workspace_root / "user-1"
    service_workdir.mkdir()
    host_workdir = tmp_path / "host-only" / "user-1"

    captured: dict[str, object] = {}
    local_sync_calls: list[str] = []
    local_fingerprint_calls: list[str] = []

    async def fake_cleanup(workdir, **kwargs):
        captured["workdir"] = workdir
        captured["kwargs"] = kwargs
        return 0

    def fake_sync(workdir, layout=None):
        local_sync_calls.append(workdir)
        return 0, []

    def fake_commit(workdir, fingerprint, layout=None):
        local_fingerprint_calls.append(workdir)

    class FakeDockerWorkspace:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.is_alive = True

        async def initialize(self):
            return None

    monkeypatch.setattr(ws, "_resolve_docker_sandbox_host_workdir", lambda **_: str(host_workdir))
    monkeypatch.setattr(ws, "_resolve_docker_public_docs_source", lambda: None)
    monkeypatch.setattr(ws, "_resolve_docker_host_skills_root", _AsyncReturn(None))
    monkeypatch.setattr(
        ws, "_resolve_docker_sandbox_resource_limits", _AsyncReturn({})
    )
    monkeypatch.setattr(ws, "_run_stale_sandbox_skill_layout_cleanup", fake_cleanup)
    monkeypatch.setattr(ws, "_sync_public_skills_into_sandbox_partitions", fake_sync)
    monkeypatch.setattr(ws, "_commit_sandbox_skills_fingerprint", fake_commit)
    monkeypatch.setattr("agentscope.workspace.DockerWorkspace", FakeDockerWorkspace)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.workspace_container_mcp.build_container_tool_mcp",
        lambda **_kwargs: object(),
    )

    async def fake_config_get(key, default=None):
        return default

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_config_get)

    result = await ws._policy_docker_workspace(
        [],
        workspace_id="user-1",
        sandbox_user_key="user-1",
        workspace_root=str(workspace_root),
    )

    assert captured["workdir"] == str(service_workdir)
    assert result.kwargs["host_workdir"] == str(host_workdir)
    assert (service_workdir / "skills").is_dir()
    assert not host_workdir.exists()
    assert result._platform_sandbox_seed_skills_dir == str(
        ws._sandbox_skills_dir(str(service_workdir), ws._skill_paths_cache_token([]))
    )
    assert local_sync_calls == [str(service_workdir)]
    assert local_fingerprint_calls == [str(service_workdir)]
