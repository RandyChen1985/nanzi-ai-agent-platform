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
