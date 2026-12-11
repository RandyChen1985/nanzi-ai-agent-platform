"""沙箱公共技能零复制只读挂载（方案 A）专项单元测试。

覆盖：
1. Docker 直挂：tmpfs(/workspace/skills) + 逐个只读公共技能挂载 + 传 skill_paths=[] 阻断复制；
2. Docker DooD 路径探测：HOST_SKILLS_DIR 优先 -> self-inspect 覆盖挂载 -> HOST_DATA_DIR 映射 -> 容器内无法映射时自动回退 .seed；
3. K8s 共享 PVC 直挂：emptyDir(/workspace/skills) + 逐个只读 subPath + 传 skill_paths=[] + 宿主机不建 sandbox/skills-*；
4. 直挂指纹：已授权技能改动/os.replace 换 inode 必失效；未授权公共技能改动与个人技能改动均不触发容器重建。
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.ai.runtime.agentscope import workspace as ws
from app.services.ai.runtime.agentscope.docker_workspace import (
    build_docker_workspace_with_extra_binds,
)
from app.services.ai.runtime.agentscope.k8s_workspace import (
    build_k8s_workspace_with_nanzi_adapter,
)

pytestmark = pytest.mark.no_infrastructure


def _make_skill(root: Path, skill_id: str, body: str = "v1") -> Path:
    d = root / skill_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {skill_id}\ndescription: test\n---\n{body}\n",
        encoding="utf-8",
    )
    return d


@pytest.fixture(autouse=True)
def _clean_workspace_caches():
    ws.clear_workspace_cache()
    yield
    ws.clear_workspace_cache()


# ---------------------------------------------------------------------------
# 1. DooD 挂载源匹配与路径探测优先级
# ---------------------------------------------------------------------------


def test_match_docker_mount_source_prefers_exact_child_override():
    """compose 中 ~/.agents/skills:/app/data/skills 覆盖在 /app/data 之上时必须命中精确子挂载。"""
    mounts = [
        {"Type": "bind", "Source": "/opt/nanzi/data", "Destination": "/app/data"},
        {"Type": "bind", "Source": "/root/.agents/skills", "Destination": "/app/data/skills"},
    ]
    assert ws._match_docker_mount_source(mounts, "/app/data/skills") == "/root/.agents/skills"
    assert ws._match_docker_mount_source(mounts, "/app/data/docs") == "/opt/nanzi/data/docs"
    assert ws._match_docker_mount_source(mounts, "/unrelated/path") is None


@pytest.mark.asyncio
async def test_resolve_docker_host_skills_root_precedence(tmp_path, monkeypatch):
    public_skills = tmp_path / "skills"
    public_skills.mkdir()
    explicit_dir = tmp_path / "explicit_host_skills"
    explicit_dir.mkdir()
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_skills))

    # 1. 显式 HOST_SKILLS_DIR 存在时优先级最高
    monkeypatch.setenv("HOST_SKILLS_DIR", str(explicit_dir))
    monkeypatch.setattr(os.path, "exists", lambda p: False if p == "/.dockerenv" else os.path.lexists(p))
    assert await ws._resolve_docker_host_skills_root() == str(explicit_dir.resolve())
    monkeypatch.delenv("HOST_SKILLS_DIR", raising=False)

    # 2. 宿主机直跑模式（非容器且无 HOST_DATA_DIR）直接返回服务侧绝对路径
    monkeypatch.delenv("HOST_DATA_DIR", raising=False)
    monkeypatch.delenv("AGENTSCOPE_WORKSPACE_HOST_ROOT", raising=False)
    assert await ws._resolve_docker_host_skills_root() == str(public_skills.resolve())

    # 3. DooD 容器内：优先 self-inspect 命中
    monkeypatch.setenv("HOST_DATA_DIR", "/srv/data")
    monkeypatch.setattr(os.path, "exists", lambda p: True if p == "/.dockerenv" else os.path.lexists(p))
    monkeypatch.setattr(
        ws,
        "_probe_docker_self_mount_source",
        AsyncMock(return_value="/host/home/.agents/skills"),
    )
    assert await ws._resolve_docker_host_skills_root() == "/host/home/.agents/skills"

    # 4. 容器内 self-inspect 未命中且路径不在 /app/data 下 -> 返回 None 触发安全回退
    monkeypatch.setattr(ws, "_probe_docker_self_mount_source", AsyncMock(return_value=None))
    assert await ws._resolve_docker_host_skills_root() is None

    # 5. 非容器宿主机即使残留 HOST_DATA_DIR，也不应触发 DooD self-inspect（避免误报 404 告警）
    probe_spy = AsyncMock(side_effect=AssertionError("non-container host must not self-inspect"))
    monkeypatch.setattr(ws, "_probe_docker_self_mount_source", probe_spy)
    monkeypatch.setattr(os.path, "exists", lambda p: False if p == "/.dockerenv" else os.path.lexists(p))
    assert await ws._resolve_docker_host_skills_root() == str(public_skills.resolve())
    probe_spy.assert_not_awaited()


@pytest.mark.asyncio
async def test_probe_docker_self_mount_negative_cache_expires_and_warns(monkeypatch, caplog):
    """自检异常不得永久锁死在内存里：发 warning、写 60s 负缓存、过期后自动恢复。"""
    import aiodocker

    calls = {"count": 0}
    fake_now = {"t": 100.0}
    monkeypatch.setattr(ws.time, "monotonic", lambda: fake_now["t"])
    monkeypatch.setattr(ws, "_detect_self_docker_container_ids", lambda: ["container-self-1"])

    class FakeDocker:
        def __init__(self):
            self.containers = SimpleNamespace(get=self._get)

        async def _get(self, _cid):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("docker daemon not ready")
            return SimpleNamespace(
                show=AsyncMock(
                    return_value={
                        "Mounts": [
                            {
                                "Type": "bind",
                                "Source": "/host/.agents/skills",
                                "Destination": "/app/data/skills",
                            }
                        ]
                    }
                )
            )

        async def close(self):
            return None

    monkeypatch.setattr(aiodocker, "Docker", FakeDocker)

    with caplog.at_level("WARNING"):
        first = await ws._probe_docker_self_mount_source("/app/data/skills")
    assert first is None
    assert calls["count"] == 1
    assert any("falling back to .seed copy mode" in r.getMessage() for r in caplog.records)

    # TTL 窗口内命中负缓存，不再重复打 socket
    fake_now["t"] = 130.0
    assert await ws._probe_docker_self_mount_source("/app/data/skills") is None
    assert calls["count"] == 1

    # 超过 60s 负缓存 TTL 后自动重试并永久缓存成功值
    fake_now["t"] = 165.0
    recovered = await ws._probe_docker_self_mount_source("/app/data/skills")
    assert recovered == "/host/.agents/skills"
    assert calls["count"] == 2

    # 成功后即使过很久也直接走永久缓存
    fake_now["t"] = 99999.0
    assert await ws._probe_docker_self_mount_source("/app/data/skills") == "/host/.agents/skills"
    assert calls["count"] == 2


@pytest.mark.asyncio
async def test_host_skills_dir_validation_on_host_and_mismatch_warning_in_dood(
    tmp_path, monkeypatch, caplog
):
    public_skills = tmp_path / "skills"
    public_skills.mkdir()
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_skills))

    # 1. 非容器模式：HOST_SKILLS_DIR 指向不存在的目录 -> 发 warning 并回退 None
    missing_dir = tmp_path / "does_not_exist"
    monkeypatch.setenv("HOST_SKILLS_DIR", str(missing_dir))
    monkeypatch.setattr(os.path, "exists", lambda p: False if p == "/.dockerenv" else os.path.lexists(p))
    with caplog.at_level("WARNING"):
        assert await ws._resolve_docker_host_skills_root() is None
    assert any("does not exist on host" in r.getMessage() for r in caplog.records)

    # 2. DooD 容器内：HOST_SKILLS_DIR 与自检挂载源不一致 -> 发 warning 提醒核对，仍尊重显式值
    caplog.clear()
    monkeypatch.setenv("HOST_SKILLS_DIR", "/wrong/host/skills")
    monkeypatch.setattr(os.path, "exists", lambda p: True if p == "/.dockerenv" else os.path.lexists(p))
    monkeypatch.setattr(
        ws,
        "_probe_docker_self_mount_source",
        AsyncMock(return_value="/real/host/skills"),
    )
    with caplog.at_level("WARNING"):
        resolved = await ws._resolve_docker_host_skills_root()
    assert resolved == "/wrong/host/skills"
    assert any("differs from container mount source" in r.getMessage() for r in caplog.records)


def test_prompt_default_sandbox_skill_layout_remains_conservative_seed():
    """漏传 sandbox_skill_layout 时应保守默认 seed，避免把 seed 布局误说成平铺。"""
    from app.services.ai.agent_prompts import AgentServicePrompts

    prompt = AgentServicePrompts.session_workspace_sandbox_block(
        session_workdir="/app/data/agent_workspaces/u1/sessions/conv-1",
        docs_dir="/app/data/agent_workspaces/u1/docs",
        file_tool_names=["Bash", "Read"],
        logical_workspace_root="/workspace",
    )
    assert ".seed" in prompt


# ---------------------------------------------------------------------------
# 2. Docker 零复制直挂模式 & 无法映射时的自动回退
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_policy_docker_direct_mounts_only_allowed_public_skills(tmp_path, monkeypatch):
    public_root = tmp_path / "public_skills"
    s_allowed_1 = _make_skill(public_root, "skill-a")
    s_allowed_2 = _make_skill(public_root, "skill-b")
    _make_skill(public_root, "skill-forbidden")  # 未授权，不得挂进容器

    ws_root = tmp_path / "agent_workspaces"
    personal_root = ws_root / "alice__1" / "skills"
    s_personal = _make_skill(personal_root, "my-personal")

    from app.core.config import settings

    monkeypatch.setattr(type(settings), "SKILLS_DIR", property(lambda self: str(public_root)))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_root))
    monkeypatch.setattr(ws, "_resolve_docker_host_skills_root", AsyncMock(return_value="/host/public_skills"))
    monkeypatch.setattr(ws, "_resolve_docker_public_docs_source", lambda: "/host/docs")
    monkeypatch.setattr("app.services.config_service.ConfigService.get", AsyncMock(return_value=""))

    class FakeDockerWorkspace:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.host_workdir = kwargs.get("host_workdir")
            self.workspace_id = kwargs.get("workspace_id", "w")
            self.env = kwargs.get("env") or {}
            self._image_tag = "python:3.11-slim"
            self._container = SimpleNamespace(id="cid-direct")

        async def initialize(self):
            return None

    import agentscope.workspace as as_ws

    monkeypatch.setattr(as_ws, "DockerWorkspace", FakeDockerWorkspace)

    # 故意把个人技能也放进 skill_paths，验证直挂时只挂允许的公共技能
    result = await ws._policy_docker_workspace(
        [str(s_allowed_1), str(s_allowed_2), str(s_personal)],
        workspace_id="alice__1-token",
        sandbox_user_key="alice__1",
        workspace_root=str(ws_root),
    )

    # 传空 skill_paths 彻底阻断 AgentScope tar 复制
    assert result.kwargs["skill_paths"] == []
    assert result._platform_sandbox_skills_direct_mounted is True
    assert result._platform_sandbox_skill_layout == "flat"
    assert result._platform_sandbox_direct_skills_fingerprint
    assert result._nanzi_tmpfs_mounts == {"/workspace/skills": ws.DOCKER_SANDBOX_SKILLS_TMPFS_OPTIONS}

    # 验证只读挂载：个人技能 + 2 个允许公共技能 + 公共 docs（不含 skill-forbidden / my-personal）
    assert result._nanzi_extra_bind_mounts == [
        (str(personal_root), "/workspace/personal-skills", "ro"),
        ("/host/public_skills/skill-a", "/workspace/skills/skill-a", "ro"),
        ("/host/public_skills/skill-b", "/workspace/skills/skill-b", "ro"),
        ("/host/docs", "/workspace/public/docs", "ro"),
    ]
    # 宿主机不再创建 sandbox/skills-* 副本目录
    assert not (ws_root / "alice__1" / "sandbox").exists()


@pytest.mark.asyncio
async def test_docker_adapter_emits_tmpfs_and_pythondontwritebytecode(tmp_path):
    created_configs: list[dict] = []

    class FakeBaseDockerWorkspace:
        def __init__(self, **kwargs):
            self.host_workdir = kwargs.get("host_workdir")
            self.workspace_id = kwargs.get("workspace_id", "ws-1")
            self.env = kwargs.get("env") or {}
            self._image_tag = "python:3.11-slim"
            self._container = None
            self._client = SimpleNamespace(
                containers=SimpleNamespace(
                    create_or_replace=self._create_or_replace,
                )
            )

        async def _create_or_replace(self, name, config):
            created_configs.append(config)
            return SimpleNamespace(id="cid-1", start=AsyncMock())

    adapter = build_docker_workspace_with_extra_binds(
        FakeBaseDockerWorkspace,
        extra_bind_mounts=[("/host/skills/a", "/workspace/skills/a", "ro")],
        tmpfs_mounts={"/workspace/skills": "size=4m"},
        host_workdir=str(tmp_path / "u__1"),
        workspace_id="u__1-abc",
    )

    with patch("agentscope.workspace._docker._docker_backend.DockerBackend", MagicMock()):
        await adapter._create_and_start_container()

    assert len(created_configs) == 1
    cfg = created_configs[0]
    assert cfg["HostConfig"]["Tmpfs"] == {"/workspace/skills": "size=4m"}
    assert "PYTHONDONTWRITEBYTECODE=1" in cfg["Env"]
    assert any(b.endswith(":/workspace/skills/a:ro") for b in cfg["HostConfig"]["Binds"])


@pytest.mark.asyncio
async def test_policy_docker_falls_back_to_seed_when_host_skills_root_unavailable(tmp_path, monkeypatch):
    public_root = tmp_path / "public_skills"
    s_a = _make_skill(public_root, "skill-a")
    ws_root = tmp_path / "agent_workspaces"

    from app.core.config import settings

    monkeypatch.setattr(type(settings), "SKILLS_DIR", property(lambda self: str(public_root)))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_root))
    monkeypatch.setattr(ws, "_resolve_docker_host_skills_root", AsyncMock(return_value=None))
    monkeypatch.setattr(ws, "_resolve_docker_public_docs_source", lambda: None)
    monkeypatch.setattr("app.services.config_service.ConfigService.get", AsyncMock(return_value=""))

    class FakeDockerWorkspace:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self._container = SimpleNamespace(id="cid-fallback")

        async def initialize(self):
            return None

    import agentscope.workspace as as_ws

    monkeypatch.setattr(as_ws, "DockerWorkspace", FakeDockerWorkspace)

    result = await ws._policy_docker_workspace(
        [str(s_a)],
        workspace_id="alice__1-token",
        sandbox_user_key="alice__1",
        workspace_root=str(ws_root),
    )

    assert result._platform_sandbox_skills_direct_mounted is False
    assert result._platform_sandbox_skill_layout == "seed"
    assert result.kwargs["skill_paths"] == [str(s_a)]
    assert result._nanzi_tmpfs_mounts == {}


# ---------------------------------------------------------------------------
# 3. K8s 共享 PVC 零复制直挂（emptyDir + subPath）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_k8s_adapter_direct_mounts_public_skills_with_emptydir_and_subpath(tmp_path):
    created_pods = []

    class FakeBaseK8sWorkspace:
        def __init__(self, **kwargs):
            self.workspace_id = kwargs.get("workspace_id", "nanzi-ws-alice__1")
            self._namespace = "nanzi-ai-agent"
            self._pod_name = "pod-alice"
            self._image = "python:3.11-slim"
            self._image_pull_policy = "IfNotPresent"
            self.gateway_port = 8080
            self._resources = {}
            self.env = {}
            self._node_selector = None
            self._tolerations = None
            self._service_account = None
            self._image_pull_secrets = None
            self._v1 = SimpleNamespace(
                create_namespaced_pod=AsyncMock(side_effect=lambda ns, pod: created_pods.append(pod))
            )

    data_root = tmp_path / "data"
    ws_root = data_root / "agent_workspaces"
    ws_root.mkdir(parents=True)

    adapter = build_k8s_workspace_with_nanzi_adapter(
        FakeBaseK8sWorkspace,
        existing_pvc="nanzi-ai-agent-data",
        sandbox_user_key="alice__1",
        sandbox_skills_layout="tok123",
        public_docs_mounted=True,
        local_data_root=str(ws_root),
        direct_mount_public_skills=True,
        public_skill_ids=["skill-b", "skill-a"],
        public_skills_subpath="skills",
    )

    await adapter._create_pod()

    assert len(created_pods) == 1
    pod = created_pods[0]
    volume_names = {v.name for v in pod.spec.volumes}
    assert {"shared-data", "skills-root"} <= volume_names
    skills_root_vol = next(v for v in pod.spec.volumes if v.name == "skills-root")
    assert skills_root_vol.empty_dir is not None

    container = pod.spec.containers[0]
    mounts_by_path = {m.mount_path: m for m in container.volume_mounts}
    assert mounts_by_path["/workspace/skills"].name == "skills-root"
    assert mounts_by_path["/workspace/skills/skill-a"].sub_path == "skills/skill-a"
    assert mounts_by_path["/workspace/skills/skill-a"].read_only is True
    assert mounts_by_path["/workspace/skills/skill-b"].sub_path == "skills/skill-b"
    assert mounts_by_path["/workspace/skills/skill-b"].read_only is True
    assert mounts_by_path["/workspace/personal-skills"].sub_path == "agent_workspaces/alice__1/skills"
    assert mounts_by_path["/workspace/personal-skills"].read_only is True

    env_map = {item.name: item.value for item in (container.env or [])}
    assert env_map.get("PYTHONDONTWRITEBYTECODE") == "1"
    # 直挂模式下不再在 PVC 上预建 sandbox/skills-* 副本目录
    assert not (ws_root / "alice__1" / "sandbox").exists()


@pytest.mark.asyncio
async def test_policy_k8s_uses_direct_mount_when_skills_under_shared_pvc(tmp_path, monkeypatch):
    data_root = tmp_path / "data"
    public_root = data_root / "skills"
    s_a = _make_skill(public_root, "skill-a")
    ws_root = data_root / "agent_workspaces"
    ws_root.mkdir(parents=True)

    from app.core.config import settings

    monkeypatch.setattr(type(settings), "SKILLS_DIR", property(lambda self: str(public_root)))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_root))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(data_root))
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.ensure_k8s_public_data_subdirs",
        lambda: str(data_root),
    )

    async def _cfg(key, default=""):
        if key == "sandbox_k8s_existing_pvc":
            return "nanzi-ai-agent-data"
        return default

    monkeypatch.setattr("app.services.config_service.ConfigService.get", _cfg)

    captured_adapter_args: dict = {}

    class FakeK8sWS:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def initialize(self):
            return None

    def _fake_builder(base_cls, **kwargs):
        captured_adapter_args.update(kwargs)
        return FakeK8sWS(**kwargs)

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.build_k8s_workspace_with_nanzi_adapter",
        _fake_builder,
    )

    result = await ws._policy_k8s_workspace(
        [str(s_a)],
        sandbox_user_key="alice__1",
        workspace_id="alice__1-tok",
        workspace_root=str(ws_root),
    )

    assert result._platform_sandbox_skills_direct_mounted is True
    assert result._platform_sandbox_skill_layout == "flat"
    assert captured_adapter_args["skill_paths"] == []
    assert captured_adapter_args["direct_mount_public_skills"] is True
    assert captured_adapter_args["public_skill_ids"] == ["skill-a"]
    assert captured_adapter_args["public_skills_subpath"] == "skills"
    assert not (ws_root / "alice__1" / "sandbox").exists()


# ---------------------------------------------------------------------------
# 4. 直挂指纹：精准失效（内容修改 / os.replace 换 inode），且忽略无关与个人技能
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_direct_fingerprint_tracks_content_and_inode_and_ignores_unrelated_or_personal(
    tmp_path, monkeypatch
):
    public_root = tmp_path / "public_skills"
    s_used = _make_skill(public_root, "skill-used", body="v1")
    s_other = _make_skill(public_root, "skill-other", body="v1")
    personal_root = tmp_path / "agent_workspaces" / "u__1" / "skills"
    _make_skill(personal_root, "my-skill", body="v1")

    from app.core.config import settings

    monkeypatch.setattr(type(settings), "SKILLS_DIR", property(lambda self: str(public_root)))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_root))
    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _u: str(personal_root),
    )

    selected = [str(s_used)]
    layout = ws._skill_paths_cache_token(selected)
    cache_key = f"{tmp_path / 'agent_workspaces'}::u__1::{layout}::docker"
    fp_initial = ws._selected_public_skills_fingerprint(selected, layout)
    assert fp_initial
    ws._sandbox_direct_skills_fingerprints[cache_key] = fp_initial

    # 1. 未修改 -> 当前有效
    assert await ws._sandbox_skills_snapshot_is_current(cache_key, skill_paths=selected) is True

    # 2. 修改未授权公共技能 -> 不影响当前容器指纹
    (s_other / "SKILL.md").write_text("---\nname: skill-other\n---\nv2-changed\n", encoding="utf-8")
    assert await ws._sandbox_skills_snapshot_is_current(cache_key, skill_paths=selected) is True

    # 3. 修改/新增个人技能 -> _sandbox_skill_paths_for_policy 自动剔除个人技能，不触发容器重建
    new_personal = _make_skill(personal_root, "my-skill-2", body="brand-new")
    filtered = ws._sandbox_skill_paths_for_policy(
        ws.SANDBOX_POLICY_DOCKER,
        [str(s_used), str(new_personal)],
        user_info={"user_id": 1, "user_name": "u"},
    )
    assert filtered == [str(s_used)]
    assert await ws._sandbox_skills_snapshot_is_current(cache_key, skill_paths=filtered) is True

    # 4. os.replace 整目录替换已授权技能（即使内容与 mtime 刻意保留相同，仅 inode 变化）-> 必须判过期
    orig_stat = os.stat(s_used / "SKILL.md")
    staged = public_root / ".staged-skill-used"
    backup = public_root / ".backup-skill-used"
    _make_skill(public_root, ".staged-skill-used", body="v1")
    os.utime(staged / "SKILL.md", ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
    os.replace(s_used, backup)
    os.replace(staged, s_used)
    shutil.rmtree(backup, ignore_errors=True)
    assert await ws._sandbox_skills_snapshot_is_current(cache_key, skill_paths=selected) is False

    # 5. 更新指纹后修改内容 -> 也必须判过期
    ws._sandbox_direct_skills_fingerprints[cache_key] = ws._selected_public_skills_fingerprint(
        selected, layout
    )
    assert await ws._sandbox_skills_snapshot_is_current(cache_key, skill_paths=selected) is True
    (s_used / "SKILL.md").write_text("---\nname: skill-used\n---\nv2-edited\n", encoding="utf-8")
    assert await ws._sandbox_skills_snapshot_is_current(cache_key, skill_paths=selected) is False


@pytest.mark.asyncio
async def test_direct_snapshot_check_does_not_loop_when_symlink_skill_filtered_out(
    tmp_path, monkeypatch
):
    """公共技能目录含越界软链被 _extract_public_skill_entries 过滤时，不得引发每轮重建死循环。"""
    public_root = tmp_path / "public_skills"
    s_real = _make_skill(public_root, "real-skill")
    outside = _make_skill(tmp_path / "outside_repo", "ext-skill")
    symlink_skill = public_root / "linked-skill"
    os.symlink(outside, symlink_skill)

    from app.core.config import settings

    monkeypatch.setattr(type(settings), "SKILLS_DIR", property(lambda self: str(public_root)))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_root))

    # 模拟 _scan_skill_paths 返回了真实技能 + 越界软链技能
    discovered = [str(s_real), str(symlink_skill)]
    layout = ws._skill_paths_cache_token(discovered)
    cache_key = f"{tmp_path / 'agent_workspaces'}::u__1::{layout}::docker"

    # 创建侧按 _extract_public_skill_entries 只挂载安全技能，并用同一 layout 记录指纹
    public_entries = ws._extract_public_skill_entries(discovered)
    assert [sid for sid, _ in public_entries] == ["real-skill"]
    fp = ws._selected_public_skills_fingerprint([p for _, p in public_entries], layout)
    assert fp
    ws._sandbox_direct_skills_fingerprints[cache_key] = fp

    # 核对侧传入同一 discovered 列表必须判为最新（不得每轮误判过期）
    assert await ws._sandbox_skills_snapshot_is_current(cache_key, skill_paths=discovered) is True


# ---------------------------------------------------------------------------
# 5. 回退路径一致性：提示词与目录清单必须跟随真实布局（直挂 flat / 回退 seed）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_docker_fallback_syncs_prompt_and_directory_catalog_to_seed(tmp_path, monkeypatch):
    """Docker 无法映射宿主机技能源回退 .seed 时，提示词与目录清单必须同步描述 .seed。"""
    import json
    from app.services.ai.tools.resource_catalog_tools import list_accessible_directories

    ws_root = tmp_path / "agent_workspaces"
    ws_root.mkdir()
    monkeypatch.setattr(ws, "_resolve_docker_host_skills_root", AsyncMock(return_value=None))
    monkeypatch.setattr(ws, "resolve_workspace_root", AsyncMock(return_value=str(ws_root)))
    monkeypatch.setattr("app.services.config_service.ConfigService.get", AsyncMock(return_value="docker"))

    # 1. 提示词必须切回 .seed（不得误导模型去读平铺目录）
    prompt = await ws.append_session_workspace_sandbox_to_system_prompt(
        "Base",
        user_id="u1",
        conversation_id="conv-fb",
        tools=[SimpleNamespace(name="Bash"), SimpleNamespace(name="Read")],
    )
    assert ".seed" in prompt
    assert "ls -a /workspace/skills" in prompt
    assert "只读方式平铺挂载" not in prompt

    # 2. 目录清单同样切回 per_user_seeded_copy + .seed 描述
    mock_ctx = SimpleNamespace(
        user_id=101,
        is_admin=False,
        conversation_id="conv-fb",
        user_dimensions={"user_name": "u1"},
    )
    with (
        patch("app.services.ai.tools.resource_catalog_tools.get_current_agent_context", return_value=mock_ctx),
        patch("app.utils.fs_access.get_public_runtime_help_files", return_value=[]),
    ):
        data = json.loads(await list_accessible_directories.ainvoke({}))
    public_skills = next(
        d for d in data["public_directories"]["directories"] if d["directory_name"] == "skills"
    )
    assert public_skills["path_semantics"] == "per_user_seeded_copy"
    assert ".seed" in public_skills["description"]


@pytest.mark.asyncio
async def test_k8s_effective_layout_distinguishes_direct_mount_and_seed_fallback(tmp_path, monkeypatch):
    """K8s 共享 PVC + PVC 内技能 -> flat；独立 PVC 或外部技能目录 -> seed；已建实例优先取实例值。"""
    data_root = tmp_path / "data"
    public_skills = data_root / "skills"
    public_skills.mkdir(parents=True)
    ws_root = data_root / "agent_workspaces"
    ws_root.mkdir(parents=True)

    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_skills))
    monkeypatch.setattr("app.utils.fs_paths.get_data_base_dir", lambda: str(data_root))

    # 1. 共享 PVC 且公共技能在 PVC 下 -> flat
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value="nanzi-ai-agent-data"),
    )
    assert await ws.resolve_effective_sandbox_skill_layout("k8s", workspace_root=str(ws_root)) == "flat"

    # 2. 显式隔离独立 PVC（none/disabled）-> 回退 seed
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value="none"),
    )
    assert await ws.resolve_effective_sandbox_skill_layout("k8s", workspace_root=str(ws_root)) == "seed"

    # 3. 公共技能目录不在共享 PVC 根下 -> 回退 seed
    outside_skills = tmp_path / "outside_skills"
    outside_skills.mkdir()
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value="nanzi-ai-agent-data"),
    )
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(outside_skills))
    assert await ws.resolve_effective_sandbox_skill_layout("k8s", workspace_root=str(ws_root)) == "seed"
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_skills))

    # 4. 已有运行中的会话沙箱实例时，直接读实例上的真实 _platform_sandbox_skill_layout
    workdir = ws._conversation_workdir(str(ws_root), "alice__1", "conv-live")
    sandbox_key = f"{ws_root}::alice__1::tok::k8s"
    ws._workspace_sandbox_refs[f"{workdir}::all::k8s"] = sandbox_key
    ws._k8s_workspace_cache[sandbox_key] = SimpleNamespace(_platform_sandbox_skill_layout="flat")
    assert (
        await ws.resolve_effective_sandbox_skill_layout(
            "k8s",
            workspace_root=str(ws_root),
            user_key="alice__1",
            conversation_id="conv-live",
        )
        == "flat"
    )


# ---------------------------------------------------------------------------
# 6. 深度审查回归：K8s 旧 Pod 复连防错位 / 惰性代理刷新 / 独立 PVC / 跨会话指纹 / DooD 容器 ID
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_k8s_ensure_pod_recreates_when_existing_pod_mount_labels_mismatch(tmp_path):
    """集群里存在旧版 .seed Running Pod（无签名标签）时，新版直挂 _ensure_pod 必须删旧重建。"""
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        K8S_SKILLS_MOUNT_HASH_LABEL,
        K8S_SKILLS_MOUNT_MODE_LABEL,
    )

    events: list[str] = []
    existing_pod_holder: dict = {}

    class FakeBaseK8sWorkspace:
        def __init__(self, **kwargs):
            self.workspace_id = kwargs.get("workspace_id", "nanzi-ws-alice__1")
            self._namespace = "nanzi-ai-agent"
            self._pod_name = "pod-alice"
            self._image = "python:3.11-slim"
            self._image_pull_policy = "IfNotPresent"
            self.gateway_port = 8080
            self._resources = {}
            self.env = {}
            self._node_selector = None
            self._tolerations = None
            self._service_account = None
            self._image_pull_secrets = None
            self._v1 = SimpleNamespace(
                read_namespaced_pod=AsyncMock(side_effect=lambda *a, **k: existing_pod_holder["pod"]),
                delete_namespaced_pod=AsyncMock(side_effect=lambda *a, **k: events.append("delete")),
                create_namespaced_pod=AsyncMock(side_effect=lambda ns, pod: events.append(
                    f"create:{pod.metadata.labels.get(K8S_SKILLS_MOUNT_MODE_LABEL)}"
                )),
            )

        async def _ensure_pod(self):
            events.append("super_ensure")

        async def _wait_pod_deleted(self):
            events.append("wait_deleted")

    data_root = tmp_path / "data"
    ws_root = data_root / "agent_workspaces"
    ws_root.mkdir(parents=True)

    adapter = build_k8s_workspace_with_nanzi_adapter(
        FakeBaseK8sWorkspace,
        existing_pvc="nanzi-ai-agent-data",
        sandbox_user_key="alice__1",
        sandbox_skills_layout="tok123",
        local_data_root=str(ws_root),
        direct_mount_public_skills=True,
        public_skill_ids=["skill-a"],
        public_skills_subpath="skills",
    )

    # 1. 旧版 Running Pod 没有挂载签名标签 -> 必须 delete -> wait_deleted -> create:direct
    existing_pod_holder["pod"] = SimpleNamespace(
        status=SimpleNamespace(phase="Running"),
        metadata=SimpleNamespace(deletion_timestamp=None, labels={"agentscope.workspace": "true"}),
    )
    await adapter._ensure_pod()
    assert events == ["delete", "wait_deleted", "create:direct"]

    # 2. 标签完全匹配的 Running Pod -> 直接交基类复用，不删不重建
    events.clear()
    expected = adapter._expected_skills_mount_labels()
    existing_pod_holder["pod"] = SimpleNamespace(
        status=SimpleNamespace(phase="Running"),
        metadata=SimpleNamespace(
            deletion_timestamp=None,
            labels={
                K8S_SKILLS_MOUNT_MODE_LABEL: expected[K8S_SKILLS_MOUNT_MODE_LABEL],
                K8S_SKILLS_MOUNT_HASH_LABEL: expected[K8S_SKILLS_MOUNT_HASH_LABEL],
            },
        ),
    )
    await adapter._ensure_pod()
    assert events == ["super_ensure"]


@pytest.mark.asyncio
async def test_lazy_sandbox_proxy_refreshes_skill_paths_on_cache_hit_before_start(
    tmp_path, monkeypatch
):
    """第 1 轮纯对话未拉起惰性沙箱，中间禁用技能后第 2 轮必须刷新代理的 skill_paths。"""
    public_root = tmp_path / "public_skills"
    s_a = _make_skill(public_root, "skill-a")
    s_b = _make_skill(public_root, "skill-b")
    ws_root = tmp_path / "agent_workspaces"
    ws_root.mkdir()

    from app.core.config import settings

    monkeypatch.setattr(type(settings), "SKILLS_DIR", property(lambda self: str(public_root)))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_root))
    monkeypatch.setattr(ws, "resolve_workspace_root", AsyncMock(return_value=str(ws_root)))
    monkeypatch.setattr("app.services.config_service.ConfigService.get", AsyncMock(return_value="docker"))

    forbidden_state = {"ids": set()}
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(side_effect=lambda *_a, **_k: set(forbidden_state["ids"])),
    )

    class FakeLocalWS:
        def __init__(self, workdir, skill_paths=None):
            self.workdir = workdir
            self.skill_paths = skill_paths

        async def initialize(self):
            return None

    import agentscope.workspace as as_ws

    monkeypatch.setattr(as_ws, "LocalWorkspace", FakeLocalWS)

    # 第 1 轮：允许 skill-a 与 skill-b，未拉起容器
    pair1 = await ws.get_local_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="conv-lazy-refresh",
        lazy_sandbox=True,
    )
    proxy1 = pair1[0]
    assert isinstance(proxy1, ws.LazySandboxWorkspaceProxy)
    assert set(proxy1.skill_paths or []) == {str(s_a), str(s_b)}

    # 管理员禁用 skill-b
    forbidden_state["ids"] = {"skill-b"}
    ws.invalidate_skill_discovery_cache()

    # 第 2 轮命中 _workspace_cache（仍未拉起容器），proxy.skill_paths 必须已刷新为仅剩 skill-a
    pair2 = await ws.get_local_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="conv-lazy-refresh",
        lazy_sandbox=True,
    )
    proxy2 = pair2[0]
    assert proxy2 is proxy1
    assert proxy2.skill_paths == [str(s_a)]


def test_k8s_isolated_pvc_keeps_personal_skills_in_sandbox_skill_paths(tmp_path, monkeypatch):
    """K8s 独立 PVC（无 /workspace/personal-skills 挂载）必须保留个人技能，避免回归消失。"""
    public_root = tmp_path / "public_skills"
    s_pub = _make_skill(public_root, "skill-pub")
    personal_root = tmp_path / "agent_workspaces" / "u__1" / "skills"
    s_personal = _make_skill(personal_root, "my-skill")

    monkeypatch.setattr(
        "app.services.ai.skill_resolver.get_user_personal_skills_dir",
        lambda _u: str(personal_root),
    )
    all_paths = [str(s_pub), str(s_personal)]
    user_info = {"user_id": 1, "user_name": "u"}

    # 共享 PVC（personal_skills_mounted=True）：剔除个人技能
    assert ws._sandbox_skill_paths_for_policy(
        ws.SANDBOX_POLICY_K8S, all_paths, user_info=user_info, personal_skills_mounted=True
    ) == [str(s_pub)]

    # 独立 PVC（personal_skills_mounted=False）：保留个人技能交给 .seed
    assert ws._sandbox_skill_paths_for_policy(
        ws.SANDBOX_POLICY_K8S, all_paths, user_info=user_info, personal_skills_mounted=False
    ) == all_paths


@pytest.mark.asyncio
async def test_acquire_docker_workspace_rebuilds_when_cached_sandbox_fingerprint_stale(
    tmp_path, monkeypatch
):
    """新会话复连旧会话缓存容器时，若公共技能已被 os.replace 替换，_acquire 必须先关旧容器再重建。"""
    public_root = tmp_path / "public_skills"
    s_a = _make_skill(public_root, "skill-a", body="v1")
    ws_root = tmp_path / "agent_workspaces"
    ws_root.mkdir()

    from app.core.config import settings

    monkeypatch.setattr(type(settings), "SKILLS_DIR", property(lambda self: str(public_root)))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_root))

    lifecycle: list[str] = []
    build_seq = {"n": 0}

    async def _fake_policy_docker(skill_paths, **kwargs):
        build_seq["n"] += 1
        idx = build_seq["n"]
        lifecycle.append(f"create:{idx}")
        layout = ws._skill_paths_cache_token(skill_paths)
        fp = ws._selected_public_skills_fingerprint(skill_paths, layout)

        async def _close():
            lifecycle.append(f"close:{idx}")

        return SimpleNamespace(
            is_alive=True,
            _platform_sandbox_skills_direct_mounted=True,
            _platform_sandbox_direct_skills_fingerprint=fp,
            close=_close,
        )

    monkeypatch.setattr(ws, "_policy_docker_workspace", _fake_policy_docker)

    # 会话 1 获取容器 1
    w1, key1 = await ws._acquire_docker_workspace(
        root=str(ws_root), user_key="u__1", skill_paths=[str(s_a)]
    )
    assert lifecycle == ["create:1"]

    # 未改动 -> 会话 2 复用容器 1
    w2, key2 = await ws._acquire_docker_workspace(
        root=str(ws_root), user_key="u__1", skill_paths=[str(s_a)]
    )
    assert w2 is w1 and key2 == key1
    assert lifecycle == ["create:1"]

    # 管理员用 os.replace 替换公共技能目录（换 inode）
    staged = public_root / ".staged-skill-a"
    backup = public_root / ".backup-skill-a"
    _make_skill(public_root, ".staged-skill-a", body="v2")
    os.replace(s_a, backup)
    os.replace(staged, s_a)
    shutil.rmtree(backup, ignore_errors=True)

    # 新会话 3 直接走 _acquire_docker_workspace -> 必须先 close:1 再 create:2
    w3, _ = await ws._acquire_docker_workspace(
        root=str(ws_root), user_key="u__1", skill_paths=[str(s_a)]
    )
    assert w3 is not w1
    assert lifecycle == ["create:1", "close:1", "create:2"]


@pytest.mark.asyncio
async def test_probe_docker_self_mount_uses_proc_id_and_silent_on_explicit_host_dir(
    tmp_path, monkeypatch, caplog
):
    """自定义 hostname 导致 404 时应靠 /proc 提取的真实 64 位 ID 命中；显式 HOST_SKILLS_DIR 失败不打误导 warning。"""
    import aiodocker

    real_cid = "a" * 64
    monkeypatch.setattr(ws, "_detect_self_docker_container_ids", lambda: [real_cid, "custom-hostname"])

    queried: list[str] = []

    class FakeDocker:
        def __init__(self):
            self.containers = SimpleNamespace(get=self._get)

        async def _get(self, cid):
            queried.append(cid)
            if cid != real_cid:
                raise RuntimeError("404 not found")
            return SimpleNamespace(
                show=AsyncMock(
                    return_value={
                        "Mounts": [
                            {
                                "Type": "bind",
                                "Source": "/host/custom/skills",
                                "Destination": "/app/data/skills",
                            }
                        ]
                    }
                )
            )

        async def close(self):
            return None

    monkeypatch.setattr(aiodocker, "Docker", FakeDocker)
    resolved = await ws._probe_docker_self_mount_source("/app/data/skills")
    assert resolved == "/host/custom/skills"
    assert queried == [real_cid]

    # 容器内显式配置 HOST_SKILLS_DIR 且 self-inspect 全部异常时，不得打出 "falling back to .seed" warning
    ws.clear_workspace_cache()
    public_skills = tmp_path / "skills"
    public_skills.mkdir()
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_skills))
    monkeypatch.setattr(os.path, "exists", lambda p: True if p == "/.dockerenv" else os.path.lexists(p))
    monkeypatch.setenv("HOST_SKILLS_DIR", "/explicit/host/skills")

    class BrokenDocker:
        def __init__(self):
            self.containers = SimpleNamespace(get=AsyncMock(side_effect=RuntimeError("socket forbidden")))

        async def close(self):
            return None

    monkeypatch.setattr(aiodocker, "Docker", BrokenDocker)
    caplog.clear()
    with caplog.at_level("WARNING"):
        assert await ws._resolve_docker_host_skills_root() == "/explicit/host/skills"
    assert not any("falling back to .seed" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_stale_eviction_defers_close_while_exec_active_and_closes_on_finish():
    """沙箱正在执行任务时因技能快照过期被逐出，必须只摘除缓存不强杀，待任务完成后自动关闭。"""
    closed: list[str] = []

    async def _close():
        closed.append("closed")

    old_key = "/root::alice__1::aaaa1111aaaa::docker"
    ws_old = SimpleNamespace(
        is_alive=True,
        workspace_id="alice__1-aaaa1111aaaa",
        _platform_workspace_id="alice__1-aaaa1111aaaa",
        close=_close,
    )
    ws._docker_workspace_cache[old_key] = ws_old
    ws._docker_workspace_locks[old_key] = ws.asyncio.Lock()
    ws._docker_workspace_last_used[old_key] = 100.0

    async with ws._sandbox_activity_heartbeat(cache_key=old_key):
        evicted = await ws._evict_sandbox_cache_entry(
            old_key, reason="skill snapshot stale"
        )
        assert evicted == 1
        # 缓存已摘除（下一次聊天将按新 SHA 创建新容器），但运行中容器绝不被强杀
        assert old_key not in ws._docker_workspace_cache
        assert closed == []

    # 活跃任务结束后，延后关闭自动触发
    assert closed == ["closed"]
    assert old_key not in ws._sandbox_active_exec_counts
    assert old_key not in ws._sandbox_deferred_close

    # 取消安全 + 优雅关机兜底：若任务仍在运行期间服务优雅退出，stop_docker_workspace_reaper 须清掉延后队列
    closed.clear()
    ws._docker_workspace_cache[old_key] = ws_old
    ws._docker_workspace_locks[old_key] = ws.asyncio.Lock()
    ws._docker_workspace_last_used[old_key] = 200.0
    ws._sandbox_active_exec_counts[old_key] = 1
    await ws._evict_sandbox_cache_entry(old_key, reason="skill snapshot stale")
    assert closed == [] and old_key in ws._sandbox_deferred_close
    await ws.stop_docker_workspace_reaper()
    assert closed == ["closed"]
    assert old_key not in ws._sandbox_deferred_close

    # K8s 同名 Pod 防误删：若同 cache_key 已被新 Pod 占据，延后关闭绝不误删同名新 Pod
    k8s_closed: list[str] = []

    async def _close_old_k8s():
        k8s_closed.append("old")

    k_key = "/root::alice__1::aaaa1111aaaa::k8s"
    old_k8s_ws = SimpleNamespace(_pod_name="as-ws-alice--1-aaaa1111aaaa", close=_close_old_k8s)
    new_k8s_ws = SimpleNamespace(_pod_name="as-ws-alice--1-aaaa1111aaaa")
    ws._k8s_workspace_cache[k_key] = new_k8s_ws
    ws._enqueue_deferred_sandbox_close(k_key, "skill snapshot stale", [old_k8s_ws])
    await ws._flush_deferred_sandbox_close(k_key)
    assert k8s_closed == [], "同名新 Pod 已重建时，旧 K8s 实例延后关闭不得误删新 Pod"

    # reaper TTL 兜底：若活跃计数异常卡死超限，reap_idle_docker_workspaces 须兜底回收
    reap_closed: list[str] = []

    async def _close_stuck():
        reap_closed.append("stuck")

    stuck_key = "/root::alice__1::bbbb2222bbbb::docker"
    stuck_ws = SimpleNamespace(close=_close_stuck)
    ws._sandbox_active_exec_counts[stuck_key] = 1
    ws._sandbox_deferred_close[stuck_key] = (0.0, "skill snapshot stale", [stuck_ws])
    reaped = await ws.reap_idle_docker_workspaces(idle_seconds=900.0, now=5000.0)
    assert reaped >= 1
    assert reap_closed == ["stuck"]
    assert stuck_key not in ws._sandbox_deferred_close
    assert stuck_key not in ws._sandbox_active_exec_counts


@pytest.mark.asyncio
async def test_docker_and_k8s_status_hide_stale_token_sandboxes_read_only(
    tmp_path, monkeypatch
):
    """状态查询发现运行中的容器/Pod 技能 SHA 已过期时，应按未启动上报且只读不删实例。"""
    import aiodocker

    root = str(tmp_path)
    monkeypatch.setattr(ws, "resolve_workspace_root", AsyncMock(return_value=root))
    monkeypatch.setattr(
        ws, "discover_platform_skill_paths", lambda **kwargs: ["/public/skills/alpha"]
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=set()),
    )

    user_key = ws._resolve_sandbox_user_key(user_id=1, user_name="alice", user_info=None)
    old_token = ws._skill_paths_cache_token(
        ["/public/skills/alpha", "/public/skills/beta"]
    )
    old_wid = f"{user_key}-{old_token}"
    old_name = ws._docker_container_name(old_wid)
    docker_deleted: list[bool] = []

    class FakeRunningOldContainer:
        id = "cnt-old-running"
        _container = {
            "Names": [f"/{old_name}"],
            "Labels": {
                "agentscope.workspace": "true",
                "agentscope.workspace.id": old_wid,
            },
            "Created": 1000,
        }

        async def show(self):
            return {
                "State": {"Running": True, "StartedAt": "2026-12-03T00:00:00Z"},
                "Id": self.id,
                "Config": {"Labels": dict(self._container["Labels"])},
            }

        async def delete(self, force=False):
            docker_deleted.append(True)

    fake_c = FakeRunningOldContainer()

    class FakeDocker:
        def __init__(self):
            self.containers = SimpleNamespace(
                list=AsyncMock(return_value=[fake_c]),
                get=AsyncMock(return_value=fake_c),
            )

        async def close(self):
            return None

    monkeypatch.setattr(aiodocker, "Docker", FakeDocker)
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value="docker"),
    )

    docker_status = await ws.docker_workspace_status(
        user_id=1, user_name="alice", conversation_id="conv-status-1"
    )
    assert docker_status["status"] == "stopped"
    assert docker_status["container_id"] is None
    assert docker_deleted == [], "status 查询必须是纯只读，不得删除运行中的旧容器"

    # K8s 状态查询同样只读过滤过期旧 Pod
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(side_effect=lambda key, default="": "k8s" if key == "sandbox_policy" else default),
    )
    monkeypatch.setattr(ws, "_k8s_uses_shared_pvc", AsyncMock(return_value=True))
    old_pod = ws._k8s_pod_name(old_wid)
    monkeypatch.setattr(
        ws,
        "_k8s_probe_workspace_pod",
        AsyncMock(
            return_value={
                "status": "running",
                "running": True,
                "execution_backend": "k8s",
                "workspace_id": user_key,
                "pod_name": old_pod,
                "started_at": "2026-12-03T00:00:00Z",
                "uptime_seconds": 60,
            }
        ),
    )

    k8s_status = await ws.k8s_workspace_status(
        user_id=1, user_name="alice", conversation_id="conv-status-1"
    )
    assert k8s_status["status"] == "idle"
    assert k8s_status["running"] is False
    assert k8s_status["pod_name"] is None


@pytest.mark.asyncio
async def test_exec_docker_terminal_fallback_rejects_without_deleting_unowned_and_switches_when_expected_exists(
    tmp_path, monkeypatch
):
    """未登记会话遇到未知归属的旧/它智能体容器时绝不误删；若期望新容器已存在则自动精确切换命中。"""
    import aiodocker

    root = str(tmp_path)
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(return_value="docker"),
    )
    monkeypatch.setattr(ws, "resolve_workspace_root", AsyncMock(return_value=root))
    # 当前平台已禁用 beta，只剩 alpha
    monkeypatch.setattr(
        ws, "discover_platform_skill_paths", lambda **kwargs: ["/public/skills/alpha"]
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=set()),
    )

    user_key = ws._resolve_sandbox_user_key(user_id=1, user_name="alice", user_info=None)
    old_token = ws._skill_paths_cache_token(
        ["/public/skills/alpha", "/public/skills/beta"]
    )
    new_token = ws._skill_paths_cache_token(["/public/skills/alpha"])
    old_wid = f"{user_key}-{old_token}"
    new_wid = f"{user_key}-{new_token}"
    old_name = ws._docker_container_name(old_wid)
    new_name = ws._docker_container_name(new_wid)
    deleted: list[str] = []

    class FakeContainer:
        def __init__(self, cid: str, name: str, wid: str, created: int):
            self.id = cid
            self._container = {
                "Names": [f"/{name}"],
                "Labels": {
                    "agentscope.workspace": "true",
                    "agentscope.workspace.id": wid,
                },
                "Created": created,
            }

        async def show(self):
            return {
                "State": {"Running": True, "StartedAt": "2026-12-03T00:00:00Z"},
                "Id": self.id,
                "Config": {"Labels": dict(self._container["Labels"])},
            }

        async def delete(self, force=False):
            deleted.append(self.id)

    old_container = FakeContainer("cnt-old-unowned", old_name, old_wid, 2000)
    new_container = FakeContainer("cnt-new-expected", new_name, new_wid, 1500)

    # 场景 1：只有旧容器（未知归属），无新容器 -> 拒绝进入，但绝不误删旧容器
    class FakeDockerOnlyOld:
        def __init__(self):
            async def _get(name):
                if name == old_name:
                    return old_container
                err = RuntimeError("404")
                err.status = 404  # type: ignore[attr-defined]
                raise err

            self.containers = SimpleNamespace(
                list=AsyncMock(return_value=[old_container]),
                get=_get,
            )

        async def close(self):
            return None

    monkeypatch.setattr(aiodocker, "Docker", FakeDockerOnlyOld)
    assert not ws._workspace_sandbox_refs
    assert not ws._docker_workspace_cache

    with pytest.raises(ws.DockerSandboxUnavailableError) as exc_info:
        await ws.exec_docker_workspace_command(
            user_id=1,
            user_name="alice",
            conversation_id="conv-brand-new",
            command="ls /workspace/skills",
        )

    assert exc_info.value.reason_code == "docker_sandbox_skills_stale"
    assert deleted == [], "未登记归属的旧/它智能体容器绝不可被误删"

    # 场景 2：双容器并存（old_container 创建更晚导致标签扫描排第一），status 必须精确切到 new_container
    class FakeDockerBoth:
        def __init__(self):
            async def _get(name):
                if name == old_name:
                    return old_container
                if name == new_name:
                    return new_container
                err = RuntimeError("404")
                err.status = 404  # type: ignore[attr-defined]
                raise err

            self.containers = SimpleNamespace(
                list=AsyncMock(return_value=[old_container, new_container]),
                get=_get,
            )

        async def close(self):
            return None

    monkeypatch.setattr(aiodocker, "Docker", FakeDockerBoth)
    status = await ws.docker_workspace_status(
        user_id=1, user_name="alice", conversation_id="conv-brand-new"
    )
    assert status["status"] == "running"
    assert status["container_id"] == "cnt-new-expected"

    # 场景 3：双容器并存时，Docker 终端同样必须自动切到 new_container 并成功执行命令
    executed_on: list[str] = []

    class FakeStream:
        def __init__(self, payload: bytes):
            self._items = [SimpleNamespace(stream=1, data=payload), None]
            self._idx = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def read_out(self):
            val = self._items[self._idx]
            self._idx += 1
            return val

    async def _fake_exec_new(cmd=None, **_kwargs):
        executed_on.append("cnt-new-expected")
        return SimpleNamespace(
            start=lambda detach=False: FakeStream(b"alpha\n"),
            inspect=AsyncMock(return_value={"ExitCode": 0}),
        )

    new_container.exec = _fake_exec_new
    exec_res = await ws.exec_docker_workspace_command(
        user_id=1,
        user_name="alice",
        conversation_id="conv-brand-new",
        command="ls /workspace/skills",
    )
    assert executed_on == ["cnt-new-expected"]
    assert exec_res["container_id"] == "cnt-new-expected"
    assert "alpha" in exec_res["stdout"]


@pytest.mark.asyncio
async def test_acquire_docker_defers_same_token_rebuild_when_busy_and_rebuilds_after_finish(
    tmp_path, monkeypatch
):
    """同令牌且仅技能文件内容变动（目录 inode 不变）时，_acquire 必须暂缓重建以免中断任务，任务完后再重建。"""
    public_root = tmp_path / "public_skills"
    s_a = _make_skill(public_root, "skill-a", body="v1")
    ws_root = tmp_path / "agent_workspaces"
    ws_root.mkdir()

    from app.core.config import settings

    monkeypatch.setattr(type(settings), "SKILLS_DIR", property(lambda self: str(public_root)))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_root))

    lifecycle: list[str] = []
    build_seq = {"n": 0}

    async def _fake_policy_docker(skill_paths, **kwargs):
        build_seq["n"] += 1
        idx = build_seq["n"]
        lifecycle.append(f"create:{idx}")
        layout = ws._skill_paths_cache_token(skill_paths)
        fp = ws._selected_public_skills_fingerprint(skill_paths, layout)

        async def _close():
            lifecycle.append(f"close:{idx}")

        return SimpleNamespace(
            is_alive=True,
            _platform_sandbox_skills_direct_mounted=True,
            _platform_sandbox_direct_skills_fingerprint=fp,
            close=_close,
        )

    monkeypatch.setattr(ws, "_policy_docker_workspace", _fake_policy_docker)

    w1, key1 = await ws._acquire_docker_workspace(
        root=str(ws_root), user_key="u__1", skill_paths=[str(s_a)]
    )
    assert lifecycle == ["create:1"]

    # 原地改写 SKILL.md（目录 inode 不变）：容器里那份只读挂载仍能读到旧内容，
    # 这类变化才允许"暂缓重建"，因此这里必须走原地写而不是 os.replace 换目录。
    (s_a / "SKILL.md").write_text(
        "---\nname: skill-a\ndescription: test\n---\nv2\n", encoding="utf-8"
    )

    # 正在执行任务期间，另一会话来 acquire 必须暂缓重建，复用 w1 不中断任务
    async with ws._sandbox_activity_heartbeat(cache_key=key1):
        w2, _ = await ws._acquire_docker_workspace(
            root=str(ws_root), user_key="u__1", skill_paths=[str(s_a)]
        )
        assert w2 is w1
        assert lifecycle == ["create:1"]

    # 任务结束后，再 acquire 必须正常关闭 w1 并建 w3
    w3, _ = await ws._acquire_docker_workspace(
        root=str(ws_root), user_key="u__1", skill_paths=[str(s_a)]
    )
    assert w3 is not w1
    assert lifecycle == ["create:1", "close:1", "create:2"]


@pytest.mark.asyncio
async def test_acquire_docker_never_kills_running_sandbox_on_dir_replaced(
    tmp_path, monkeypatch
):
    """公共技能目录被整体替换（发布新版本 os.replace / 下架 rmtree）时，只要沙箱里有进行中
    任务就**不得重建**：Docker 新容器与旧容器同名，create_or_replace 会先 stop+delete 同名
    容器，等于强杀正在跑的任务。此时暂缓重建（旧容器里该技能挂载已空、任务结束后的下一次
    请求会重建恢复），并保证任务结束后确实重建到位。"""
    public_root = tmp_path / "public_skills"
    s_a = _make_skill(public_root, "skill-a", body="v1")
    ws_root = tmp_path / "agent_workspaces"
    ws_root.mkdir()

    from app.core.config import settings

    monkeypatch.setattr(type(settings), "SKILLS_DIR", property(lambda self: str(public_root)))
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_root))

    lifecycle: list[str] = []
    build_seq = {"n": 0}

    async def _fake_policy_docker(skill_paths, **kwargs):
        build_seq["n"] += 1
        idx = build_seq["n"]
        lifecycle.append(f"create:{idx}")
        layout = ws._skill_paths_cache_token(skill_paths)
        fp = ws._selected_public_skills_fingerprint(skill_paths, layout)

        async def _close():
            lifecycle.append(f"close:{idx}")

        return SimpleNamespace(
            is_alive=True,
            _platform_sandbox_skills_direct_mounted=True,
            _platform_sandbox_direct_skills_fingerprint=fp,
            close=_close,
        )

    monkeypatch.setattr(ws, "_policy_docker_workspace", _fake_policy_docker)

    w1, key1 = await ws._acquire_docker_workspace(
        root=str(ws_root), user_key="u__1", skill_paths=[str(s_a)]
    )
    assert lifecycle == ["create:1"]
    assert ws._sandbox_direct_skill_inodes[key1] == {"skill-a": os.stat(s_a).st_ino}

    # 模拟 materialize_snapshot：os.replace 换目录 + 删备份 → 旧 inode 内容不复存在，
    # 旧容器里那份只读挂载此刻已是空目录
    staged = public_root / ".staged-a"
    backup = public_root / ".backup-a"
    _make_skill(public_root, ".staged-a", body="v2")
    os.replace(s_a, backup)
    os.replace(staged, s_a)
    shutil.rmtree(backup, ignore_errors=True)

    assert ws._public_skill_dirs_replaced(key1, [str(s_a)]), "目录被替换后必须判为已换"

    # 关键契约：任务进行中绝不重建 → 不 stop/delete 同名旧容器
    async with ws._sandbox_activity_heartbeat(cache_key=key1):
        w2, _ = await ws._acquire_docker_workspace(
            root=str(ws_root), user_key="u__1", skill_paths=[str(s_a)]
        )
        assert w2 is w1, "有进行中任务时不得重建（否则会强杀同名容器）"
        assert lifecycle == ["create:1"], "任务期间不得出现 close/create"

    # 任务结束后指纹仍持续判定过期 → 下一次取用必须重建并恢复正确技能内容
    w3, _ = await ws._acquire_docker_workspace(
        root=str(ws_root), user_key="u__1", skill_paths=[str(s_a)]
    )
    assert w3 is not w1
    assert lifecycle == ["create:1", "close:1", "create:2"]
    assert ws._sandbox_direct_skill_inodes[key1] == {"skill-a": os.stat(s_a).st_ino}


def test_public_skill_dirs_replaced_never_returns_true_without_record():
    """没有 inode 记录（未直挂 / 旧缓存 / 进程刚重启）时一律 False，避免引入重建风暴。"""
    assert ws._public_skill_dirs_replaced("::no-such-key::", ["/nonexistent/skill"]) is False


def test_public_skill_dirs_replaced_detects_replace_and_skips_content_only_change(
    tmp_path, monkeypatch
):
    """原地改文件内容（inode 不变）不算"目录已换"，否则每次内容改动都会重建容器；
    目录被替换或从集合里消失才算，因为那两种情况下容器里的挂载点已经空了。"""
    public_root = tmp_path / "public_skills"
    s_a = _make_skill(public_root, "skill-a", body="v1")
    monkeypatch.setattr(
        "app.utils.fs_access.get_platform_skills_root", lambda: str(public_root)
    )

    key = f"{os.path.abspath(str(tmp_path))}::u__1::aaaa1111aaaa::docker"
    ws._sandbox_direct_skill_inodes[key] = ws._public_skill_dir_inodes([str(s_a)])

    # 1) 原地改内容：inode 不变 → 不重建（保留"暂缓重建"的前提条件）
    (s_a / "SKILL.md").write_text(
        "---\nname: skill-a\ndescription: test\n---\nv2\n", encoding="utf-8"
    )
    assert ws._public_skill_dirs_replaced(key, [str(s_a)]) is False

    # 2) 目录整体替换（发布新版本的实际做法）：inode 变 → 必须重建
    staged = public_root / ".staged-a"
    _make_skill(public_root, ".staged-a", body="v3")
    os.replace(s_a, public_root / ".old-a")
    os.replace(staged, s_a)
    assert ws._public_skill_dirs_replaced(key, [str(s_a)]) is True

    # 3) 记录过的技能从集合里消失（下架/删除）：同样算已换
    ws._sandbox_direct_skill_inodes[key] = {"skill-a": os.stat(s_a).st_ino}
    shutil.rmtree(s_a, ignore_errors=True)
    assert ws._public_skill_dirs_replaced(key, []) is True

    # 4) 没有任何 inode 记录（未直挂 / 旧缓存 / 进程刚重启）→ 放行，不引入重建风暴
    assert ws._public_skill_dirs_replaced("::no-such-key::", [str(s_a)]) is False


@pytest.mark.asyncio
async def test_matched_ref_still_rejects_fallback_old_token_container_and_exact_busy_check(
    tmp_path, monkeypatch
):
    """登记的新容器被外部删掉后，终端回退命中旧令牌容器时不得因 matched_ref 短路放行；且 busy 须精确按 stale_key 判定。"""
    root = str(tmp_path)
    user_key = "alice__1"
    conv_id = "conv-ref-deleted"
    workdir = ws._conversation_workdir(root, user_key, conv_id)

    monkeypatch.setattr(
        ws, "discover_platform_skill_paths", lambda **kwargs: ["/public/skills/alpha"]
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=set()),
    )

    new_token = ws._skill_paths_cache_token(["/public/skills/alpha"])
    old_token = ws._skill_paths_cache_token(["/public/skills/alpha", "/public/skills/beta"])
    fresh_key = f"{root}::{user_key}::{new_token}::docker"
    ws._workspace_sandbox_refs[f"{workdir}::all::docker"] = fresh_key

    # 登记的 fresh_key 本身仍是最新，但实际回退命中的容器却是 old_token -> 必须拦住！
    stale = await ws._conversation_stale_skills_snapshot(
        root=root,
        user_key=user_key,
        conversation_id=conv_id,
        policy=ws.SANDBOX_POLICY_DOCKER,
        user_info=None,
        container_workspace_id=f"{user_key}-{old_token}",
    )
    assert stale is not None
    assert stale[0] == f"{root}::{user_key}::{old_token}::docker"

    # 同用户另一台沙箱忙碌时，不应让当前过期 stale_key 误判为 busy
    other_key = f"{root}::{user_key}::{new_token}::docker"
    stale_key = f"{root}::{user_key}::{old_token}::docker"
    ws._sandbox_active_exec_counts[other_key] = 1
    assert ws._sandbox_has_active_exec(stale_key) is False
    assert ws._sandbox_has_active_exec(other_key) is True


@pytest.mark.asyncio
async def test_exec_k8s_terminal_fallback_rejects_without_deleting_unowned_and_switches_when_expected_exists(
    tmp_path, monkeypatch
):
    """K8s 终端未登记会话遇到未知归属旧 Pod 时拒绝进入且不误删；若期望 Pod 已在运行则自动切换。"""
    from app.services.ai.runtime.agentscope import k8s_workspace as k8s_ws

    root = str(tmp_path)
    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        AsyncMock(side_effect=lambda key, default="": "k8s" if key == "sandbox_policy" else default),
    )
    monkeypatch.setattr(ws, "resolve_workspace_root", AsyncMock(return_value=root))
    monkeypatch.setattr(ws, "_k8s_uses_shared_pvc", AsyncMock(return_value=True))
    monkeypatch.setattr(
        ws, "discover_platform_skill_paths", lambda **kwargs: ["/public/skills/alpha"]
    )
    monkeypatch.setattr(
        "app.services.ai.skills.policy.get_forbidden_skill_ids",
        AsyncMock(return_value=set()),
    )

    user_key = ws._resolve_sandbox_user_key(user_id=1, user_name="alice", user_info=None)
    old_token = ws._skill_paths_cache_token(
        ["/public/skills/alpha", "/public/skills/beta"]
    )
    new_token = ws._skill_paths_cache_token(["/public/skills/alpha"])
    old_pod = ws._k8s_pod_name(f"{user_key}-{old_token}")
    new_pod = ws._k8s_pod_name(f"{user_key}-{new_token}")
    monkeypatch.setattr(
        ws, "_k8s_named_pod_identity", AsyncMock(return_value=("default", old_pod))
    )
    deleted_pods: list[tuple[str, str]] = []

    async def _fake_delete_pod(namespace: str, pod_name: str) -> bool:
        deleted_pods.append((namespace, pod_name))
        return True

    monkeypatch.setattr(k8s_ws, "delete_k8s_sandbox_pod", _fake_delete_pod)
    monkeypatch.setattr(
        k8s_ws,
        "read_k8s_sandbox_pod",
        AsyncMock(return_value={"available": True, "found": False}),
    )

    with pytest.raises(k8s_ws.K8sSandboxUnavailableError) as exc_info:
        await ws.exec_k8s_workspace_command(
            user_id=1,
            user_name="alice",
            conversation_id="conv-brand-new",
            command="ls /workspace/skills",
        )

    assert exc_info.value.reason_code == "k8s_sandbox_skills_stale"
    assert deleted_pods == [], "未知归属的旧/它智能体 Pod 绝不可被误删"

    # 若期望的新 Pod 已经在运行，终端必须自动切换到新 Pod 执行
    monkeypatch.setattr(
        k8s_ws,
        "read_k8s_sandbox_pod",
        AsyncMock(
            return_value={
                "available": True,
                "found": True,
                "deleting": False,
                "phase": "Running",
                "start_time": "2026-12-03T00:00:00Z",
            }
        ),
    )
    executed_pods: list[str] = []

    async def _fake_exec_k8s(namespace, pod_name, command, workdir=None):
        executed_pods.append(pod_name)
        return {"output": "ok", "stdout": "ok", "stderr": "", "exit_code": 0}

    monkeypatch.setattr(k8s_ws, "exec_k8s_sandbox_command", _fake_exec_k8s)
    res = await ws.exec_k8s_workspace_command(
        user_id=1,
        user_name="alice",
        conversation_id="conv-brand-new",
        command="ls /workspace/skills",
    )
    assert res["pod_name"] == new_pod
    assert executed_pods == [new_pod]


def test_find_cached_sandbox_workspace_prefers_most_recently_used(tmp_path):
    """同一用户并存多台缓存沙箱且无会话登记时，应优先返回最近活跃的新容器而非最早插入的老容器。"""
    root = str(tmp_path)
    user_key = "alice__1"
    ws_old = SimpleNamespace(workspace_id="alice__1-111111111111")
    ws_new = SimpleNamespace(workspace_id="alice__1-222222222222")

    old_dkey = f"{root}::{user_key}::111111111111::docker"
    new_dkey = f"{root}::{user_key}::222222222222::docker"
    ws._docker_workspace_cache[old_dkey] = ws_old
    ws._docker_workspace_cache[new_dkey] = ws_new
    ws._docker_workspace_last_used[old_dkey] = 100.0
    ws._docker_workspace_last_used[new_dkey] = 250.0

    assert ws._find_cached_docker_workspace(root, user_key) is ws_new

    old_kkey = f"{root}::{user_key}::111111111111::k8s"
    new_kkey = f"{root}::{user_key}::222222222222::k8s"
    ws._k8s_workspace_cache[old_kkey] = ws_old
    ws._k8s_workspace_cache[new_kkey] = ws_new
    ws._k8s_workspace_last_used[old_kkey] = 100.0
    ws._k8s_workspace_last_used[new_kkey] = 250.0

    assert ws._find_cached_k8s_workspace(root, user_key) is ws_new


@pytest.mark.asyncio
async def test_toggle_skill_invalidates_cache_without_killing_running_sandboxes(
    tmp_path, monkeypatch
):
    """平台技能启停只清发现缓存以切换后续 SHA 令牌，绝不主动强杀正在运行中的沙箱。"""
    from app.api.portal.endpoints import skills as skills_api

    skill_dir = _make_skill(tmp_path, "demo-skill")
    monkeypatch.setattr(skills_api, "validate_secure_skill_path", lambda sid: str(skill_dir))

    closed: list[str] = []

    async def _close():
        closed.append("killed")

    running_key = "/root::alice__1::aaaa1111aaaa::docker"
    ws._docker_workspace_cache[running_key] = SimpleNamespace(
        is_alive=True, workspace_id="alice__1-aaaa1111aaaa", close=_close
    )
    ws._skill_discovery_cache[("dummy",)] = (0.0, [str(skill_dir)])

    resp = await skills_api.toggle_skill("demo-skill", enabled=False, user={"role": "admin"})
    assert resp["status"] == "success"
    assert "enabled: false" in (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    assert not ws._skill_discovery_cache, "禁用必须立刻清掉技能发现缓存，使后续 SHA 立刻变更"
    assert closed == [], "禁用接口绝不能强杀正在运行中的沙箱容器"
    assert running_key in ws._docker_workspace_cache


# ---------------------------------------------------------------------------
# 8. 沙箱挂载「目录版本身份」：重启后仍能识别目录被替换（挂旧 inode 的老实例）
# ---------------------------------------------------------------------------


def test_skills_mount_identity_ignores_content_but_tracks_dir_replacement(tmp_path, monkeypatch):
    """目录版本身份：原地改内容不变，``os.replace`` 换目录必变。

    主服务重启后进程内的 ``_sandbox_direct_skills_fingerprints`` /
    ``_sandbox_direct_skill_inodes`` 全丢，直挂模式又没有磁盘指纹；此时
    「同 ID 技能发布新版换了目录」在 K8s 眼里只是「同样的 ID 列表」（标签不变），
    在 Docker 眼里只是「同样的 config」（``create_or_replace`` 直接复用）——都会
    复连挂着失效旧 inode 的老 Pod/老容器，且复连后把当前指纹写进内存，从此永不自愈。
    这个身份是唯一还能持久化比对、并在重启后生效的依据。
    """
    root = tmp_path / "skills"
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(root))
    skill_dir = _make_skill(root, "skill-a")
    paths = [str(skill_dir)]

    first = ws._sandbox_skills_mount_identity(paths)
    assert first and first != "noskills"

    # 原地改内容：inode 不变 → 身份不变（bind mount 实时可见，不该因此重建）
    (skill_dir / "SKILL.md").write_text("v2", encoding="utf-8")
    assert ws._sandbox_skills_mount_identity(paths) == first

    # 发布新版：os.replace 换掉整个目录 → 新 inode → 身份必变
    staging = root / ".skill-a.staging"
    staging.mkdir()
    (staging / "SKILL.md").write_text("v2", encoding="utf-8")
    # 目标目录非空时 rename 会被拒绝（POSIX 就不允许覆盖非空目录），先删再换入
    shutil.rmtree(skill_dir)
    os.replace(staging, skill_dir)
    assert ws._sandbox_skills_mount_identity(paths) != first

    # 空集合必须有稳定值，避免 None 参与标签拼接
    assert ws._sandbox_skills_mount_identity([]) == "noskills"


def test_k8s_mount_signature_label_tracks_skill_dir_identity():
    """Pod 挂载签名必须含目录身份：只有 ID 列表时，重启后会把旧 inode 的老 Pod 复用。"""
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        K8S_SKILLS_MOUNT_HASH_LABEL,
        K8S_SKILLS_MOUNT_MODE_LABEL,
    )

    class _BaseK8sWorkspace:
        def __init__(self, **kwargs):
            self._pod_name = "as_ws_alice__1"
            self._namespace = "default"

    def _labels(identity: str) -> dict:
        adapter = build_k8s_workspace_with_nanzi_adapter(
            _BaseK8sWorkspace,
            existing_pvc="nanzi-data",
            sandbox_user_key="alice__1",
            sandbox_skills_layout="tok123",
            direct_mount_public_skills=True,
            public_skill_ids=["skill-a"],
            public_skills_subpath="skills",
            public_skills_identity=identity,
        )
        return adapter._expected_skills_mount_labels()

    old = _labels("aaaaaaaaaaaa")
    new = _labels("bbbbbbbbbbbb")

    assert old[K8S_SKILLS_MOUNT_MODE_LABEL] == "direct"
    # 同一批技能 ID、只有目录 inode 变了（发布新版换目录）→ 签名必须不同，
    # 这样 _ensure_pod 才会判失配并删旧重建
    assert old[K8S_SKILLS_MOUNT_HASH_LABEL] != new[K8S_SKILLS_MOUNT_HASH_LABEL]


@pytest.mark.asyncio
async def test_docker_container_config_carries_skills_mount_identity(tmp_path):
    """Docker 容器 config 带上目录版本身份标签。

    **判决口径要说清**：当前 aiodocker 的 ``create_or_replace`` 用
    ``identical(config, inspect)`` 比较，而 inspect 顶层没有 ``Labels`` / ``Cmd``，
    键集合天然不同 → 它实际是「每次都删旧重建」。也就是说 Docker 侧本来就不会复用
    挂着旧目录的容器，这个标签是前向兼容/可观测元数据（换掉 aiodocker 实现或补
    显式复用路径时才需要它参与判定），不是当前的复用判据。
    """
    captured: dict = {}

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

    workspace = build_docker_workspace_with_extra_binds(
        FakeDockerWorkspace,
        workspace_id="alice__1",
        host_workdir=str(tmp_path / "alice__1"),
        extra_bind_mounts=[],
        extra_labels={"nanzi.ai/skills-mount-identity": "abc123abc123"},
    )
    await workspace._create_and_start_container()

    labels = captured["config"]["Labels"]
    assert labels["nanzi.ai/skills-mount-identity"] == "abc123abc123"
    # 既有标签不能被覆盖
    assert labels["agentscope.workspace"] == "true"
    assert labels["agentscope.workspace.id"] == "alice__1"


@pytest.mark.asyncio
async def test_k8s_restart_recreates_pod_when_skill_dir_replaced(tmp_path, monkeypatch):
    """★ 主服务重启后：同 ID 技能换了目录（inode 变）也必须重建，不能复用老 Pod。

    评审场景：Pod 挂载签名原先只含「模式 + 技能ID列表」。同 ID 发布新版用
    ``os.replace`` 换掉目录后 ID 列表不变；而进程内的 inode 记录与直挂指纹都随重启
    丢失（直挂模式不写磁盘指纹）→ ``_ensure_pod`` 把挂着失效旧 inode 的老 Pod 判成
    最新并复用，复连后还会把当前指纹写进内存，从此永不自愈。签名里加上目录身份
    之后，重启后的第一次取用就能判出失配并删旧重建。
    """
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        K8S_SKILLS_MOUNT_HASH_LABEL,
        K8S_SKILLS_MOUNT_MODE_LABEL,
    )

    public_root = tmp_path / "public_skills"
    monkeypatch.setattr("app.utils.fs_access.get_platform_skills_root", lambda: str(public_root))
    skill_dir = _make_skill(public_root, "skill-a")
    skill_paths = [str(skill_dir)]
    created_labels: dict = {}

    old_identity = ws._sandbox_skills_mount_identity(skill_paths)
    # 发布新版：换掉整个目录（新 inode）
    staging = public_root / ".skill-a.staging"
    staging.mkdir()
    (staging / "SKILL.md").write_text("v2", encoding="utf-8")
    shutil.rmtree(skill_dir)
    os.replace(staging, skill_dir)
    new_identity = ws._sandbox_skills_mount_identity(skill_paths)
    assert new_identity != old_identity

    events: list[str] = []
    existing_pod_holder: dict = {}

    class FakeBaseK8sWorkspace:
        def __init__(self, **kwargs):
            self.workspace_id = kwargs.get("workspace_id", "nanzi-ws-alice__1")
            self._namespace = "nanzi-ai-agent"
            self._pod_name = "pod-alice"
            self._image = "python:3.11-slim"
            self._image_pull_policy = "IfNotPresent"
            self.gateway_port = 8080
            self._resources = {}
            self.env = {}
            self._node_selector = None
            self._tolerations = None
            self._service_account = None
            self._image_pull_secrets = None
            self._v1 = SimpleNamespace(
                read_namespaced_pod=AsyncMock(
                    side_effect=lambda *a, **k: existing_pod_holder["pod"]
                ),
                delete_namespaced_pod=AsyncMock(
                    side_effect=lambda *a, **k: events.append("delete")
                ),
                create_namespaced_pod=AsyncMock(
                    side_effect=lambda ns, pod: (
                        events.append(
                            f"create:{pod.metadata.labels.get(K8S_SKILLS_MOUNT_MODE_LABEL)}"
                        ),
                        created_labels.update(pod.metadata.labels),
                    )
                ),
            )

        async def _ensure_pod(self):
            events.append("super_ensure")

        async def _wait_pod_deleted(self):
            events.append("wait_deleted")

    data_root = tmp_path / "data"
    ws_root = data_root / "agent_workspaces"
    ws_root.mkdir(parents=True)

    def _build(identity: str):
        return build_k8s_workspace_with_nanzi_adapter(
            FakeBaseK8sWorkspace,
            existing_pvc="nanzi-ai-agent-data",
            sandbox_user_key="alice__1",
            sandbox_skills_layout="tok123",
            local_data_root=str(ws_root),
            direct_mount_public_skills=True,
            public_skill_ids=["skill-a"],
            public_skills_subpath="skills",
            public_skills_identity=identity,
        )

    # 老 Pod：标签是「旧目录身份」
    old_labels = _build(old_identity)._expected_skills_mount_labels()
    existing_pod_holder["pod"] = SimpleNamespace(
        status=SimpleNamespace(phase="Running"),
        metadata=SimpleNamespace(deletion_timestamp=None, labels=old_labels),
    )

    # 模拟主服务重启：进程内缓存与 inode 记录全丢，只剩集群里的老 Pod
    ws.clear_workspace_cache()
    adapter = _build(new_identity)
    await adapter._ensure_pod()

    assert events == ["delete", "wait_deleted", "create:direct"]
    # 新建的 Pod 必须带上**新**身份标签，否则下一次取用又会判失配、反复重建
    expected = _build(new_identity)._expected_skills_mount_labels()
    assert (
        created_labels[K8S_SKILLS_MOUNT_HASH_LABEL]
        == expected[K8S_SKILLS_MOUNT_HASH_LABEL]
    )
    assert (
        created_labels[K8S_SKILLS_MOUNT_HASH_LABEL]
        != old_labels[K8S_SKILLS_MOUNT_HASH_LABEL]
    )


def test_both_sandbox_adapters_receive_skills_mount_identity():
    """接线契约：Docker 与 K8s 两条构造路径都必须把目录身份交给 adapter。

    只算 identity 而不传给 adapter 等于没修：两侧还是会用「同样的 ID 列表 / 同样的
    config」复连老实例。这里用源码级断言钉住两处接线，防止以后重构漏掉一侧。
    """
    from pathlib import Path

    src = (
        Path(__file__).resolve().parents[2]
        / "app/services/ai/runtime/agentscope/workspace.py"
    ).read_text(encoding="utf-8")

    # 技能标签 + 团队只读挂载标签要一起下发（团队签名是「撤权即换台」的第二道闸）
    assert 'adapter_kwargs["extra_labels"] = extra_labels' in src
    assert "extra_labels[SANDBOX_SKILLS_MOUNT_IDENTITY_LABEL] = skills_mount_identity" in src
    assert "extra_labels[SANDBOX_TEAM_MOUNT_IDENTITY_LABEL] = team_signature" in src
    assert 'adapter_extra_kwargs["public_skills_identity"] = await asyncio.to_thread(' in src
    # 两处调用（Docker / K8s 各一次），不能只是定义了函数却没人用
    assert src.count("_sandbox_skills_mount_identity,") == 2


@pytest.mark.asyncio
async def test_k8s_ensure_pod_fails_closed_when_label_check_cannot_run():
    """读 Pod 非 404 失败时不能静默交回基类——那等于「未核对标签就复用」。

    基类 ``_ensure_pod`` 看到 Running Pod 会直接复连。主服务重启后进程内 inode
    记录已丢，这条静默回退会把挂着失效旧目录的 Pod 当成最新，并把当前指纹写进
    内存 → 之后永不自愈。读不到标签时宁可报不可用，也不能跳过核对。
    """
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        K8sSandboxUnavailableError,
    )

    class _ApiError(Exception):
        def __init__(self, status: int):
            super().__init__(f"api error {status}")
            self.status = status

    events: list[str] = []

    class FakeBaseK8sWorkspace:
        def __init__(self, **kwargs):
            self.workspace_id = "nanzi-ws-alice__1"
            self._namespace = "nanzi-ai-agent"
            self._pod_name = "pod-alice"
            self._image = "python:3.11-slim"
            self._image_pull_policy = "IfNotPresent"
            self.gateway_port = 8080
            self._resources = {}
            self.env = {}
            self._node_selector = None
            self._tolerations = None
            self._service_account = None
            self._image_pull_secrets = None
            self._v1 = SimpleNamespace(
                read_namespaced_pod=AsyncMock(side_effect=_ApiError(500)),
            )

        async def _ensure_pod(self):
            events.append("super_ensure")

    adapter = build_k8s_workspace_with_nanzi_adapter(
        FakeBaseK8sWorkspace,
        existing_pvc="nanzi-ai-agent-data",
        sandbox_user_key="alice__1",
        sandbox_skills_layout="tok123",
        direct_mount_public_skills=True,
        public_skill_ids=["skill-a"],
        public_skills_subpath="skills",
        public_skills_identity="aaaaaaaaaaaa",
    )

    with pytest.raises(K8sSandboxUnavailableError):
        await adapter._ensure_pod()
    assert "super_ensure" not in events, "读不到标签时不得回退到「直接复连」"


@pytest.mark.asyncio
async def test_k8s_ensure_pod_lets_missing_pod_fall_through_to_base():
    """Pod 不存在（404）是正常路径：交回基类创建，不必报错。"""
    class _ApiError(Exception):
        def __init__(self, status: int):
            super().__init__(f"api error {status}")
            self.status = status

    events: list[str] = []

    class FakeBaseK8sWorkspace:
        def __init__(self, **kwargs):
            self.workspace_id = "nanzi-ws-alice__1"
            self._namespace = "nanzi-ai-agent"
            self._pod_name = "pod-alice"
            self._image = "python:3.11-slim"
            self._image_pull_policy = "IfNotPresent"
            self.gateway_port = 8080
            self._resources = {}
            self.env = {}
            self._node_selector = None
            self._tolerations = None
            self._service_account = None
            self._image_pull_secrets = None
            self._v1 = SimpleNamespace(
                read_namespaced_pod=AsyncMock(side_effect=_ApiError(404)),
            )

        async def _ensure_pod(self):
            events.append("super_ensure")

    adapter = build_k8s_workspace_with_nanzi_adapter(
        FakeBaseK8sWorkspace,
        existing_pvc="nanzi-ai-agent-data",
        sandbox_user_key="alice__1",
        sandbox_skills_layout="tok123",
        direct_mount_public_skills=True,
        public_skill_ids=["skill-a"],
        public_skills_subpath="skills",
        public_skills_identity="aaaaaaaaaaaa",
    )

    await adapter._ensure_pod()
    assert events == ["super_ensure"]


@pytest.mark.asyncio
async def test_docker_extra_labels_cannot_override_framework_labels(tmp_path):
    """框架基础标签不可被 extra_labels 覆盖（否则容器身份识别会被打穿）。"""
    captured: dict = {}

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
        extra_labels={
            "agentscope.workspace": "hacked",
            "agentscope.workspace.id": "hacked",
            "custom.label": "ok",
        },
    )
    await workspace._create_and_start_container()

    labels = captured["config"]["Labels"]
    assert labels["agentscope.workspace"] == "true"
    assert labels["agentscope.workspace.id"] == "alice__1"
    assert labels["custom.label"] == "ok"


def _iter_acquire_k8s_call_args(code: str) -> list[str]:
    """取出每一处 ``_acquire_k8s_workspace(`` **调用**的实参文本（跳过函数定义）。"""
    calls: list[str] = []
    marker = "_acquire_k8s_workspace("
    cursor = 0
    while True:
        idx = code.find(marker, cursor)
        if idx < 0:
            break
        cursor = idx + len(marker)
        # 定义处形如 ``async def _acquire_k8s_workspace(``，不是调用点
        if code[max(0, idx - 12):idx].rstrip().endswith("def"):
            continue
        depth = 1
        end = cursor
        while end < len(code) and depth:
            if code[end] == "(":
                depth += 1
            elif code[end] == ")":
                depth -= 1
            end += 1
        calls.append(code[cursor:end - 1])
    return calls


def test_team_plan_wired_for_both_sandbox_policies():
    """接线契约：Docker 与 K8s 两条链路都必须能拿到团队挂载计划。

    只放开 Docker 会让 K8s 沙箱永远零团队挂载（P1 的已知边界）；这里用源码级断言
    钉住三处策略条件与两处 ``_acquire_k8s_workspace`` 调用点，防止重构把 K8s 落回去。
    """
    from pathlib import Path

    src = (
        Path(__file__).resolve().parents[2]
        / "app/services/ai/runtime/agentscope/workspace.py"
    ).read_text(encoding="utf-8")

    assert src.count("policy in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S)") >= 2
    # 定义 1 次 + 调用 ≥2 次（lazy proxy、主构建，以及降级重试的递归调用）。
    # 用 >= 而不是 ==：新增一个合法调用点不该让契约测试变红，真正的接线由下面
    # 按实参文本做的结构化断言负责。
    assert src.count("_acquire_k8s_workspace(") >= 3
    assert src.count("team_mounts=self._team_mounts") >= 1
    assert src.count("team_mounts=plan") >= 2

    # 上面四条计数断言在动手前**已经**成立（`team_mounts=plan` 命中的是惰性代理构造
    # 与 Docker 取用两处），单靠计数抓不住「K8s 取用漏传计划」。下面两条结构化断言
    # 才是本任务真正的契约：
    # 1) 两处 `_acquire_k8s_workspace` **调用**都必须显式传 `team_mounts=`：漏传时
    #    Pod 里零团队挂载、令牌却按计划算，正是「令牌说 A、挂载给 B」的幽灵沙箱。
    k8s_calls = _iter_acquire_k8s_call_args(src)
    # ≥2：lazy proxy + 主构建（降级重试会再递归一次，同样必须带 team_mounts=）
    assert len(k8s_calls) >= 2, k8s_calls
    for call_args in k8s_calls:
        assert "team_mounts=" in call_args, call_args
    # 2) `is_already_alive` 的 K8s 分支既要按签名算缓存键，也要按签名核对技能快照：
    #    只在一边加签名，撤权后仍会命中旧 Pod 并原地复用。
    branch_start = src.index("elif policy == SANDBOX_POLICY_K8S:")
    branch_end = src.index("if lazy_sandbox and not is_already_alive:", branch_start)
    k8s_alive_branch = src[branch_start:branch_end]
    assert "plan.signature" in k8s_alive_branch, k8s_alive_branch
    assert "team_signature=plan.signature" in k8s_alive_branch, k8s_alive_branch
