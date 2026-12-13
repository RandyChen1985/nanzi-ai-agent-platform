import asyncio
import os
import pathlib

import pytest
from unittest.mock import AsyncMock, patch, MagicMock

pytestmark = pytest.mark.no_infrastructure

#: 测试用技能集合令牌：必须出现在 subPath 目录名里（``skills-<令牌>``）。
SKILLS_LAYOUT = "deadbeef1234"


@pytest.mark.asyncio
async def test_policy_k8s_workspace_build_and_initialize(monkeypatch):
    from app.services.ai.runtime.agentscope.workspace import (
        _policy_k8s_workspace,
        SANDBOX_POLICY_K8S,
    )

    # 避免任何 config 键触达真实 Redis（redis asyncio 连接跨 event loop 复用时
    # 会在组合测试顺序下抛 "Future attached to a different loop"）。
    async def fake_get(key, default=None):
        return default

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    mock_ws = MagicMock()
    mock_ws.initialize = AsyncMock()

    config_overrides = {
        "sandbox_k8s_namespace": "custom-ns",
        "sandbox_k8s_image": "python:3.11-custom",
        "sandbox_k8s_existing_pvc": "shared-data-pvc",
        "sandbox_k8s_cpu_request": "200m",
        "sandbox_k8s_memory_request": "256Mi",
        "sandbox_k8s_cpu_limit": "2000m",
        "sandbox_k8s_memory_limit": "4Gi",
        "sandbox_k8s_delete_pvc_on_close": "true",
    }

    with patch(
        "app.services.ai.runtime.agentscope.k8s_workspace.build_k8s_workspace_with_nanzi_adapter",
        return_value=mock_ws,
    ) as mock_builder:
        ws = await _policy_k8s_workspace(
            skill_paths=["/fake/skill"],
            config_overrides=config_overrides,
            sandbox_user_key="test_user__1",
        )

        assert ws is mock_ws
        assert ws._platform_sandbox_policy == SANDBOX_POLICY_K8S
        assert ws._platform_execution_backend == SANDBOX_POLICY_K8S
        mock_ws.initialize.assert_awaited_once()

        # 校验构造参数装配
        call_kwargs = mock_builder.call_args.kwargs
        assert call_kwargs["namespace"] == "custom-ns"
        assert call_kwargs["image"] == "python:3.11-custom"
        assert call_kwargs["existing_pvc"] == "shared-data-pvc"
        assert call_kwargs["sandbox_user_key"] == "test_user__1"
        assert call_kwargs["delete_pvc_on_close"] is True
        assert call_kwargs["resources"] == {
            "requests": {"cpu": "200m", "memory": "256Mi"},
            "limits": {"cpu": "2000m", "memory": "4Gi"},
        }
        assert call_kwargs["default_mcps"][0].model_dump(mode="json")["mcp_config"]["command"] == (
            "/root/.agentscope/.venv/bin/python"
        )


@pytest.mark.asyncio
async def test_policy_k8s_workspace_auto_detects_platform_pvc(monkeypatch):
    """sandbox_k8s_existing_pvc 留空时零配置自动共享平台数据卷（无需硬编码 PVC 名）。"""
    from app.services.ai.runtime.agentscope.workspace import _policy_k8s_workspace

    async def fake_get(key, default=None):
        return default

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.detect_platform_data_pvc",
        AsyncMock(return_value="platform-detected-pvc"),
    )

    mock_ws = MagicMock()
    mock_ws.initialize = AsyncMock()

    with patch(
        "app.services.ai.runtime.agentscope.k8s_workspace.build_k8s_workspace_with_nanzi_adapter",
        return_value=mock_ws,
    ) as mock_builder:
        await _policy_k8s_workspace(
            skill_paths=[],
            config_overrides={"sandbox_k8s_existing_pvc": ""},
            sandbox_user_key="u__1",
        )

    assert mock_builder.call_args.kwargs["existing_pvc"] == "platform-detected-pvc"


@pytest.mark.asyncio
async def test_policy_k8s_workspace_isolated_sentinel_skips_detection(monkeypatch):
    """sandbox_k8s_existing_pvc=none 显式要求独立空卷，且不触发自动探测。"""
    from app.services.ai.runtime.agentscope.workspace import _policy_k8s_workspace
    from app.services.ai.runtime.agentscope import k8s_workspace as kw

    async def fake_get(key, default=None):
        return default

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)
    detect = AsyncMock(return_value="platform-detected-pvc")
    monkeypatch.setattr(kw, "detect_platform_data_pvc", detect)

    mock_ws = MagicMock()
    mock_ws.initialize = AsyncMock()

    with patch(
        "app.services.ai.runtime.agentscope.k8s_workspace.build_k8s_workspace_with_nanzi_adapter",
        return_value=mock_ws,
    ) as mock_builder:
        await _policy_k8s_workspace(
            skill_paths=[],
            config_overrides={"sandbox_k8s_existing_pvc": "none"},
            sandbox_user_key="u__1",
        )

    assert mock_builder.call_args.kwargs["existing_pvc"] is None
    detect.assert_not_awaited()


@pytest.mark.asyncio
async def test_policy_k8s_workspace_prohibits_unauthenticated_shared_pvc():
    from app.services.ai.runtime.agentscope.workspace import _policy_k8s_workspace

    config_overrides = {
        "sandbox_k8s_namespace": "agent-sandboxes",
        "sandbox_k8s_image": "python:3.11-slim",
        "sandbox_k8s_existing_pvc": "shared-data-pvc",
        "sandbox_k8s_storage_class": "",
        "sandbox_k8s_storage_size": "1Gi",
        "sandbox_k8s_cpu_request": "100m",
        "sandbox_k8s_memory_request": "128Mi",
        "sandbox_k8s_cpu_limit": "1000m",
        "sandbox_k8s_memory_limit": "1Gi",
        "sandbox_k8s_delete_pvc_on_close": "true",
    }

    with pytest.raises(ValueError, match="sandbox_user_key 不能为空"):
        await _policy_k8s_workspace(
            skill_paths=[],
            config_overrides=config_overrides,
            sandbox_user_key=None,
        )


@pytest.mark.asyncio
async def test_build_sandbox_workspace_for_test_dispatches_k8s():
    from app.services.ai.runtime.agentscope.workspace import (
        build_sandbox_workspace_for_test,
    )

    mock_ws = MagicMock()
    mock_ws.initialize = AsyncMock()

    with patch(
        "app.services.ai.runtime.agentscope.workspace._policy_k8s_workspace",
        new=AsyncMock(return_value=mock_ws),
    ) as mock_policy:
        res = await build_sandbox_workspace_for_test("k8s", {"sandbox_k8s_namespace": "test-ns"})
        assert res is mock_ws
        mock_policy.assert_awaited_once_with([], {"sandbox_k8s_namespace": "test-ns"})


@pytest.mark.asyncio
async def test_nanzi_k8s_adapter_handles_existing_pvc_subpath():
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        build_k8s_workspace_with_nanzi_adapter,
    )

    class DummyBaseK8sWorkspace:
        def __init__(self, **kwargs):
            self._pod_name = "test-pod"
            self._namespace = "agent-sandboxes"
            self._image = "python:3.11-slim"
            self._image_pull_policy = "IfNotPresent"
            self.gateway_port = 5600
            self.env = {}
            self._resources = kwargs.get("resources")
            self._node_selector = None
            self._tolerations = None
            self._service_account = None
            self._image_pull_secrets = None
            self._delete_pvc_on_close = True
            self._v1 = MagicMock()
            self._api_client = MagicMock()
            self.workspace_id = "test-ws-id"

        async def _ensure_pvc(self):
            raise AssertionError("Should not be called when using existing_pvc")

        async def _create_pod(self):
            pass

        async def _teardown_backend(self):
            pass

    ws = build_k8s_workspace_with_nanzi_adapter(
        DummyBaseK8sWorkspace,
        existing_pvc="platform-app-data",
        sandbox_user_key="user__101",
        public_docs_mounted=True,
    )

    # 1. ensure_pvc 遇已有 PVC 自动跳过，不创建新 PVC
    await ws._ensure_pvc()

    # 2. teardown 时不误删平台共享 PVC
    await ws._teardown_backend()
    assert ws._delete_pvc_on_close is True  # 状态复原


@pytest.mark.asyncio
async def test_nanzi_k8s_adapter_create_pod_spec_structure(tmp_path):
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        build_k8s_workspace_with_nanzi_adapter,
    )

    created_pod_holder = []

    class DummyBaseWithPod:
        def __init__(self, **kwargs):
            self._pod_name = "test-pod"
            self._namespace = "agent-sandboxes"
            self._image = "python:3.11-slim"
            self._image_pull_policy = "IfNotPresent"
            self.gateway_port = 5600
            self.env = {"FOO": "BAR"}
            self._resources = kwargs.get("resources")
            self._node_selector = None
            self._tolerations = None
            self._service_account = None
            self._image_pull_secrets = None
            self._delete_pvc_on_close = True
            self.workspace_id = "test-ws-id"
            self._v1 = MagicMock()

            async def mock_create_namespaced_pod(ns, pod):
                created_pod_holder.append((ns, pod))

            self._v1.create_namespaced_pod = mock_create_namespaced_pod

    ws = build_k8s_workspace_with_nanzi_adapter(
        DummyBaseWithPod,
        existing_pvc="shared-pvc",
        sandbox_user_key="u_test_123",
        sandbox_skills_layout=SKILLS_LAYOUT,
        public_docs_mounted=True,
        local_data_root=str(tmp_path),
        resources={"limits": {"cpu": "1000m", "memory": "1Gi"}},
    )

    # 技能集合令牌必须真的落到实例上：构造时漏传会让 subPath 恒挂历史单份布局
    # ``sandbox/skills``，与平台按令牌分片的治理目录脱节（多技能集合互见）。
    assert ws._nanzi_skills_layout == SKILLS_LAYOUT

    await ws._create_pod()

    assert len(created_pod_holder) == 1
    ns, pod = created_pod_holder[0]
    assert ns == "agent-sandboxes"

    spec = pod.spec
    assert len(spec.containers) == 1
    container = spec.containers[0]

    # 校验 subPath 挂载整个用户工作区（与 Docker 对齐），而非 sandbox 子目录
    mounts = container.volume_mounts
    assert len(mounts) == 4
    user_mount = next(m for m in mounts if m.mount_path == "/workspace")
    assert user_mount.sub_path == "agent_workspaces/u_test_123"

    # 技能两条挂载必须与 Docker 沙箱路径语义完全一致：否则 AgentScope 的技能根
    # （${workdir}/skills）会落在个人技能源目录上，把模板 .seed 写进用户源码目录，
    # 同时丢掉「公共技能打包副本」与「个人技能源」的隔离。
    skills_mount = next(m for m in mounts if m.mount_path == "/workspace/skills")
    assert (
        skills_mount.sub_path
        == f"agent_workspaces/u_test_123/sandbox/skills-{SKILLS_LAYOUT}"
    )
    assert skills_mount.read_only is not True

    personal_skills_mount = next(
        m for m in mounts if m.mount_path == "/workspace/personal-skills"
    )
    assert personal_skills_mount.sub_path == "agent_workspaces/u_test_123/skills"
    assert personal_skills_mount.read_only is True

    docs_mount = next(m for m in mounts if m.sub_path == "docs")
    assert docs_mount.mount_path == "/workspace/public/docs"
    assert docs_mount.read_only is True

    # 校验 subPath 物理目录预建的是整个用户工作区根（而非其下的 sandbox 子目录）
    precreated_user_workdir = os.path.join(
        str(tmp_path), "agent_workspaces", "u_test_123"
    )
    assert os.path.isdir(precreated_user_workdir)
    # 技能两条 subPath 目录必须在 kubelet 挂载前物理存在，否则 Pod 会卡在
    # ContainerCreating（MountVolume.SetUp failed）
    assert os.path.isdir(
        os.path.join(precreated_user_workdir, "sandbox", f"skills-{SKILLS_LAYOUT}")
    )
    assert os.path.isdir(os.path.join(precreated_user_workdir, "skills"))

    # 校验 resources 自动补齐 requests
    assert container.resources is not None
    assert container.resources.requests["cpu"] == "100m"
    assert container.resources.requests["memory"] == "128Mi"
    assert container.resources.limits["cpu"] == "1000m"
    assert container.resources.limits["memory"] == "1Gi"

    # 校验 uv venv 幂等开关注入（避免 Pod 重复 initialize 时 bootstrap 因 venv 已存在而失败）
    env_map = {e.name: e.value for e in (container.env or [])}
    assert env_map.get("UV_VENV_CLEAR") == "1"

    # 沙箱里跑的是不可信代码，绝不能挂载 ServiceAccount Token：拿到它就能访问
    # kubernetes.default.svc（集群探测，且会被任何 RBAC 放宽放大成横向提权）。
    assert spec.automount_service_account_token is False


@pytest.mark.asyncio
async def test_nanzi_k8s_adapter_isolated_pvc_pod_disables_sa_token():
    """独立空 PVC 路径走基类构造，同样必须摘掉 SA Token 自动挂载。"""
    from kubernetes_asyncio import client as k8s_client

    from app.services.ai.runtime.agentscope.k8s_workspace import (
        build_k8s_workspace_with_nanzi_adapter,
    )

    created: list[tuple[str, object]] = []

    class DummyBaseWithOwnPodSpec:
        def __init__(self, **kwargs):
            self._pod_name = "test-pod"
            self._namespace = "agent-sandboxes"
            self._image = "python:3.11-slim"
            self._image_pull_policy = "IfNotPresent"
            self.gateway_port = 5600
            self.env = {}
            self._resources = None
            self._node_selector = None
            self._tolerations = None
            self._service_account = None
            self._image_pull_secrets = None
            self._delete_pvc_on_close = False
            self.workspace_id = "test-ws-id"
            self._api_client = MagicMock()

            async def mock_create_namespaced_pod(namespace, body, **kwargs):
                created.append((namespace, body))

            self._v1 = MagicMock()
            self._v1.create_namespaced_pod = mock_create_namespaced_pod

        async def _create_pod(self):
            pod = k8s_client.V1Pod(
                metadata=k8s_client.V1ObjectMeta(name=self._pod_name),
                spec=k8s_client.V1PodSpec(
                    restart_policy="OnFailure",
                    containers=[
                        k8s_client.V1Container(name="workspace", image=self._image)
                    ],
                ),
            )
            await self._v1.create_namespaced_pod(self._namespace, pod)

    ws = build_k8s_workspace_with_nanzi_adapter(
        DummyBaseWithOwnPodSpec,
        existing_pvc=None,
        sandbox_user_key="u_test_123",
    )

    await ws._create_pod()

    assert len(created) == 1
    namespace, pod = created[0]
    # 包装只为加固：命名空间与调用约定不能被改掉
    assert namespace == "agent-sandboxes"
    assert pod.spec.automount_service_account_token is False


@pytest.mark.asyncio
async def test_nanzi_k8s_adapter_ensure_namespace_graceful_403():
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        build_k8s_workspace_with_nanzi_adapter,
    )

    class DummyWith403:
        def __init__(self, **kwargs):
            self._namespace = "agent-sandboxes"

        async def _ensure_namespace(self):
            exc = Exception("User cannot create resource 'namespaces' in API group")
            exc.status = 403
            raise exc

    ws = build_k8s_workspace_with_nanzi_adapter(
        DummyWith403,
        existing_pvc="shared-pvc",
        sandbox_user_key="u_1",
    )

    # 遇到 403 不应抛异常抛出，应优雅跳过（假设管理员已预建）
    await ws._ensure_namespace()


@pytest.mark.asyncio
async def test_k8s_workspace_lifecycle_refcounts():
    from app.services.ai.runtime.agentscope.workspace import (
        _acquire_k8s_workspace,
        _release_k8s_workspace,
        _k8s_workspace_cache,
        _k8s_workspace_refcounts,
    )

    mock_ws = MagicMock()
    mock_ws.is_alive = True
    mock_ws.close = AsyncMock()

    with patch(
        "app.services.ai.runtime.agentscope.workspace._policy_k8s_workspace",
        new=AsyncMock(return_value=mock_ws),
    ):
        # 第一次请求：初始化并获得引用
        ws1, key1 = await _acquire_k8s_workspace(
            root="/tmp/data",
            user_key="user_alpha",
            skill_paths=[],
        )
        assert ws1 is mock_ws
        assert _k8s_workspace_refcounts[key1] == 1

        # 第二次并发请求：复用已有实例，递增引用计数
        ws2, key2 = await _acquire_k8s_workspace(
            root="/tmp/data",
            user_key="user_alpha",
            skill_paths=[],
        )
        assert ws2 is ws1
        assert key2 == key1
        assert _k8s_workspace_refcounts[key1] == 2

        # 释放第一个会话：引用计数减为 1，Pod 依然存活未被删除
        await _release_k8s_workspace(key1, reason="session 1 closed")
        assert _k8s_workspace_refcounts[key1] == 1
        mock_ws.close.assert_not_awaited()

        # 释放第二个会话：引用计数归零，真正触发销毁关闭
        await _release_k8s_workspace(key1, reason="session 2 closed")
        assert key1 not in _k8s_workspace_cache
        assert key1 not in _k8s_workspace_refcounts
        mock_ws.close.assert_awaited_once()


def test_resolve_sandbox_namespace_follows_platform_by_default(monkeypatch):
    """空值 / 历史默认值都应跟随平台命名空间；显式自定义值被尊重。"""
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        DEFAULT_PLATFORM_NAMESPACE,
        resolve_sandbox_namespace,
    )

    monkeypatch.delenv("NANZI_PLATFORM_NAMESPACE", raising=False)
    monkeypatch.delenv("POD_NAMESPACE", raising=False)
    monkeypatch.delenv("K8S_NAMESPACE", raising=False)

    assert resolve_sandbox_namespace(None) == DEFAULT_PLATFORM_NAMESPACE
    assert resolve_sandbox_namespace("") == DEFAULT_PLATFORM_NAMESPACE
    # 历史默认值 agent-sandboxes 视为“未配置”，跟随平台命名空间（共享 PVC 的前提）
    assert resolve_sandbox_namespace("agent-sandboxes") == DEFAULT_PLATFORM_NAMESPACE
    # 显式自定义命名空间保持原样（强隔离变体）
    assert resolve_sandbox_namespace("my-sandbox-ns") == "my-sandbox-ns"


def test_resolve_platform_namespace_prefers_env_override(monkeypatch):
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        resolve_platform_namespace,
    )

    monkeypatch.setenv("NANZI_PLATFORM_NAMESPACE", "custom-platform-ns")
    assert resolve_platform_namespace() == "custom-platform-ns"


def test_parse_existing_pvc_config_semantics():
    """留空=自动探测、哨兵值=强制隔离、其它值=显式共享 PVC。"""
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        parse_existing_pvc_config,
    )

    assert parse_existing_pvc_config(None) == (None, False)
    assert parse_existing_pvc_config("") == (None, False)
    assert parse_existing_pvc_config("   ") == (None, False)
    for sentinel in ("none", "NONE", "disabled", "off", "false", "-"):
        assert parse_existing_pvc_config(sentinel) == (None, True)
    assert parse_existing_pvc_config(" my-shared-pvc ") == ("my-shared-pvc", False)


def test_claim_name_for_data_mount_extracts_backing_pvc():
    """从 Pod spec 中解析平台数据目录背后的 PVC（纯函数，best-effort 不抛异常）。"""
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        _claim_name_for_data_mount,
    )

    class _Mount:
        def __init__(self, name, mount_path):
            self.name = name
            self.mount_path = mount_path

    class _Claim:
        def __init__(self, claim_name):
            self.claim_name = claim_name

    class _Volume:
        def __init__(self, name, claim_name=None):
            self.name = name
            self.persistent_volume_claim = _Claim(claim_name) if claim_name else None

    class _Container:
        def __init__(self, mounts):
            self.volume_mounts = mounts

    class _Spec:
        def __init__(self, containers, volumes):
            self.containers = containers
            self.volumes = volumes

    class _Pod:
        def __init__(self, spec):
            self.spec = spec

    pod = _Pod(
        _Spec(
            [_Container([_Mount("app-data", "/app/data")])],
            [_Volume("app-data", "nanzi-ai-agent-data")],
        )
    )
    assert _claim_name_for_data_mount(pod, "/app/data") == "nanzi-ai-agent-data"
    # 尾斜杠写法同样命中
    assert _claim_name_for_data_mount(pod, "/app/data/") == "nanzi-ai-agent-data"

    # 数据目录不是 PVC（emptyDir/hostPath）：返回 None
    pod_no_pvc = _Pod(
        _Spec([_Container([_Mount("app-data", "/app/data")])], [_Volume("app-data")])
    )
    assert _claim_name_for_data_mount(pod_no_pvc, "/app/data") is None

    # 没有挂到数据目录：返回 None
    pod_other_mount = _Pod(
        _Spec([_Container([_Mount("other", "/tmp")])], [_Volume("other", "x")])
    )
    assert _claim_name_for_data_mount(pod_other_mount, "/app/data") is None

    # 畸形输入不得抛异常（best-effort 契约，避免拖垮沙箱启动）
    assert _claim_name_for_data_mount(MagicMock(), "/app/data") is None
    assert _claim_name_for_data_mount(_Pod(None), "/app/data") is None


@pytest.mark.asyncio
async def test_resolve_shared_pvc_sources(monkeypatch):
    """四种来源：configured / isolated / auto / unavailable。"""
    from unittest.mock import AsyncMock

    from app.services.ai.runtime.agentscope import k8s_workspace as kw

    # 显式指定或强制隔离时不触发自动探测
    detect = AsyncMock(return_value="should-not-be-used")
    monkeypatch.setattr(kw, "detect_platform_data_pvc", detect)

    assert await kw.resolve_shared_pvc("my-pvc") == {
        "pvc": "my-pvc",
        "source": "configured",
    }
    assert await kw.resolve_shared_pvc("none") == {"pvc": None, "source": "isolated"}
    detect.assert_not_awaited()

    # 留空 + 自动探测成功
    monkeypatch.setattr(kw, "detect_platform_data_pvc", AsyncMock(return_value="platform-pvc"))
    assert await kw.resolve_shared_pvc("") == {"pvc": "platform-pvc", "source": "auto"}

    # 留空 + 自动探测失败（非 K8s / 数据目录非 PVC）：安全回退独立空卷
    monkeypatch.setattr(kw, "detect_platform_data_pvc", AsyncMock(return_value=None))
    assert await kw.resolve_shared_pvc("") == {"pvc": None, "source": "unavailable"}


def test_evaluate_k8s_workspace_mount_config_warnings(monkeypatch):
    """仅「共享工作区静默失效」的配置产生告警；显式隔离不告警。"""
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        evaluate_k8s_workspace_mount_config,
    )

    monkeypatch.delenv("NANZI_PLATFORM_NAMESPACE", raising=False)
    monkeypatch.delenv("POD_NAMESPACE", raising=False)
    monkeypatch.delenv("K8S_NAMESPACE", raising=False)

    # 1. 未能确定共享卷（自动探测失败）：沙箱看不到用户工作区
    warnings = evaluate_k8s_workspace_mount_config(
        namespace="nanzi-ai-agent", pvc=None, pvc_source="unavailable"
    )
    assert len(warnings) == 1
    assert "sandbox_k8s_existing_pvc" in warnings[0]

    # 2. 管理员显式要求独立空卷：有意选择，不告警
    assert (
        evaluate_k8s_workspace_mount_config(
            namespace="nanzi-ai-agent", pvc=None, pvc_source="isolated"
        )
        == []
    )

    # 3. 自动探测成功（零配置）：同命名空间，无告警
    assert (
        evaluate_k8s_workspace_mount_config(
            namespace="nanzi-ai-agent", pvc="platform-pvc", pvc_source="auto"
        )
        == []
    )

    # 4. 显式独立命名空间 + 共享 PVC：PVC 为命名空间级，跨命名空间引用不到
    warnings = evaluate_k8s_workspace_mount_config(
        namespace="my-sandbox-ns", pvc="nanzi-ai-agent-data", pvc_source="configured"
    )
    assert len(warnings) == 1
    assert "命名空间" in warnings[0]

    # 5. 历史默认值等价于跟随平台命名空间，不算不匹配
    assert (
        evaluate_k8s_workspace_mount_config(
            namespace="agent-sandboxes",
            pvc="nanzi-ai-agent-data",
            pvc_source="configured",
        )
        == []
    )

    # 6. 正确配置（同命名空间 + 共享平台 PVC）：无告警
    assert (
        evaluate_k8s_workspace_mount_config(
            namespace="nanzi-ai-agent",
            pvc="nanzi-ai-agent-data",
            pvc_source="configured",
        )
        == []
    )


@pytest.mark.asyncio
async def test_check_k8s_rbac_status_no_sdk():
    from app.services.ai.runtime.agentscope.k8s_workspace import check_k8s_rbac_status

    with patch.dict("sys.modules", {"kubernetes_asyncio": None}):
        result = await check_k8s_rbac_status(namespace="test-sandboxes")
        assert result["ok"] is False
        assert "未安装 kubernetes-asyncio" in result["message"]
        assert "warnings" in result


@pytest.mark.asyncio
async def test_check_k8s_rbac_status_success():
    from app.services.ai.runtime.agentscope.k8s_workspace import check_k8s_rbac_status

    mock_auth_api = MagicMock()
    mock_review_allowed = MagicMock()
    mock_review_allowed.status.allowed = True
    mock_auth_api.create_self_subject_access_review = AsyncMock(return_value=mock_review_allowed)

    mock_client_module = MagicMock()
    mock_client_module.AuthorizationV1Api.return_value = mock_auth_api

    class FakeApiClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            return None

    mock_client_module.ApiClient = FakeApiClient

    mock_config_module = MagicMock()
    mock_config_module.load_incluster_config.return_value = None

    mock_k8s = MagicMock()
    mock_k8s.client = mock_client_module
    mock_k8s.config = mock_config_module

    with patch.dict("sys.modules", {
        "kubernetes_asyncio": mock_k8s,
        "kubernetes_asyncio.client": mock_client_module,
        "kubernetes_asyncio.config": mock_config_module,
    }):
        result = await check_k8s_rbac_status(namespace="test-sandboxes")
        assert result["ok"] is True
        assert result["namespace"] == "test-sandboxes"
        assert result["can_create_pods"] is True
        assert result["can_create_pvcs"] is True
        assert "具备命名空间 [test-sandboxes] 的 Pod 与 PVC 操作权限" in result["message"]


@pytest.mark.asyncio
async def test_check_k8s_rbac_status_forbidden_pods():
    from app.services.ai.runtime.agentscope.k8s_workspace import check_k8s_rbac_status

    mock_auth_api = MagicMock()
    mock_review_forbidden = MagicMock()
    mock_review_forbidden.status.allowed = False
    mock_auth_api.create_self_subject_access_review = AsyncMock(return_value=mock_review_forbidden)

    mock_client_module = MagicMock()
    mock_client_module.AuthorizationV1Api.return_value = mock_auth_api

    class FakeApiClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            return None

    mock_client_module.ApiClient = FakeApiClient

    mock_config_module = MagicMock()
    mock_config_module.load_incluster_config.return_value = None

    mock_k8s = MagicMock()
    mock_k8s.client = mock_client_module
    mock_k8s.config = mock_config_module

    with patch.dict("sys.modules", {
        "kubernetes_asyncio": mock_k8s,
        "kubernetes_asyncio.client": mock_client_module,
        "kubernetes_asyncio.config": mock_config_module,
    }):
        result = await check_k8s_rbac_status(namespace="test-sandboxes")
        assert result["ok"] is False
        assert result["can_create_pods"] is False
        assert "缺少 Pods 创建权限" in result["message"]
        assert "kubectl apply -f k8s_deploy/sandbox-rbac.example.yaml" in result["remedy"]


@pytest.mark.asyncio
async def test_release_sandbox_workspace_routes_by_policy_suffix():
    """''_release_sandbox_workspace'' must route by the policy suffix, not by
    a substring scan, so a user_key containing ``k8s`` cannot be misrouted."""
    from app.services.ai.runtime.agentscope.workspace import _release_sandbox_workspace

    # A cache_key whose *user* identity contains "k8s" but whose policy is docker:
    # must be released via the docker channel (no false-positive k8s routing).
    docker_key = "/data::myk8s_user_7::docker"
    with patch(
        "app.services.ai.runtime.agentscope.workspace._release_k8s_workspace",
        new=AsyncMock(),
    ) as mock_rel_k8s, patch(
        "app.services.ai.runtime.agentscope.workspace._release_docker_workspace",
        new=AsyncMock(),
    ) as mock_rel_docker:
        await _release_sandbox_workspace(docker_key, reason="test")
        mock_rel_docker.assert_awaited_once_with(docker_key, reason="test")
        mock_rel_k8s.assert_not_awaited()

    # A genuine k8s cache_key must be released via the k8s channel.
    k8s_key = "/data::user_1::k8s"
    with patch(
        "app.services.ai.runtime.agentscope.workspace._release_k8s_workspace",
        new=AsyncMock(),
    ) as mock_rel_k8s, patch(
        "app.services.ai.runtime.agentscope.workspace._release_docker_workspace",
        new=AsyncMock(),
    ) as mock_rel_docker:
        await _release_sandbox_workspace(k8s_key, reason="test")
        mock_rel_k8s.assert_awaited_once_with(k8s_key, reason="test")
        mock_rel_docker.assert_not_awaited()


@pytest.mark.asyncio
async def test_k8s_reaper_start_stop_and_idle_reap():
    from app.services.ai.runtime.agentscope import workspace as ws_module

    # Reset any lingering reaper task from a previous run.
    if ws_module._k8s_workspace_reaper_task is not None:
        ws_module._k8s_workspace_reaper_task.cancel()
        try:
            await ws_module._k8s_workspace_reaper_task
        except Exception:
            pass
        ws_module._k8s_workspace_reaper_task = None

    ws_module._k8s_workspace_cache.clear()
    ws_module._k8s_workspace_refcounts.clear()
    ws_module._k8s_workspace_last_used.clear()
    ws_module._k8s_workspace_locks.clear()

    try:
        mock_ws = MagicMock()
        mock_ws.is_alive = True
        mock_ws.close = AsyncMock()

        with patch(
            "app.services.ai.runtime.agentscope.workspace._policy_k8s_workspace",
            new=AsyncMock(return_value=mock_ws),
        ):
            # 缓存键含技能集合令牌：同一用户的不同技能集合各占一个沙箱条目
            # （sandbox_user_key 只看用户身份，不区分智能体的技能白名单）。
            k8s_key = f"/data::reap_user::{ws_module._skill_paths_cache_token([])}::k8s"
            await ws_module._acquire_k8s_workspace(
                root="/data",
                user_key="reap_user",
                skill_paths=[],
            )
            assert ws_module._k8s_workspace_refcounts[k8s_key] == 1

            # Arc the last_used timestamp back so the workspace is idle.
            ws_module._k8s_workspace_last_used[k8s_key] = (
                ws_module.time.monotonic()
                - ws_module.K8S_WORKSPACE_IDLE_SECONDS
                - 5
            )
            # 仍有会话持有的条目会按 DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER 倍
            # 放宽（心跳只覆盖工具执行期）；这里要测的是基础回收路径，先摘掉引用。
            ws_module._k8s_workspace_refcounts[k8s_key] = 0
            reaped = await ws_module.reap_idle_k8s_workspaces(
                idle_seconds=ws_module.K8S_WORKSPACE_IDLE_SECONDS
            )
            assert reaped == 1
            mock_ws.close.assert_awaited_once()
            assert k8s_key not in ws_module._k8s_workspace_cache

        # start/stop wiring and idempotency
        task1 = ws_module.start_k8s_workspace_reaper()
        assert task1 is not None and not task1.done()
        task2 = ws_module.start_k8s_workspace_reaper()
        assert task2 is task1  # idempotent
        await ws_module.stop_k8s_workspace_reaper()
        assert ws_module._k8s_workspace_reaper_task is None

        # start() raises on non-positive interval
        with pytest.raises(ValueError):
            ws_module.start_k8s_workspace_reaper(interval_seconds=0)
    finally:
        if ws_module._k8s_workspace_reaper_task is not None:
            ws_module._k8s_workspace_reaper_task.cancel()
            try:
                await ws_module._k8s_workspace_reaper_task
            except Exception:
                pass
            ws_module._k8s_workspace_reaper_task = None
        ws_module._k8s_workspace_cache.clear()
        ws_module._k8s_workspace_refcounts.clear()
        ws_module._k8s_workspace_last_used.clear()
        ws_module._k8s_workspace_locks.clear()


@pytest.mark.asyncio
async def test_read_k8s_sandbox_pod_running():
    from app.services.ai.runtime.agentscope.k8s_workspace import read_k8s_sandbox_pod

    pod_status = MagicMock()
    pod_status.phase = "Running"
    pod_status.start_time = None
    container_state = MagicMock()
    container_state.ready = True
    pod_status.container_statuses = [container_state]
    pod = MagicMock()
    pod.metadata.creation_timestamp = None
    pod.status = pod_status

    mock_core = MagicMock()
    mock_core.read_namespaced_pod = AsyncMock(return_value=pod)
    mock_client = MagicMock()
    mock_client.CoreV1Api.return_value = mock_core

    class FakeApiClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            return None

    mock_client.ApiClient = FakeApiClient
    mock_config = MagicMock()
    mock_config.load_incluster_config.return_value = None
    mock_k8s = MagicMock()
    mock_k8s.client = mock_client
    mock_k8s.config = mock_config

    with patch.dict("sys.modules", {
        "kubernetes_asyncio": mock_k8s,
        "kubernetes_asyncio.client": mock_client,
        "kubernetes_asyncio.config": mock_config,
    }):
        result = await read_k8s_sandbox_pod(namespace="agent-sandboxes", pod_name="as-ws-admin--1")
    assert result["available"] is True
    assert result["found"] is True
    assert result["phase"] == "Running"
    assert result["ready"] is True


@pytest.mark.asyncio
async def test_read_k8s_sandbox_pod_not_found():
    from app.services.ai.runtime.agentscope.k8s_workspace import read_k8s_sandbox_pod

    async def _raise_404(*args, **kwargs):
        exc = Exception("not found")
        exc.status = 404
        raise exc

    mock_core = MagicMock()
    mock_core.read_namespaced_pod = AsyncMock(side_effect=_raise_404)
    mock_client = MagicMock()
    mock_client.CoreV1Api.return_value = mock_core

    class FakeApiClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            return None

    mock_client.ApiClient = FakeApiClient
    mock_config = MagicMock()
    mock_config.load_incluster_config.return_value = None
    mock_k8s = MagicMock()
    mock_k8s.client = mock_client
    mock_k8s.config = mock_config

    with patch.dict("sys.modules", {
        "kubernetes_asyncio": mock_k8s,
        "kubernetes_asyncio.client": mock_client,
        "kubernetes_asyncio.config": mock_config,
    }):
        result = await read_k8s_sandbox_pod(namespace="agent-sandboxes", pod_name="as-ws-missing")
    assert result["available"] is True
    assert result["found"] is False
    assert result["phase"] is None


@pytest.mark.asyncio
async def test_read_k8s_sandbox_pod_missing_dependency():
    from app.services.ai.runtime.agentscope.k8s_workspace import read_k8s_sandbox_pod

    with patch.dict("sys.modules", {"kubernetes_asyncio": None}):
        result = await read_k8s_sandbox_pod(namespace="agent-sandboxes", pod_name="as-ws-admin--1")
    assert result["available"] is False
    assert result["found"] is None


@pytest.mark.asyncio
async def test_read_k8s_sandbox_pod_api_error_degrades():
    from app.services.ai.runtime.agentscope.k8s_workspace import read_k8s_sandbox_pod

    async def _raise_forbidden(*args, **kwargs):
        exc = Exception("forbidden")
        exc.status = 403
        raise exc

    mock_core = MagicMock()
    mock_core.read_namespaced_pod = AsyncMock(side_effect=_raise_forbidden)
    mock_client = MagicMock()
    mock_client.CoreV1Api.return_value = mock_core

    class FakeApiClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            return None

    mock_client.ApiClient = FakeApiClient
    mock_config = MagicMock()
    mock_config.load_incluster_config.return_value = None
    mock_k8s = MagicMock()
    mock_k8s.client = mock_client
    mock_k8s.config = mock_config

    with patch.dict("sys.modules", {
        "kubernetes_asyncio": mock_k8s,
        "kubernetes_asyncio.client": mock_client,
        "kubernetes_asyncio.config": mock_config,
    }):
        result = await read_k8s_sandbox_pod(namespace="agent-sandboxes", pod_name="as-ws-admin--1")
    assert result["available"] is False
    assert result["found"] is None
    assert result["phase"] is None

K8S_RUNTIME_CACHE_KEY = "/data::alice__1::k8s"


async def _patch_k8s_policy(monkeypatch):
    """让 runtime guard 读到 k8s 有效策略，避免触碰真实 Redis。"""
    async def fake_get(key, default=None):
        return "k8s"

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_get,
    )


@pytest.mark.asyncio
async def test_k8s_workspace_status_idle_when_no_workspace_cached(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import k8s_workspace_status

    await _patch_k8s_policy(monkeypatch)

    async def fake_root():
        return "/data"

    monkeypatch.setattr(ws_module, "resolve_workspace_root", fake_root)
    ws_module._k8s_workspace_cache.clear()

    result = await k8s_workspace_status(
        user_id=1,
        user_name="alice",
        conversation_id="conv-1",
    )
    assert result["execution_backend"] == "k8s"
    assert result["status"] == "idle"
    assert result["running"] is False
    assert result["pod_name"] is None


@pytest.mark.asyncio
async def test_k8s_workspace_status_rejects_non_k8s_policy(monkeypatch):
    from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError
    from app.services.ai.runtime.agentscope.workspace import k8s_workspace_status

    async def fake_get(key, default=None):
        return "docker"

    monkeypatch.setattr(
        "app.services.config_service.ConfigService.get",
        fake_get,
    )
    with pytest.raises(K8sSandboxUnavailableError) as exc_info:
        await k8s_workspace_status(
            user_id=1,
            user_name="alice",
            conversation_id="conv-1",
        )
    assert exc_info.value.reason_code == "k8s_policy_not_effective"


@pytest.mark.asyncio
async def test_k8s_workspace_status_uses_live_pod_probe(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import k8s_workspace_status

    await _patch_k8s_policy(monkeypatch)

    async def fake_root():
        return "/data"

    monkeypatch.setattr(ws_module, "resolve_workspace_root", fake_root)

    existing = MagicMock()
    existing.is_alive = True
    existing._pod_name = "as-ws-alice__1"
    existing._namespace = "agent-sandboxes"
    existing._platform_execution_backend = "k8s"
    existing.workspace_id = "alice__1"
    existing._platform_started_at = "2026-09-09T10:00:00+00:00"

    async def fake_probe(namespace, pod_name):
        return {
            "available": True,
            "found": True,
            "phase": "Running",
            "start_time": "2026-09-09T10:00:00+00:00",
            "ready": True,
        }

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.read_k8s_sandbox_pod",
        fake_probe,
    )
    ws_module._k8s_workspace_cache.clear()
    ws_module._k8s_workspace_cache[K8S_RUNTIME_CACHE_KEY] = existing

    result = await k8s_workspace_status(
        user_id=1,
        user_name="alice",
        conversation_id="conv-1",
    )
    assert result["status"] == "running"
    assert result["running"] is True
    assert result["pod_name"] == "as-ws-alice__1"
    assert result["started_at"] == "2026-09-09T10:00:00+00:00"
    assert isinstance(result["uptime_seconds"], int)


@pytest.mark.asyncio
async def test_k8s_workspace_status_degrades_when_probe_unavailable(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import k8s_workspace_status

    await _patch_k8s_policy(monkeypatch)

    async def fake_root():
        return "/data"

    monkeypatch.setattr(ws_module, "resolve_workspace_root", fake_root)

    existing = MagicMock()
    existing.is_alive = True
    existing._pod_name = "as-ws-alice__1"
    existing._namespace = "agent-sandboxes"
    existing._platform_started_at = "2026-09-09T10:00:00+00:00"

    async def fake_probe(namespace, pod_name):
        return {"available": False, "found": None, "phase": None, "start_time": None}

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.read_k8s_sandbox_pod",
        fake_probe,
    )
    ws_module._k8s_workspace_cache.clear()
    ws_module._k8s_workspace_cache[K8S_RUNTIME_CACHE_KEY] = existing

    result = await k8s_workspace_status(
        user_id=1,
        user_name="alice",
        conversation_id="conv-1",
    )
    # 探针不可用 -> 降级为 is_alive 缓存视图
    assert result["status"] == "running"
    assert result["running"] is True
    assert result["started_at"] == "2026-09-09T10:00:00+00:00"


@pytest.mark.asyncio
async def test_k8s_workspace_ensure_reuses_cached_workspace(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import ensure_k8s_workspace, k8s_workspace_metadata

    await _patch_k8s_policy(monkeypatch)

    existing = MagicMock()
    existing.is_alive = True
    existing._pod_name = "as-ws-alice__1"
    existing._namespace = "agent-sandboxes"
    existing._platform_execution_backend = "k8s"
    existing._platform_sandbox_policy = "k8s"
    existing._platform_started_at = None
    existing.workspace_id = "alice__1"

    async def fake_get_local_workspace(**kwargs):
        return (existing, None)

    monkeypatch.setattr(ws_module, "get_local_workspace", fake_get_local_workspace)

    meta = k8s_workspace_metadata(existing)
    assert meta["execution_backend"] == "k8s"
    assert meta["status"] == "running"
    assert meta["pod_name"] == "as-ws-alice__1"

    result = await ensure_k8s_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="conv-1",
    )
    assert result["status"] == "running"
    assert result["pod_name"] == "as-ws-alice__1"
    assert result["started_at"] is not None  # _record_k8s_started_at 已写入


@pytest.mark.asyncio
async def test_k8s_workspace_stop_evicts_cache_and_returns_stopped(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import stop_k8s_workspace

    await _patch_k8s_policy(monkeypatch)

    existing = MagicMock()
    existing.is_alive = True
    existing._pod_name = "as-ws-alice__1"
    existing._namespace = "agent-sandboxes"
    existing.close = AsyncMock()

    async def fake_root():
        return "/data"

    monkeypatch.setattr(ws_module, "resolve_workspace_root", fake_root)
    ws_module._k8s_workspace_cache.clear()
    ws_module._k8s_workspace_locks.pop(K8S_RUNTIME_CACHE_KEY, None)
    ws_module._k8s_workspace_cache[K8S_RUNTIME_CACHE_KEY] = existing
    ws_module._k8s_workspace_locks[K8S_RUNTIME_CACHE_KEY] = asyncio.Lock()

    try:
        result = await stop_k8s_workspace(
            user_id=1,
            user_name="alice",
            conversation_id="conv-1",
        )
        assert result["status"] == "stopped"
        assert result["execution_backend"] == "k8s"
        assert K8S_RUNTIME_CACHE_KEY not in ws_module._k8s_workspace_cache
        existing.close.assert_awaited_once()
    finally:
        ws_module._k8s_workspace_cache.pop(K8S_RUNTIME_CACHE_KEY, None)
        ws_module._k8s_workspace_locks.pop(K8S_RUNTIME_CACHE_KEY, None)


@pytest.mark.asyncio
async def test_k8s_workspace_restart_recreates_via_get_local_workspace(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import restart_k8s_workspace

    await _patch_k8s_policy(monkeypatch)

    recreated = MagicMock()
    recreated.is_alive = True
    recreated._pod_name = "as-ws-alice__1"
    recreated._namespace = "agent-sandboxes"
    recreated._platform_execution_backend = "k8s"
    recreated._platform_sandbox_policy = "k8s"
    recreated._platform_started_at = None
    recreated.workspace_id = "alice__1"

    async def fake_get_local_workspace(**kwargs):
        return (recreated, None)

    async def fake_root():
        return "/data"

    monkeypatch.setattr(ws_module, "get_local_workspace", fake_get_local_workspace)
    monkeypatch.setattr(ws_module, "resolve_workspace_root", fake_root)
    ws_module._k8s_workspace_cache.clear()
    ws_module._k8s_workspace_locks.clear()

    result = await restart_k8s_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="conv-1",
    )
    assert result["status"] == "running"
    assert result["pod_name"] == "as-ws-alice__1"
    assert result["started_at"] is not None


@pytest.mark.asyncio
async def test_k8s_workspace_status_best_effort_running_when_cache_missed(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import k8s_workspace_status

    async def fake_get(key, default=None):
        return "agent-sandboxes" if key == "sandbox_k8s_namespace" else "k8s"

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    async def fake_root():
        return "/data"

    monkeypatch.setattr(ws_module, "resolve_workspace_root", fake_root)

    async def fake_probe(namespace, pod_name):
        return {
            "available": True,
            "found": True,
            "phase": "Running",
            "start_time": "2026-09-09T10:00:00+00:00",
            "ready": True,
        }

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.read_k8s_sandbox_pod",
        fake_probe,
    )
    ws_module._k8s_workspace_cache.clear()

    result = await k8s_workspace_status(
        user_id=1,
        user_name="alice",
        conversation_id="conv-1",
    )
    assert result["status"] == "running"
    assert result["running"] is True
    assert result["pod_name"] == "as-ws-alice--1"
    assert result["started_at"] == "2026-09-09T10:00:00+00:00"


@pytest.mark.asyncio
async def test_build_host_only_workspace_initializes_local(tmp_path, monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import build_host_only_workspace

    fake_local = MagicMock()
    fake_local.initialize = AsyncMock()

    async def fake_root():
        return str(tmp_path)

    monkeypatch.setattr(ws_module, "resolve_workspace_root", fake_root)
    monkeypatch.setattr(ws_module, "resolve_session_workdir", lambda *a, **k: str(tmp_path))
    monkeypatch.setattr(ws_module, "discover_platform_skill_paths", lambda **kwargs: [])
    monkeypatch.setattr("agentscope.workspace.LocalWorkspace", lambda **kwargs: fake_local)

    ws = await build_host_only_workspace(
        user_id=1,
        user_name="alice",
        conversation_id="conv-1",
    )
    assert ws is fake_local
    fake_local.initialize.assert_awaited_once()


@pytest.mark.asyncio
async def test_exec_k8s_sandbox_command_returns_output_and_workdir():
    import re

    from app.services.ai.runtime.agentscope.k8s_workspace import exec_k8s_sandbox_command

    core = MagicMock()

    def fake_exec(name, namespace, container, command, **kw):
        cmd = command[-1] if isinstance(command, list) and command else ""
        m = re.search(r"(__NANZI_PWD_[0-9a-f]+__)", cmd or "")
        marker = m.group(1) if m else "x"
        return f"hello world\n{marker}:/workspace\n"

    core.connect_get_namespaced_pod_exec = AsyncMock(side_effect=fake_exec)

    mock_client = MagicMock()
    mock_client.CoreV1Api.return_value = core
    mock_config = MagicMock()
    mock_config.load_incluster_config.return_value = None
    mock_ws = MagicMock()
    mock_ws.WsApiClient.return_value = MagicMock(close=AsyncMock())

    k8s = MagicMock()
    k8s.client = mock_client
    k8s.config = mock_config
    stream = MagicMock()
    stream.ws_client = mock_ws

    with patch.dict("sys.modules", {
        "kubernetes_asyncio": k8s,
        "kubernetes_asyncio.client": mock_client,
        "kubernetes_asyncio.config": mock_config,
        "kubernetes_asyncio.stream": stream,
        "kubernetes_asyncio.stream.ws_client": mock_ws,
    }):
        result = await exec_k8s_sandbox_command(
            namespace="agent-sandboxes",
            pod_name="as-ws-admin--1",
            command="ls",
        )
    assert result["output"] == "hello world"
    assert result["workdir"] == "/workspace"
    assert result["exit_code"] is None
    assert isinstance(result["duration_ms"], int)


@pytest.mark.asyncio
async def test_exec_k8s_workspace_command_derives_pod_and_returns(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import exec_k8s_workspace_command

    await _patch_k8s_policy(monkeypatch)

    async def fake_root():
        return "/data"

    monkeypatch.setattr(ws_module, "resolve_workspace_root", fake_root)
    ws_module._k8s_workspace_cache.clear()

    async def fake_exec_cmd(namespace, pod_name, command, workdir=None):
        return {
            "output": "hi",
            "stdout": "hi",
            "stderr": "",
            "exit_code": None,
            "duration_ms": 5,
            "workdir": "/workspace",
        }

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.exec_k8s_sandbox_command",
        fake_exec_cmd,
    )

    result = await exec_k8s_workspace_command(
        user_id=1,
        user_name="alice",
        conversation_id="conv-1",
        command="ls",
    )
    assert result["pod_name"] == "as-ws-alice--1"
    assert result["execution_backend"] == "k8s"
    assert result["output"] == "hi"


@pytest.mark.asyncio
async def test_read_k8s_sandbox_pod_terminating_sets_deleting():
    from datetime import datetime, timezone

    from app.services.ai.runtime.agentscope.k8s_workspace import read_k8s_sandbox_pod

    pod_status = MagicMock()
    pod_status.phase = "Running"
    pod_status.start_time = None
    pod_status.container_statuses = []
    pod = MagicMock()
    pod.metadata.creation_timestamp = None
    pod.metadata.deletion_timestamp = datetime.now(timezone.utc)
    pod.status = pod_status

    mock_core = MagicMock()
    mock_core.read_namespaced_pod = AsyncMock(return_value=pod)
    mock_client = MagicMock()
    mock_client.CoreV1Api.return_value = mock_core

    class FakeApiClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            return None

    mock_client.ApiClient = FakeApiClient
    mock_config = MagicMock()
    mock_config.load_incluster_config.return_value = None
    mock_k8s = MagicMock()
    mock_k8s.client = mock_client
    mock_k8s.config = mock_config

    with patch.dict("sys.modules", {
        "kubernetes_asyncio": mock_k8s,
        "kubernetes_asyncio.client": mock_client,
        "kubernetes_asyncio.config": mock_config,
    }):
        result = await read_k8s_sandbox_pod(namespace="agent-sandboxes", pod_name="as-ws-admin--1")
    assert result["found"] is True
    assert result["deleting"] is True


@pytest.mark.asyncio
async def test_k8s_workspace_status_terminating_reports_stopping(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import k8s_workspace_status

    await _patch_k8s_policy(monkeypatch)

    async def fake_root():
        return "/data"

    monkeypatch.setattr(ws_module, "resolve_workspace_root", fake_root)

    existing = MagicMock()
    existing.is_alive = True
    existing._pod_name = "as-ws-alice__1"
    existing._namespace = "agent-sandboxes"
    existing._platform_started_at = "2026-09-09T10:00:00+00:00"

    async def fake_probe(namespace, pod_name):
        return {
            "available": True,
            "found": True,
            "phase": "Running",
            "start_time": "2026-09-09T10:00:00+00:00",
            "ready": False,
            "deleting": True,
        }

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.read_k8s_sandbox_pod",
        fake_probe,
    )
    ws_module._k8s_workspace_cache.clear()
    ws_module._k8s_workspace_cache[K8S_RUNTIME_CACHE_KEY] = existing

    result = await k8s_workspace_status(
        user_id=1,
        user_name="alice",
        conversation_id="conv-1",
    )
    assert result["status"] == "stopping"
    assert result["running"] is False


@pytest.mark.asyncio
async def test_k8s_workspace_status_best_effort_terminating_reports_stopping(monkeypatch):
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import k8s_workspace_status

    async def fake_get(key, default=None):
        return "agent-sandboxes" if key == "sandbox_k8s_namespace" else "k8s"

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    async def fake_root():
        return "/data"

    monkeypatch.setattr(ws_module, "resolve_workspace_root", fake_root)

    async def fake_probe(namespace, pod_name):
        return {
            "available": True,
            "found": True,
            "phase": "Running",
            "start_time": "2026-09-09T10:00:00+00:00",
            "ready": False,
            "deleting": True,
        }

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.read_k8s_sandbox_pod",
        fake_probe,
    )
    ws_module._k8s_workspace_cache.clear()

    result = await k8s_workspace_status(
        user_id=1,
        user_name="alice",
        conversation_id="conv-1",
    )
    assert result["status"] == "stopping"
    assert result["running"] is False
    assert result["pod_name"] == "as-ws-alice--1"


@pytest.mark.asyncio
async def test_policy_k8s_workspace_reuses_sandbox_skill_governance(monkeypatch, tmp_path):
    """K8s 分支必须复用与 Docker 相同的技能治理。

    历史问题：K8s 分支完全没有这段治理——公共技能变更后沙箱内 ``.seed`` 永不刷新，
    且因为缺少 ``sandbox/skills`` 子挂载，AgentScope 的技能根会直接落在个人技能源目录上。
    这里同时钉住三件事：两个技能目录被预建（subPath 挂载前提）、公共技能变更后 seed 被
    作废、initialize 后同步分区并提交指纹。
    """
    from app.services.ai.runtime.agentscope import workspace as ws_mod
    from app.services.ai.runtime.agentscope.workspace import (
        _personal_skills_dir,
        _policy_k8s_workspace,
        _sandbox_skills_dir,
        SANDBOX_POLICY_K8S,
    )

    async def fake_get(key, default=None):
        return default

    monkeypatch.setattr("app.services.config_service.ConfigService.get", fake_get)

    # workspace_root 的语义是「用户工作区根」，即 <data>/agent_workspaces
    # （与 Docker 侧 _resolve_docker_sandbox_host_workdir 传入的 root 一致）。
    workspace_root = tmp_path / "agent_workspaces"
    # 造出"沙箱技能目录已有旧 seed、但没有任何指纹记录"的初始状态。
    # 刻意用**历史单份布局** ``sandbox/skills``：升级到带令牌的分片布局时必须整体迁移过去，
    # 否则 agent 用技能 API 自建的技能（落在分区里）会凭空消失。
    host_workdir = workspace_root / "test_user__1"
    legacy_skills_dir = host_workdir / "sandbox" / "skills"
    stale_skill = legacy_skills_dir / ".seed" / "alpha"
    stale_skill.mkdir(parents=True)
    (stale_skill / "SKILL.md").write_text("---\nname: alpha\n---\n", encoding="utf-8")
    layout = ws_mod._skill_paths_cache_token(["/fake/skill"])
    skills_dir = pathlib.Path(ws_mod._sandbox_skills_dir(str(host_workdir), layout))
    assert skills_dir != legacy_skills_dir, "带令牌的目录必须与历史单份布局分开"

    sync_calls: list[str] = []
    monkeypatch.setattr(
        ws_mod,
        "_sync_public_skills_into_sandbox_partitions",
        lambda host, layout=None: sync_calls.append(host) or (0, []),
    )

    seed_state_before_initialize: list[bool] = []

    mock_ws = MagicMock()

    async def fake_initialize():
        # 记录 initialize 之前 .seed 是否已被作废；随后模拟 AgentScope 按最新
        # skill_paths 重新打包 seed（真实 initialize 的行为，指纹提交依赖它非空）
        seed_state_before_initialize.append((skills_dir / ".seed").exists())
        rebuilt = skills_dir / ".seed" / "alpha"
        rebuilt.mkdir(parents=True, exist_ok=True)
        (rebuilt / "SKILL.md").write_text(
            "---\nname: alpha\n---\n", encoding="utf-8"
        )

    mock_ws.initialize = AsyncMock(side_effect=fake_initialize)

    with patch(
        "app.services.ai.runtime.agentscope.k8s_workspace.build_k8s_workspace_with_nanzi_adapter",
        return_value=mock_ws,
    ):
        ws = await _policy_k8s_workspace(
            skill_paths=["/fake/skill"],
            sandbox_user_key="test_user__1",
            workspace_root=str(workspace_root),
        )

    # ① 两个技能目录都被预建：subPath 目录缺失会让 Pod 卡在 ContainerCreating
    assert os.path.isdir(_sandbox_skills_dir(str(host_workdir), layout))
    assert os.path.isdir(_personal_skills_dir(str(host_workdir)))
    # ①' 历史单份布局已整体迁移到带令牌目录（agent 自建技能随之保留）
    assert not legacy_skills_dir.exists(), "历史目录迁移后不该继续存在"
    # ② 指纹缺失（等价于公共技能已变更）→ 旧 seed 在 initialize 之前就被作废
    assert seed_state_before_initialize == [False]
    # ③ initialize 之后同步既有分区，并提交指纹避免下一轮重复作废
    assert sync_calls == [str(host_workdir)]
    assert ws_mod._read_sandbox_skills_fingerprint(str(host_workdir), layout)
    assert ws._platform_sandbox_policy == SANDBOX_POLICY_K8S
    assert ws._platform_sandbox_public_docs_mounted is True


@pytest.mark.asyncio
async def test_k8s_workspace_stop_deletes_pods_missing_from_cache(monkeypatch):
    """★ 停止沙箱不能只看进程内缓存：集群里真实存在但本进程不认识的 Pod 也要删掉。

    只遍历 ``_k8s_workspace_cache`` 时，进程重启过、或 Pod 由别的副本创建的场合，接口
    会回一个 ``status="stopped"`` 而 Pod 仍在跑（既不回收资源，"停止沙箱"也是假的），
    只能等孤儿回收器按最小存活时长兜底。Docker 侧的 ``stop`` 早已按标签反查全部容器，
    K8s 侧这里对齐。
    """
    from app.services.ai.runtime.agentscope import workspace as ws_module
    from app.services.ai.runtime.agentscope.workspace import stop_k8s_workspace

    await _patch_k8s_policy(monkeypatch)
    ws_module._k8s_workspace_cache.clear()
    ws_module._k8s_workspace_locks.pop(K8S_RUNTIME_CACHE_KEY, None)

    scanned: list[tuple[str, list[str]]] = []
    deleted: list[tuple[str, str]] = []

    async def fake_pod_names(namespace, patterns):
        scanned.append((namespace, list(patterns)))
        return ["as-ws-alice__1-deadbeef", "as-ws-alice__1-cafebabe"]

    async def fake_delete(namespace, pod_name):
        deleted.append((namespace, pod_name))
        return True

    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.find_k8s_sandbox_pod_names",
        fake_pod_names,
    )
    monkeypatch.setattr(
        "app.services.ai.runtime.agentscope.k8s_workspace.delete_k8s_sandbox_pod",
        fake_delete,
    )

    try:
        result = await stop_k8s_workspace(
            user_id=1,
            user_name="alice",
            conversation_id="conv-1",
        )
    finally:
        ws_module._k8s_workspace_cache.clear()
        ws_module._k8s_workspace_locks.pop(K8S_RUNTIME_CACHE_KEY, None)

    assert result["status"] == "stopped"
    assert result["deleted_pods"] == [
        "as-ws-alice__1-deadbeef",
        "as-ws-alice__1-cafebabe",
    ]
    assert deleted, "缓存里没有的 Pod 也必须真的删掉"
    assert scanned and scanned[0][1], "必须按用户标识的模式做标签反查"
    assert "alice" in scanned[0][1][0], "反查模式要限定到当前用户"


# ---------------------------------------------------------------------------
# Task 3：团队空间只读视图挂进沙箱 Pod（emptyDir 遮罩 + 逐前缀 ro subPath）
# ---------------------------------------------------------------------------

#: 团队挂载的容器内根，与 ``team_mounts.TEAM_MOUNT_CONTAINER_ROOT`` 同值。
TEAM_CONTAINER_ROOT = "/workspace/.team"


def _build_team_adapter(base_cls, **kwargs):
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        build_k8s_workspace_with_nanzi_adapter,
    )

    return build_k8s_workspace_with_nanzi_adapter(base_cls, **kwargs)


class _PodCapturingBase:
    """最小可用的 K8sWorkspace 替身：只提供 `_create_pod` 需要的属性。"""

    def __init__(self, **kwargs):
        self._pod_name = "test-pod"
        self._namespace = "nanzi-ai-agent"
        self._image = "python:3.11-slim"
        self._image_pull_policy = "IfNotPresent"
        self.gateway_port = 5600
        self.env = {}
        self._resources = kwargs.get("resources")
        self._node_selector = None
        self._tolerations = None
        self._service_account = None
        self._image_pull_secrets = None
        self._delete_pvc_on_close = True
        self.workspace_id = "test-ws-id"
        self._v1 = MagicMock()
        self.created: list = []

        async def _create(ns, pod):
            self.created.append((ns, pod))

        self._v1.create_namespaced_pod = _create

    async def _ensure_pvc(self):
        pass

    async def _create_pod(self):
        pass

    async def _teardown_backend(self):
        pass


@pytest.mark.asyncio
async def test_nanzi_k8s_adapter_mounts_team_dirs_readonly(tmp_path):
    """团队只读视图：一条 emptyDir 遮罩 `/workspace/.team` + 每个前缀一条 ro subPath。"""
    import app.services.ai.runtime.agentscope.k8s_workspace as k8s_ws_mod

    original = k8s_ws_mod._ensure_local_team_subpaths

    def _noop(subpaths):
        # 预创建另有专门用例覆盖，这里只断言被调用、且传的是 PVC 相对路径
        _noop.seen = list(subpaths)

    _noop.seen = []
    k8s_ws_mod._ensure_local_team_subpaths = _noop
    try:
        ws = _build_team_adapter(
            _PodCapturingBase,
            existing_pvc="shared-pvc",
            sandbox_user_key="u_team",
            public_docs_mounted=True,
            local_data_root=str(tmp_path),
            team_mount_specs=[
                ("team/alpha", TEAM_CONTAINER_ROOT + "/sp-1"),
                ("team/alpha/docs", TEAM_CONTAINER_ROOT + "/sp-2/docs"),
            ],
            team_mount_identity="abcdef123456",
        )
        await ws._create_pod()
    finally:
        k8s_ws_mod._ensure_local_team_subpaths = original

    assert _noop.seen == ["team/alpha", "team/alpha/docs"]

    _ns, pod = ws.created[0]
    container = pod.spec.containers[0]
    mounts = container.volume_mounts

    mask = next(m for m in mounts if m.mount_path == TEAM_CONTAINER_ROOT)
    assert mask.sub_path in (None, "")
    assert not mask.read_only

    team_mounts = [m for m in mounts if m.mount_path.startswith(TEAM_CONTAINER_ROOT + "/")]
    assert sorted((m.sub_path, m.mount_path) for m in team_mounts) == [
        ("team/alpha", "/workspace/.team/sp-1"),
        ("team/alpha/docs", "/workspace/.team/sp-2/docs"),
    ]
    assert all(m.read_only for m in team_mounts)
    assert all(m.name == "shared-data" for m in team_mounts)

    # emptyDir 遮罩必须存在：否则挂载点目录会写进用户工作区（PVC 上留空壳）
    volume_names = {v.name: v for v in pod.spec.volumes}
    assert "team-view" in volume_names
    assert volume_names["team-view"].empty_dir is not None
    # 遮罩根对容器来说是**可写**的（子挂载才是 ro）：必须设上限，否则一条 dd 就能
    # 写满节点 ephemeral storage，同节点其它 Pod 吃 DiskPressure（与 Docker 的
    # tmpfs size=4m 对齐）。
    assert volume_names["team-view"].empty_dir.size_limit == "4Mi"

    # 团队签名进 Pod 标签：排查时一眼看出这台挂的是哪套目录
    assert pod.metadata.labels["nanzi.ai/team-mount-hash"] == "abcdef123456"


@pytest.mark.asyncio
async def test_nanzi_k8s_adapter_without_team_specs_keeps_history_shape(tmp_path):
    """零团队挂载时 Pod 形态与改造前一致：不加 emptyDir、不加团队标签。"""
    ws = _build_team_adapter(
        _PodCapturingBase,
        existing_pvc="shared-pvc",
        sandbox_user_key="u_none",
        public_docs_mounted=True,
        local_data_root=str(tmp_path),
    )
    await ws._create_pod()
    _ns, pod = ws.created[0]
    assert all(v.name != "team-view" for v in pod.spec.volumes)
    assert "nanzi.ai/team-mount-hash" not in pod.metadata.labels
    assert not any(
        m.mount_path.startswith(TEAM_CONTAINER_ROOT)
        for m in pod.spec.containers[0].volume_mounts
    )


@pytest.mark.asyncio
async def test_ensure_local_team_subpaths_creates_dirs_under_data_root(tmp_path, monkeypatch):
    """subPath 目录必须先在 PVC 内物理存在，否则 kubelet 卡 ContainerCreating。"""
    import app.services.ai.runtime.agentscope.k8s_workspace as k8s_ws_mod
    from app.utils import fs_paths

    monkeypatch.setattr(fs_paths, "get_data_base_dir", lambda base=None: str(tmp_path))

    k8s_ws_mod._ensure_local_team_subpaths(["team/alpha", "team/alpha/docs"])

    assert (tmp_path / "team" / "alpha").is_dir()
    assert (tmp_path / "team" / "alpha" / "docs").is_dir()


def _fake_config_value(existing_pvc: str):
    """`_sandbox_config_value` 的替身：只固定 ``sandbox_k8s_existing_pvc``，其余走默认值。"""

    async def _get(key, default, overrides=None):
        if key == "sandbox_k8s_existing_pvc":
            return existing_pvc
        return default

    return _get


@pytest.mark.asyncio
async def test_policy_k8s_passes_team_plan_to_adapter(monkeypatch, tmp_path):
    """接线契约：团队计划必须一路传到 adapter（规格 + 签名），并回挂到 workspace 上。"""
    import app.services.ai.runtime.agentscope.k8s_workspace as k8s_ws_mod
    import app.services.ai.runtime.agentscope.workspace as ws_mod
    from app.services.ai.runtime.agentscope import team_mounts as tm

    seen: dict = {}

    class FakeK8sWorkspace:
        async def initialize(self):
            return None

    def fake_build(base_cls, **kwargs):
        seen["adapter_kwargs"] = kwargs
        fake = FakeK8sWorkspace()
        seen["workspace"] = fake
        return fake

    monkeypatch.setattr(
        k8s_ws_mod, "build_k8s_workspace_with_nanzi_adapter", fake_build
    )
    # `_policy_k8s_workspace` 在函数体内 `from ... import` 取这几个名字，
    # 所以必须打在 k8s_workspace 模块属性上，打在 workspace 模块上无效。
    monkeypatch.setattr(
        k8s_ws_mod, "ensure_k8s_public_data_subdirs", lambda: str(tmp_path)
    )
    monkeypatch.setattr(
        k8s_ws_mod,
        "resolve_shared_pvc",
        AsyncMock(return_value={"pvc": "shared-pvc", "source": "configured"}),
    )
    monkeypatch.setattr(ws_mod, "_sandbox_config_value", _fake_config_value("shared-pvc"))
    monkeypatch.setattr(ws_mod, "apply_sandbox_gateway_timeout", AsyncMock())

    team_root = tmp_path / "team"
    (team_root / "alpha").mkdir(parents=True)
    monkeypatch.setattr(
        "app.utils.fs_access.get_team_root", lambda base=None: str(team_root)
    )

    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])
    await ws_mod._policy_k8s_workspace(
        [],
        None,
        sandbox_user_key="u_team",
        workspace_id="u_team-abcdef123456-tdeadbeef0000",
        workspace_root=str(tmp_path),
        team_mounts=plan,
    )

    kwargs = seen["adapter_kwargs"]
    assert kwargs["team_mount_specs"] == [("team/alpha", "/workspace/.team/sp-1")]
    assert kwargs["team_mount_identity"] == plan.signature
    # 计划回挂到对象上：文件工具映射靠它把 /workspace/.team/... 翻回磁盘路径
    assert seen["workspace"]._platform_sandbox_team_mount_plan == plan


def _isolate_k8s_workspace_registries(monkeypatch, ws_mod):
    """把取用链路用到的模块级字典全换成新实例，避免用例之间互相污染。

    ``_acquire_k8s_workspace`` 除了读缓存/锁/探测时间，还会写引用计数与最后使用
    时间；漏替换会让「上一个用例创建的 Pod」留在注册表里影响下一个用例。
    """
    monkeypatch.setattr(ws_mod, "_k8s_workspace_cache", {})
    monkeypatch.setattr(ws_mod, "_k8s_workspace_locks", {})
    monkeypatch.setattr(ws_mod, "_k8s_workspace_verified_at", {})
    monkeypatch.setattr(ws_mod, "_k8s_workspace_refcounts", {})
    monkeypatch.setattr(ws_mod, "_k8s_workspace_last_used", {})


@pytest.mark.asyncio
async def test_acquire_k8s_downgrades_team_plan_on_isolated_pvc(monkeypatch, tmp_path):
    """独立空卷下必须**在算身份令牌前**降级：否则 Pod 名带签名、实际没有挂载。"""
    import app.services.ai.runtime.agentscope.workspace as ws_mod
    from app.services.ai.runtime.agentscope import team_mounts as tm

    monkeypatch.setattr(
        ws_mod, "_k8s_shared_pvc_available_for_team", AsyncMock(return_value=False)
    )
    seen: dict = {}

    async def _fake_policy(skill_paths, **kwargs):
        seen.update(kwargs)
        ws = MagicMock()
        ws.is_alive = True
        return ws

    monkeypatch.setattr(ws_mod, "_policy_k8s_workspace", _fake_policy)
    _isolate_k8s_workspace_registries(monkeypatch, ws_mod)

    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])
    _ws, cache_key = await ws_mod._acquire_k8s_workspace(
        root=str(tmp_path), user_key="u_iso", skill_paths=[], team_mounts=plan
    )

    assert seen["team_mounts"] == tm.EMPTY_TEAM_MOUNT_PLAN
    assert "-t" not in str(seen["workspace_id"])
    # 缓存键也必须已经是降级后的：若先在原计划上算键、之后再降级，
    # 这里会残留 ``-t<hash>``，Pod 名带签名而实际零挂载。
    assert "-t" not in cache_key


@pytest.mark.asyncio
async def test_acquire_k8s_keeps_team_plan_with_shared_pvc(monkeypatch, tmp_path):
    """共享 PVC 可用时令牌带 ``-t<hash>``，且计划原样下传。"""
    import app.services.ai.runtime.agentscope.workspace as ws_mod
    from app.services.ai.runtime.agentscope import team_mounts as tm

    monkeypatch.setattr(
        ws_mod, "_k8s_shared_pvc_available_for_team", AsyncMock(return_value=True)
    )
    seen: dict = {}

    async def _fake_policy(skill_paths, **kwargs):
        seen.update(kwargs)
        ws = MagicMock()
        ws.is_alive = True
        return ws

    monkeypatch.setattr(ws_mod, "_policy_k8s_workspace", _fake_policy)
    _isolate_k8s_workspace_registries(monkeypatch, ws_mod)

    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])
    await ws_mod._acquire_k8s_workspace(
        root=str(tmp_path), user_key="u_shared", skill_paths=[], team_mounts=plan
    )

    assert seen["team_mounts"] == plan
    assert str(seen["workspace_id"]).endswith(f"-t{plan.signature}")


@pytest.mark.asyncio
async def test_k8s_shared_pvc_available_for_team_fails_closed_on_error(
    monkeypatch, caplog
):
    """判定失败必须 fail-closed 到「不可用」（WARN），绝不抛异常拖垮沙箱创建。"""
    import app.services.ai.runtime.agentscope.k8s_workspace as k8s_ws_mod
    import app.services.ai.runtime.agentscope.workspace as ws_mod

    monkeypatch.setattr(ws_mod, "_sandbox_config_value", _fake_config_value(""))
    monkeypatch.setattr(ws_mod, "_K8S_TEAM_MOUNTS_CAPABILITY", None)
    monkeypatch.setattr(
        k8s_ws_mod,
        "resolve_shared_pvc",
        AsyncMock(side_effect=RuntimeError("集群不可达")),
    )

    with caplog.at_level("WARNING"):
        available = await ws_mod._k8s_shared_pvc_available_for_team()

    assert available is False
    assert any("共享数据卷" in rec.message for rec in caplog.records)


@pytest.mark.asyncio
async def test_k8s_shared_pvc_available_for_team_reads_config(monkeypatch):
    """显式共享卷 → True；显式独立空卷 → False（团队目录的唯一可挂源判定）。"""
    import app.services.ai.runtime.agentscope.workspace as ws_mod

    monkeypatch.setattr(ws_mod, "_K8S_TEAM_MOUNTS_CAPABILITY", None)
    monkeypatch.setattr(
        ws_mod, "_sandbox_config_value", _fake_config_value("shared-data-pvc")
    )
    assert await ws_mod._k8s_shared_pvc_available_for_team() is True

    monkeypatch.setattr(ws_mod, "_sandbox_config_value", _fake_config_value("none"))
    assert await ws_mod._k8s_shared_pvc_available_for_team() is False


def test_sanitize_team_mount_specs_rejects_dangerous_entries():
    """Pod spec 前的最后一道护栏：总根 / 跨租户 / ``..`` / 挂到团队根一律丢弃。

    当前唯一生产者是 `pvc_subpath_for()`，所以这些输入今天到不了这里；但 adapter 是
    可被其它调用方复用的工厂，一旦有人直接构造 specs，这里就是唯一能拦住
    「把 data/team 总根挂进容器」或「跨租户 subPath」的地方（规格 §2 不变量 3）。
    """
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        build_k8s_workspace_with_nanzi_adapter,
    )

    class _Base:
        def __init__(self, **kwargs):
            self.workspace_id = "test-ws-id"
            self._v1 = MagicMock()

    ws = build_k8s_workspace_with_nanzi_adapter(
        _Base,
        existing_pvc="shared-pvc",
        sandbox_user_key="u",
        team_mount_specs=[
            ("team", "/workspace/.team/sp-1"),                      # 团队总根
            ("agent_workspaces/other", "/workspace/.team/sp-2"),    # 跨租户
            ("team/alpha/../beta", "/workspace/.team/sp-3"),        # ..
            ("/team/alpha", "/workspace/.team"),                    # 挂到团队根（顶掉遮罩）
            ("team/alpha", "/workspace/.team/sp-4"),                # 合法
        ],
    )
    assert ws._nanzi_team_mount_specs == [("team/alpha", "/workspace/.team/sp-4")]


@pytest.mark.asyncio
async def test_k8s_team_mount_circuit_breaker_skips_team_on_acquire(monkeypatch, tmp_path):
    """该用户这套签名挂不上时熔断：取用侧直接降级，Pod 名不带 ``-t``。

    subPath 缺失会让 Pod 卡 ContainerCreating 直到超时；签名不变就会每次撞同一台
    起不来的 Pod，该用户的 Bash 永远不可用。熔断期内先用无团队的沙箱。
    """
    import app.services.ai.runtime.agentscope.workspace as ws_mod
    from app.services.ai.runtime.agentscope import team_mounts as tm

    _isolate_k8s_workspace_registries(monkeypatch, ws_mod)
    monkeypatch.setattr(
        ws_mod, "_k8s_shared_pvc_available_for_team", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(ws_mod, "_K8S_TEAM_MOUNT_FAILURES", {})
    seen: dict = {}

    async def _fake_policy(skill_paths, **kwargs):
        seen.update(kwargs)
        fake = MagicMock()
        fake.is_alive = True
        return fake

    monkeypatch.setattr(ws_mod, "_policy_k8s_workspace", _fake_policy)

    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])
    ws_mod._mark_k8s_team_mount_failure("u_break", plan.signature)

    await ws_mod._acquire_k8s_workspace(
        root=str(tmp_path), user_key="u_break", skill_paths=[], team_mounts=plan
    )

    assert seen["team_mounts"] == tm.EMPTY_TEAM_MOUNT_PLAN
    assert "-t" not in str(seen["workspace_id"])

    # 熔断只针对这个用户：另一个用户仍然照常挂载
    await ws_mod._acquire_k8s_workspace(
        root=str(tmp_path), user_key="u_ok", skill_paths=[], team_mounts=plan
    )
    assert seen["team_mounts"] == plan
    assert str(seen["workspace_id"]).endswith(f"-t{plan.signature}")


@pytest.mark.asyncio
async def test_acquire_k8s_retries_without_team_on_degraded(monkeypatch, tmp_path):
    """团队挂载降级必须由**拥有 cache_key 的一方**重试，键与 Pod 名一起去签名。

    否则会出现「缓存键带签名、Pod 名不带（或反之）」的错配：前者在熔断到期后
    会稳定复用一台零挂载的幽灵 Pod，后者会让空闲回收按同名误删别的沙箱。
    """
    import app.services.ai.runtime.agentscope.workspace as ws_mod
    from app.services.ai.runtime.agentscope import team_mounts as tm

    _isolate_k8s_workspace_registries(monkeypatch, ws_mod)
    monkeypatch.setattr(
        ws_mod, "_k8s_shared_pvc_available_for_team", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(ws_mod, "_K8S_TEAM_MOUNT_FAILURES", {})

    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])
    calls: list = []

    async def _fake_policy(skill_paths, **kwargs):
        team_mounts = kwargs.get("team_mounts")
        calls.append(team_mounts)
        if team_mounts is not None and not team_mounts.is_empty:
            raise ws_mod.K8sTeamMountDegraded("subPath 挂不上", signature=plan.signature)
        fake = MagicMock()
        fake.is_alive = True
        return fake

    monkeypatch.setattr(ws_mod, "_policy_k8s_workspace", _fake_policy)

    _ws, cache_key = await ws_mod._acquire_k8s_workspace(
        root=str(tmp_path), user_key="u_retry", skill_paths=[], team_mounts=plan
    )

    assert len(calls) == 2
    assert calls[1] == tm.EMPTY_TEAM_MOUNT_PLAN
    assert "-t" not in cache_key  # 重试后的键不再带团队签名
    assert ws_mod._k8s_team_mount_failure_active("u_retry", plan.signature)


@pytest.mark.asyncio
async def test_detect_platform_pvc_caches_only_conclusive_results(monkeypatch):
    """探测失败不能与「确实没有 PVC」混为一谈（一次抖动会被缓存 300s）。"""
    import app.services.ai.runtime.agentscope.k8s_workspace as k8s_ws_mod

    # 1) 探测抛错 → 不写缓存
    monkeypatch.setattr(k8s_ws_mod, "_platform_pvc_cache", {})
    monkeypatch.setattr(
        k8s_ws_mod,
        "_read_own_pvc_claim",
        AsyncMock(side_effect=RuntimeError("rbac 抖动")),
    )
    assert await k8s_ws_mod.detect_platform_data_pvc() is None
    assert k8s_ws_mod._platform_pvc_cache == {}

    # 2) 明确「平台自身没挂 PVC」→ 写缓存（稳定事实）
    monkeypatch.setattr(k8s_ws_mod, "_platform_pvc_cache", {})
    monkeypatch.setattr(k8s_ws_mod, "_read_own_pvc_claim", AsyncMock(return_value=None))
    assert await k8s_ws_mod.detect_platform_data_pvc() is None
    assert k8s_ws_mod._platform_pvc_cache

    # 3) 成功 → 写缓存
    monkeypatch.setattr(k8s_ws_mod, "_platform_pvc_cache", {})
    monkeypatch.setattr(
        k8s_ws_mod, "_read_own_pvc_claim", AsyncMock(return_value="pvc-ok")
    )
    assert await k8s_ws_mod.detect_platform_data_pvc() == "pvc-ok"

    # 4) 缓存过期后探测失败 → 沿用上次成功值，而不是把结论翻成 None
    key = next(iter(k8s_ws_mod._platform_pvc_cache))
    ts, value = k8s_ws_mod._platform_pvc_cache[key]
    k8s_ws_mod._platform_pvc_cache[key] = (
        ts - k8s_ws_mod._PLATFORM_PVC_CACHE_TTL_SECONDS - 1,
        value,
    )
    monkeypatch.setattr(
        k8s_ws_mod, "_read_own_pvc_claim", AsyncMock(side_effect=RuntimeError("net"))
    )
    assert await k8s_ws_mod.detect_platform_data_pvc() == "pvc-ok"


@pytest.mark.asyncio
async def test_policy_k8s_raises_degraded_and_closes_on_team_init_failure(monkeypatch, tmp_path):
    """带团队规格初始化失败 → 先关闭失败对象、再抛降级异常交给上层重试（不漏 Pod）。"""
    import app.services.ai.runtime.agentscope.k8s_workspace as k8s_ws_mod
    import app.services.ai.runtime.agentscope.workspace as ws_mod
    from app.services.ai.runtime.agentscope import team_mounts as tm

    class _FakeWs:
        async def initialize(self):
            raise RuntimeError("MountVolume.SetUp failed for volume shared-data")

    monkeypatch.setattr(
        k8s_ws_mod,
        "build_k8s_workspace_with_nanzi_adapter",
        lambda base_cls, **kwargs: _FakeWs(),
    )
    monkeypatch.setattr(
        k8s_ws_mod, "ensure_k8s_public_data_subdirs", lambda: str(tmp_path)
    )
    monkeypatch.setattr(
        k8s_ws_mod,
        "resolve_shared_pvc",
        AsyncMock(return_value={"pvc": "shared-pvc", "source": "configured"}),
    )
    monkeypatch.setattr(ws_mod, "_sandbox_config_value", _fake_config_value("shared-pvc"))

    closed: list[str] = []

    async def _fake_close(ws, *, reason):
        closed.append(reason)

    monkeypatch.setattr(ws_mod, "_close_workspace_safely", _fake_close)

    team_root = tmp_path / "team"
    (team_root / "alpha").mkdir(parents=True)
    monkeypatch.setattr(
        "app.utils.fs_access.get_team_root", lambda base=None: str(team_root)
    )

    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])

    with pytest.raises(ws_mod.K8sTeamMountDegraded) as exc_info:
        await ws_mod._policy_k8s_workspace(
            [],
            None,
            sandbox_user_key="u_fail",
            workspace_id="u_fail-abcdef123456-t123456789abc",
            workspace_root=str(tmp_path),
            team_mounts=plan,
        )

    assert exc_info.value.signature == plan.signature
    # 失败对象必须关闭：否则那条卡在 MountVolume 的 Pod 会一直留在集群里
    assert closed
