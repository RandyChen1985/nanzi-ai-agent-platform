# 团队空间只读挂载进 K8s 沙箱（P2）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 K8s 沙箱的 Bash 也能以只读视图访问「用户有权限的团队空间目录」（`/workspace/.team/<space_id>/…`），与 Docker 沙箱行为对齐，且「撤权 = 换 Pod」。

**Architecture:** 复用 P1 已落地的、与策略无关的三件事——`team_mounts.py` 的挂载计划与签名、`_sandbox_identity_token` 的 `-t<hash>` 后缀、`_platform_sandbox_team_mount_plan` 驱动的文件工具路径映射。K8s 侧只做「把同一份计划翻译成 subPath」：一条 emptyDir 遮罩 `/workspace/.team`，每个可读前缀一条 `shared-data` 的只读 subPath volumeMount，并在 kubelet 挂载前把对应目录在 PVC 里预创建。计划为空或沙箱用独立空卷时**恒降级为零挂载**，令牌与 Pod 名不带后缀，保证「令牌说 A、挂载给 B」不会出现。

**Tech Stack:** Python 3.11 / pytest（异步 `pytest.mark.asyncio`）/ `kubernetes_asyncio` / AgentScope `K8sWorkspace` 适配器。

**关联规格：** [`2026-12-10-team-space-readonly-sandbox-mount-design.md`](../specs/2026-12-10-team-space-readonly-sandbox-mount-design.md)（P1 已实现，本文是 §10 的 P2）。

---

## 0. 动手前必须知道的事实（已核实）

| 事实 | 证据位置 |
| --- | --- |
| 身份令牌 / 缓存键 / Pod 名 / 名称反查**已支持**团队签名，K8s 只是没传 | `workspace.py:3398` `_k8s_workspace_cache_key(..., team_signature)`、`workspace.py:3411` `_sandbox_workspace_id(..., team_signature)`、`workspace.py:3581` `_sandbox_workspace_id_pattern`、`workspace.py:3350` `_extract_full_identity_token`（含 K8s 前缀分支） |
| 技能分片用 `_split_identity_token()` 剥后缀，K8s 共用，故加后缀不会让技能目录「消失」 | `workspace.py:2430` |
| 文件工具挂载映射调用点已读 `_platform_sandbox_team_mount_plan`，K8s 只要设置该属性即自动生效 | `workspace.py:7578`、`workspace.py:6802`、`workspace.py:1904` |
| 后端 Deployment 已把 `nanzi-ai-agent-data` PVC 挂到 `/app/data`，`get_team_root()` = `<data>/team` 落在 PVC 内 | `k8s_deploy/deployment.yaml:46,79`、`fs_access.py:626` |
| `subPath` 目录必须**先物理存在**，否则 Pod 卡 `ContainerCreating`；现有 `_ensure_local_subpath_dirs` / `ensure_k8s_public_data_subdirs` 是同款 best-effort 模板 | `k8s_workspace.py:340`、`k8s_workspace.py:417` |
| 独立空卷模式（`sandbox_k8s_existing_pvc=none`）没有 `team/` 可挂 → 必须整体降级 | `k8s_workspace.py:261` `resolve_shared_pvc` 返回 `{"pvc": None, "source": "isolated"}` |
| 管理端挂载视图直接从 Pod spec 的 `volume_mounts` 读（`sandbox_admin.py:1265`），团队 subPath 会自然出现在列表里，无需额外改动 | `sandbox_admin.py:1141-1275` |
| 现网实跑的是 **Docker** 沙箱；K8s 只在切部署形态时生效 | 本机 `docker ps` 有 `as_ws_*` 容器、无 K8s 沙箱 Pod |

**两条不可让步的约束（来自 P1 不变量 4/6）：**

1. **令牌与挂载同源**：先定「实际挂得上的集合」→ 由它算签名 → 同一份集合既进 Pod 名/缓存键，也进 volumeMount。任何分支都不允许「令牌说新的、挂载还是旧的」。
2. **零授权等于历史行为**：没有可挂载内容时令牌不带 `-t` 后缀，Pod 名/缓存键与改造前逐字节一致，上线不引发 K8s 全量 Pod 重建。

**仓库约定：** 本仓库 Agent **不执行 `git commit`**。计划里的提交步骤由用户自行执行。

---

## 1. 文件结构

| 文件 | 职责 | 动作 |
| --- | --- | --- |
| `app/services/ai/runtime/agentscope/team_mounts.py` | 挂载计划与签名（策略无关）；新增 PVC 相对路径能力 | 修改 |
| `app/services/ai/runtime/agentscope/workspace.py` | 计划 → 挂载规格翻译（新增可注入的源解析）、K8s 取用与构建接线、只读入口签名口径 | 修改 |
| `app/services/ai/runtime/agentscope/k8s_workspace.py` | Pod spec 组装：emptyDir 遮罩 + 逐前缀 ro subPath + 标签 + 预创建 | 修改 |
| `app/services/ai/agent_prompts.py` | 「仅 Docker 沙箱」文案 | 修改 |
| `app/services/ai/tools/resource_catalog_tools.py` | `paths.bash` 的运行时判定与文案 | 修改 |
| `app/services/ai/tools/workspace_transfer_tools.py` | 注释里「只有 Docker」的口径 | 修改 |
| `tests/ai/runtime/test_team_mount_plan.py` | PVC 相对路径 + 源解析注入的单测 | 追加 |
| `tests/services/test_sandbox_policy_k8s.py` | Pod spec 的团队挂载断言、独立卷降级、签名进 Pod 名 | 追加 |
| `docs/superpowers/specs/2026-12-10-team-space-readonly-sandbox-mount-design.md` | 状态行与 P2 实施记录 | 修改 |
| `tests/CHECKLIST.md` | 本轮改动登记（提交前） | 修改 |

> 不新建模块：K8s 增量按现有职责落位，避免为「一个多出来的挂载」拆文件。

---

## 2. 任务

### Task 1: 给 `TeamMountEntry` 加 PVC 相对路径

**Files:**
- Modify: `app/services/ai/runtime/agentscope/team_mounts.py:33`（常量区）、`:74`（`host_path` 之后）
- Test: `tests/ai/runtime/test_team_mount_plan.py`（文件末尾追加）

- [ ] **Step 1: 写失败测试**

追加到 `tests/ai/runtime/test_team_mount_plan.py` 末尾：

```python
def test_pvc_subpath_root_matches_team_root_dir_name():
    """K8s subPath 的 ``team`` 前缀必须与 fs_access 的团队目录名一致。

    两处各写一个字面量迟早会漂移：那时 K8s 挂的是 ``teams/<slug>``，而服务侧映射
    算的是 ``data/team/<slug>``，表现为「挂上了但目录是空的」。
    """
    from app.utils.fs_access import TEAM_ROOT_DIR_NAME

    assert tm.TEAM_PVC_SUBPATH_ROOT == TEAM_ROOT_DIR_NAME


def test_pvc_subpath_for_entry_and_prefix():
    entry = tm.TeamMountEntry("sp-1", "alpha", "docs/2026")
    assert entry.pvc_subpath() == "team/alpha/docs/2026"
    assert entry.pvc_subpath_for("") == "team/alpha"
    assert entry.pvc_subpath_for("docs") == "team/alpha/docs"


def test_pvc_subpath_rejects_parent_escape():
    """``..`` 会被 kubelet 归一化，必须在这里就拒掉（同 P1 的 rel_prefix 护栏）。"""
    entry = tm.TeamMountEntry("sp-1", "alpha", "")
    with pytest.raises(ValueError):
        entry.pvc_subpath_for("../other")
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd /Users/chenxiaolong/workspace/nanzi-ai-agent-platform && .venv/bin/python -m pytest tests/ai/runtime/test_team_mount_plan.py -k pvc_subpath -q`
Expected: FAIL（`AttributeError: module ... has no attribute 'TEAM_PVC_SUBPATH_ROOT'`）

- [ ] **Step 3: 实现**

在 `team_mounts.py` 的 `TEAM_MOUNT_MODE = "ro"` 之后追加：

```python
#: 团队空间在共享 PVC / 平台 data 根下的目录名（K8s ``subPath`` 的基准前缀）。
#:
#: 必须与 :data:`app.utils.fs_access.TEAM_ROOT_DIR_NAME` 一致；这里**不 import** 它，
#: 是为了让本模块保持零依赖（`team_mounts` 不 import `fs_access`，避免循环导入）。
#: 一致性由单测 ``test_pvc_subpath_root_matches_team_root_dir_name`` 钉住。
TEAM_PVC_SUBPATH_ROOT = "team"
```

在 `TeamMountEntry.host_path` 之后追加：

```python
    def pvc_subpath_for(self, rel_prefix: str) -> str:
        """PVC 内相对路径（K8s ``subPath`` 用）：``team/<slug>[/<rel_prefix>]``。

        ``subPath`` 必须是相对路径且不能含 ``..``：kubelet 会做路径归一化，
        ``team/<slug>/../..`` 这类值能把父目录换成别的东西。正常写入口
        （``normalize_rel_path``）本来就拒 ``..``，这里是纵深防御。
        """
        parts = [part for part in str(rel_prefix or "").split("/") if part]
        if ".." in parts:
            raise ValueError(f"团队挂载前缀不得包含 '..': {rel_prefix!r}")
        return "/".join([TEAM_PVC_SUBPATH_ROOT, self.slug, *parts])

    def pvc_subpath(self) -> str:
        """整条 entry 对应的 PVC 相对路径（``rel_prefix`` 可能为空）。"""
        return self.pvc_subpath_for(self.rel_prefix)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd /Users/chenxiaolong/workspace/nanzi-ai-agent-platform && .venv/bin/python -m pytest tests/ai/runtime/test_team_mount_plan.py -q`
Expected: PASS（原 17 条 + 新增 3 条）

- [ ] **Step 5: 提交（由用户执行）**

```bash
git add app/services/ai/runtime/agentscope/team_mounts.py tests/ai/runtime/test_team_mount_plan.py
git commit -m "feat(sandbox): 团队挂载条目支持 PVC 相对路径（K8s P2 第一步）"
```

---

### Task 2: 把「团队挂载规格」的源解析做成可注入（Docker 行为不变）

**Files:**
- Modify: `app/services/ai/runtime/agentscope/workspace.py:1736`（`_build_docker_workspace_mounts` 之后）、`:1897`（`_resolve_team_readonly_specs`）
- Test: `tests/ai/runtime/test_team_mount_plan.py`（文件末尾追加）

- [ ] **Step 1: 写失败测试**

追加到 `tests/ai/runtime/test_team_mount_plan.py`：

```python
def test_resolve_specs_accepts_injected_source_resolver(tmp_path, monkeypatch):
    """K8s 用同一份展开逻辑，只是把「服务侧路径」换成「PVC 相对路径」。

    存在性判断与子目录枚举必须仍然基于**服务侧**路径：K8s 侧能枚举的前提正是
    「后端 pod 挂着同一 PVC」，用相对路径去 isdir/listdir 会永远判不存在。
    """
    from app.utils import fs_access

    team_root = tmp_path / "team"
    space = team_root / "alpha"
    (space / "docs").mkdir(parents=True)
    (space / ".trash").mkdir()
    monkeypatch.setattr(fs_access, "get_team_root", lambda base=None: str(team_root))

    plan = tm.TeamMountPlan.from_entries(
        [
            tm.TeamMountEntry("sp-1", "alpha", ""),
            tm.TeamMountEntry("sp-2", "alpha", "", mask_dot_dirs=True),
        ]
    )
    specs, tmpfs = ws._resolve_team_readonly_specs(
        plan,
        source_for=lambda entry, rel: entry.pvc_subpath_for(rel),
    )

    assert specs == [
        ("team/alpha", "/workspace/.team/sp-1"),
        ("team/alpha/docs", "/workspace/.team/sp-2/docs"),
    ]
    # tmpfs 遮罩只有 Docker 用；K8s 用一条 emptyDir 覆盖整个 `/workspace/.team`
    assert tmpfs == {"/workspace/.team/sp-2": ws.DOCKER_SANDBOX_TEAM_TMPFS_OPTIONS}
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/bin/python -m pytest tests/ai/runtime/test_team_mount_plan.py -k injected_source_resolver -q`
Expected: FAIL（`TypeError: _resolve_team_readonly_specs() got an unexpected keyword argument 'source_for'`）

- [ ] **Step 3: 实现**

`Callable` 无需新增 import：`workspace.py:21` 已经 `from collections.abc import Awaitable, Callable, Mapping`。

在 `workspace.py` 的 `TEAM_MASK_MAX_CHILDREN = 64` 之后追加：

```python
def _entry_service_path(entry: TeamMountEntry, rel_prefix: str, team_root: str) -> str:
    """团队条目在**服务侧**的绝对路径（``<team_root>/<slug>/<rel_prefix>``）。

    存在性判断、子目录枚举、realpath containment 全部以它为准：K8s 侧能这么做的
    前提正是「后端 pod 挂着同一个共享 PVC」，因此服务侧路径与 PVC 内路径一一对应。
    """
    parts = [part for part in str(rel_prefix or "").split("/") if part]
    return os.path.join(team_root, entry.slug, *parts)


def _resolve_team_readonly_specs(
    plan: TeamMountPlan | None,
    *,
    source_for: Callable[[TeamMountEntry, str], str] | None = None,
) -> tuple[list[tuple[str, str]], dict[str, str]]:
```

函数体只改两处（其余原样保留，注释里补一句 K8s）：

```python
    三条规矩不变：只挂存在的目录；``data/team`` 总根永不挂；下发给 Docker 的 source 必须
    是**宿主机**物理路径（DooD 下 `/app/data/...` 在宿主上不存在，daemon 会建空目录挂进来）。

    ``source_for`` 让 K8s 复用同一套「展开 + 护栏」逻辑：默认返回**服务侧**绝对路径
    （Docker 后续再由 :func:`_team_specs_to_bind_mounts` 翻成宿主路径），K8s 侧传入
    ``lambda entry, rel: entry.pvc_subpath_for(rel)`` 得到 PVC 相对路径。
    """
    if plan is None or plan.is_empty:
        return [], {}
    from app.utils.fs_access import get_team_root

    team_root = get_team_root()
    resolve_source = source_for or (
        lambda entry, rel: _entry_service_path(entry, rel, team_root)
    )
    specs: list[tuple[str, str]] = []
```

整根分支：

```python
        if not entry.mask_dot_dirs:
            specs.append(
                (
                    resolve_source(entry, entry.rel_prefix),
                    entry.container_path,
                )
            )
            continue
```

子目录分支（原来 `specs.append((child_source, f"{entry.container_path}/{name}"))`）：

```python
            child_rel = (
                f"{entry.rel_prefix}/{name}" if entry.rel_prefix else name
            )
            specs.append(
                (resolve_source(entry, child_rel), f"{entry.container_path}/{name}")
            )
            mounted += 1
```

> 注意：`service_source` / `child_source` 这两个变量**保持原样**用于 `os.path.isdir` / `os.listdir` / `realpath` 判定，绝不替换成 `resolve_source` 的返回值。

- [ ] **Step 4: 跑测试确认通过（含 Docker 侧回归）**

Run: `.venv/bin/python -m pytest tests/ai/runtime/test_team_mount_plan.py tests/services/test_sandbox_skill_seed_fingerprint.py -q`
Expected: PASS

- [ ] **Step 5: 提交（由用户执行）**

```bash
git add app/services/ai/runtime/agentscope/workspace.py tests/ai/runtime/test_team_mount_plan.py
git commit -m "refactor(sandbox): 团队挂载规格支持注入源解析，Docker 行为不变"
```

---

### Task 3: K8s 适配器挂载团队目录（Pod spec + 标签 + 预创建）

**Files:**
- Modify: `app/services/ai/runtime/agentscope/k8s_workspace.py:33`（常量）、`:340`（预创建）、`:463`（adapter 签名）、`:558`（`_ensure_pod`）、`:679`（`_create_pod`）
- Test: `tests/services/test_sandbox_policy_k8s.py`（末尾追加）

- [ ] **Step 1: 写失败测试**

追加到 `tests/services/test_sandbox_policy_k8s.py`：

```python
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
```

若文件顶部没有 `MagicMock` 导入，补 `from unittest.mock import MagicMock`（该文件已有多处使用，先确认）。

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/bin/python -m pytest tests/services/test_sandbox_policy_k8s.py -k "team" -q`
Expected: FAIL（`TypeError: __init__() got an unexpected keyword argument 'team_mount_specs'`）

- [ ] **Step 3: 实现——常量与预创建**

在 `k8s_workspace.py` 的 `K8S_SKILLS_MOUNT_HASH_LABEL` 之后追加：

```python
#: 团队只读挂载签名标签：与 Docker 侧 ``nanzi.ai/team-mount-identity`` 同义，
#: 只作可观测元数据与复连前核对（拦截主闸仍是 Pod 名里的 ``-t<hash>``）。
K8S_TEAM_MOUNT_HASH_LABEL = "nanzi.ai/team-mount-hash"
```

在 `ensure_k8s_public_data_subdirs()` 之后追加：

```python
def _ensure_local_team_subpaths(team_subpaths: list[str]) -> None:
    """在共享 PVC 根下预创建团队挂载的 subPath 目录（**best-effort**）。

    kubelet 不会替我们建 ``subPath`` 目录：目标不存在时 Pod 会一直卡在
    ``ContainerCreating`` / ``MountVolume.SetUp failed``，整台沙箱不可用。
    这里只在「PVC 恰好挂在本机」时有效（与 :func:`_ensure_local_subpath_dirs`、
    :func:`ensure_k8s_public_data_subdirs` 同一假设），失败只 WARN：
    远端卷时无法预判，宁可让 Pod 报错也不要静默不挂。
    """
    if not team_subpaths:
        return
    from app.utils.fs_paths import get_data_base_dir

    root = get_data_base_dir()
    for sub_path in team_subpaths:
        text = str(sub_path or "").strip().strip("/")
        if not text or ".." in text.split("/"):
            continue
        try:
            os.makedirs(os.path.join(root, text), exist_ok=True)
        except OSError as exc:  # noqa: BLE001 - 只读/无权限时静默，由 kubelet 报真实错误
            logger.warning(
                "[k8s_workspace] 团队 subPath 预创建失败：%s（%s）", text, exc
            )
```

- [ ] **Step 4: 实现——adapter 参数与校验**

`build_k8s_workspace_with_nanzi_adapter` 与其内部 `__init__` 的签名各加两个参数（位置在 `public_skills_identity: str = "",` 之后）：

```python
        team_mount_specs: list[tuple[str, str]] | None = None,
        team_mount_identity: str = "",
```

内部 `__init__` 在 `self._nanzi_public_skills_identity = ...` 之后追加：

```python
            #: 团队只读挂载规格：``[(PVC 相对路径, 容器内路径)]``。
            #: 校验在这里做一次（``..``、绝对路径、容器根之外一律丢弃），
            #: 后面的 Pod spec 组装就不用再防御。
            self._nanzi_team_mount_specs = self._sanitize_team_mount_specs(
                team_mount_specs
            )
            #: 团队挂载签名（空串表示这台 Pod 不挂团队目录）——进标签与复连核对。
            self._nanzi_team_mount_identity = (
                str(team_mount_identity or "").strip()
                if self._nanzi_team_mount_specs
                else ""
            )
```

并在类里（`_expected_skills_mount_labels` 之前）加两个方法：

```python
        @staticmethod
        def _sanitize_team_mount_specs(
            specs: list[tuple[str, str]] | None,
        ) -> list[tuple[str, str]]:
            """丢掉不合法的团队挂载规格：``subPath`` 必须相对、容器路径必须在团队根下。"""
            from app.services.ai.runtime.agentscope.team_mounts import (
                TEAM_MOUNT_CONTAINER_ROOT,
            )

            cleaned: list[tuple[str, str]] = []
            for raw in specs or []:
                try:
                    sub_path, mount_path = raw
                except (TypeError, ValueError):
                    continue
                sub = str(sub_path or "").strip().strip("/")
                mount = str(mount_path or "").strip().rstrip("/")
                if not sub or not mount:
                    continue
                if ".." in sub.split("/") or ".." in mount.split("/"):
                    continue
                if mount != TEAM_MOUNT_CONTAINER_ROOT and not mount.startswith(
                    TEAM_MOUNT_CONTAINER_ROOT + "/"
                ):
                    continue
                cleaned.append((sub, mount))
            cleaned.sort(key=lambda item: (item[1], item[0]))
            return cleaned

        def _expected_team_mount_labels(self) -> dict[str, str]:
            """当前 Pod 期望的团队挂载标签；零团队挂载时为空（保持历史 Pod 形态）。"""
            if not self._nanzi_team_mount_identity:
                return {}
            return {K8S_TEAM_MOUNT_HASH_LABEL: self._nanzi_team_mount_identity}
```

- [ ] **Step 5: 实现——`_create_pod` 挂载与预创建**

在 `_create_pod` 里，紧跟 `_ensure_local_subpath_dirs(...)` 调用之后追加：

```python
            _ensure_local_team_subpaths(
                [sub_path for sub_path, _mount in self._nanzi_team_mount_specs]
            )
```

在 `volumes = [...]` 构造块之后、`container = k8s_client.V1Container(...)` 之前追加：

```python
            if self._nanzi_team_mount_specs:
                # 一条 emptyDir 遮住整个团队根：kubelet 建子挂载点目录时不会写回
                # 用户工作区（否则 PVC 的 ``agent_workspaces/<user>/.team`` 会攒下空壳）。
                volume_mounts.append(
                    k8s_client.V1VolumeMount(
                        name="team-view",
                        mount_path=TEAM_MOUNT_CONTAINER_ROOT,
                    )
                )
                volumes.append(
                    k8s_client.V1Volume(
                        name="team-view",
                        empty_dir=k8s_client.V1EmptyDirVolumeSource(),
                    )
                )
                for sub_path, mount_path in self._nanzi_team_mount_specs:
                    volume_mounts.append(
                        k8s_client.V1VolumeMount(
                            name="shared-data",
                            mount_path=mount_path,
                            sub_path=sub_path,
                            read_only=True,
                        )
                    )
```

文件顶部（与其它 `workspace.py` 常量 import 同处）加入：

```python
from app.services.ai.runtime.agentscope.team_mounts import (
    TEAM_MOUNT_CONTAINER_ROOT,
)
```

并把 Pod 标签构造改成合并两份期望：

```python
                        **self._expected_skills_mount_labels(),
                        **self._expected_team_mount_labels(),
```

`_create_pod` 的独立空卷分支（`super()._create_pod()` 包装）里，`labels.update(self._expected_skills_mount_labels())` 之后也追加：

```python
                        labels.update(self._expected_team_mount_labels())
```

- [ ] **Step 6: 实现——`_ensure_pod` 复连核对**

把 `_ensure_pod` 里 `expected = self._expected_skills_mount_labels()` 改成：

```python
            expected = {
                **self._expected_skills_mount_labels(),
                **self._expected_team_mount_labels(),
            }
```

并把失配判定改成「期望的每个键都相等，且现存不该多出团队标签」：

```python
                mismatch = any(
                    existing_labels.get(key) != value
                    for key, value in expected.items()
                ) or (
                    K8S_TEAM_MOUNT_HASH_LABEL in existing_labels
                    and K8S_TEAM_MOUNT_HASH_LABEL not in expected
                )
                if mismatch:
```

（其余日志与重建逻辑原样保留，日志里 `got mode=... hash=...` 部分改成打印 `existing_labels.get(K8S_TEAM_MOUNT_HASH_LABEL)`。）

- [ ] **Step 7: 跑测试确认通过**

Run: `.venv/bin/python -m pytest tests/services/test_sandbox_policy_k8s.py -q`
Expected: PASS（含原有用例 + 新增 3 条；注意 `test_nanzi_k8s_adapter_create_pod_spec_structure` 里 `len(mounts) == 4` 在无团队规格时仍成立）

- [ ] **Step 8: 提交（由用户执行）**

```bash
git add app/services/ai/runtime/agentscope/k8s_workspace.py tests/services/test_sandbox_policy_k8s.py
git commit -m "feat(sandbox): K8s Pod 挂载团队目录只读视图（emptyDir 遮罩 + 逐前缀 subPath）"
```

---

### Task 4: `_policy_k8s_workspace` 接收团队计划并下发给 adapter

**Files:**
- Modify: `app/services/ai/runtime/agentscope/workspace.py:6319`（函数签名）、`:6560`（adapter kwargs）、`:6590`（build 后回挂属性）
- Test: `tests/services/test_sandbox_policy_k8s.py`（末尾追加）

- [ ] **Step 1: 写失败测试**

追加到 `tests/services/test_sandbox_policy_k8s.py`：

```python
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
```

> 执行提示：`_policy_k8s_workspace` 内部还有若干配置读取与技能目录治理（`_resolve_k8s_public_skills_subpath` / `_migrate_legacy_sandbox_skills_dir` 等）。若断言因这些路径失败，**调整 fake 的返回值，不要改被测逻辑**——本用例只钉「计划 → adapter kwargs → 回挂属性」这条接线。

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/bin/python -m pytest tests/services/test_sandbox_policy_k8s.py -k "team_plan_to_adapter" -q`
Expected: FAIL（`TypeError: _policy_k8s_workspace() got an unexpected keyword argument 'team_mounts'`）

- [ ] **Step 3: 实现**

`_policy_k8s_workspace` 签名加参数：

```python
async def _policy_k8s_workspace(
    skill_paths: list[str] | None,
    config_overrides: Mapping[str, Any] | None = None,
    *,
    sandbox_user_key: str | None = None,
    workspace_id: str | None = None,
    workspace_root: str | None = None,
    team_mounts: TeamMountPlan | None = None,
) -> Any:
```

docstring 追加一段：

```python
    ``team_mounts`` 非空且沙箱用**共享 PVC** 时，把计划展开成
    ``（PVC 相对路径, 容器内路径）`` 并交给 adapter（见 ``k8s_workspace.py`` 的
    ``team_mount_specs``）；独立空卷没有 ``team/`` 可挂，恒降级为零挂载。
```

在 `existing_pvc = pvc_resolution["pvc"]` 之后（`evaluate_k8s_workspace_mount_config` 之前）插入：

```python
    # 团队只读挂载：源在共享 PVC 的 ``team/`` 下，独立空卷没有源 → 恒降级。
    # 这里是防御分支：生产链路已由 ``_acquire_k8s_workspace`` 在算身份令牌前降级，
    # 保证「Pod 名里的签名 = 实际挂载集合」。
    team_plan = team_mounts or EMPTY_TEAM_MOUNT_PLAN
    team_specs: list[tuple[str, str]] = []
    if not team_plan.is_empty:
        if not existing_pvc:
            logger.warning(
                "[workspace] K8s 沙箱使用独立空卷，团队只读挂载不可用，已跳过"
            )
            team_plan = EMPTY_TEAM_MOUNT_PLAN
        else:
            team_specs, _team_tmpfs = _resolve_team_readonly_specs(
                team_plan,
                source_for=lambda entry, rel: entry.pvc_subpath_for(rel),
            )
            if not team_specs:
                # 与 Docker 同口径（P1 §8）：展开为空也不改签名，避免「令牌说挂 3 条、
                # 实际 0 条」的反复重建；根级散文件本就只能走宿主工具。
                logger.warning("[workspace] K8s 团队挂载展开为空，本次无团队目录")
```

在 `adapter_extra_kwargs` 组装处追加（紧跟 `adapter_extra_kwargs["public_skills_identity"] = await asyncio.to_thread(...)` 那段之后、`build_k8s_workspace_with_nanzi_adapter(...)` 之前）：

```python
    if team_specs:
        adapter_extra_kwargs["team_mount_specs"] = team_specs
        adapter_extra_kwargs["team_mount_identity"] = team_plan.signature
```

在 `workspace._platform_sandbox_public_docs_mounted = True` 附近追加：

```python
    # 文件工具映射与提示词都要用「实际生效的那份」：K8s 与 Docker 语义一致。
    workspace._platform_sandbox_team_mount_plan = team_plan
    workspace._platform_sandbox_team_mount_specs = team_specs
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/bin/python -m pytest tests/services/test_sandbox_policy_k8s.py -q`
Expected: PASS

- [ ] **Step 5: 提交（由用户执行）**

```bash
git add app/services/ai/runtime/agentscope/workspace.py tests/services/test_sandbox_policy_k8s.py
git commit -m "feat(sandbox): K8s 策略把团队挂载计划下发给适配器"
```

---

### Task 5: `_acquire_k8s_workspace` 接团队计划（含独立卷降级）

**Files:**
- Modify: `app/services/ai/runtime/agentscope/workspace.py:4137`（`_acquire_k8s_workspace`）、`:3398` 附近（新增 `_k8s_shared_pvc_available_for_team`）
- Test: `tests/services/test_sandbox_policy_k8s.py`（末尾追加）

- [ ] **Step 1: 写失败测试**

```python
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
    monkeypatch.setattr(ws_mod, "_k8s_workspace_cache", {})
    monkeypatch.setattr(ws_mod, "_k8s_workspace_locks", {})
    monkeypatch.setattr(ws_mod, "_k8s_workspace_verified_at", {})

    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])
    await ws_mod._acquire_k8s_workspace(
        root=str(tmp_path), user_key="u_iso", skill_paths=[], team_mounts=plan
    )

    assert seen["team_mounts"] == tm.EMPTY_TEAM_MOUNT_PLAN
    assert "-t" not in str(seen["workspace_id"])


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
    monkeypatch.setattr(ws_mod, "_k8s_workspace_cache", {})
    monkeypatch.setattr(ws_mod, "_k8s_workspace_locks", {})
    monkeypatch.setattr(ws_mod, "_k8s_workspace_verified_at", {})

    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])
    await ws_mod._acquire_k8s_workspace(
        root=str(tmp_path), user_key="u_shared", skill_paths=[], team_mounts=plan
    )

    assert seen["team_mounts"] == plan
    assert str(seen["workspace_id"]).endswith(f"-t{plan.signature}")
```

> 两个用例都在 `monkeypatch` 里替换了 `_k8s_workspace_cache` / `_k8s_workspace_locks` / `_k8s_workspace_verified_at`。若执行时发现 `_acquire_k8s_workspace` 还写了别的模块级字典（`_k8s_workspace_refcounts` / `_k8s_workspace_last_used`），一并替换掉，避免用例之间互相污染。

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/bin/python -m pytest tests/services/test_sandbox_policy_k8s.py -k "acquire_k8s" -q`
Expected: FAIL（`TypeError: _acquire_k8s_workspace() got an unexpected keyword argument 'team_mounts'`）

- [ ] **Step 3: 实现**

在 `_k8s_workspace_cache_key` 之前新增：

```python
async def _k8s_shared_pvc_available_for_team(
    config_overrides: Mapping[str, Any] | None = None,
) -> bool:
    """K8s 沙箱是否挂着**共享 PVC**（团队目录的唯一可挂源）。

    独立空卷（``sandbox_k8s_existing_pvc=none``）或自动探测失败时返回 ``False``：
    这种部署下 PVC 里没有 ``team/``，任何团队挂载都无处可来，必须整体降级。
    判定失败按「不可用」处理（fail-closed 到零挂载），绝不猜。
    """
    try:
        from app.services.ai.runtime.agentscope.k8s_workspace import resolve_shared_pvc

        raw = (
            await _sandbox_config_value(
                "sandbox_k8s_existing_pvc", "", config_overrides
            )
        ).strip()
        resolution = await resolve_shared_pvc(raw)
        return bool(resolution.get("pvc"))
    except Exception:  # noqa: BLE001 - 判定不了就不挂，不能拖垮沙箱创建
        logger.warning(
            "[workspace] 判定 K8s 共享数据卷失败，本次不挂团队目录", exc_info=True
        )
        return False
```

`_acquire_k8s_workspace` 改造（改动集中在头部与三处调用）：

```python
async def _acquire_k8s_workspace(
    *,
    root: str,
    user_key: str,
    skill_paths: list[str] | None,
    team_mounts: TeamMountPlan | None = None,
) -> tuple[Any, str]:
    """...（docstring 追加一行）...

    与 Docker 侧同口径：``team_mounts`` 的签名进缓存键与 Pod 名，Pod 换名即换台；
    沙箱用独立空卷时**在算令牌之前**降级为空计划，保证「令牌 = 实际挂载」。
    """
    team_plan = team_mounts or EMPTY_TEAM_MOUNT_PLAN
    if not team_plan.is_empty and not await _k8s_shared_pvc_available_for_team():
        logger.info(
            "[workspace] K8s 沙箱未使用共享数据卷，团队只读挂载降级为空：user=%s",
            user_key,
        )
        team_plan = EMPTY_TEAM_MOUNT_PLAN
    cache_key = _k8s_workspace_cache_key(
        root, user_key, skill_paths, team_plan.signature
    )
```

函数内另外三处：

```python
            if not await _sandbox_skills_snapshot_is_current(
                cache_key, skill_paths=skill_paths, team_signature=team_plan.signature
            ):
```

```python
            workspace = await _policy_k8s_workspace(
                skill_paths,
                workspace_id=_sandbox_workspace_id(
                    user_key, skill_paths, team_plan.signature
                ),
                sandbox_user_key=user_key,
                workspace_root=root,
                team_mounts=team_plan,
            )
```

（该函数内 `_sandbox_skills_snapshot_is_current` 只有一处调用——P1 版本约在 4159 行，缓存命中分支——改的就是这一处；不要新增第二处核对。）

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/bin/python -m pytest tests/services/test_sandbox_policy_k8s.py tests/ai/runtime/test_lazy_sandbox_workspace.py -q`
Expected: PASS

- [ ] **Step 5: 提交（由用户执行）**

```bash
git add app/services/ai/runtime/agentscope/workspace.py tests/services/test_sandbox_policy_k8s.py
git commit -m "feat(sandbox): K8s 取用链路接入团队挂载签名与独立卷降级"
```

---

### Task 6: 顶层会话链路放开 K8s（3 处策略条件 + 2 处调用点）

**Files:**
- Modify: `app/services/ai/runtime/agentscope/workspace.py:7129`（顶层计划）、`:7396`（`_build_pair` 权威解析）、`:7450`（`is_already_alive`）、`:7505`（`_acquire_k8s_workspace`）、`:6780`（lazy proxy）
- Test: `tests/services/test_sandbox_direct_skill_mounts.py:1915`（源码级契约测试）、`tests/ai/runtime/test_lazy_sandbox_workspace.py`

- [ ] **Step 1: 写失败测试**

在 `tests/services/test_sandbox_direct_skill_mounts.py` 末尾追加：

```python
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
    # 定义 1 次 + 调用 2 次（lazy proxy 与主构建），两次调用都必须带团队计划
    assert src.count("_acquire_k8s_workspace(") == 3
    assert src.count("team_mounts=self._team_mounts") >= 1
    assert src.count("team_mounts=plan") >= 2
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/bin/python -m pytest tests/services/test_sandbox_direct_skill_mounts.py -k team_plan_wired_for_both -q`
Expected: FAIL（断言计数不符）

- [ ] **Step 3: 实现——顶层计划解析放开**

`get_local_workspace` 内：

```python
    #: 团队空间只读挂载计划：Docker 与 K8s 都挂（K8s 走 subPath，见 P2）。
    #: **同步**取（用请求入口已注入的 `fs_acl` 快照），因为这段代码在单飞表之外：
    #: 在这里 `await` 一次快照加载会把并发请求的到达时序打散（P1 实施记录坑①）。
    sandbox_team_plan: TeamMountPlan = EMPTY_TEAM_MOUNT_PLAN
    if policy in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
        try:
            sandbox_team_plan = (
                plan_from_user_snapshot(user_info)
                or cached_team_mount_plan(user_info)
            )
        except Exception:  # noqa: BLE001 - 团队挂载是可选能力，不能拖垮会话准备
            logger.warning(
                "[workspace] 从会话快照推导团队挂载计划失败，退回进程内缓存", exc_info=True
            )
            sandbox_team_plan = cached_team_mount_plan(user_info)
```

- [ ] **Step 4: 实现——`_build_pair` 权威解析放开**

```python
        if policy in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
```

（函数体其它不变；注释里的 `<skills>[-t<hash>]` 说明补一句「K8s 走 subPath，同一份计划」。）

- [ ] **Step 5: 实现——`is_already_alive` 与取用调用**

K8s 分支：

```python
                    elif policy == SANDBOX_POLICY_K8S:
                        k_key = _k8s_workspace_cache_key(
                            root, sandbox_user_key, sandbox_skill_paths, plan.signature
                        )
                        existing_k8s = _k8s_workspace_cache.get(k_key)
                        # 与 Docker 侧同口径：必须刚确认 Pod 存活且技能快照未过期才直接复用。
                        if (
                            existing_k8s is not None
                            and getattr(existing_k8s, "is_alive", True) is not False
                            and _k8s_sandbox_confirmed_alive(k_key)
                            and (
                                not lazy_sandbox
                                or await _sandbox_skills_snapshot_is_current(
                                    k_key,
                                    skill_paths=sandbox_skill_paths,
                                    team_signature=plan.signature,
                                )
                            )
                        ):
                            is_already_alive = True
```

取用调用：

```python
                        else:
                            sandbox_ws, sandbox_cache_key = await _acquire_k8s_workspace(
                                root=root,
                                user_key=sandbox_user_key,
                                skill_paths=sandbox_skill_paths,
                                team_mounts=plan,
                            )
```

- [ ] **Step 6: 实现——lazy proxy 的取用分支**

`LazySandboxWorkspaceProxy` 里（`workspace.py:6780` 附近）：

```python
                elif self.policy == SANDBOX_POLICY_K8S:
                    ws, s_key = await _acquire_k8s_workspace(
                        root=self.root,
                        user_key=self.user_key,
                        skill_paths=self.skill_paths,
                        # 与顶层准备时算的那份计划同源：懒加载只是把「建 Pod」推迟，
                        # 身份令牌与挂载集合不能因此换一份。
                        team_mounts=self._team_mounts,
                    )
```

- [ ] **Step 7: 跑测试确认通过**

Run: `.venv/bin/python -m pytest tests/services/test_sandbox_direct_skill_mounts.py tests/ai/runtime/test_lazy_sandbox_workspace.py -q`
Expected: PASS

> 若 `test_lazy_sandbox_workspace.py` 因替身签名不符而失败（P1 实施记录坑④的同类），修的是**测试替身**：给它补 `team_mounts=None` 形参并原样透传，不要改 `_acquire_k8s_workspace` 的签名。

- [ ] **Step 8: 提交（由用户执行）**

```bash
git add app/services/ai/runtime/agentscope/workspace.py tests/services/test_sandbox_direct_skill_mounts.py
git commit -m "feat(sandbox): 会话链路对 K8s 放开团队挂载计划"
```

---

### Task 7: 只读入口的团队签名核对对 K8s 生效

**Files:**
- Modify: `app/services/ai/runtime/agentscope/workspace.py:3320`（`_expected_team_signature`）
- Test: `tests/ai/runtime/test_team_mount_plan.py`（末尾追加）

- [ ] **Step 1: 写失败测试**

```python
def test_expected_team_signature_covers_k8s(monkeypatch):
    """K8s 也挂团队目录后，只读入口不能再把期望签名硬判成空串。

    硬判空串的后果：任何带 ``-t<hash>`` 的 Pod 都会被判「不匹配」，终端/状态入口
    对**所有**有团队授权的用户报「沙箱已过期」。
    """
    from app.services.ai.runtime.agentscope import team_mounts as tm

    plan = tm.TeamMountPlan.from_entries([tm.TeamMountEntry("sp-1", "alpha", "")])
    # `workspace.py` 顶层 `from ...team_mounts import plan_from_user_snapshot`，
    # 所以必须打在 workspace 模块的属性上（打在 team_mounts 上不会生效）。
    monkeypatch.setattr(ws, "plan_from_user_snapshot", lambda user_info, require_existing=True: plan)
    monkeypatch.setattr(ws, "cached_team_mount_plan_or_none", lambda user_info: None)

    assert ws._expected_team_signature({"user_id": 1}, "k8s") == plan.signature
    assert ws._expected_team_signature({"user_id": 1}, "docker") == plan.signature

    # 判不了时仍返回 None（不误杀），与 P1 取舍一致
    monkeypatch.setattr(ws, "plan_from_user_snapshot", lambda user_info, require_existing=True: None)
    assert ws._expected_team_signature({"user_id": 1}, "k8s") is None

    # 无关策略（e2b/ssh/local）仍然恒为空串：改了会让那些策略的容器被判失配
    assert ws._expected_team_signature({"user_id": 1}, "ssh") == ""
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/bin/python -m pytest tests/ai/runtime/test_team_mount_plan.py -k expected_team_signature_covers_k8s -q`
Expected: FAIL（返回 `""` 而不是签名）

- [ ] **Step 3: 实现**

```python
    if policy not in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
        return ""
```

同时把 docstring 里「K8s 运行时目前不挂团队目录，期望签名恒为空串」那段改成：

```python
    Docker 与 K8s 都挂团队目录（K8s 用 subPath，见 P2），两者口径一致：
    判不了返回 ``None``（调用方跳过团队维度核对，不误杀），判得了返回签名。
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/bin/python -m pytest tests/ai/runtime/test_team_mount_plan.py -q`
Expected: PASS

- [ ] **Step 5: 提交（由用户执行）**

```bash
git add app/services/ai/runtime/agentscope/workspace.py tests/ai/runtime/test_team_mount_plan.py
git commit -m "fix(sandbox): 只读入口的团队签名核对对 K8s 生效"
```

---

### Task 8: 提示词与资源清单按运行时说实话

**Files:**
- Modify: `app/services/ai/agent_prompts.py:191`、`app/services/ai/tools/resource_catalog_tools.py:665` 与 `:726`、`app/services/ai/tools/workspace_transfer_tools.py:9,47`
- Test: `tests/ai/tools/`（既有清单测试，跑定向即可）

- [ ] **Step 1: 改 `resource_catalog_tools.py` 的运行时判定**

`SANDBOX_POLICY_K8S` 已在同函数的局部 import 块里（`resource_catalog_tools.py:689`），无需新增 import；只改判定条件：

```python
        #: 沙箱 Bash 里团队目录的只读挂载根（Docker 走 bind、K8s 走 subPath）。
        bash_team_root = ""
        if is_sandbox and effective_policy in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
            from app.services.ai.runtime.agentscope.team_mounts import (
                TEAM_MOUNT_CONTAINER_ROOT,
            )

            bash_team_root = TEAM_MOUNT_CONTAINER_ROOT
```

- [ ] **Step 2: 改文案（三处，去掉「仅 Docker」）**

`resource_catalog_tools.py:665`：`（`paths.bash` 给出 `/workspace/.team/<space_id>`，只在 Docker 沙箱可用）` → `（`paths.bash` 给出 `/workspace/.team/<space_id>`，Docker 与 K8s 沙箱可用）`

`agent_prompts.py:191`：`（`/workspace/.team/<space_id>/…`，仅 Docker 沙箱）` → `（`/workspace/.team/<space_id>/…`，Docker 与 K8s 沙箱）`

`workspace_transfer_tools.py:47` 注释里的「早期这里写成 `/workspace/team`」保留，另在该文件顶部说明里补一句：`容器内团队根在 Docker、K8s 两种沙箱下一致（`/workspace/.team`）。`

- [ ] **Step 3: 跑定向测试**

Run: `.venv/bin/python -m pytest tests/ai/tools -k "team or catalog or resource" -q`
Expected: PASS

- [ ] **Step 4: 提交（由用户执行）**

```bash
git add app/services/ai/agent_prompts.py app/services/ai/tools/resource_catalog_tools.py app/services/ai/tools/workspace_transfer_tools.py
git commit -m "docs(sandbox): 提示词与资源清单按 Docker/K8s 双运行时说实话"
```

---

### Task 9: 规格文档、CHECKLIST 与整体验证

**Files:**
- Modify: `docs/superpowers/specs/2026-12-10-team-space-readonly-sandbox-mount-design.md`（状态行 + 新增 §14 P2 实施记录）
- Modify: `tests/CHECKLIST.md`（按现有表格格式追加一行）

- [ ] **Step 1: 更新规格文档**

状态行改为：

```markdown
- 状态：P1 已实现（Docker）；P2 已实现（K8s，subPath 形态），待集群实机验收
```

新增 §14：

```markdown
## 14. P2 实施记录（K8s）

1. **形态**：一条 emptyDir 遮罩 `/workspace/.team` + 每个可读前缀一条 `shared-data`
   只读 `subPath` volumeMount（Docker 的 tmpfs 遮罩在这里由 emptyDir 替身，且**只需一条**——
   emptyDir 同时解决「成员空间根遮罩」与「不往用户工作区落空壳」两件事）。
2. **预创建**：`_ensure_local_team_subpaths()` 在 PVC 根下 `makedirs` 每条 subPath；
   best-effort，依赖「后端 pod 挂着同一 PVC」，与 `ensure_k8s_public_data_subdirs` 同假设。
3. **独立空卷降级**：`_k8s_shared_pvc_available_for_team()` 在**算身份令牌之前**判定，
   不可用时把计划置空 → Pod 名不带 `-t` 后缀、也不挂载，绝不出现「令牌说有、实际没挂」。
4. **复用而非复制**：`_resolve_team_readonly_specs(plan, source_for=...)` 一套展开逻辑
   两处用；存在性/枚举/containment 仍基于服务侧路径，只把「挂载源」换成 PVC 相对路径。
5. **已知取舍**：遮罩形态下空间根散文件在 Bash 里仍看不到（与 Docker 一致，用宿主 Read）；
   一级子目录增删不改签名，要等下次换台才可见；`/workspace/.team` 遮罩目录仍会在 PVC 的
   `agent_workspaces/<user>/.team` 留下点开头空壳（不可见、无害，与 P1 同口径不主动清理）。
```

- [ ] **Step 2: 跑本轮全部相关测试**

```bash
cd /Users/chenxiaolong/workspace/nanzi-ai-agent-platform && .venv/bin/python -m pytest \
  tests/ai/runtime/test_team_mount_plan.py \
  tests/services/test_sandbox_policy_k8s.py \
  tests/services/test_sandbox_direct_skill_mounts.py \
  tests/services/test_sandbox_skill_seed_fingerprint.py \
  tests/ai/runtime/test_lazy_sandbox_workspace.py \
  tests/ai/tools -k "team or catalog or resource or k8s or mount" -q
```

Expected: 全绿。**不跑**后端全量（约 3~4 分钟且输出上千行）。

- [ ] **Step 3: 静态检查**

```bash
.venv/bin/ruff check app/services/ai/runtime/agentscope/team_mounts.py \
  app/services/ai/runtime/agentscope/workspace.py \
  app/services/ai/runtime/agentscope/k8s_workspace.py \
  app/services/ai/tools/resource_catalog_tools.py \
  app/services/ai/agent_prompts.py
```

Expected: 无新增问题（既有 F401 债不算本次回归）。

- [ ] **Step 4: 集群手工验收（需用户在控制台执行，Agent 不跑部署脚本）**

| # | 场景 | 期望 |
| --- | --- | --- |
| 1 | 共享 PVC + 有团队授权 | Pod spec 有 `team-view` emptyDir；`kubectl exec` 里 `ls /workspace/.team` **只**出现自己的 `space_id` |
| 2 | 只读性 | `echo x > /workspace/.team/<sid>/f` → `Read-only file system` |
| 3 | 成员整空间授权 | 空间根下 `ls -a` **看不到** `.trash`/`.versions`，一级子目录齐全 |
| 4 | 撤权 | 发新消息后 Pod 名带新的 `-t<hash>`，旧 Pod 进延后关闭 |
| 5 | 独立空卷（`sandbox_k8s_existing_pvc=none`） | 日志有「团队只读挂载降级为空」，Pod 正常起来（不能因缺目录卡住） |
| 5b | 独立空卷下连发 3 条消息 | `kubectl get pods` 只有**一台**、Pod 名无 `-t` 后缀（不每轮重建）；终端能进（不被判「沙箱已过期」）；资源清单里**没有** `paths.bash` |
| 5c | 遮罩根写入 | `dd if=/dev/zero of=/workspace/.team/<sid>/x` 在 ~4Mi 处失败（No space left），节点盘不受影响 |
| 5d | 团队 subPath 缺目录（人为删掉某前缀目录） | 该用户沙箱先降级为「无团队目录」可用 + ERROR 日志；10 分钟内不再撞坏 Pod |
| 6 | 零授权用户 | Pod 名/缓存键与改造前一致（无 `-t`），无 `team-view` 卷 |
| 7 | 宿主工具映射 | 把 `kubectl exec` 里 `grep` 出的 `/workspace/.team/<sid>/x` 直接交给 Read，能读到 |

- [ ] **Step 5: CHECKLIST 与提交（由用户执行）**

按 `tests/CHECKLIST.md` 现有表格补一行：改动文件清单、验证命令与结果、未执行项（后端全量、前端、`./dev.sh`）。

```bash
git add docs/superpowers/specs/2026-12-10-team-space-readonly-sandbox-mount-design.md tests/CHECKLIST.md
git commit -m "docs(sandbox): 记录团队挂载 P2（K8s）实施方案与验收口径"
```

---

## 3. 风险与回滚

| 风险 | 影响 | 处置 |
| --- | --- | --- |
| PVC 内 subPath 未预创建成功 → Pod 卡 `ContainerCreating` | 该用户沙箱不可用 | 预创建失败只 WARN 不阻断；集群验收场景 1/5 必须覆盖；必要时把 `sandbox_k8s_existing_pvc` 置 `none` 即整体降级为不挂团队 |
| 后端与沙箱 pod 分挂不同卷（远程 PVC 只读） | 团队目录挂空 | `filter_existing_entries` 会让计划为空 → 令牌不带后缀，行为等同零授权（可接受降级） |
| volumeMount 数随「空间 × 子目录」增长 | Pod 启动略慢 | 已受 `TEAM_MOUNT_MAX_ENTRIES`(32)/`TEAM_MASK_MAX_CHILDREN`(64) 约束 |
| 签名进 Pod 名后无法回退到旧命名 | 回滚需重建 Pod | 回退方式：把 P2 三处策略条件改回 Docker-only，Pod 名自动回落到不带后缀（旧 Pod 会因标签不符被删重建一次） |

## 4. 自审

- **规格覆盖**：§10 P2「emptyDir 遮罩 + 逐前缀 subPath ro volumeMount + subPath 预创建」→ Task 3/4/5；不变量 4/6（令牌与挂载同源）→ Task 5 的降级 + Task 6 的键；不变量 2（`.trash`/`.versions` 结构性排除）→ 复用 Task 2 的展开逻辑（点开头仍被跳过）；不变量 5（零授权等于历史行为）→ Task 3 的「无 team-view 卷、无团队标签」用例 + Task 5 降级。
- **占位扫描**：无 TBD/TODO；每个代码步骤给出可直接粘贴的实现；命令均带预期结果。
- **类型一致性**：`TeamMountEntry.pvc_subpath_for`（Task 1）→ `_resolve_team_readonly_specs(source_for=)`（Task 2）→ adapter `team_mount_specs`（Task 3）→ `_policy_k8s_workspace(team_mounts=)`（Task 4）→ `_acquire_k8s_workspace(team_mounts=)`（Task 5）→ 调用点（Task 6），命名与签名一致。
