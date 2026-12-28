from __future__ import annotations

import asyncio
import contextlib
import contextvars
import copy
import fnmatch
import hashlib
import inspect
import json
import logging
import os
import shlex
import re
import shutil
import socket
import stat
import tempfile
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from app.services.ai.runtime.agentscope.build_progress import BuildStageTimer
from app.services.ai.runtime.agentscope.team_mounts import (
    EMPTY_TEAM_MOUNT_PLAN,
    TEAM_MOUNT_CONTAINER_ROOT,
    TEAM_MOUNT_MODE,
    TeamMountEntry,
    TeamMountPlan,
    cached_team_mount_plan,
    cached_team_mount_plan_or_none,
    plan_from_user_snapshot,
    resolve_team_mount_plan,
    store_team_mount_plan,
)
from app.services.ai.runtime.agentscope.tool_timeout import (
    apply_sandbox_gateway_timeout,
    apply_sandbox_gateway_timeout_for,
    get_active_tool_timeout_seconds,
)
from app.services.ai.runtime.sandbox_errors import SandboxUnavailableError
from app.services.ai.tools.registry import AGENTSCOPE_BUILTIN_TOOL_ALIASES

logger = logging.getLogger(__name__)

WORKSPACE_BUILTIN_TOOL_NAMES = frozenset(
    {"Bash", "Read", "Write", "Edit", "Glob", "Grep"}
)
DOCKER_WORKSPACE_LOGICAL_ROOT = "/workspace"

#: 容器标签：技能挂载的「目录版本身份」（技能ID + 目录 inode 的哈希）。
#: Docker 侧仅为前向兼容 / 可观测元数据（当前 ``create_or_replace`` 对已存在容器
#: 恒判不一致、每次删旧重建，并不依赖此标签）；K8s 侧的真正判据是同一身份拼进
#: Pod 挂载签名标签（``public_skills_identity``）。
SANDBOX_SKILLS_MOUNT_IDENTITY_LABEL = "nanzi.ai/skills-mount-identity"
#: 容器标签：团队只读挂载集合的签名（``TeamMountPlan.signature``）。
#: 与 ``SANDBOX_SKILLS_MOUNT_IDENTITY_LABEL`` 同性质：**前向兼容 / 可观测元数据**，
#: 当前没有读取方。真正的换容器判据是身份令牌里的 ``-t<hash>`` 后缀（缓存键、容器名、
#: 只读入口的完整令牌比对都跟着它走），不要指望这个标签拦住任何东西。
SANDBOX_TEAM_MOUNT_IDENTITY_LABEL = "nanzi.ai/team-mount-identity"
#: 容器内团队只读挂载根（用 tmpfs 遮罩，不落盘）。挂在用户工作区下而不是另起顶层，
#: 是为了让模型看到的路径和它的「家」在一起，且与技能直挂的既有做法一致。
DOCKER_WORKSPACE_TEAM_PATH = TEAM_MOUNT_CONTAINER_ROOT
#: 用 tmpfs 遮罩团队挂载根时的选项：空目录即可，够放每空间的挂载点。
DOCKER_SANDBOX_TEAM_TMPFS_OPTIONS = "size=4m"
DOCKER_WORKSPACE_FILE_TOOL_NAMES = frozenset(
    WORKSPACE_BUILTIN_TOOL_NAMES - {"Bash"}
)
WORKSPACE_PROMPT_TOOL_NAMES = WORKSPACE_BUILTIN_TOOL_NAMES

_workspace_cache: dict[str, Any] = {}
_docker_workspace_cache: dict[str, Any] = {}
_docker_workspace_refcounts: dict[str, int] = {}
_docker_workspace_locks: dict[str, asyncio.Lock] = {}
_docker_workspace_last_used: dict[str, float] = {}
#: 最近一次确认「容器确实还在」的探测时间（monotonic），见
#: :data:`DOCKER_WORKSPACE_ALIVE_PROBE_TTL_SECONDS`。
_docker_workspace_verified_at: dict[str, float] = {}
#: 「技能快照过期 → 逐出并重建」的串行化锁（键即沙箱缓存键）：同一台沙箱被多个
#: 并发请求同时判定过期时，只允许第一个真正逐出，其余在锁内双检后复用重建结果。
_sandbox_rebuild_locks: dict[str, asyncio.Lock] = {}
_k8s_workspace_cache: dict[str, Any] = {}
_k8s_workspace_refcounts: dict[str, int] = {}
_k8s_workspace_locks: dict[str, asyncio.Lock] = {}
_k8s_workspace_last_used: dict[str, float] = {}
#: 最近一次确认「K8s 沙箱 Pod 确实还在运行」的探测时间（monotonic），见
#: :data:`K8S_WORKSPACE_ALIVE_PROBE_TTL_SECONDS`。
_k8s_workspace_verified_at: dict[str, float] = {}
_k8s_workspace_reaper_task: asyncio.Task[None] | None = None
_workspace_sandbox_refs: dict[str, str] = {}
#: 未命中的工作区准备按 cache_key 单飞（见 :func:`_await_workspace_build`）：preflight
#: 预热与构建段会打到同一个键上，同一份工作只该干一次。
_workspace_inflight: dict[str, asyncio.Task[Any]] = {}
#: 单飞表里正在跑的那次构建是否为惰性调用（cache_key -> lazy_sandbox）。
#: 只有当 inflight 是「eager 真建容器」时，后到的 lazy 调用才走快速路径；
#: 若 inflight 本身就是 lazy（如 preflight 预热），后到的 lazy 调用应直接单飞复用。
_workspace_inflight_is_lazy: dict[str, bool] = {}
#: 最近一次构建的分段测量（cache_key → :class:`WorkspacePrepareTrace`）。
#: 只用于展示与日志，不参与任何判断。
_workspace_prepare_traces: dict[str, "WorkspacePrepareTrace"] = {}
_docker_workspace_reaper_task: asyncio.Task[None] | None = None
#: 用户级（``<root>/<user_key>``）宿主机准备锁：见 :func:`_sandbox_host_prepare_lock`。
_sandbox_host_prepare_locks: dict[str, asyncio.Lock] = {}
#: 直挂模式（方案 A）下活跃沙箱创建时记录的公共技能指纹（cache_key -> fingerprint）。
#: 仅保存在内存（不再写宿主机 ``sandbox/.public_skills_fingerprint-*``），进程重启后
#: 缓存清空本来就会重建容器，因此内存态与沙箱缓存生命周期严格一致。
_sandbox_direct_skills_fingerprints: dict[str, str] = {}
#: 直挂模式下「建容器时各公共技能目录的 st_ino」（cache_key -> {skill_id: inode}）。
#: 用途是**区分两种"同令牌技能快照过期"**，供日志与排查：
#: ① 只改了文件内容（inode 不变）——旧容器里仍能读到旧内容，任务不受影响；
#: ② 目录被整体替换或删除（发布新版本走 ``os.replace``、下架走 ``rmtree``）——只读
#:    bind mount 绑定的是旧 inode，容器里那份挂载已变成空目录，且同名重建也看不到新
#:    内容，只有重建容器才能恢复。②在"不打断进行中任务"的约束下无法当场重建（同名
#:    ``create_or_replace`` 会 stop+delete 同名容器，等于强杀），因此只如实记录日志，
#:    等任务结束后的下一次取用再重建。
_sandbox_direct_skill_inodes: dict[str, dict[str, int]] = {}
#: 正在执行 Bash / 脚本 / 终端命令的沙箱活跃任务计数（cache_key -> 进行中任务数）。
#: 技能变更触发缓存摘除时，若该沙箱仍有正在运行的任务，绝不强杀容器，而是登记到
#: ``_sandbox_deferred_close`` 等最后一个活跃任务结束后自动关闭。
_sandbox_active_exec_counts: dict[str, int] = {}
#: 因技能快照过期已从缓存摘除、但因存在活跃任务而延后关闭的沙箱对象列表
#: （cache_key -> (enqueued_at_monotonic, reason, objects)）。
_sandbox_deferred_close: dict[str, tuple[float, str, list[Any]]] = {}
#: 终端/状态兜底查询会话所属智能体技能范围的短 TTL 缓存（conv_id -> (ts, (skills_custom, skills))），
#: 避免前端每 2 秒轮询 status 时高频查库。
_terminal_skills_scope_cache: dict[str, tuple[float, tuple[bool, list[str]]]] = {}
_TERMINAL_SKILLS_SCOPE_CACHE_TTL_SECONDS = 15.0
_TERMINAL_SKILLS_SCOPE_CACHE_MAX_ENTRIES = 256
#: DooD 容器自检缓存：容器内挂载路径（如 ``/app/data/skills``）-> ``(宿主机源路径, 过期时间)``。
#: 命中有效源路径时过期时间为 ``None``（容器挂载运行期不变）；探测失败或未命中时写入短 TTL
#: 负缓存，避免启动早期 Docker daemon 抖动导致整进程永久回退 ``.seed``。
_docker_self_mount_source_cache: dict[str, tuple[str | None, float | None]] = {}
DOCKER_SELF_MOUNT_NEGATIVE_CACHE_TTL_SECONDS = 60.0


#: 工作区准备分段测量的子阶段名 → 摘要里的展示名（顺序即摘要顺序）。
_WORKSPACE_TRACE_STAGE_LABELS: dict[str, str] = {
    "config": "配置与会话目录",
    # 权限禁用集合与技能扫描都会改变 skill_paths，但开销来源完全不同：前者是一次
    # 权限查询（Redis 命中后还可能补一次明细聚合，未命中直接走 DB），后者是逐个目录
    # 读 SKILL.md 的纯磁盘 IO。合成一格时「15s」无法判断该优化谁，故拆开测。
    "forbidden": "权限禁用集合",
    "skills": "技能发现",
    "sandbox": "沙箱获取",
    "preseed": "技能快照播种",
    "session": "会话工作区初始化",
}
#: 摘要里 notes 的展示名。
_WORKSPACE_TRACE_NOTE_LABELS: dict[str, str] = {
    "policy": "策略",
    "skills": "技能",
    "sandbox": "沙箱",
}
#: 沙箱获取结果 → 摘要文案。
_WORKSPACE_TRACE_SANDBOX_TEXT: dict[str, str] = {
    "lazy": "待按需拉起",
    "reused": "复用存活沙箱",
    "created": "本轮新建",
    "none": "无（宿主工作区）",
}
#: 超过这个时长就以 WARNING 打一条带分解的日志（首 token 前的静默期要能追）。
_WORKSPACE_PREPARE_SLOW_WARN_MS = 3000.0


@dataclass
class WorkspacePrepareTrace:
    """工作区准备的「花在哪、遇到了什么」的测量结果。

    单独一个对象而不是直接往构建计时器里写，是因为这段准备可能**不是本轮发起的**：
    preflight 预热先跑，本轮构建只是接续同一次工作（见
    :func:`_await_workspace_build`）。子阶段耗时属于那次构建，本轮等待时间可能只有
    几百毫秒，所以两者分开记录，由调用方决定怎么展示——绝不把父阶段墙钟改写成子阶段
    之和，那是在编数据。

    ``Workflow``：由 :func:`get_local_workspace` 内部创建并测量，调用方传入一个空对象
    接收（:meth:`absorb`），随后自行决定怎么用（时间线明细 / 日志 / 卡片 details）。
    """

    #: ``(子阶段名, 毫秒)``，按真实执行顺序。
    stages: list[tuple[str, float]] = field(default_factory=list)
    #: 关键事实：沙箱策略、技能数量、沙箱是本轮新建还是复用。
    notes: dict[str, Any] = field(default_factory=dict)
    #: 那次构建的真实总耗时（毫秒）。
    total_ms: float = 0.0
    #: 本轮是否只是接续了一次已经在跑的构建（预热先发起）。
    joined_inflight: bool = False

    def absorb(self, other: "WorkspacePrepareTrace", *, joined: bool) -> None:
        """拷贝另一次构建的测量结果（``joined`` 标记本轮是否只是接续它）。"""
        self.stages = list(other.stages)
        self.notes = dict(other.notes)
        self.total_ms = other.total_ms
        self.joined_inflight = joined

    def summary(self) -> str:
        """一行中文摘要，给日志与 ``workspace:prepare`` 卡片的 details 用。"""
        parts: list[str] = []
        if self.joined_inflight:
            parts.append(f"接续预热中的构建（该次构建共 {self.total_ms:.0f}ms）")
        for key, value in self.notes.items():
            if value is None or value == "":
                continue
            if key == "sandbox":
                parts.append(
                    f"{_WORKSPACE_TRACE_NOTE_LABELS.get(key, key)}="
                    f"{_WORKSPACE_TRACE_SANDBOX_TEXT.get(str(value), value)}"
                )
                continue
            parts.append(f"{_WORKSPACE_TRACE_NOTE_LABELS.get(key, key)}={value}")
        slowest = max(self.stages, key=lambda item: item[1], default=None)
        if slowest is not None and self.total_ms >= 1000.0:
            parts.append(
                f"最慢：{_WORKSPACE_TRACE_STAGE_LABELS.get(slowest[0], slowest[0])} "
                f"{slowest[1]:.0f}ms"
            )
        return "；".join(parts)


def _sandbox_host_prepare_lock(host_workdir: str) -> asyncio.Lock:
    """取该用户工作区的「宿主机准备」锁（键即 ``<root>/<user_key>``）。

    细粒度的缓存键锁只保证「同一技能集合不会被并发建两次」，但同一用户的**多个技能
    集合**会并发读写同一份宿主目录：个人技能源、公共文档目录、以及历史单份布局的一次性
    迁移（``os.rename``）。两个协程同时判断「历史目录还在、没有兄弟目录」再各自 rename，
    就会有一个撞 FileNotFoundError（虽有兜底，但语义靠运气）。这里把这段准备动作串起来。

    只覆盖**同步的目录准备**（不含 await），因此不可能自我重入死锁；构建容器/ Pod 的
    长耗时部分仍在各自的缓存键锁里并行执行。
    """
    key = os.path.abspath(host_workdir)
    lock = _sandbox_host_prepare_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _sandbox_host_prepare_locks[key] = lock
    return lock


def _sandbox_rebuild_lock(sandbox_cache_key: str) -> asyncio.Lock:
    """取该沙箱的「核对指纹 → 逐出 → 重建」串行锁。

    与 ``_docker_workspace_locks`` 分工不同：那把握住「同一技能集合不会被并发建两次」，
    这把握住「判过期之后只逐出一次」。两把锁获取顺序固定（先 rebuild、后 workspace），
    不会成环；构建容器的长耗时部分在 workspace 锁里，不在 rebuild 锁里。
    """
    lock = _sandbox_rebuild_locks.get(sandbox_cache_key)
    if lock is None:
        lock = asyncio.Lock()
        _sandbox_rebuild_locks[sandbox_cache_key] = lock
    return lock


DOCKER_WORKSPACE_INIT_RETRY_DELAY_SECONDS = 0.5
#: 缓存命中的沙箱多久做一次「容器真的还在吗」的轻量探测（秒）。
#:
#: AgentScope 的 ``is_alive`` 只是普通布尔属性，只在 ``initialize()`` / ``close()``
#: 时改写：容器被 ``docker rm``、daemon prune、OOM 或**别的实例** ``create_or_replace``
#: 掉之后它仍是 True，平台于是把 404 ``No such container`` 一直抛给工具层，且永不自愈
#: （代理只在「沙箱对象为 None」时才重建）。每次命中都调 Docker 又会把热路径变成一次
#: RPC，所以按 TTL 摊薄：正常路径每 30 秒最多一次 ``container.show()``，换来
#: 「容器没了最多 30 秒内被发现、并就地重建」。
DOCKER_WORKSPACE_ALIVE_PROBE_TTL_SECONDS = 30.0
#: 单次存活探测的超时（秒）。探测发生在 ``cache_key`` 锁内，daemon 卡住时不能让它
#: 把该沙箱上所有请求一起拖死：超时按「还活着」处理，宁可多跑一盘 404 也不锁死。
DOCKER_WORKSPACE_ALIVE_PROBE_TIMEOUT_SECONDS = 5.0
#: K8s 缓存命中沙箱的存活探测 TTL 与单次探测超时（与 Docker 侧同口径）。
K8S_WORKSPACE_ALIVE_PROBE_TTL_SECONDS = 30.0
K8S_WORKSPACE_ALIVE_PROBE_TIMEOUT_SECONDS = 5.0
#: 进程优雅退出（shutdown）时并发关闭单个沙箱的超时上限（秒）。
#: ``docker stop`` 默认只给 10 秒宽限期，Linux 下单个 Docker 容器 close() 还要
#: 执行 ``chown -R``（最长 10s），串行关闭极易被 SIGKILL 打断并遗留孤儿容器。
SANDBOX_SHUTDOWN_CLOSE_TIMEOUT_SECONDS = 8.0
K8S_WORKSPACE_IDLE_SECONDS = 900.0
K8S_WORKSPACE_REAPER_INTERVAL_SECONDS = 60.0

#: 沙箱空闲回收可配置：分钟（docker/k8s 共用）。默认 15 分钟，对应上方 900s。
SANDBOX_IDLE_TIME_KEY = "sandbox_idle_time"
SANDBOX_IDLE_TIME_DEFAULT_MINUTES = 15


async def resolve_effective_sandbox_idle_seconds(*, default_seconds: float) -> float:
    """读取 ``sandbox_idle_time``（分钟）并换算为秒；非法/未配置时回退到默认秒。

    这是「沙箱空闲多久被回收」的**唯一真相来源**：回收器、执行期心跳与前端浮标文案
    都必须经过它，避免展示口径与实际回收口径漂移（历史上浮标把 30 分钟写死在组件里，
    管理台改成 15 分钟后界面仍在说 30m）。
    """
    from app.services.config_service import ConfigService

    try:
        raw = await ConfigService.get(
            SANDBOX_IDLE_TIME_KEY,
            str(SANDBOX_IDLE_TIME_DEFAULT_MINUTES),
        )
        minutes = float(str(raw or "0").strip())
        if minutes > 0:
            return minutes * 60.0
    except (TypeError, ValueError):
        pass
    return float(default_seconds)


#: 兼容既有引用（历史测试与调用点仍按旧名访问）；新代码请用公共名。
_effective_sandbox_idle_seconds = resolve_effective_sandbox_idle_seconds


class DockerSandboxUnavailableError(SandboxUnavailableError):
    """Docker 沙箱未能初始化，调用方不得回退到宿主 Bash。"""

    def __init__(
        self,
        message: str,
        *,
        policy: str = "docker",
        reason_code: str = "docker_workspace_start_failed",
        user_message: str | None = None,
    ) -> None:
        super().__init__(
            message,
            policy=policy,
            reason_code=reason_code,
            user_message=user_message
            or "Docker 沙箱不可用，Bash 未执行。请检查 Docker daemon、镜像和权限。",
        )


class K8sTeamMountDegraded(RuntimeError):
    """团队只读挂载在**本机**不可用，需要上层去掉团队目录重建。

    触发面：subPath 在 PVC 里不存在（Pod 卡 MountVolume.SetUp）、展开为空、
    带团队规格初始化失败。异常由 :func:`_policy_k8s_workspace` 抛出，交给
    **拥有 cache_key 的** :func:`_acquire_k8s_workspace` 降级重试——只有它能同时把
    团队签名从 ``cache_key`` 与 Pod 名里去干净。若在 ``_policy_k8s_workspace`` 里
    自行重试，只能改一半（键带签名、名字不带，或反之），必然留下
    「名字说挂了、容器里零挂载」的幽灵沙箱。
    """

    def __init__(self, message: str, *, signature: str = "") -> None:
        super().__init__(message)
        self.signature = signature


def _docker_init_reason_code(exc: BaseException) -> str:
    """把 Docker 初始化异常归一为前端/API 可识别的稳定错误码。"""
    text = str(exc).lower()
    if isinstance(exc, (ConnectionError, TimeoutError, asyncio.TimeoutError)):
        return "docker_daemon_unavailable"
    if isinstance(exc, PermissionError) or any(
        marker in text
        for marker in (
            "permission denied",
            "access denied",
            "unauthorized",
            "docker socket",
        )
    ):
        return "docker_daemon_unavailable"
    if any(
        marker in text
        for marker in (
            "no such image",
            "image not found",
            "manifest unknown",
            "pull access denied",
        )
    ):
        return "docker_image_unavailable"
    return "docker_workspace_start_failed"


def _docker_init_is_retryable(exc: BaseException) -> bool:
    """只重试连接瞬断和容器创建竞争，不重试权限/镜像/配置错误。"""
    if isinstance(exc, (ConnectionError, TimeoutError, asyncio.TimeoutError)):
        return True
    text = str(exc).lower()
    return "connection reset" in text or "container is already in use" in text


WORKSPACE_USER_KEY_SEP = "__"
USER_DOCS_DIR_NAME = "docs"
USER_SESSIONS_DIR_NAME = "sessions"
DOCKER_SANDBOX_DIR_NAME = "sandbox"
DOCKER_PUBLIC_DIR_NAME = "public"
DOCKER_WORKSPACE_SKILLS_PATH = "/workspace/skills"
DOCKER_WORKSPACE_PERSONAL_SKILLS_PATH = "/workspace/personal-skills"
DOCKER_WORKSPACE_PUBLIC_DOCS_PATH = "/workspace/public/docs"
DockerMountMapping = tuple[str, str | None, str]
DOCKER_CONTAINER_ONLY_PATH_PREFIXES = ("/tmp", "/proc", "/sys", "/dev", "/root")


def _stable_key_part(value: str, fallback_prefix: str) -> str:
    """清洗后一个合法字符都不剩时的**稳定**占位名：``<prefix>_<sha256 前 8 位>``。

    这里绝对不能退回 ``uuid4``。清洗后为空最常见的来源是**纯中文账号名**
    （``re.sub`` 把「张三」整段抹成空串），而 user_key 是要落盘、拼进容器/Pod
    名、并作为工作区缓存键的身份片段：每次调用给一个新随机值，等于同一个用户
    每开一次会话就换一个新工作区——沙箱缓存永不命中、每次重建容器，会话目录与
    技能副本在磁盘上只增不减，用户自己也看不到上一轮的 docs/uploads，连删除会话
    都会因为路径重算而打空。

    用内容哈希代替随机：同一名字永远得到同一目录，且不把中文写进容器/Pod 名
    （K8s 的 DNS-1123 不允许非 ASCII 字符）。
    """
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]
    return f"{fallback_prefix}_{digest}"


def _clean_key_part(value: str | None, fallback_prefix: str) -> str:
    raw = value or f"{fallback_prefix}_{uuid.uuid4().hex[:12]}"
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", raw).strip("_")
    return cleaned or _stable_key_part(raw, fallback_prefix)


def extract_workspace_identity(
    *,
    user_id: str | int | None = None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> tuple[str | int | None, str | None]:
    """Resolve workspace identity from explicit args or user_info."""
    resolved_user_id = user_id
    resolved_user_name = user_name
    if user_info:
        if resolved_user_id is None:
            resolved_user_id = user_info.get("user_id") or user_info.get("id")
        if not resolved_user_name:
            raw_name = user_info.get("user_name") or user_info.get("username")
            resolved_user_name = str(raw_name).strip() if raw_name else None
    if resolved_user_name:
        resolved_user_name = str(resolved_user_name).strip() or None
    return resolved_user_id, resolved_user_name


def resolve_workspace_user_key(
    *,
    user_id: str | int | None,
    user_name: str | None = None,
) -> str:
    """Build a readable, stable workspace directory key: user_name__user_id."""
    from app.services.ai.conversation_identity import require_user_id

    uid_str = require_user_id(user_id)

    raw_name = (user_name or "").strip()
    if raw_name:
        name_part = _clean_key_part(raw_name, "user")
        id_part = _clean_key_part(uid_str, "user")
        return f"{name_part}{WORKSPACE_USER_KEY_SEP}{id_part}"

    return _clean_key_part(uid_str, "user")


def build_workspace_key(trace_id: str | None, conversation_id: str | None = None) -> str:
    trace_part = _clean_key_part(trace_id, "trace")
    if not conversation_id:
        return trace_part
    return f"{trace_part}__{_clean_key_part(conversation_id, 'conversation')}"


def default_workspace_root() -> str:
    for candidate in ("/app/data/agent_workspaces", "data/agent_workspaces"):
        if candidate == "/app/data/agent_workspaces" and not os.path.exists("/app/data"):
            continue
        return os.path.abspath(candidate)
    return os.path.abspath("data/agent_workspaces")


#: 技能发现的进程内缓存 TTL。
#:
#: 发现一次要 scandir 技能库 + 逐个 SKILL.md 读 8KB 解析 frontmatter，而它在**每次**
#: ``get_local_workspace`` 里都会跑（缓存命中也要跑，因为要拿 ``skill_paths`` 去核对
#: 沙箱里的技能快照）。慢盘上（PVC / 网络盘）这一步实测能到 7 秒级，且每轮对话要走
#: 两次（preflight 预热 + 构建段）。
#:
#: 取 60 秒：人的打字间隔通常远超 5 秒，TTL 太短等于每轮都 miss（只省下同一轮里
#: preflight + 构建段两次调用中的一次）。技能集合的三条变化路径都已覆盖：
#: 增删技能目录走目录 mtime（参与缓存键，立即失效）、启停走
#: :func:`invalidate_skill_discovery_cache`（写入口主动清）、编辑 SKILL.md 的平台与
#: 个人两个端点也接了失效钩子。所以这个 TTL 只兜底「绕过平台直接改文件」的极端情况。
_SKILL_DISCOVERY_TTL_SECONDS = 60.0

_skill_discovery_cache: dict[tuple[Any, ...], tuple[float, list[str]]] = {}
_skill_discovery_lock = threading.Lock()
_skill_discovery_hits = 0
_skill_discovery_misses = 0


def invalidate_skill_discovery_cache(*, reason: str = "") -> None:
    """技能库被写过之后调用：下一次发现必须重新扫盘。

    没有它，禁用/启用技能后最多要等一个 TTL 才进沙箱——权限改动不该有这种延迟，
    所以 ``toggle_skill_enabled_in_file`` 这类写入口会主动清一次。
    """
    global _skill_discovery_cache
    with _skill_discovery_lock:
        if _skill_discovery_cache:
            logger.debug(
                "[workspace] 技能发现缓存失效（%s），丢弃 %d 项",
                reason or "未注明原因",
                len(_skill_discovery_cache),
            )
        _skill_discovery_cache = {}


async def invalidate_skill_discovery_cache_globally(*, reason: str = "") -> None:
    """清本进程技能发现缓存，并递增 Redis 版本号通知其他 Worker。

    技能内容/启停/白名单变更只清当前 Worker 的进程内缓存时，另一个 Worker 最多还会
    沿用 60 秒旧集合（禁用技能仍进沙箱）。写入口统一走本函数；别的 Worker 在下一次
    权限读取的 ``sync_skill_access_cache_version`` 中看到版本号前进后，会一并清掉
    技能发现缓存，从而把跨 Worker 陈旧窗口收敛到「下一次工具/会话读取」。
    """
    invalidate_skill_discovery_cache(reason=reason)
    try:
        from app.services.ai.skills.policy import bump_skill_access_cache_version

        await bump_skill_access_cache_version()
    except Exception as exc:  # noqa: BLE001 - Redis 抖动不能阻断主流程
        logger.debug(
            "[workspace] Failed to bump skill discovery cache version (%s): %s",
            reason,
            exc,
        )


def schedule_skill_discovery_cache_global_invalidation(*, reason: str = "") -> None:
    """同步写入口使用的跨 Worker 技能发现缓存失效桥接。

    立即清空当前进程发现缓存；若当前线程存在运行中的事件循环，则顺手调度异步任务
    递增 Redis 版本号，让其它 Worker 也能立即感知变更；纯同步上下文（如单测）无事件循环时
    静默降级为本进程清理，绝不抛异常阻断主流程。
    """
    invalidate_skill_discovery_cache(reason=reason)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    try:
        from app.services.ai.skills.policy import bump_skill_access_cache_version

        loop.create_task(bump_skill_access_cache_version())
    except Exception as exc:  # noqa: BLE001
        logger.debug(
            "[workspace] Failed to schedule skill discovery cache version bump (%s): %s",
            reason,
            exc,
        )


def skill_discovery_cache_stats() -> dict[str, int]:
    """命中率快照：排查「技能发现为什么慢」时比日志好使。"""
    with _skill_discovery_lock:
        return {
            "hits": _skill_discovery_hits,
            "misses": _skill_discovery_misses,
            "entries": len(_skill_discovery_cache),
        }


def _dir_mtime_ns(path: str | None) -> int:
    """目录 mtime（纳秒）；取不到按 0。

    增删技能目录会改父目录 mtime，所以它进缓存键就等于「增删即失效」，
    不必依赖写入口逐个记得清缓存。内容修改不动目录 mtime，由 TTL 与显式失效兜。
    """
    if not path:
        return 0
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return 0


def _skill_discovery_key(
    *,
    skills_root: str,
    personal_dir: str | None,
    skills_custom: bool,
    allowlist: set[str] | None,
    forbidden: set[str],
) -> tuple[Any, ...]:
    # 白名单/禁用集都参与键：同一进程里不同智能体的技能范围不同，缓存不能串。
    return (
        os.path.abspath(skills_root),
        _dir_mtime_ns(skills_root),
        personal_dir or "",
        _dir_mtime_ns(personal_dir),
        bool(skills_custom),
        tuple(sorted(allowlist or ())),
        tuple(sorted(forbidden)),
    )


def discover_platform_skill_paths(
    user_info: dict[str, Any] | None = None,
    *,
    skills_custom: bool = False,
    allowed_global_skills: list[str] | None = None,
    forbidden_skill_ids: list[str] | None = None,
) -> list[str]:
    """Collect skill directories: global platform skills + user personal skills.

    When skills_custom is True, only allowlisted global skill ids are included;
    personal skills are always appended (if enabled).

    forbidden_skill_ids 是权限侧的禁用集合：同样只作用于全局技能，个人技能不受影响。

    结果带一个短 TTL 的进程内缓存（见 ``_SKILL_DISCOVERY_TTL_SECONDS``）：这个函数在
    每次 ``get_local_workspace`` 都会被执行，慢盘上一次就要数秒。
    """
    global _skill_discovery_hits, _skill_discovery_misses

    try:
        from app.core.config import settings

        skills_root = getattr(settings, "SKILLS_DIR", None)
    except Exception:
        return []
    if not skills_root or not os.path.isdir(skills_root):
        return []

    forbidden: set[str] = {
        str(s).strip() for s in (forbidden_skill_ids or []) if str(s).strip()
    }

    allowlist: set[str] | None = None
    if skills_custom:
        allowlist = {str(s).strip() for s in (allowed_global_skills or []) if str(s).strip()}

    # 个人技能目录是纯路径推导（不读盘），提前算出来参与缓存键。
    personal_dir: str | None = None
    if user_info:
        try:
            from app.services.ai.skill_resolver import get_user_personal_skills_dir

            personal_dir = get_user_personal_skills_dir(user_info) or None
        except Exception as exc:  # noqa: BLE001
            logger.debug("[workspace] Failed to resolve personal skills dir: %s", exc)
            personal_dir = None

    cache_key = _skill_discovery_key(
        skills_root=skills_root,
        personal_dir=personal_dir,
        skills_custom=skills_custom,
        allowlist=allowlist,
        forbidden=forbidden,
    )
    now = time.monotonic()
    with _skill_discovery_lock:
        cached = _skill_discovery_cache.get(cache_key)
        if cached is not None and now - cached[0] < _SKILL_DISCOVERY_TTL_SECONDS:
            _skill_discovery_hits += 1
            # 拷贝一份再返回：调用方（沙箱快照核对、提示词拼装）可能就地改这个列表，
            # 缓存里那份不能被带着变。
            return list(cached[1])
        _skill_discovery_misses += 1

    paths = _scan_skill_paths(
        skills_root=skills_root,
        personal_dir=personal_dir,
        allowlist=allowlist,
        forbidden=forbidden,
    )

    with _skill_discovery_lock:
        _skill_discovery_cache[cache_key] = (now, list(paths))
    return paths


def _scan_skill_paths(
    *,
    skills_root: str,
    personal_dir: str | None,
    allowlist: set[str] | None,
    forbidden: set[str],
) -> list[str]:
    """真正的扫盘逻辑：与加缓存前逐行一致，单独拆出来便于缓存层包在外面。"""
    paths: list[str] = []
    from app.utils.skill_metadata import is_skill_enabled, parse_skill_frontmatter

    # 用 scandir 而不是 listdir + isdir：目录项类型由 readdir 的 d_type 直接给出，
    # 省掉「每个条目一次 stat」。技能库上千条时这一项就是秒级差距（网络盘/同步盘上
    # 单次 stat 可达毫秒量级）。白名单/禁用过滤放在读 SKILL.md 之前——只有真正入选的
    # 技能才需要 open + 解析 frontmatter。
    try:
        with os.scandir(skills_root) as scan:
            entries = sorted(scan, key=lambda item: item.name)
    except OSError as exc:
        logger.warning("[workspace] Failed to scan skills root %s: %s", skills_root, exc)
        return []

    for entry in entries:
        if not entry.is_dir():
            continue
        name = entry.name
        # 以 ``.`` 开头的目录一律不算技能：与 ``platform_skill_id_set`` /
        # ``_extract_public_skill_entries`` / ``validate_skill_id`` 白名单同口径
        # （通过平台 API 建不出这种 ID）。它们只可能是两类东西，都不该进技能集合：
        # ① ``materialize_snapshot`` 发布过程中的临时目录（``mkdtemp(prefix=".<id>-")``
        #    直接建在 SKILLS_DIR 下）与备份目录，扫到会让令牌抖动、技能列表冒出幽灵项；
        # ② 手工拷进技能库的隐藏目录。
        if name.startswith("."):
            continue
        # 白名单是精确 ID 边界（允许 Foo/foo 并存的 Linux 目录）；历史 forbidden
        # 权限表可能有大小写脏数据，只有禁用集合做 casefold 兼容。
        if allowlist is not None and name not in allowlist:
            continue
        if name.casefold() in {str(s).casefold() for s in forbidden}:
            continue
        skill_md = os.path.join(entry.path, "SKILL.md")
        if not os.path.isfile(skill_md):
            continue
        # 过滤禁用的技能
        meta = parse_skill_frontmatter(name, skill_md)
        if not is_skill_enabled(meta):
            continue
        paths.append(os.path.abspath(entry.path))

    # 追加用户个人技能路径
    if personal_dir and os.path.isdir(personal_dir):
        try:
            # 个人技能源需兼容历史遗留的 .seed 布局：否则这些技能不会进入
            # skill_paths，AgentScope 既不会预铺、也不会把它们注入模型上下文
            # （比"列表为空"更严重——模型会以为自己没有这个技能）。
            from app.services.ai.skill_resolver import iter_personal_skill_dirs

            for entry, skill_dir in iter_personal_skill_dirs(personal_dir):
                skill_md = os.path.join(skill_dir, "SKILL.md")
                if not os.path.isfile(skill_md):
                    continue
                meta = parse_skill_frontmatter(entry, skill_md)
                if not is_skill_enabled(meta):
                    continue
                abs_path = os.path.abspath(skill_dir)
                if abs_path not in paths:
                    paths.append(abs_path)
        except Exception as exc:
            logger.debug("[workspace] Failed to load personal skill paths: %s", exc)

    return paths


#: 后台配置的 ``agentscope_workspace_root`` 绝不能**恰好等于**的系统目录。
#:
#: 拦的不是"越权读写"（那由 ``fs_access`` 负责），而是"工作区根本身就选在系统目录"：
#: 一旦踩中，技能播种与会话目录会直接写进 ``/`` 或 ``/etc``，空闲回收还会对着系统
#: 目录做 rmtree。``/app`` 只在这里拦——它的子孙（容器内默认的
#: ``/app/data/agent_workspaces``）是合法值。
_PROTECTED_WORKSPACE_ROOT_EXACT = frozenset(
    {
        "/",
        "/Applications",
        "/Library",
        "/System",
        "/Users",
        "/app",
        "/bin",
        "/boot",
        "/data",
        "/dev",
        "/etc",
        "/home",
        "/lib",
        "/lib64",
        "/media",
        "/mnt",
        "/opt",
        "/private",
        "/proc",
        "/root",
        "/run",
        "/sbin",
        "/srv",
        "/sys",
        "/tmp",
        "/usr",
        "/var",
        "/workspace",
    }
)

#: 绝不允许工作区根落在其**内部**的系统目录（比上面更严：子孙也不许）。
#:
#: ``/var`` 与 ``/private`` 刻意只出现在上面的 exact 名单里：macOS 的 ``/tmp``、
#: ``/var/folders`` 经 realpath 解析后都在 ``/private`` 下，若列为前缀会把测试临时
#: 目录、正常部署路径一并误杀。
_PROTECTED_WORKSPACE_ROOT_PREFIXES = (
    "/Applications",
    "/Library",
    "/System",
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/lib",
    "/lib64",
    "/proc",
    "/root",
    "/sbin",
    "/sys",
    "/usr",
)


def _repository_root_dir() -> str:
    """平台代码根目录（``workspace.py`` 往上 5 层到仓库根）。"""
    return os.path.abspath(os.path.join(os.path.dirname(__file__), *[os.pardir] * 5))


#: 已经就"配置值非法"告警过的原始值。
#:
#: ``resolve_workspace_root()`` 在每次构建会话工作区时都会被调用，若配置一直非法，
#: 逐次打 error 日志会把日志刷满。这里只对**第一次**见到的非法值告警；集合本身有
#: 上限，避免长期运行下无限增长。
_WARNED_BAD_WORKSPACE_ROOTS: set[str] = set()
_WARNED_BAD_WORKSPACE_ROOTS_LIMIT = 16


def workspace_root_config_error(raw: Any) -> str | None:
    """校验后台配置的工作区根，返回错误原因；合法时返回 ``None``。

    历史实现是 ``os.path.abspath(str(raw))`` 照单全收，于是：

    * 配成相对路径 ``20`` 得到 ``<cwd>/20``——单测把 ``ConfigService.get`` 一刀切
      成返回 ``"20"`` 时，技能快照就被 copytree 进了仓库根（仓库根 ``./20/admin__1/``
      就是这么来的）；
    * 配成 ``/`` 得到根目录，后续 ``makedirs`` / 写入直接落到宿主根。

    这类值必须忽略并回退 ``default_workspace_root()``，绝不能"照配执行"。
    """
    text = str(raw or "").strip()
    if not text:
        return "空值"
    if any(char in text for char in ("\n", "\r", "\t", "\0")):
        return "包含控制字符或换行"
    if not os.path.isabs(text):
        return "不是绝对路径"
    # 同时看"字面规范路径"与"解引用软链接后的路径"：前者给出可读的拒绝理由
    # （`/etc` 不会被 macOS 解析成 `/private/etc` 而误导管理员），后者防软链接绕过。
    literal = os.path.normpath(os.path.abspath(text))
    resolved = os.path.normpath(os.path.realpath(text))
    for candidate in (literal, resolved):
        if candidate in _PROTECTED_WORKSPACE_ROOT_EXACT:
            return "指向系统敏感目录"
        for prefix in _PROTECTED_WORKSPACE_ROOT_PREFIXES:
            if candidate == prefix or candidate.startswith(prefix + os.sep):
                return f"位于系统目录 {prefix} 下"
    repository_root = os.path.normpath(os.path.realpath(_repository_root_dir()))
    for candidate in {literal, resolved}:
        if candidate == repository_root:
            return "指向平台代码根目录"
        if repository_root.startswith(candidate + os.sep):
            return "是平台代码根目录的上级目录"
    if len([part for part in literal.split(os.sep) if part]) < 2:
        return "层级过浅"
    return None


async def resolve_workspace_root(*, ensure_exists: bool = True) -> str:
    try:
        from app.services.config_service import ConfigService

        raw = await ConfigService.get("agentscope_workspace_root")
        if raw:
            # 先校验再 abspath：非法值（相对路径、系统根、代码根）一律回退默认根。
            config_error = workspace_root_config_error(raw)
            if config_error:
                if str(raw) not in _WARNED_BAD_WORKSPACE_ROOTS:
                    if len(_WARNED_BAD_WORKSPACE_ROOTS) >= _WARNED_BAD_WORKSPACE_ROOTS_LIMIT:
                        _WARNED_BAD_WORKSPACE_ROOTS.clear()
                    _WARNED_BAD_WORKSPACE_ROOTS.add(str(raw))
                    logger.error(
                        "[workspace] 忽略非法的 agentscope_workspace_root=%r（%s），"
                        "回退默认工作区根 %s。请在系统配置中填写部署时真实存在的绝对路径。",
                        raw,
                        config_error,
                        default_workspace_root(),
                    )
                raw = None
        if raw:
            configured = os.path.abspath(str(raw))
            # 个人技能源由 default_workspace_root() 拼接（不读该配置），二者不一致时
            # 沙箱工作区与个人技能目录会指向不同位置 → 技能列表为空、写入写到别处。
            fallback_root = default_workspace_root()
            if configured != fallback_root:
                logger.warning(
                    "[workspace] agentscope_workspace_root=%s 与个人技能源所用的默认工作区根 %s "
                    "不一致：沙箱工作区会用配置值，而个人技能仍按默认根拼接，可能导致个人技能列表为空。"
                    "生产环境请勿修改该配置，除非同时迁移 agent_workspaces 目录。",
                    configured,
                    fallback_root,
                )
            return configured
    except Exception as exc:
        logger.warning("[workspace] Failed to load agentscope_workspace_root: %s", exc)
    root = default_workspace_root()
    if ensure_exists:
        os.makedirs(root, exist_ok=True)
    return root


def resolve_user_sessions_dir(
    *,
    root: str,
    user_id: str | int | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> str:
    """用户级会话目录容器：agent_workspaces/{user_key}/sessions。"""
    resolved_user_id, resolved_user_name = extract_workspace_identity(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    uid = resolve_workspace_user_key(
        user_id=resolved_user_id,
        user_name=resolved_user_name,
    )
    return os.path.join(os.path.abspath(root), uid, USER_SESSIONS_DIR_NAME)


def resolve_legacy_session_workdir(
    *,
    root: str,
    user_id: str | int | None,
    conversation_id: str,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> str:
    """旧版会话目录：agent_workspaces/{user_key}/{conversation_id}（兼容历史数据）。"""
    resolved_user_id, resolved_user_name = extract_workspace_identity(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    uid = resolve_workspace_user_key(
        user_id=resolved_user_id,
        user_name=resolved_user_name,
    )
    cid = _clean_key_part(conversation_id, "conversation")
    return os.path.join(os.path.abspath(root), uid, cid)


def resolve_session_workdir(
    *,
    root: str,
    user_id: str | int | None,
    conversation_id: str,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> str:
    resolved_user_id, resolved_user_name = extract_workspace_identity(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    uid = resolve_workspace_user_key(
        user_id=resolved_user_id,
        user_name=resolved_user_name,
    )
    cid = _clean_key_part(conversation_id, "conversation")
    return os.path.join(os.path.abspath(root), uid, USER_SESSIONS_DIR_NAME, cid)


def resolve_user_docs_dir(
    *,
    root: str,
    user_id: str | int | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> str:
    """用户级文档目录：agent_workspaces/{user_key}/docs（跨会话集中存放 AI 落盘文件）。"""
    resolved_user_id, resolved_user_name = extract_workspace_identity(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    uid = resolve_workspace_user_key(
        user_id=resolved_user_id,
        user_name=resolved_user_name,
    )
    return os.path.join(os.path.abspath(root), uid, USER_DOCS_DIR_NAME)


def resolve_user_workspace_root(
    *,
    root: str,
    user_id: str | int | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> str | None:
    """Return the per-user workspace root when it exists on disk."""
    resolved_user_id, resolved_user_name = extract_workspace_identity(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    user_key = resolve_workspace_user_key(
        user_id=resolved_user_id,
        user_name=resolved_user_name,
    )
    user_root = os.path.normpath(os.path.join(os.path.abspath(root), user_key))
    if os.path.isdir(user_root):
        return user_root
    return None


def _resolve_identity_user_id(user_info: dict | None) -> Any:
    """从原始 ``user_info`` 里取用户主键。

    生产侧 ``current_user_info`` 塞进 contextvar 的是**原始** user_info（键为
    ``user_id`` / ``user_name`` / ``role``），因此键顺序必须包含 ``user_id``——
    此前只找 ``u_id_val`` / ``id``，这个回退实际是死代码，只能靠 agent ctx 兜底。
    """
    info = user_info or {}
    return info.get("u_id_val") or info.get("id") or info.get("user_id") or info.get("uid")



def _hardlink_or_copy2(src: str, dst: str) -> None:
    """copytree ``copy_function``: always a real copy.

    用于沙箱技能副本（``sandbox/skills-<令牌>`` 的分区同步）：副本必须与公共技能源
    断开 inode。早年这里优先 ``os.link``，而硬链接与源技能共享 inode，沙箱内对副本的
    写入会顺着 inode 改到**平台技能源文件**、影响所有用户。只读约定挡不住同 inode 的
    写入，因此改为真实复制（``copy2``，保留 mtime）。
    """
    shutil.copy2(src, dst)


SANDBOX_POLICY_LOCAL = "local"
SANDBOX_POLICY_DOCKER = "docker"
SANDBOX_POLICY_K8S = "k8s"
SANDBOX_POLICY_E2B = "e2b"
SANDBOX_POLICY_SSH = "ssh"
DOCKER_WORKSPACE_IDLE_SECONDS = 15 * 60
#: 「仍有会话持有引用」的沙箱，空闲阈值放宽到这个倍数。
#:
#: 心跳只在**工具执行期**刷新活跃时间（Bash / 终端 / 代码执行），Read / Grep / 长思考
#: 都不刷新，于是「会话还开着、接连读了一批文件」的场景会在阈值整点被当空闲回收，
#: 而回收会连带清掉会话缓存条目、关掉容器——正在跑的那次 Bash 直接吃 404。
#: 放宽一点躲开这类短静默段，同时保留兜底：不删除会话的用户不会把容器一直留到
#: 进程重启（那才是真的泄漏）。
#:
#: 取值演进：4 倍 → 2 倍 → 现在 1.2 倍。
#: - 4 倍时 `sandbox_idle_time` 默认 30 分钟要等 ~2 小时，管理台一屏「119 分钟后空闲
#:   回收」，既看不清真实回收时机，也让长期不用的容器白占宿主机内存；
#: - 2 倍时用户反馈「配置写 30 分钟、实际一小时才收」，体感上是资源迟迟不释放；
#: - 1.2 倍只多给 20%（配置 30 分 → 36 分、默认 15 分 → 18 分），够跨过「连续读文件 /
#:   长思考」这种短静默段，又不会让用户以为配置没生效。心跳覆盖整个工具执行期，
#:   真正在跑长任务时 `last_used` 一直在刷新，本就不依赖这个倍数。
#:
#: 页面口径：浮标与「我的沙箱」都读 `effective_idle_seconds`（已含本倍数），并写出
#: 「阈值 36 分（会话引用 ×1.2）」，所以这里调值不需要同步改前端文案。
DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER = 1.2
DOCKER_WORKSPACE_REAPER_INTERVAL_SECONDS = 60
#: Docker 沙箱 cgroups 上限的默认值（配置项留空时生效）。DooD 部署下沙箱是宿主机上
#: 与平台平级的兄弟容器，不设限时一次内存爆破或 fork bomb 会把整台宿主机（含平台
#: 进程、MySQL、Redis）打进 OOM；这几个默认值要「够日常 pip/uv 构建用，又挡得住
#: 打满整机」。配置项填 0 表示该维度显式不限制。
DOCKER_SANDBOX_DEFAULT_MEMORY_MB = 2048
DOCKER_SANDBOX_DEFAULT_CPU_CORES = 2
DOCKER_SANDBOX_DEFAULT_PIDS_LIMIT = 512
#: 三个上限对应的系统配置键（category=sandbox，管理台可见可改）。
DOCKER_SANDBOX_MEMORY_LIMIT_KEY = "sandbox_docker_memory_limit_mb"
DOCKER_SANDBOX_CPU_LIMIT_KEY = "sandbox_docker_cpu_limit"
DOCKER_SANDBOX_PIDS_LIMIT_KEY = "sandbox_docker_pids_limit"
KNOWN_SANDBOX_POLICIES = frozenset(
    {
        SANDBOX_POLICY_LOCAL,
        SANDBOX_POLICY_DOCKER,
        SANDBOX_POLICY_K8S,
        SANDBOX_POLICY_E2B,
        SANDBOX_POLICY_SSH,
    }
)

#: 沙箱策略 → Bash 看到的逻辑工作区根。``local`` 不在表里：它没有逻辑根，
#: Bash 与宿主文件工具共用后端真实路径。
#:
#: - docker / k8s：平台把宿主用户工作区挂到 ``/workspace``；
#: - e2b：AgentScope ``E2BWorkspace`` 的 workdir（``_e2b/_constants.SANDBOX_WORKDIR``），
#:   平台没有覆盖它，所以是 ``/home/user/workspace`` 而不是 ``/workspace``；
#: - ssh：取系统配置 ``sandbox_ssh_remote_workdir``（默认 ``/workspace``），
#:   由 :func:`resolve_sandbox_logical_root` 异步读取。
SANDBOX_POLICY_LOGICAL_ROOTS: dict[str, str] = {
    SANDBOX_POLICY_DOCKER: DOCKER_WORKSPACE_LOGICAL_ROOT,
    SANDBOX_POLICY_K8S: DOCKER_WORKSPACE_LOGICAL_ROOT,
    SANDBOX_POLICY_E2B: "/home/user/workspace",
}

#: 沙箱内技能目录的布局形态（技能根固定是 ``<逻辑根>/skills``）：
#:
#: - ``flat``：直接平铺目录 ``skills/<id>/SKILL.md``（无隐藏的 ``.seed``）。
#:   docker / k8s 采用「容器私有空根（tmpfs / emptyDir）+ 按允许的公共技能逐个只读挂载」
#:   零复制直挂，ssh 采用远端平铺复制；
#: - ``seed``：AgentScope 工作区基类的 ``skills/.seed`` 模板（e2b 云沙箱，以及 docker/k8s
#:   无法映射宿主机/共享 PVC 公共技能源时的回退路径）。
SANDBOX_SKILL_LAYOUTS: dict[str, str] = {
    SANDBOX_POLICY_DOCKER: "flat",
    SANDBOX_POLICY_K8S: "flat",
    SANDBOX_POLICY_E2B: "seed",
    SANDBOX_POLICY_SSH: "flat",
}

#: Docker 直挂模式下 ``/workspace/skills`` 容器私有内存挂载参数：
#: 4MB 仅用于存放 ``/workspace/skills/<skill_id>`` 空挂载点目录项（供 runc 自动建子挂载点），
#: 不存放任何技能文件内容（只读技能文件全部位于宿主机源目录），容器销毁即自动释放。
DOCKER_SANDBOX_SKILLS_TMPFS_OPTIONS = "size=4m"

#: 个人技能**源目录**以只读方式挂进沙箱的策略。e2b / ssh 只把技能复制进
#: ``skills/`` 副本，没有源目录挂载，提示词不能声称 ``/workspace/personal-skills``。
SANDBOX_PERSONAL_SKILLS_MOUNTED_POLICIES = frozenset(
    {SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S}
)

#: 沙箱内技能目录名（对齐 AgentScope ``DEFAULT_SKILLS_DIR``）。
SANDBOX_SKILLS_DIR_NAME = "skills"


def sandbox_policy_is_sandbox(policy: str | None) -> bool:
    """该策略是否真的把 Bash 放进隔离环境。

    与 ``assemble_step._effective_policy_is_sandbox`` / ``agent_service`` 预检同口径
    （local 以外都算沙箱）。历史教训：这里曾只认 docker/k8s，导致 e2b/ssh 被当成
    「Bash 跑在后端」，提示词给出后端技能路径，与真实执行环境相反。
    """
    return str(policy or "").strip().lower() in (
        SANDBOX_POLICY_DOCKER,
        SANDBOX_POLICY_K8S,
        SANDBOX_POLICY_E2B,
        SANDBOX_POLICY_SSH,
    )


def sandbox_skill_layout(policy: str | None) -> str:
    """沙箱内技能目录默认布局；``local`` 与未知策略按 ``seed`` 返回（调用方只在沙箱内使用）。

    注意：Docker / K8s 在无法映射宿主机或共享 PVC 公共技能源时会自动回退到 ``seed``，
    运行时提示词与目录清单应优先调用 :func:`resolve_effective_sandbox_skill_layout` 获取实际布局。
    """
    return SANDBOX_SKILL_LAYOUTS.get(str(policy or "").strip().lower(), "seed")


def _cached_sandbox_skill_layout(
    policy: str,
    *,
    workspace_root: str | None = None,
    user_key: str | None = None,
    conversation_id: str | None = None,
) -> str | None:
    """若当前会话已绑定活跃的真实沙箱实例，直接读取其实例上的实际布局（``flat``/``seed``）。"""
    if policy not in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
        return None
    cache = (
        _docker_workspace_cache
        if policy == SANDBOX_POLICY_DOCKER
        else _k8s_workspace_cache
    )
    if workspace_root and user_key and conversation_id:
        workdir = _conversation_workdir(
            workspace_root, user_key, str(conversation_id).strip()
        )
        prefix = f"{workdir}::"
        suffix = f"::{policy}"
        for ws_key, sandbox_key in list(_workspace_sandbox_refs.items()):
            if (
                isinstance(ws_key, str)
                and ws_key.startswith(prefix)
                and ws_key.endswith(suffix)
            ):
                ws_obj = cache.get(sandbox_key)
                layout = getattr(ws_obj, "_platform_sandbox_skill_layout", None)
                if layout in ("flat", "seed"):
                    return str(layout)
    return None


async def resolve_effective_sandbox_skill_layout(
    policy: str | None,
    *,
    workspace_root: str | None = None,
    user_key: str | None = None,
    conversation_id: str | None = None,
) -> str:
    """解析沙箱内 ``/workspace/skills`` 的**实际**布局（``flat`` 或 ``seed``）。

    解决静态表在回退路径下失真的问题：当 Docker 无法映射宿主机公共技能源、或 K8s
    走独立 PVC / 公共技能不在共享 PVC 根下时，沙箱会自动回退到 ``.seed`` 复制模式；
    本函数与 ``_policy_docker_workspace`` / ``_policy_k8s_workspace`` 同源判定，确保
    提示词与目录清单告诉模型的目录布局永远与容器内真实布局一致。
    """
    normalized = str(policy or "").strip().lower()
    if normalized not in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
        return sandbox_skill_layout(normalized)

    cached_layout = _cached_sandbox_skill_layout(
        normalized,
        workspace_root=workspace_root,
        user_key=user_key,
        conversation_id=conversation_id,
    )
    if cached_layout:
        return cached_layout

    if normalized == SANDBOX_POLICY_DOCKER:
        try:
            host_skills_root = await _resolve_docker_host_skills_root()
        except Exception:  # noqa: BLE001 - 判定失败按保守 seed 处理
            return "seed"
        return "flat" if host_skills_root else "seed"

    # K8s：必须同时满足「公共技能在共享 PVC 根下」且「有效共享 PVC 可用」才走直挂
    if not _resolve_k8s_public_skills_subpath(workspace_root):
        return "seed"
    try:
        from app.services.ai.runtime.agentscope.k8s_workspace import resolve_shared_pvc
        from app.services.config_service import ConfigService

        raw_existing_pvc = str(
            await ConfigService.get("sandbox_k8s_existing_pvc", "") or ""
        ).strip()
        pvc_info = await resolve_shared_pvc(raw_existing_pvc)
        return "flat" if pvc_info.get("pvc") else "seed"
    except Exception:  # noqa: BLE001 - 判定失败按保守 seed 处理
        return "seed"


def sandbox_personal_skills_path(policy: str | None) -> str | None:
    """个人技能源目录在沙箱内的只读挂载点；未挂载（e2b/ssh/local）返回 None。"""
    if str(policy or "").strip().lower() not in SANDBOX_PERSONAL_SKILLS_MOUNTED_POLICIES:
        return None
    return DOCKER_WORKSPACE_PERSONAL_SKILLS_PATH


async def resolve_sandbox_logical_root(
    policy: str | None,
    *,
    config_overrides: Mapping[str, Any] | None = None,
    user_key: str | None = None,
) -> str | None:
    """该策略下 Bash 的逻辑工作区根；``local`` 返回 None（Bash 直接用后端真实路径）。

    提示词、目录清单、工具元数据展示统一走这里，别再各自硬编码 ``/workspace``
    ——e2b 的根是 ``/home/user/workspace``，ssh 的根由管理员配置。
    """
    normalized = str(policy or "").strip().lower()
    if normalized == SANDBOX_POLICY_SSH:
        remote = (
            await _sandbox_config_value(
                "sandbox_ssh_remote_workdir",
                DOCKER_WORKSPACE_LOGICAL_ROOT,
                config_overrides,
            )
        ).strip()
        base = remote or DOCKER_WORKSPACE_LOGICAL_ROOT
        if user_key:
            # SSH 的 Bash cwd/文件读写根已按用户下移；提示词与路径翻译也必须用
            # 同一个用户根，而不是还拿 base 拼 <base>/skills/<user_key>。
            from app.services.ai.runtime.agentscope.workspace_ssh import (
                ssh_user_remote_workdir,
            )

            return ssh_user_remote_workdir(base, str(user_key))
        return base
    return SANDBOX_POLICY_LOGICAL_ROOTS.get(normalized)


def _sandbox_limit_number(raw: str | None, default: float) -> float:
    """解析一个非负数值型上限配置：空/非法 → 回退默认，0 → 显式不限制。

    「空」必须回退默认而不是当成不限制：管理台清空输入框是很常见的误操作，
    把它读成「不限」等于悄悄关掉整台宿主机的保护。
    """
    text = str(raw if raw is not None else "").strip()
    if not text:
        return float(default)
    try:
        value = float(text)
    except (TypeError, ValueError):
        logger.warning(
            "[workspace] 沙箱资源上限配置 %r 不是数字，回退默认值 %s", text, default
        )
        return float(default)
    if value <= 0:
        return 0.0
    return value


async def _resolve_docker_sandbox_resource_limits(
    config_overrides: Mapping[str, Any] | None = None,
) -> dict[str, int]:
    """读出 Docker 沙箱的 cgroups 上限，折算成 ``HostConfig`` 需要的整数。

    返回的键是 ``memory_bytes`` / ``nano_cpus`` / ``pids_limit``；值为 0 的维度
    不下发（保持 Docker 默认的不限制），便于运维按部署规格调整或临时放开。
    """
    memory_mb = _sandbox_limit_number(
        await _sandbox_config_value(
            DOCKER_SANDBOX_MEMORY_LIMIT_KEY,
            str(DOCKER_SANDBOX_DEFAULT_MEMORY_MB),
            config_overrides,
        ),
        DOCKER_SANDBOX_DEFAULT_MEMORY_MB,
    )
    cpu_cores = _sandbox_limit_number(
        await _sandbox_config_value(
            DOCKER_SANDBOX_CPU_LIMIT_KEY,
            str(DOCKER_SANDBOX_DEFAULT_CPU_CORES),
            config_overrides,
        ),
        DOCKER_SANDBOX_DEFAULT_CPU_CORES,
    )
    pids_limit = _sandbox_limit_number(
        await _sandbox_config_value(
            DOCKER_SANDBOX_PIDS_LIMIT_KEY,
            str(DOCKER_SANDBOX_DEFAULT_PIDS_LIMIT),
            config_overrides,
        ),
        DOCKER_SANDBOX_DEFAULT_PIDS_LIMIT,
    )

    limits: dict[str, int] = {}
    if memory_mb:
        # 1MiB = 1024*1024：配置按 MB 填，下发按字节。
        limits["memory_bytes"] = int(memory_mb * 1024 * 1024)
    if cpu_cores:
        limits["nano_cpus"] = int(cpu_cores * 1_000_000_000)
    if pids_limit:
        limits["pids_limit"] = int(pids_limit)
    return limits


def _resolve_docker_sandbox_host_workdir(
    workspace_root: str | None,
    sandbox_user_key: str | None,
) -> str | None:
    """计算下发给宿主机 Docker Daemon 的沙箱挂载真实物理路径。

    当平台部署在 Docker 容器内（DooD 架构）时：
    1. 优先读取环境变量 HOST_DATA_DIR / AGENTSCOPE_WORKSPACE_HOST_ROOT；
    2. 若配置了 HOST_DATA_DIR 且容器内 workspace_root 以 /app/data 开头，
       自动将其映射为宿主机对应的真实物理路径；
    3. 宿主机直跑环境下直接使用 os.path.abspath(workspace_root)。
    """
    if not workspace_root or not sandbox_user_key:
        return None

    abs_root = os.path.abspath(workspace_root)
    host_data_dir = (
        os.getenv("HOST_DATA_DIR", "").strip()
        or os.getenv("AGENTSCOPE_WORKSPACE_HOST_ROOT", "").strip()
    )

    if host_data_dir:
        # 如果容器内根路径以 /app/data 开头（标准 Docker 镜像内工作目录）
        if abs_root.startswith("/app/data"):
            rel_part = os.path.relpath(abs_root, "/app/data")
            if rel_part and rel_part != ".":
                return os.path.join(host_data_dir, rel_part, sandbox_user_key)
            return os.path.join(host_data_dir, sandbox_user_key)
        # 如果 host_data_dir 直接作为宿主机 workspace root
        if not abs_root.startswith(host_data_dir):
            return os.path.join(host_data_dir, sandbox_user_key)

    return os.path.join(abs_root, sandbox_user_key)


def _sandbox_skills_host_workdir(root: str, user_key: str, policy: str) -> str:
    """沙箱技能目录 / 指纹文件所在的**工作区根**（必须与创建侧同一口径）。

    为什么单独抽一个函数：DooD（平台自己跑在容器里）部署下，创建沙箱时下发给 Docker
    Daemon 的挂载源是 ``HOST_DATA_DIR`` 映射后的**宿主机物理路径**
    （:func:`_resolve_docker_sandbox_host_workdir`），技能目录、``.seed`` 与指纹文件全都
    写在那个路径上。核对 / 回收侧若图省事用容器内路径 ``<root>/<user_key>``，读到的就是
    **创建侧从不写的那棵树**：``recorded`` 恒为空 → 核对判「最新」→ 本轮新增的权限治理
    在这类部署上静默失效；GC 反过来还会作用在真实的租户目录上而判据取自影子目录。

    K8s 走 PVC 内的容器路径（subPath 由 Daemon 侧解析），不做宿主机映射。
    """
    if str(policy or "") == SANDBOX_POLICY_K8S:
        return os.path.join(os.path.abspath(root), user_key)
    return (
        _resolve_docker_sandbox_host_workdir(root, user_key)
        or os.path.join(os.path.abspath(root), user_key)
    )


def _sandbox_skills_service_workdir(root: str, user_key: str) -> str:
    """平台进程本地 IO（快照核对 / GC）使用的工作区根。

    DooD 下 :func:`_sandbox_skills_host_workdir` 返回的是下给 Docker daemon 的宿主机
    挂载源（``HOST_DATA_DIR`` 映射后），平台容器未必能直接读；创建侧的技能目录、
    指纹与清理都写在 ``<root>/<user_key>``（容器的 service 路径）。所有平台本地的
    stat/read/rmtree 也必须走这个路径，否则指纹读不到会被误判「最新」、GC 也会对着
    创建侧从不写的影子目录空转。
    """
    return os.path.join(os.path.abspath(root), user_key)


def _personal_skills_dir(host_workdir: str) -> str:
    """Return the canonical personal skills source under a user workspace."""
    return os.path.join(os.path.abspath(host_workdir), "skills")


def _sandbox_skills_dir(host_workdir: str, layout: str | None = None) -> str:
    """Return the Docker-only materialized skills directory.

    This directory intentionally contains the merged public + personal skill
    snapshot used by the sandbox. It must never be used as the personal-skill
    API source.

    ``layout`` = 技能集合令牌：每个技能集合一份独立目录，容器名/Pod 名同源。
    共用一份目录时，两个集合的容器会互相 rmtree 对方的 ``.seed``、互相把半成品
    记成"最新"，而且模型能在 ``.seed`` 里读到不属于自己的技能。缺省（``None``）
    即历史单份布局 ``sandbox/skills``。
    """
    name = "skills" if not layout else f"skills-{layout}"
    return os.path.join(
        os.path.abspath(host_workdir),
        DOCKER_SANDBOX_DIR_NAME,
        name,
    )


def _migrate_legacy_sandbox_skills_dir(host_workdir: str, layout: str | None) -> None:
    """把历史单份布局 ``sandbox/skills`` 整体迁移到带令牌的技能目录。

    分片之前所有技能集合共用 ``sandbox/skills``：里面既有 seed 模板，也有 AgentScope
    已装备的分区（agent 用技能 API **自建**的技能就落在分区里，平台技能库里没有它们）。
    直接改用新目录会让这些自建技能凭空消失，所以在该用户**还没有任何带令牌目录**时，
    把历史目录整体改名过来（``os.rename`` 同一文件系统内是原子的；已在运行的容器按
    inode 持有 bind mount，不受影响）。

    已经存在 ``skills-*`` 兄弟目录时不动历史目录：那可能是另一个技能集合正在用的目录，
    删改它等于破坏别人的沙箱。此时退化为各自使用新目录（另见「历史目录不自动清理」）。
    """
    if not layout:
        return
    legacy = _sandbox_skills_dir(host_workdir)
    target = _sandbox_skills_dir(host_workdir, layout)
    if os.path.exists(target) or not os.path.isdir(legacy):
        return
    parent = os.path.dirname(target)
    try:
        siblings = [name for name in os.listdir(parent) if name.startswith("skills-")]
    except OSError:
        return
    if siblings:
        return
    try:
        os.rename(legacy, target)
    except OSError as exc:  # noqa: BLE001
        logger.warning(
            "[workspace] Failed to migrate legacy skills dir %s -> %s: %s",
            legacy,
            target,
            exc,
        )
        return
    logger.info("[workspace] Migrated legacy sandbox skills dir %s -> %s", legacy, target)


def _sandbox_skill_layout_is_in_use(
    layout: str, host_workdir: str | None = None
) -> bool:
    """该用户是否仍有活跃的 Docker / K8s 沙箱引用这个技能集合令牌。

    必须带 user_key 维度比对：技能令牌由「公共技能集合」派生，不同用户很容易相同
    （都允许全部公共技能时），如果只看 layout，会把别的用户的活跃沙箱误当成本用户
    正在使用，导致本用户的旧目录清理永远跳过。
    """
    expected_user_key = (
        os.path.basename(os.path.normpath(host_workdir)) if host_workdir else None
    )
    for key in list(_docker_workspace_cache) + list(_k8s_workspace_cache):
        parsed = _parse_sandbox_cache_key(key)
        if parsed is None:
            continue
        try:
            if expected_user_key is not None and parsed[1] != expected_user_key:
                continue
            if _strip_team_suffix(parsed[2]) == layout:
                return True
        except Exception:  # noqa: BLE001 - 解析失败时保守按“仍在使用”处理
            return True
    return False


def _sandbox_cleanup_allowed_skill_ids(
    skill_paths: list[str] | None,
    workdir: str | None,
) -> set[str]:
    """本轮仍允许的技能 ID（公共 + 个人），旧布局逐项清理的白名单。

    ``skill_paths`` 在 Docker / K8s 下已经剔除了个人技能（它们经
    ``/workspace/personal-skills`` 只读直挂，不参与沙箱身份）。直接把它当白名单会让
    旧 ``.seed`` 里仍合法的个人技能被当成平台残留删掉；这里用与发现侧相同的口径
    （平铺优先、``.seed`` 回退，判定 ``enabled``）从个人技能源补齐。
    """
    allowed = {
        os.path.basename(os.path.normpath(str(path)))
        for path in (skill_paths or [])
        if str(path or "").strip()
    }
    if not workdir:
        return allowed
    try:
        from app.services.ai.skill_resolver import iter_personal_skill_dirs
        from app.utils.skill_metadata import is_skill_enabled, parse_skill_frontmatter

        for entry, skill_dir in iter_personal_skill_dirs(_personal_skills_dir(workdir)):
            skill_md = os.path.join(skill_dir, "SKILL.md")
            if not os.path.isfile(skill_md):
                continue
            try:
                if not is_skill_enabled(parse_skill_frontmatter(entry, skill_md)):
                    continue
            except Exception:  # noqa: BLE001 - 单个技能元数据坏了不连坐其它技能
                continue
            allowed.add(entry)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] personal skill ids for cleanup unavailable: %s", exc)
    return allowed


def _has_stale_sandbox_skill_layout_candidates(
    host_workdir: str, current_layout: str | None
) -> bool:
    """是否存在值得检查的旧 ``sandbox/skills[-<令牌>]`` 目录（避免无谓扫容器）。"""
    sandbox_parent = os.path.join(os.path.abspath(host_workdir), DOCKER_SANDBOX_DIR_NAME)
    try:
        names = os.listdir(sandbox_parent)
    except OSError:
        return False
    current_name = "skills" if not current_layout else f"skills-{current_layout}"
    return any(
        name != current_name and (name == "skills" or name.startswith("skills-"))
        for name in names
    )


def _cleanup_stale_sandbox_skill_layouts(
    host_workdir: str,
    *,
    current_layout: str | None,
    allowed_skill_ids: set[str] | None,
    externally_in_use_layouts: set[str] | None = None,
    min_age_seconds: float = 0.0,
) -> int:
    """清理不再使用（且无活跃沙箱）的旧 ``sandbox/skills-*`` 里的禁用技能副本。

    ``sandbox/skills-<令牌>`` 是按技能集合分片的物化目录；管理员禁用/下架技能后令牌
    会变，新目录里没有该技能，但旧目录还在用户工作区里（Docker 下整个工作区挂进
    ``/workspace``），模型仍然可以 ``cat`` 到已禁用技能的 SKILL.md 和脚本。这里在
    创建新 layout 时尽力回收：

    1. 无任何活跃缓存引用、且只有平台可再生内容的旧目录 → 整目录回收（含指纹旁文件）；
    2. 仍含 agent 自建技能不能整删时 → 只删「旧才 seed/账本里记录过的平台技能」中
       本轮已不在允许集合的项（禁用 / 删除 / 白名单收紧），不碰自建技能。

    清理是纵深防御的一层，任何异常只告警，不能阻断沙箱创建。
    """
    if not host_workdir:
        return 0
    sandbox_parent = os.path.join(os.path.abspath(host_workdir), DOCKER_SANDBOX_DIR_NAME)
    try:
        candidate_names = os.listdir(sandbox_parent)
    except OSError:
        return 0
    current_name = "skills" if not current_layout else f"skills-{current_layout}"
    # 必须用「本轮全部允许技能 ID」（公共 + 个人），不能只拿当前公共目录列表：
    # 删除/改名的技能已不在磁盘上，只比当前公共列表会让它永远不算 stale，旧副本残留。
    allowed = {str(sid).strip() for sid in (allowed_skill_ids or set()) if str(sid).strip()}
    external_in_use = {
        str(layout).strip() for layout in (externally_in_use_layouts or set())
    }
    removed = 0
    for name in candidate_names:
        if name == current_name:
            continue
        is_legacy_single = name == "skills" and bool(current_layout)
        if not is_legacy_single and not name.startswith("skills-"):
            continue
        old_layout = "" if is_legacy_single else name[len("skills-"):]
        if not is_legacy_single and not old_layout:
            continue
        old_dir = os.path.join(sandbox_parent, name)
        if os.path.islink(old_dir) or not os.path.isdir(old_dir):
            continue
        # 其他 Worker 的活跃沙箱（容器/Pod 标签反查结果）仍挂着这个 layout，不能删。
        if old_layout in external_in_use:
            continue
        # 刚建的目录可能属于另一个 Worker 正在拉起、容器/Pod 尚未出现的沙箱：
        # 给一个最小年龄，跨过「目录已建但容器未出现在列表」的窗口。
        if min_age_seconds > 0:
            try:
                age = time.time() - os.path.getmtime(old_dir)
            except OSError:
                continue
            if age < min_age_seconds:
                continue
        try:
            if _sandbox_skill_layout_is_in_use(old_layout, host_workdir):
                continue
        except Exception:  # noqa: BLE001 - 判定不了就保守跳过
            continue
        if not is_legacy_single:
            try:
                if _sandbox_skills_dir_is_disposable(host_workdir, old_layout):
                    claim = f"{old_dir}.gc-{uuid.uuid4().hex}"
                    try:
                        os.replace(old_dir, claim)
                    except OSError:
                        continue
                    shutil.rmtree(claim, ignore_errors=True)
                    try:
                        os.remove(_sandbox_skills_fingerprint_path(host_workdir, old_layout))
                    except OSError:
                        pass
                    removed += 1
                    logger.info(
                        "[workspace] Reclaimed stale sandbox skills layout after layout switch: %s",
                        old_dir,
                    )
                    continue
            except OSError as exc:  # noqa: BLE001
                logger.debug(
                    "[workspace] stale skills layout inspect failed for %s: %s", old_dir, exc
                )
                continue

        # 旧目录里有 agent 自建技能：不能整删。只移除「确实由平台 seed 过 / 账本记过」
        # 且已经不在本轮允许集合中的公共技能副本，避免误删与公共技能同名的自建技能。
        seed_dir = os.path.join(old_dir, SANDBOX_SKILL_SEED_DIR_NAME)
        managed = set(_read_sandbox_skill_manifest(host_workdir, old_layout))
        managed |= set(_list_visible_entries(seed_dir))
        removed_this_layout = removed
        for entry in _list_visible_entries(seed_dir):
            if entry in allowed:
                continue
            target = os.path.join(seed_dir, entry)
            if os.path.isdir(target) and not os.path.islink(target):
                shutil.rmtree(target, ignore_errors=True)
                removed += 1
        for partition in _list_visible_entries(old_dir):
            partition_dir = os.path.join(old_dir, partition)
            if not os.path.isdir(partition_dir) or os.path.islink(partition_dir):
                continue
            for entry in _list_visible_entries(partition_dir):
                if entry in allowed or entry not in managed:
                    continue
                target = os.path.join(partition_dir, entry)
                if os.path.isdir(target) and not os.path.islink(target):
                    shutil.rmtree(target, ignore_errors=True)
                    removed += 1
        if removed > removed_this_layout:
            # 删过条目后旧指纹不能再沿用：技能恢复时 layout token 可能回到旧值，
            # 若旧指纹还在，_invalidate_stale_sandbox_skill_seed 会以为 seed 最新，
            # 不会重建被清掉的技能；删指纹可强制下次重建并重写 manifest。
            try:
                os.remove(_sandbox_skills_fingerprint_path(host_workdir, old_layout))
            except OSError:
                pass
    return removed


async def _externally_active_sandbox_skill_layouts(
    *,
    user_key: str | None,
    policy: str,
) -> set[str] | None:
    """按 Docker 容器 / K8s Pod 标签反查其他 Worker 仍在使用的技能集合令牌。

    进程内 ``_docker_workspace_cache`` / ``_k8s_workspace_cache`` 看不到另一个副本的
    活跃沙箱；清理旧 ``sandbox/skills-<令牌>`` 前若不查，就会把别的 Worker 正在挂载
    的目录删掉。沙箱的 ``agentscope.workspace.id`` 标签里带技能集合令牌（见
    :func:`_sandbox_workspace_id`），按本用户前缀筛选即可。查询失败返回 ``None``，
    调用方据此保守跳过本轮清理（宁可晚一点清，也不能删错）。
    """
    clean_user_key = str(user_key or "").strip()
    if not clean_user_key:
        return None
    try:
        if policy == SANDBOX_POLICY_K8S:
            from kubernetes_asyncio import client as k8s_client
            from kubernetes_asyncio import config as k8s_async_config

            from app.services.ai.runtime.agentscope.k8s_workspace import (
                resolve_sandbox_namespace,
            )
            from app.services.config_service import ConfigService

            try:
                namespace = resolve_sandbox_namespace(
                    await ConfigService.get("sandbox_k8s_namespace", "")
                )
            except Exception:  # noqa: BLE001
                namespace = resolve_sandbox_namespace(None)
            try:
                k8s_async_config.load_incluster_config()
            except Exception:
                try:
                    await k8s_async_config.load_kube_config()
                except Exception:  # noqa: BLE001
                    return None
            async with k8s_client.ApiClient() as api_client:
                core_v1 = k8s_client.CoreV1Api(api_client)
                pods = await asyncio.wait_for(
                    core_v1.list_namespaced_pod(
                        namespace=namespace,
                        label_selector="agentscope.workspace=true",
                    ),
                    timeout=5.0,
                )
            workspace_ids = [
                str(
                    (getattr(getattr(pod, "metadata", None), "labels", None) or {}).get(
                        "agentscope.workspace.id"
                    )
                    or ""
                )
                for pod in (getattr(pods, "items", None) or [])
            ]
        else:
            import aiodocker

            client = aiodocker.Docker()
            try:
                listed = await asyncio.wait_for(
                    client.containers.list(
                        all=True, filters=_docker_workspace_label_filters()
                    ),
                    timeout=5.0,
                )
            finally:
                with contextlib.suppress(Exception):
                    await client.close()
            workspace_ids = [
                _container_label(item, "agentscope.workspace.id") for item in (listed or [])
            ]
    except Exception as exc:  # noqa: BLE001 - 查询失败交给调用方保守处理
        logger.debug(
            "[workspace] external sandbox skill layouts probe failed (%s): %s", policy, exc
        )
        return None

    layouts: set[str] = set()
    for workspace_id in workspace_ids:
        parts = _workspace_id_parts(workspace_id)
        if parts is None:
            # 历史无令牌命名（共用单份 ``sandbox/skills``）仍可能被别的 Worker 的旧
            # 沙箱挂着：按空 layout 记下，清理时同样跳过。
            if workspace_id == clean_user_key:
                layouts.add("")
            continue
        _prefix, token = parts
        # 长用户键的 workspace_id 前缀会随「不带/带 -t<团队签名>」长度不同而不同；
        # 不能只用 token 长度重算前缀，否则带团队挂载的长用户名活跃沙箱会被漏判，
        # 其旧 layout 目录可能被误删。用统一的全形态匹配器判断是否属于该用户。
        if not re.fullmatch(_sandbox_workspace_id_pattern(clean_user_key), workspace_id):
            continue
        layouts.add(token)
    return layouts


async def _run_stale_sandbox_skill_layout_cleanup(
    host_workdir: str,
    *,
    current_layout: str | None,
    allowed_skill_ids: set[str] | None,
    sandbox_user_key: str | None,
    policy: str,
) -> int:
    """旧布局清理的安全入口：先确认有候选目录，再查跨 Worker 活跃引用，最后删。

    必须在 ``_sandbox_host_prepare_lock`` 锁内调用（同一 Worker 的准备动作与清理
    串行）；跨 Worker 的活跃引用由容器/Pod 标签兜底，刚建目录另由最小年龄兜底。
    任何一步无法确认都返回 0，不做破坏性操作。
    """
    if not _has_stale_sandbox_skill_layout_candidates(host_workdir, current_layout):
        return 0
    external_in_use = await _externally_active_sandbox_skill_layouts(
        user_key=sandbox_user_key, policy=policy
    )
    if external_in_use is None:
        logger.debug(
            "[workspace] skip stale sandbox skill layout cleanup: external activity unknown"
        )
        return 0
    try:
        return await asyncio.to_thread(
            _cleanup_stale_sandbox_skill_layouts,
            host_workdir,
            current_layout=current_layout,
            allowed_skill_ids=allowed_skill_ids,
            externally_in_use_layouts=external_in_use,
            min_age_seconds=SANDBOX_SKILLS_DIR_MIN_AGE_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 - 清理失败不能阻断沙箱创建
        logger.warning("[workspace] Cleanup stale sandbox skill layouts failed: %s", exc)
        return 0


def _extract_public_skill_entries(
    skill_paths: list[str] | None,
) -> list[tuple[str, str]]:
    """从 ``skill_paths`` 中提取属于平台公共技能库的 ``(skill_id, abs_path)`` 列表。

    Docker / K8s 沙箱已经通过 ``/workspace/personal-skills``（ro）直接挂载用户的个人
    技能源目录，公共技能直挂目录 ``/workspace/skills/<skill_id>`` 只需挂载平台公共
    技能，避免个人技能在沙箱内出现双份、也避免个人技能增删改连带触发容器重建。
    """
    from app.utils.fs_access import get_platform_skills_root

    public_root = get_platform_skills_root()
    if not public_root or not os.path.isdir(public_root):
        return []
    real_public_root = os.path.realpath(os.path.abspath(public_root))
    entries_by_id: dict[str, str] = {}
    for raw_path in skill_paths or []:
        if not raw_path or not str(raw_path).strip():
            continue
        abs_path = os.path.abspath(str(raw_path))
        if not os.path.isdir(abs_path):
            continue
        real_path = os.path.realpath(abs_path)
        try:
            if os.path.commonpath([real_public_root, real_path]) != real_public_root:
                continue
        except ValueError:
            continue
        if real_path == real_public_root:
            continue
        rel = os.path.relpath(real_path, real_public_root)
        # 仅接受公共技能根下的一级子目录（防止路径穿越或嵌套目录）
        if os.sep in rel or "/" in rel or "\\" in rel or rel.startswith(".") or rel in (".", ".."):
            continue
        entries_by_id[rel] = abs_path
    return sorted(entries_by_id.items(), key=lambda item: item[0])


def _filter_public_skill_paths(skill_paths: list[str] | None) -> list[str]:
    """返回 ``skill_paths`` 中属于平台公共技能库的路径列表（按技能 ID 排序）。"""
    return [abs_path for _, abs_path in _extract_public_skill_entries(skill_paths)]


def _public_skill_dir_inodes(skill_paths: list[str] | None) -> dict[str, int]:
    """采集当前入选公共技能目录的 ``{skill_id: st_ino}``（不扫文件树，只 stat 一层）。"""
    inodes: dict[str, int] = {}
    for skill_id, abs_path in _extract_public_skill_entries(skill_paths):
        try:
            inodes[skill_id] = os.stat(abs_path).st_ino
        except OSError:
            # 目录在校验后消失或不可 stat（竞态 / 权限）：记一个不可能出现的 inode，
            # 让比对必然判为"已换"
            inodes[skill_id] = -1
    return inodes


def _public_skill_dirs_replaced(
    cache_key: str, skill_paths: list[str] | None
) -> bool:
    """已有容器的公共技能挂载目录是否被**整体替换或删除**（不只是文件内容变了）。

    只读 bind mount 绑定的是 inode：``materialize_snapshot`` 发布新版本时用
    ``os.replace`` 换掉整个技能目录、下架时 ``rmtree`` 掉，容器里那份挂载就会变成空
    目录，且**同名重建也恢复不了**（新目录是新 inode）。相反，原地改文件内容不换
    inode，旧容器照样能读到（旧）内容。

    **本函数只做判定与日志区分，不用来改变重建决策**：Docker 侧新容器与旧容器同名
    （``create_or_replace`` 会先 stop+delete 同名容器）、K8s 侧同名 Pod 同理，所以
    "立刻重建"本身就等于强杀正在跑的任务。有活跃任务时仍然暂缓，靠指纹持续过期在任务
    结束后的下一次取用恢复；这里只让日志说清"是内容变了还是目录被换掉了"，避免排查
    "技能怎么没生效"时误判。

    ``True`` 只在**确实记录过 inode**且比对发现不一致时返回；没有记录（未走直挂、进程
    刚重启、缓存来自旧版本代码）一律 ``False``。
    """
    recorded = _sandbox_direct_skill_inodes.get(cache_key)
    if not recorded:
        return False
    current = _public_skill_dir_inodes(skill_paths)
    for skill_id, inode in current.items():
        if recorded.get(skill_id) != inode:
            return True
    # 建容器时挂过、现在却已不在集合里的技能（被下架/删除）：容器里那份挂载点已空。
    # 正常路径上这种变化会让令牌改变、根本走不到这里，这里只是兜住"令牌判定失效"的退化场景。
    for skill_id in recorded:
        if skill_id not in current:
            return True
    return False


async def _k8s_uses_shared_pvc() -> bool:
    """判断当前 K8s 沙箱配置是否使用共享 PVC（决定是否挂载 ``/workspace/personal-skills``）。

    独立 PVC 模式下 Pod 走基类构造，容器内没有 ``/workspace/personal-skills`` 挂载，
    个人技能必须保留在 ``skill_paths`` 里由 ``.seed`` 打包进容器；共享 PVC 模式下
    个人技能已实时只读直挂 ``/workspace/personal-skills``，可从容器技能令牌中剔除。
    """
    try:
        from app.services.ai.runtime.agentscope.k8s_workspace import resolve_shared_pvc
        from app.services.config_service import ConfigService

        raw_existing_pvc = str(
            await ConfigService.get("sandbox_k8s_existing_pvc", "") or ""
        ).strip()
        pvc_info = await resolve_shared_pvc(raw_existing_pvc)
        return bool(pvc_info.get("pvc"))
    except Exception:  # noqa: BLE001 - 无法判定时保守保留个人技能，避免消失
        return False


def _sandbox_skill_paths_for_policy(
    policy: str,
    skill_paths: list[str] | None,
    *,
    user_info: dict[str, Any] | None = None,
    personal_skills_mounted: bool | None = None,
) -> list[str]:
    """按沙箱策略收口容器承载的技能列表。

    仅当容器确实具备 ``/workspace/personal-skills``（ro）实时挂载（Docker 始终具备；
    K8s 仅共享 PVC 模式具备）时，剔除个人技能路径，避免用户增删改个人技能引起无谓的
    沙箱令牌变化与容器重建。
    K8s 独立 PVC 模式（``personal_skills_mounted=False``）以及 e2b / ssh 没有个人技能
    独立挂载点，必须保留完整列表（公共 + 个人）。
    """
    paths = [str(p) for p in (skill_paths or []) if str(p or "").strip()]
    if policy not in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
        return paths
    if personal_skills_mounted is False:
        return paths
    if not user_info:
        return paths
    try:
        from app.services.ai.skill_resolver import get_user_personal_skills_dir

        personal_dir = get_user_personal_skills_dir(user_info)
    except Exception:  # noqa: BLE001
        personal_dir = None
    if not personal_dir:
        return paths
    real_personal = os.path.realpath(os.path.abspath(personal_dir))
    filtered: list[str] = []
    for path in paths:
        real_path = os.path.realpath(os.path.abspath(path))
        try:
            if os.path.commonpath([real_personal, real_path]) == real_personal:
                continue
        except ValueError:
            pass
        filtered.append(path)
    return filtered


async def resolve_sandbox_skill_paths(
    *,
    user_info: dict[str, Any] | None,
    policy: str,
    prepare: "BuildStageTimer | None" = None,
) -> list[str]:
    """沙箱技能集合的唯一真源：**只由「用户 + 用户权限」决定**。

    沙箱身份 = 用户 + 技能集合令牌（令牌 → 缓存键 / 容器名 / Pod 名 / 技能目录）。此前
    令牌由 ``skills_custom`` / ``allowed_global_skills`` 参与计算，于是同一个用户的四处
    入口（面板预热 / 聊天构建 / 状态查询 / 终端）各自按自己那套口径反查白名单，谁算出的
    集合不一样就是**另一台容器**。真实表现：面板上刚启动的沙箱，聊天里说「不存在」又建
    一台；状态浮标显示「容器未启动」，而「我的沙箱」里躺着两三台在跑。

    白名单是**功能裁剪**（这个智能体该看到哪些技能），不是权限边界——真正的权限过滤是
    ``forbidden_skill_ids``（只作用于公共技能），而技能清单在应用层已按白名单裁剪
    （见 :func:`app.services.ai.skill_resolver.list_skill_metas`）。把白名单从物理身份里
    摘掉之后，一个用户固定一台沙箱：换智能体、开新会话、面板启动、状态刷新都指向同一个
    容器名，智能体之间只差「能看见哪些技能」。

    同理，智能体级禁用（``agent_id`` 维度）也不参与：它属于智能体功能裁剪，不是"用户是否
    有权使用这个技能"。注意**不能靠"不传 agent_id"来表达这件事**——``resolve_agent_scope``
    在显式值为 None 时会回退到 contextvar 里的当前 agent，聊天链路里恰好有一个，于是同一个
    用户仍会算出两个令牌。这里必须用 ``global_only=True`` 才能真正拿到纯用户口径。

    个人技能不参与 Docker/K8s 共享 PVC 的令牌（它们走 ``/workspace/personal-skills``
    实时只读挂载，增删个人技能不该重建容器），见 :func:`_sandbox_skill_paths_for_policy`。
    """
    from app.services.ai.skills.policy import get_forbidden_skill_ids_stable

    forbidden_skill_ids = await get_forbidden_skill_ids_stable(
        _resolve_identity_user_id(user_info),
        # 纯用户口径：不带 contextvar 里的当前 agent（见 docstring）。
        global_only=True,
    )
    # 权限查询与技能扫描是两种完全不同的开销来源，分段观测必须分开打点
    # （调用方传入 BuildStageTimer 时才有内容；stale 判定等只读路径不传）。
    if prepare is not None:
        prepare.mark("forbidden")
    skill_paths = await asyncio.to_thread(
        discover_platform_skill_paths,
        user_info=user_info,
        # 恒为全量公共技能：白名单不参与沙箱身份（见 docstring）。
        skills_custom=False,
        allowed_global_skills=None,
        forbidden_skill_ids=forbidden_skill_ids,
    )
    k8s_shared_pvc = (
        await _k8s_uses_shared_pvc() if policy == SANDBOX_POLICY_K8S else None
    )
    return _sandbox_skill_paths_for_policy(
        policy,
        skill_paths,
        user_info=user_info,
        personal_skills_mounted=k8s_shared_pvc,
    )


def _workspace_cache_skills_fp() -> str:
    """进程缓存键的第二维（``<workdir>::<skills_fp>::<policy>``）。

    沙箱身份已收敛成「用户 + 用户权限」（见 :func:`resolve_sandbox_skill_paths`），技能
    集合不再随智能体白名单分裂，这里也就不能再按白名单拆键：否则同一台容器（同名）会在
    缓存里出现多条条目，各自 ``create_or_replace`` 时互相删。

    取值 ``"all"`` = 「全量技能」，正是新的身份口径；沿用这个历史值还让热重载（进程不
    重启）时的旧缓存条目继续有效，少一次无谓重建。

    单独抽成函数而不是内联字符串，是为了让"这一维不再按白名单分裂"变成可断言的行为，
    而不是靠读源码字符串来保护。
    """
    return "all"


def _sandbox_skills_mount_identity(skill_paths: list[str] | None) -> str:
    """沙箱技能挂载的**目录版本身份**：``技能ID:目录inode`` 集合的稳定哈希。

    为什么必须写进沙箱自身的持久化标签（K8s Pod labels / Docker container labels），
    而不是只留在进程内：同 ID 技能发布新版会用 ``os.replace`` 换掉整个目录——inode 变、
    ID 列表不变。主服务重启后 ``_sandbox_direct_skills_fingerprints`` 与
    ``_sandbox_direct_skill_inodes`` 全丢，直挂模式又没有磁盘指纹，于是
    K8s 的 ``_ensure_pod`` 只比「模式 + ID 列表」、Docker 的 ``create_or_replace`` 只比
    config，都会复连挂着失效旧 inode 的老 Pod / 老容器；复连后还会把当前指纹写进内存，
    从此永不自愈（技能读不到，直到空闲回收才重建）。

    **刻意只算 inode，不算文件内容**：原地改内容时 bind mount 实时可见，不需要重建；
    把内容指纹也纳入会让「改个 SKILL.md」在每次重启后都无谓重建一次容器。
    """
    # 与进程内 inode 记录同口径（同一函数采集），避免两处 stat / 失败兜底逻辑漂移
    inodes = _public_skill_dir_inodes(skill_paths)
    if not inodes:
        return "noskills"
    parts = [f"{skill_id}:{inode}" for skill_id, inode in inodes.items()]
    return hashlib.sha256("\n".join(sorted(parts)).encode("utf-8")).hexdigest()[:12]


def _selected_public_skills_fingerprint(
    skill_paths: list[str] | None,
    layout: str | None = None,
) -> str | None:
    """直挂模式下「当前入选公共技能集合」的轻量指纹（含目录 inode + 文件元数据）。

    与旧版 ``_sandbox_skills_seed_fingerprint`` 的三点区别：
    1. 只扫描**本次入选**的公共技能，修改未授权公共技能不会触发无谓重建；
    2. 把每个技能根目录的 ``st_ino`` 纳入哈希，精准识别 ``os.replace`` 整目录替换
       （Linux bind mount 绑定旧 inode，旧容器需逐出重建才能切到新目录）；
    3. 不纳入个人技能目录（个人技能经 ``/workspace/personal-skills:ro`` 实时直挂）。
    """
    entries = _extract_public_skill_entries(skill_paths)
    if layout is None:
        layout = _skill_paths_cache_token([path for _, path in entries])
    digest = hashlib.sha256()
    digest.update(f"direct_skills:{layout or 'noskills'}\n".encode("utf-8"))
    for skill_id, abs_path in entries:
        try:
            dir_stat = os.stat(abs_path)
        except OSError:
            digest.update(f"missing:{skill_id}\n".encode("utf-8"))
            continue
        tree_fp = _dir_tree_fingerprint(abs_path) or "-"
        digest.update(
            f"skill:{skill_id}|ino:{dir_stat.st_ino}|tree:{tree_fp}\n".encode("utf-8")
        )
    return digest.hexdigest()


def _selected_public_skills_tree_digest(
    entries: list[tuple[str, str]],
) -> str:
    """「本次入选」公共技能的内容树摘要（seed 回退模式的指纹用）。

    与 :func:`_selected_public_skills_fingerprint` 的分工：那个给直挂模式用（还要带
    ``st_ino`` 识别 ``os.replace`` 换目录），这个给 seed 回退模式用——seed 是**复制**进
    沙箱的，目录 inode 与容器内无关，只需要内容。

    为什么必须按入选集合算：旧实现用的是**整个技能库**的目录树指纹，于是任何一个与本
    智能体无关的公共技能被发布/下架/删除，都会让所有用户的 seed 模式沙箱判过期重建。
    """
    digest = hashlib.sha256()
    for skill_id, abs_path in sorted(entries):
        digest.update(
            f"{skill_id}|tree:{_dir_tree_fingerprint(abs_path) or '-'}\n".encode("utf-8")
        )
    return digest.hexdigest()


def _build_docker_workspace_direct_skill_mounts(
    host_workdir: str,
    host_skills_root: str,
    public_skill_ids: list[str],
    public_docs_source: str | None = None,
) -> tuple[list[tuple[str, str, str]], dict[str, str]]:
    """构造 Docker 零复制公共技能直挂方案的挂载列表与 tmpfs 配置。

    返回 ``(mounts, tmpfs_mounts)``：
    - ``mounts[0]`` 为父挂载 ``<host_workdir> -> /workspace (rw)``；
    - ``/workspace/personal-skills`` 为个人技能源只读挂载；
    - ``/workspace/skills`` 通过容器私有 ``tmpfs`` 遮蔽宿主机 ``<host_workdir>/skills``
      并允许 runc 自动建立子挂载点（宿主机零副本目录、零文件复制）；
    - 允许的每个公共技能按 ``<host_skills_root>/<id> -> /workspace/skills/<id> (ro)``
      逐个只读挂载，未授权或被禁用的技能不进入容器挂载表。
    """
    mounts: list[tuple[str, str, str]] = [
        (os.path.abspath(host_workdir), DOCKER_WORKSPACE_LOGICAL_ROOT, "rw"),
        (
            _personal_skills_dir(host_workdir),
            DOCKER_WORKSPACE_PERSONAL_SKILLS_PATH,
            "ro",
        ),
    ]
    abs_skills_root = os.path.abspath(host_skills_root)
    seen_ids: set[str] = set()
    for raw_id in sorted(public_skill_ids):
        skill_id = str(raw_id or "").strip()
        if (
            not skill_id
            or skill_id in seen_ids
            or skill_id.startswith(".")
            or "/" in skill_id
            or "\\" in skill_id
        ):
            continue
        seen_ids.add(skill_id)
        mounts.append(
            (
                os.path.join(abs_skills_root, skill_id),
                f"{DOCKER_WORKSPACE_SKILLS_PATH}/{skill_id}",
                "ro",
            )
        )
    if public_docs_source:
        mounts.append(
            (
                os.path.abspath(public_docs_source),
                DOCKER_WORKSPACE_PUBLIC_DOCS_PATH,
                "ro",
            )
        )
    tmpfs_mounts = {
        DOCKER_WORKSPACE_SKILLS_PATH: DOCKER_SANDBOX_SKILLS_TMPFS_OPTIONS,
    }
    return mounts, tmpfs_mounts


def _build_docker_workspace_mounts(
    host_workdir: str,
    public_docs_source: str | None = None,
    layout: str | None = None,
) -> list[tuple[str, str, str]]:
    """Build the Docker bind mounts while keeping source roots separate.

    Three mounts, in order:

    1. the user workspace at ``/workspace`` (rw);
    2. the **merged runtime skills snapshot** at ``/workspace/skills`` (rw) —
       ``<workdir>/sandbox/skills[-<layout>]``, which AgentScope fills with a
       one-off ``.seed`` template. It shadows ``<workdir>/skills`` underneath
       ``/workspace``, so the personal-skill source is *not* reachable there;
    3. the **personal skill source** at ``/workspace/personal-skills`` (ro) —
       mounted read-only so a sandboxed agent can execute a skill's bundled
       scripts straight from the source, without waiting for the next ``.seed``
       rebuild or copying files around first.

    ``layout``（技能集合令牌）让物理沙箱与缓存条目一一对应：不同技能集合的容器
    各自挂载自己的 skills 目录，不再互相覆盖 ``.seed``/分区。
    """
    mounts = [
        (os.path.abspath(host_workdir), DOCKER_WORKSPACE_LOGICAL_ROOT, "rw"),
        (
            _sandbox_skills_dir(host_workdir, layout),
            DOCKER_WORKSPACE_SKILLS_PATH,
            "rw",
        ),
        (
            _personal_skills_dir(host_workdir),
            DOCKER_WORKSPACE_PERSONAL_SKILLS_PATH,
            "ro",
        ),
    ]
    if public_docs_source:
        mounts.append(
            (
                os.path.abspath(public_docs_source),
                DOCKER_WORKSPACE_PUBLIC_DOCS_PATH,
                "ro",
            ),
        )
    return mounts


#: 「遮罩形态」下每个空间最多展开多少个一级子目录。团队空间根通常是「几个模板文件 +
#: 几个年份/项目目录」，64 足够；超出只挂前 64 个并 WARN，避免单台容器的 bind 数量失控。
TEAM_MASK_MAX_CHILDREN = 64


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
    """把团队挂载计划翻译成 ``[(挂载源, 容器内路径)]`` 与额外的 tmpfs 覆盖点。

    两种形态（由 ``entry.mask_dot_dirs`` 决定）：

    - **整根（owner）**：直接把空间根只读挂到 ``/workspace/.team/<space_id>``。
      所有者本来就能看自己空间的 `.trash` / `.versions`，挂整根不增加越权面。
    - **遮罩（成员整空间授权）**：先给 ``/workspace/.team/<space_id>`` 铺一层 tmpfs，
      再把每个**非点开头的一级子目录**只读挂进去。`.trash`（别人删掉的文件）与
      `.versions`（覆盖前历史副本）因此完全不出现在容器里——这是安全要求，不是可选优化：
      `_team_permission` 对成员的 `.trash` 是硬拒绝，挂进来一条 `cat` 就绕过了。

    为什么不能「挂整根再用 tmpfs 遮蔽点目录」：实测 runc 在只读父挂载里创建 tmpfs
    挂载点直接失败（``mkdirat ... read-only file system``）。父 tmpfs + 子 bind 的组合
    才是可用的（已实测）。

    已知取舍：遮罩形态下**空间根下的散文件**在 Bash 里看不到（单文件 bind 在 tmpfs 父下
    会被 Docker 建成目录，实测 ``Is a directory``）；根级散文件用宿主文件工具（Read）读。
    另外一级子目录的增删不改变身份签名（签名只认 ACL 前缀），新增目录要等下次换台才可见。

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
    tmpfs: dict[str, str] = {}
    for entry in plan.entries:
        service_source = entry.host_path(team_root)
        if not os.path.isdir(service_source):
            # 计划阶段已过滤过一次，走到这里说明判断与挂载之间目录被删了。
            logger.warning(
                "[workspace] 团队挂载源不存在，跳过：%s（space_id=%s）",
                service_source,
                entry.space_id,
            )
            continue
        if not entry.mask_dot_dirs:
            specs.append(
                (
                    resolve_source(entry, entry.rel_prefix),
                    entry.container_path,
                )
            )
            continue
        # 遮罩形态：父层 tmpfs（空目录）+ 逐一级子目录只读挂载。
        tmpfs[entry.container_path] = DOCKER_SANDBOX_TEAM_TMPFS_OPTIONS
        try:
            children = sorted(os.listdir(service_source))
        except OSError as exc:  # noqa: BLE001
            logger.warning(
                "[workspace] 读取团队空间目录失败，按空空间挂载：%s（%s）",
                service_source,
                exc,
            )
            continue
        # 基准是**该空间根**：指向 `data/team/<其它 slug>` 的软链在团队总根口径下看着
        # 合法，但成员没有那个空间的授权（评审 I1）。
        root_real = os.path.realpath(service_source)
        mounted = 0
        for name in children:
            if name.startswith("."):
                continue  # .trash / .versions 以及任何点开头条目一律不进容器
            child_source = os.path.join(service_source, name)
            if not os.path.isdir(child_source):
                # 根级散文件：单文件 bind 在 tmpfs 父下会被 Docker 建成目录，只能不挂。
                continue
            # 子目录**逐项**再做一次 realpath containment：`filter_existing_entries`
            # 只校验了 entry 本身（空间根/授权前缀），而 Docker 对 bind source 会解析
            # 软链——一个指向 `/etc` 的子目录软链就能把系统目录只读挂进容器。
            child_real = os.path.realpath(child_source)
            try:
                inside = os.path.commonpath([root_real, child_real]) == root_real
            except ValueError:
                inside = False
            if not inside:
                logger.warning(
                    "[workspace] 团队子目录解析到团队根之外（软链？），不挂载：%s -> %s",
                    child_source,
                    child_real,
                )
                continue
            if mounted >= TEAM_MASK_MAX_CHILDREN:
                logger.warning(
                    "[workspace] 团队空间 %s 的一级子目录超过 %d 个，其余未挂载",
                    entry.space_id,
                    TEAM_MASK_MAX_CHILDREN,
                )
                break
            # 用**未做 realpath 的服务侧路径**作为挂载源：`_resolve_docker_host_data_path`
            # 按 `/app/data` 前缀判断要不要翻成宿主路径，若这里先 realpath（`/app/data`
            # 万一本身是软链就会变成别的字符串），DooD 转换会失效。软链安全由上面的
            # containment 判断保证，不需要改路径本身。
            # `child_source` 只用于上面这些判定；挂载源一律走 `resolve_source`
            # （默认仍是同一条服务侧路径，K8s 侧换成 PVC 相对路径）。
            child_rel = f"{entry.rel_prefix}/{name}" if entry.rel_prefix else name
            specs.append(
                (resolve_source(entry, child_rel), f"{entry.container_path}/{name}")
            )
            mounted += 1
    return specs, tmpfs


def _team_specs_to_bind_mounts(
    specs: list[tuple[str, str]],
) -> list[tuple[str, str, str]]:
    """``[(服务侧源路径, 容器内路径)]`` → Docker bind mount（source 翻成宿主物理路径）。

    单独抽出来是为了能直接单测：**下发给 Docker 的 source 必须是宿主路径**。DooD 部署
    （平台跑在容器里、Docker 是宿主 daemon）下 `/app/data/team/...` 在宿主上不存在，
    daemon 会就地建一个空目录挂进来，表现为「挂上了但目录是空的」。与公共 docs 口径一致。
    """
    return [
        (
            _resolve_docker_host_data_path(os.path.abspath(service_source)),
            container_path,
            TEAM_MOUNT_MODE,
        )
        for service_source, container_path in specs
    ]


def _build_sandbox_file_tool_mount_mappings(
    backend_workspace_root: str,
    *,
    public_docs_mounted: bool = True,
    team_mounts: TeamMountPlan | None = None,
) -> list[DockerMountMapping]:
    """Build the Docker-to-backend path mapping for host file tools.

    The user workspace is shared with the Docker container. Public docs, the
    merged runtime skills and the personal-skill source are child mounts and
    therefore must be resolved before the parent ``/workspace`` mount. The
    merged runtime skills mount is container-only for host file tools; callers
    should use the backend skills path from the resource catalog when they need
    to read a platform skill. The personal-skill mount, by contrast, *is* the
    user workspace's ``skills/`` directory, so it maps straight back (read-only)
    and a sandbox path can be handed to Read/Grep unchanged.

    团队只读挂载**逐前缀一条映射**：容器里用 ``space_id``（``/workspace/.team/<space_id>/…``），
    磁盘上用 ``slug``（``<data>/team/<slug>/…``），一条通用 ``/workspace/.team -> data/team``
    翻译不了。Bash 里 ``grep`` 出来的容器路径要能直接交给 Read/Grep，反之亦然。
    """
    from app.utils.fs_paths import get_data_base_dir

    backend_skills_root = None
    backend_personal_skills_root = os.path.join(
        os.path.abspath(backend_workspace_root), "skills"
    )

    mappings: list[DockerMountMapping] = [
        (
            DOCKER_WORKSPACE_PUBLIC_DOCS_PATH,
            os.path.join(get_data_base_dir(), "docs")
            if public_docs_mounted
            else None,
            "ro",
        ),
        (DOCKER_WORKSPACE_PERSONAL_SKILLS_PATH, backend_personal_skills_root, "ro"),
        (DOCKER_WORKSPACE_SKILLS_PATH, backend_skills_root, "ro"),
    ]
    if team_mounts is not None and not team_mounts.is_empty:
        from app.utils.fs_access import get_team_root

        team_root = get_team_root()
        for entry in team_mounts.entries:
            mappings.append(
                (entry.container_path, entry.host_path(team_root), TEAM_MOUNT_MODE)
            )
        # 兜底：`/workspace/.team` 本身在容器里是 tmpfs（容器私有），绝不能落到 `_map_*`
        # 的 `/workspace` 分支上——那会把 `Write /workspace/.team/x` 翻译成用户自己的
        # 工作区路径并**真的写成功**，而容器里又看不到它。`None` 表示 container-only，
        # 工具层会按「容器私有路径」报错。
        mappings.append((DOCKER_WORKSPACE_TEAM_PATH, None, TEAM_MOUNT_MODE))
    mappings.append(
        (DOCKER_WORKSPACE_LOGICAL_ROOT, os.path.abspath(backend_workspace_root), "rw")
    )
    return mappings


#: AgentScope 的 seed 模板目录名（对应其 ``SKILL_SEED_DIR``）。内容是
#: ``_setup_skills`` 一次性打包出来的技能副本；平台靠下面的指纹比对在公共技能
#: 变更后主动作废它，让下一次 initialize() 重新打包。
SANDBOX_SKILL_SEED_DIR_NAME = ".seed"
#: 上一版 ``.seed`` 的条目名账本（点开头，不会被当成技能条目）
SANDBOX_SKILL_MANIFEST_NAME = ".seed-manifest.json"
#: 上一次打包 seed 时公共技能库的指纹，落在 ``<workdir>/sandbox/`` 下（不进
#: skills 目录，避免被 AgentScope 当成技能条目）。
DOCKER_SANDBOX_SKILLS_FINGERPRINT_NAME = ".public_skills_fingerprint"


def _list_visible_entries(path: str) -> list[str]:
    """列出目录下的非隐藏条目；目录不存在或不可读时返回空列表。"""
    try:
        return sorted(name for name in os.listdir(path) if not name.startswith("."))
    except OSError:
        return []


def _sandbox_skill_manifest_path(host_workdir: str, layout: str | None = None) -> str:
    return os.path.join(
        _sandbox_skills_dir(host_workdir, layout), SANDBOX_SKILL_MANIFEST_NAME
    )


def _write_sandbox_skill_manifest(
    host_workdir: str, entries: list[str], layout: str | None = None
) -> None:
    """记下上一版 ``.seed`` 里都有哪些条目。

    分区同步需要区分「这个目录是 seed 提供的技能」和「这个目录是 agent 自己用技能 API
    建的」——前者在技能被删/被禁用后必须清掉，后者绝不能碰。账本在作废 ``.seed`` 之前
    写入，所以即使 ``.seed`` 已被删除也仍然知道上一版装了哪些。
    """
    path = _sandbox_skill_manifest_path(host_workdir, layout)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _atomic_write_text(
            path, json.dumps({"entries": sorted(entries)}, ensure_ascii=False)
        )
    except OSError as exc:  # noqa: BLE001
        logger.debug("[workspace] Failed to write skill manifest %s: %s", path, exc)


def _read_sandbox_skill_manifest(host_workdir: str, layout: str | None = None) -> set[str]:
    """读取上一版 ``.seed`` 的条目名；缺失或损坏时返回空集合（退化为只认公共技能）。"""
    path = _sandbox_skill_manifest_path(host_workdir, layout)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return set()
    if not isinstance(data, dict):
        return set()
    entries = data.get("entries")
    if not isinstance(entries, list):
        return set()
    return {str(item) for item in entries if str(item).strip()}


def _atomic_write_text(path: str, content: str) -> None:
    """同目录临时文件 + ``os.replace`` 的原子写。

    治理状态文件（指纹/账本）都是「读一次判一次」的判据：并发读者（同一用户另一会话、
    另一 worker）读到半截 JSON 会退化成"没有账本"，读到空指纹会误判成"已变更"而多一次
    全量重建。Windows 上 ``os.replace`` 对已存在目标也可用，因此不需要额外分支。
    """
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    handle_fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def _dir_tree_fingerprint(root: str | None) -> str | None:
    """目录树的内容指纹；目录不存在时返回 ``None``。

    用「相对路径 + 大小 + mtime」而不是文件内容：技能包可能带几 MB 脚本与二进制资源，
    而容器初始化是热路径，不值得全量读一遍——任何内容改动都会改 mtime。

    刻意跳过点开头条目与 ``__pycache__``（口径与 :func:`_list_visible_entries` 一致）：
    编辑器临时文件与字节码缓存不是技能内容，把它们算进指纹会让"什么都没改"也触发一次
    全量重建。
    """
    if not root or not os.path.isdir(root):
        return None
    digest = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            name
            for name in dirnames
            if not name.startswith(".") and name != "__pycache__"
        )
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            full = os.path.join(dirpath, name)
            try:
                stat = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, root)
            digest.update(
                f"{rel}|{stat.st_size}|{stat.st_mtime_ns}\n".encode("utf-8")
            )
    return digest.hexdigest()


def _platform_public_skills_fingerprint() -> str | None:
    """公共技能库的内容指纹；技能库不可用时返回 ``None``。"""
    from app.utils.fs_access import get_platform_skills_root

    return _dir_tree_fingerprint(get_platform_skills_root())


async def _sandbox_skills_seed_fingerprint(
    host_workdir: str,
    skill_paths: list[str] | None = None,
    layout: str | None = None,
) -> str | None:
    """沙箱技能 seed 的完整指纹 = 技能集合令牌 + 公共技能库 + 个人技能库。

    **为什么不能只 hash 公共技能库**：``.seed`` 里装的是 ``skill_paths``（公共 + 个人）
    减去禁用项，但原先的指纹只覆盖公共库的**文件内容**，于是下面三件事都不会让它失效：

    * **管理员禁用某个公共技能**——只改权限、不动技能文件，指纹不变；
    * **个人技能被删除或改版**——个人技能库根本不在指纹里；
    * **智能体的技能白名单变了**——``skill_paths`` 变了而磁盘一个字节都没动。

    后果是 AgentScope 的 ``_setup_skills``（``.seed`` 非空即跳过）永不刷新，沙箱里
    一直躺着平台已经认为「不存在/已禁用/不属于该智能体」的技能目录；而提示词恰好教
    模型去 ``.seed`` 里 ``ls -a`` 找技能文件，于是出现「平台说没有、沙箱里能翻到甚至
    能执行」。

    **为什么禁用集合刻意不进指纹**：禁用（权限禁用 ``forbidden_skills`` 或管理端
    ``enabled: false``）必然改变 :func:`discover_platform_skill_paths` 的输出——它同时
    过滤这两种禁用——于是 ``skill_paths`` 变、令牌变，指纹里的 ``skills:<令牌>`` 一项
    已经覆盖了权限变更。再单独塞一份禁用集合只会引入第二个真相来源：创建侧可能因为
    「没有用户/智能体上下文」拿到空集（例如沙箱预热接口、权限服务抖动时的 fail-open），
    核对侧拿到真集合，两边算出的指纹**永远不相等** → 每轮对话都逐出并重建容器
    （实测 3 轮 3 台）。这类"两个来源各取一次"的漂移是本项目已经踩过的坑，因此这里
    只保留**同一份** ``skill_paths`` 作为技能集合的唯一真相来源。

    会话目录不再物化技能副本（见 :func:`get_local_workspace`），因此这里不需要
    关心会话快照与指纹的关系；沙箱侧只看 ``skill_paths`` 这一份真相来源。

    **公共技能只扫「本次入选」的那些**（有 ``skill_paths`` 时）：此前用的是整个技能库的
    目录树指纹，于是管理员发布/删除**任何一个**与本次白名单无关的公共技能，都会让所有
    走 seed 回退模式的沙箱判过期重建——一次无关改动 = 全平台沙箱重建。直挂模式早就改成
    只扫入选集合（见 :func:`_selected_public_skills_fingerprint`），这里对齐同一口径。
    拿不到 ``skill_paths`` 的调用方（同步轻量路径）才退化为全库指纹。
    """
    # 目录树指纹是**同步 IO**（逐个文件 stat + 读内容做 hash）：技能库大时要几十毫秒，
    # 而这条路径每轮对话都会走，直接算会把事件循环卡住。放线程里跑，不阻塞其他请求。
    if skill_paths is None:
        public = await asyncio.to_thread(_platform_public_skills_fingerprint)
        if public is None:
            return None
    else:
        from app.utils.fs_access import get_platform_skills_root

        # 公共技能库读不到时无法判定，返回 None 让调用方判「最新」放行（宁可少失效一次，
        # 也不能因为判定不了就每轮重建容器）。
        public_root = get_platform_skills_root()
        if not public_root:
            return None
        entries = _extract_public_skill_entries(skill_paths)
        public = await asyncio.to_thread(_selected_public_skills_tree_digest, entries)

    digest = hashlib.sha256()
    if layout is None and skill_paths is not None:
        layout = _skill_paths_cache_token(skill_paths)
    if layout:
        # 技能集合进指纹：白名单增删一个技能不会改任何文件，只有它能触发失效。
        digest.update(f"skills:{layout}\n".encode("utf-8"))
    digest.update(f"public:{public}\n".encode("utf-8"))
    personal = await asyncio.to_thread(
        _dir_tree_fingerprint, _personal_skills_dir(host_workdir)
    )
    digest.update(f"personal:{personal or '-'}\n".encode("utf-8"))
    return digest.hexdigest()


def _sandbox_skills_fingerprint_path(host_workdir: str, layout: str | None = None) -> str:
    """指纹文件路径；带 layout 时按技能集合分文件（互不覆盖）。"""
    name = DOCKER_SANDBOX_SKILLS_FINGERPRINT_NAME
    if layout:
        name = f"{name}-{layout}"
    return os.path.join(host_workdir, DOCKER_SANDBOX_DIR_NAME, name)


def _read_sandbox_skills_fingerprint(
    host_workdir: str, layout: str | None = None
) -> str | None:
    try:
        with open(
            _sandbox_skills_fingerprint_path(host_workdir, layout), "r", encoding="utf-8"
        ) as handle:
            value = handle.read().strip()
    except OSError:
        return None
    return value or None


def _write_sandbox_skills_fingerprint(
    host_workdir: str, fingerprint: str, layout: str | None = None
) -> None:
    path = _sandbox_skills_fingerprint_path(host_workdir, layout)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _atomic_write_text(path, fingerprint)
    except OSError as exc:  # noqa: BLE001
        logger.warning("[workspace] Failed to record skills fingerprint: %s", exc)


def _public_skill_directory_names() -> set[str]:
    """公共技能在 ``.seed`` / 分区里可能出现的**目录名**（= 源目录 basename）。

    刻意**不再**把 SKILL.md frontmatter 的 ``name`` 算进来。AgentScope 打包 seed 用的
    是 ``arcname=os.path.basename(os.path.abspath(path))``（``_base.py`` 的
    ``_setup_skills``），只有**通过 AgentScope 技能 API 新建**的技能才按 frontmatter
    ``name`` 的 sanitize 结果命名——而后者正是本函数要保护、绝不能删的「agent 自建
    技能」。把 frontmatter name 当公共技能名，会让「目录名恰好等于某个公共技能
    frontmatter name 的自建技能」在公共技能被删/被禁时被当成残留清掉。
    """
    from app.utils.fs_access import get_platform_skills_root

    root = get_platform_skills_root()
    if not root or not os.path.isdir(root):
        return set()
    try:
        entries = sorted(os.listdir(root))
    except OSError:
        return set()
    return {
        entry
        for entry in entries
        if not entry.startswith(".")
        and os.path.isfile(os.path.join(root, entry, "SKILL.md"))
    }


def _invalidate_stale_sandbox_skill_seed(
    host_workdir: str, fingerprint: str | None = None, layout: str | None = None
) -> tuple[bool, str | None]:
    """技能集合或权限变了就作废沙箱技能模板，返回 ``(是否已作废, 当前指纹)``。

    AgentScope 的 ``_setup_skills`` 只在 ``skills/.seed`` 为空时打包一次，之后「假定
    上一次运行或用户才是真相来源」永不刷新：新加的技能、改过的脚本、被删除或被禁用的
    技能、以及智能体白名单的增删都不会反映到沙箱里。这里在容器初始化**之前**比对指纹，
    不一致就删掉 ``.seed``——随后的 ``initialize()`` 会按当前 ``skill_paths`` 重新打包，
    顺带把被禁技能挡在包外。

    ``fingerprint`` 由调用方用 :func:`_sandbox_skills_seed_fingerprint` 算好传入（它需要
    await 权限查询）；不传时退化为只看公共技能库内容指纹（老行为，供同步轻量调用与
    测试使用）。指纹不存在（老部署首次升级）同样视为不一致，让历史快照一次性对齐。
    ``layout`` 是技能集合令牌：技能目录与指纹文件都按它分片，缺省即历史单份布局。
    """
    if fingerprint is None:
        fingerprint = _platform_public_skills_fingerprint()
    if fingerprint is None:
        return False, None
    if _read_sandbox_skills_fingerprint(host_workdir, layout) == fingerprint:
        return False, fingerprint

    seed_dir = os.path.join(
        _sandbox_skills_dir(host_workdir, layout), SANDBOX_SKILL_SEED_DIR_NAME
    )
    # 删之前记下这一版 seed 里都有什么：分区同步要靠它区分「seed 提供的技能」
    # 与「agent 自己用技能 API 建的技能」，只清前者，后者必须原样保留。
    _write_sandbox_skill_manifest(host_workdir, _list_visible_entries(seed_dir), layout)
    if os.path.isdir(seed_dir):
        shutil.rmtree(seed_dir, ignore_errors=True)
    logger.info(
        "[workspace] Sandbox skill seed invalidated for %s (skill set or permissions changed)",
        seed_dir,
    )
    return True, fingerprint


def _sync_public_skills_into_sandbox_partitions(
    host_workdir: str, layout: str | None = None
) -> tuple[int, list[str]]:
    """把重建后的 ``.seed`` 同步进已装备的分区，返回 ``(处理条目数, 失败明细)``。

    AgentScope 的分区只在首次出现时从 seed 复制一次（``isdir(partition)`` 即退出），
    所以仅重建 seed 还不够：已有分区的 agent 仍会读到旧技能。这里逐个分区——删掉
    「上一版 seed 装过、这一版没有」的条目（技能被删除/被禁用都属于这种），再从新
    seed 覆盖一遍。

    **纳入个人技能**：seed 里装的是公共 + 个人技能，只按公共技能名单清理会让**被删掉
    的个人技能**永久留在老分区里（模型 ``ls`` 就能翻到）。因此判据改为「上一版 seed
    的账本」（:func:`_read_sandbox_skill_manifest`），并保留公共技能名单作为账本缺失
    时的兜底。分区里其它条目属于 agent 自建技能，一律保留。

    **失败明细必须向上冒泡**：此前 copytree 失败只 warning 然后照常提交指纹，于是
    「这一次没同步成功」被记成「已是最新」，该分区永久缺这个技能且不会重试。
    """
    skills_dir = _sandbox_skills_dir(host_workdir, layout)
    seed_dir = os.path.join(skills_dir, SANDBOX_SKILL_SEED_DIR_NAME)
    if not os.path.isdir(seed_dir):
        return 0, []
    seed_names = set(_list_visible_entries(seed_dir))
    previously_seeded = _read_sandbox_skill_manifest(host_workdir, layout)
    # 公共技能名单**只在账本缺失时**当兜底（本功能上线前就装备好的分区没有账本）。
    # 账本存在时以账本为权威：否则「目录名恰好与某个公共技能同名的 agent 自建技能」
    # 会被当平台残留删掉，而自建技能只存在于这一份里。
    public_names = set() if previously_seeded else _public_skill_directory_names()
    if not seed_names and not public_names:
        return 0, []

    synced = 0
    failed: list[str] = []
    try:
        partitions = sorted(os.listdir(skills_dir))
    except OSError:
        return 0, []
    for entry in partitions:
        if entry == SANDBOX_SKILL_SEED_DIR_NAME or entry.startswith("."):
            continue
        partition = os.path.join(skills_dir, entry)
        if not os.path.isdir(partition):
            continue
        present = _list_visible_entries(partition)
        # 先清残留：上一版 seed 装过、这一版没有的条目（含被删的个人技能），
        # 以及名字落在公共技能名单里但已不在新 seed 的（无账本时的兜底）。
        for name in present:
            if name in seed_names:
                continue
            if name not in previously_seeded and name not in public_names:
                continue
            if name not in previously_seeded:
                logger.info(
                    "[workspace] 无账本兜底：按公共技能名单清掉分区残留 %s/%s",
                    entry,
                    name,
                )
            stale = os.path.join(partition, name)
            try:
                if os.path.isdir(stale) and not os.path.islink(stale):
                    shutil.rmtree(stale)
                else:
                    os.remove(stale)
            except OSError as exc:  # noqa: BLE001
                if os.path.exists(stale):
                    # 删不掉也要冒泡：否则指纹会被提交，这个「平台已认为不存在」的
                    # 技能就永久留在分区里，而提示词恰好教模型去分区里翻技能。
                    logger.warning(
                        "[workspace] Failed to drop stale skill %s: %s", stale, exc
                    )
                    failed.append(f"{entry}/{name}")
                    continue
            synced += 1
        # 再从新 seed 覆盖全部条目（公共 + 个人）。用 staging + os.replace 原子替换：
        # 同用户另一个会话/容器可能正在同一个挂载目录里跑 Bash，先 rmtree 再 copytree
        # 会让它读到「目录不存在」或半个技能。
        for name in sorted(seed_names):
            source = os.path.join(seed_dir, name)
            if not os.path.isdir(source):
                continue
            target = os.path.join(partition, name)
            # 点开头命名：既不会被 _list_visible_entries 当成技能条目，也不会被
            # AgentScope 的技能枚举看到（它只认 partition 下的可见条目）。
            staged = os.path.join(partition, f".tmp-{uuid.uuid4().hex}")
            try:
                shutil.copytree(source, staged, copy_function=_hardlink_or_copy2)
                if os.path.isdir(target) and not os.path.islink(target):
                    # 非空目录无法用 os.replace 直接替换（要求目标为空），先删再换；
                    # 文件/符号链接走 os.replace 本身原子路径。
                    shutil.rmtree(target)
                os.replace(staged, target)
            except OSError as exc:  # noqa: BLE001
                shutil.rmtree(staged, ignore_errors=True)
                logger.warning(
                    "[workspace] Failed to sync skill %s into %s: %s",
                    name,
                    partition,
                    exc,
                )
                failed.append(f"{entry}/{name}")
                continue
            synced += 1
    if synced:
        logger.info(
            "[workspace] Synced %d skill entries into sandbox partitions under %s",
            synced,
            skills_dir,
        )
    if failed:
        logger.warning(
            "[workspace] 技能分区同步失败 %d 项（本次不提交指纹，下次启动重试）：%s",
            len(failed),
            ", ".join(failed[:10]),
        )
    return synced, failed


def _commit_sandbox_skills_fingerprint(
    host_workdir: str, fingerprint: str | None, layout: str | None = None
) -> None:
    """打包成功后才记录指纹，避免打包失败被当成「已是最新」而永久跳过刷新。"""
    if not fingerprint:
        return
    seed_dir = os.path.join(
        _sandbox_skills_dir(host_workdir, layout), SANDBOX_SKILL_SEED_DIR_NAME
    )
    try:
        if not os.path.isdir(seed_dir) or not os.listdir(seed_dir):
            return
    except OSError:
        return
    _write_sandbox_skills_fingerprint(host_workdir, fingerprint, layout)


def _parse_sandbox_cache_key(cache_key: str) -> tuple[str, str, str, str] | None:
    """拆解 ``<root>::<user_key>::<skills_token>::<policy>``；格式不符返回 ``None``。

    ``user_key`` 由 ``_clean_key_part`` 归一化（不含 ``:``），技能集合令牌是纯十六进制
    或 ``noskills``，所以从右侧切三段是安全的。
    """
    parts = str(cache_key or "").rsplit("::", 3)
    if len(parts) != 4:
        return None
    root, user_key, layout, policy = parts
    if not root or not user_key or not policy:
        return None
    return root, user_key, layout, policy


async def _sandbox_skills_snapshot_is_current(
    cache_key: str,
    *,
    skill_paths: list[str] | None,
    team_signature: str | None = None,
) -> bool:
    """该沙箱里的技能快照 / 团队只读挂载是否仍与当前身份一致。

    「容器还活着」≠「容器里的技能集合是对的」：缓存键只由工作区 + 用户口径技能集合
    + 策略决定（智能体白名单不参与），
    管理员禁用/下架技能、公共技能内容改动、个人技能删除都不会改缓存键，于是缓存命中会
    把**老快照**直接交给本次会话——沙箱里依然能 ``ls`` 到、能执行那些技能，直到空闲
    回收（默认 15 分钟）为止。这个函数就是那个核对点，覆盖两种过期：

    ① 技能集合令牌变了（**用户权限的禁用集合**变化 → 挂载目录/容器名都该换）；
       智能体白名单不在此列：它不参与沙箱身份（见 :func:`resolve_sandbox_skill_paths`），
       改白名单只影响应用层可见性，重建容器纯属浪费；
    ② 令牌没变但公共库/个人库内容变了。

    禁用（权限禁用 / 管理端 ``enabled: false``）走的是 ①：两者都会改变
    :func:`discover_platform_skill_paths` 的输出，于是令牌必变——因此这里**不需要**再传
    一份禁用集合，也就不会出现"建沙箱用一份、比指纹用另一份"的漂移（见
    :func:`_sandbox_skills_seed_fingerprint` 的说明）。

    公共技能库读不到时无法重算，仍放行以避免每轮重建；但**指纹文件缺失不能放行**：
    该文件位于沙箱可写的工作区里，删掉它就能让所有内容/权限变更跳过刷新，属于攻击者
    可控的 fail-open。没有可信指纹时宁可重建一次，也不能把旧副本继续交给模型。
    """
    parsed = _parse_sandbox_cache_key(cache_key)
    if parsed is None:
        return True
    root, user_key, layout, policy = parsed
    skill_layout, cached_team_signature = _split_identity_token(layout)
    # 团队只读挂载集合变了（授权新增/撤销/改档、空间停用、部门成员调整）：这台容器里
    # 现在挂着的目录已经不是「这个人该看见的」了，必须换台。`team_signature=None`
    # 表示调用方拿不到当前集合（例如后台清理链路），此时只比技能，不误杀。
    if team_signature is not None and cached_team_signature != str(team_signature or "").strip():
        return False
    # 直挂模式（方案 A）：指纹存在内存字典里，只核对允许的公共技能集合与内容/inode。
    # 令牌必须与创建侧 cache_key 用同一份 skill_paths 口径比对：若公共库中存在被安全过滤
    # 掉的越界软链，用过滤后的 public_paths 比对未过滤的 layout 会导致每轮误判过期死循环。
    direct_recorded = _sandbox_direct_skills_fingerprints.get(cache_key)
    if direct_recorded is not None:
        if skill_paths is None:
            return True
        if _skill_paths_cache_token(skill_paths) != skill_layout:
            return False
        public_paths = _filter_public_skill_paths(skill_paths)
        current_direct = await asyncio.to_thread(
            _selected_public_skills_fingerprint,
            public_paths,
            skill_layout or None,
        )
        if not current_direct:
            return True
        return current_direct == direct_recorded

    if skill_paths is not None and _skill_paths_cache_token(skill_paths) != skill_layout:
        return False
    # 与创建侧同口径：平台本地 IO 走 service 路径（DooD 的 host 映射只供 Docker
    # daemon 挂载；平台容器读不到那个宿主机路径，会因指纹缺失而误判「最新」）。
    service_workdir = _sandbox_skills_service_workdir(root, user_key)
    recorded = _read_sandbox_skills_fingerprint(service_workdir, skill_layout or None)
    if not recorded:
        # 从未真正物化过技能（目录不存在/为空）时没有可泄漏的旧副本，可视为最新；
        # 一旦已有快照，缺指纹就必须判过期，不能把控制文件删除当成“刷新完成”。
        snapshot_dir = _sandbox_skills_dir(service_workdir, skill_layout or None)
        try:
            has_snapshot = os.path.isdir(snapshot_dir) and bool(os.listdir(snapshot_dir))
        except OSError:
            # 读不了目录就无法确认它为空（chmod/IO 故障），按有过快照处理。
            has_snapshot = True
        return not has_snapshot
    if skill_paths is None:
        # 拿不到本次技能集合时，指纹只能按「整个技能库」算，而创建侧记录的是「入选集合」
        # 口径——两者必然不等，比下去就是每轮判过期 → 重建 → 下一轮再判过期。判不了就
        # 放行，与其它「无法判定」分支同一取舍（宁可少失效一次，也不制造重建死循环）。
        return True
    current = await _sandbox_skills_seed_fingerprint(
        service_workdir,
        skill_paths,
        skill_layout or None,
    )
    if not current:
        return True
    return current == recorded


async def _evict_sandbox_cache_entry(
    cache_key: str,
    *,
    reason: str,
    expected_last_used: float | None = None,
) -> int:
    """按缓存键里的策略后缀逐出一台沙箱（Docker / K8s 各自的逐出实现）。

    ``expected_last_used`` 是并发保护：调用方在**判定过期时**记下这台条目的活跃时间，
    逐出前用它确认「缓存里还是我看到的那一台」。不传就是无条件逐出（用户主动停止/重启
    等语义明确的操作）。
    """
    if str(cache_key).endswith(f"::{SANDBOX_POLICY_K8S}"):
        return await _evict_k8s_workspace_cache_entry(
            cache_key, reason=reason, expected_last_used=expected_last_used
        )
    return await _evict_docker_workspace_cache_entry(
        cache_key, reason=reason, expected_last_used=expected_last_used
    )


#: 技能集合目录被回收的最小"年龄"（秒）：刚建好就被回收的目录留着，避免
#: 「切换智能体 → 立即重建 → 再被回收」的抖动把目录反复删了又建。
SANDBOX_SKILLS_DIR_MIN_AGE_SECONDS = 600.0


def _sandbox_skills_dir_is_disposable(host_workdir: str, layout: str) -> bool:
    """该技能集合目录里是否**只有平台可再生**的内容（没有 agent 自建技能）。

    分区（``skills-<layout>/<agent_id>/``）里既可能有平台铺的技能，也可能有 agent 用
    技能 API 自建的技能——后者只存在于这个目录里，删了就真丢了。判据刻意只认
    「当前 seed ∪ 上一版账本」这两个**平台自己的记录**：任何不在里面的条目都当作自建
    技能，整目录保留（刻意的保守，宁可漏收也不丢数据）。

    为什么不再把「公共技能目录名」算进判据：目录名相同不等于同源。agent 完全可以在自己
    的分区里建一个与某个公共技能**同名**的技能（公共技能不在它白名单里时尤其容易发生），
    按名字判就会把它当平台残留，连同整个技能集合目录一起 ``rmtree``——那是不可再生的
    用户数据（已用探针复现）。账本缺失的老分区可能因此少收一次残留，但这换来的是
    「绝不误删自建技能」，方向与 :func:`_sync_public_skills_into_sandbox_partitions`
    的兜底一致。
    """
    skills_dir = _sandbox_skills_dir(host_workdir, layout)
    if not os.path.isdir(skills_dir):
        return False
    seed_dir = os.path.join(skills_dir, SANDBOX_SKILL_SEED_DIR_NAME)
    managed = set(_list_visible_entries(seed_dir))
    managed |= _read_sandbox_skill_manifest(host_workdir, layout)
    for entry in _list_visible_entries(skills_dir):
        if entry == SANDBOX_SKILL_SEED_DIR_NAME:
            continue
        partition = os.path.join(skills_dir, entry)
        if not os.path.isdir(partition) or os.path.islink(partition):
            return False
        for name in _list_visible_entries(partition):
            if name not in managed:
                return False
    return True


def collect_orphan_sandbox_skills_dir(cache_key: str) -> str | None:
    """回收一台已逐出沙箱的技能集合目录（磁盘），返回被删目录或 ``None``。

    ``sandbox/skills-<令牌>`` 是按技能集合分片的物化目录：白名单每变一次就多一份，
    容器被回收后目录却会一直留着（不回收是有原因的——同用户另一台容器可能正挂着它）。
    因此在**逐出这台沙箱之后**、且满足下面全部条件时才删：

    1. 该用户 + 该令牌没有任何活跃缓存条目（进程内别的会话没在用同一集合）；
    2. 目录年龄超过 :data:`SANDBOX_SKILLS_DIR_MIN_AGE_SECONDS`；
    3. 目录里没有 agent 自建技能（见 :func:`_sandbox_skills_dir_is_disposable`）。

    历史单份布局 ``sandbox/skills`` 不在此列（可能装的是旧版本自建技能，见
    :func:`_migrate_legacy_sandbox_skills_dir`）。任何异常都只告警不抛出——回收是
    尽力而为的清理，绝不能影响沙箱逐出本身。
    """
    parsed = _parse_sandbox_cache_key(cache_key)
    if parsed is None:
        return None
    root, user_key, layout, policy = parsed
    if not layout:
        return None
    # 技能分片目录只按技能集合分，不含团队挂载签名（见 `_sandbox_identity_token`）。
    skill_layout = _strip_team_suffix(layout)
    if not skill_layout:
        return None
    prefix = f"{os.path.abspath(root)}::{user_key}::"
    for key in list(_docker_workspace_cache) + list(_k8s_workspace_cache):
        if not isinstance(key, str) or not key.startswith(prefix):
            continue
        parsed_key = _parse_sandbox_cache_key(key)
        if parsed_key is not None and _strip_team_suffix(parsed_key[2]) == skill_layout:
            return None
    # 与创建侧技能播种/清理同口径：GC 是平台本地 IO，必须操作 service 路径，
    # 不能用 DooD 映射后的宿主挂载源（容器内可能根本看不到那棵树）。
    service_workdir = _sandbox_skills_service_workdir(root, user_key)
    skills_dir = _sandbox_skills_dir(service_workdir, skill_layout)
    if not os.path.isdir(skills_dir):
        return None
    try:
        age = time.time() - os.path.getmtime(skills_dir)
    except OSError:
        return None
    if age < SANDBOX_SKILLS_DIR_MIN_AGE_SECONDS:
        return None
    try:
        if not _sandbox_skills_dir_is_disposable(service_workdir, skill_layout):
            return None
    except OSError as exc:  # noqa: BLE001
        logger.debug("[workspace] skills dir inspect failed for %s: %s", skills_dir, exc)
        return None
    # 「先改名再删」：多个副本（或同一进程的多个会话）可能同时判定这份目录是孤儿，
    # 直接 rmtree 会互相踩到半删状态；改名是原子操作，抢不到的那个直接放弃，
    # 抢到的那个再从容删掉自己独占的目录。
    claim = f"{skills_dir}.gc-{uuid.uuid4().hex}"
    try:
        os.replace(skills_dir, claim)
    except OSError as exc:  # noqa: BLE001
        logger.debug("[workspace] skills dir claim skipped for %s: %s", skills_dir, exc)
        return None
    try:
        shutil.rmtree(claim)
    except OSError as exc:  # noqa: BLE001
        logger.warning("[workspace] Failed to reclaim skills dir %s: %s", claim, exc)
        return None
    # 指纹旁文件单独存放（在 ``sandbox/`` 下），一并清掉；账本在目录里已随目录删除
    try:
        os.remove(_sandbox_skills_fingerprint_path(service_workdir, skill_layout))
    except OSError:
        pass
    logger.info("[workspace] Reclaimed orphan sandbox skills dir: %s", skills_dir)
    return skills_dir


def _workspace_id_parts(workspace_id: str) -> tuple[str, str] | None:
    """把容器/Pod 的 ``workspace_id`` 拆回 ``(用户键前缀, 技能集合令牌)``。

    令牌只有两种形态：``noskills``（空技能集）或 12 位十六进制，由
    :func:`_skill_paths_cache_token` 产生。历史命名（``as_ws_<user_key>``，不带令牌）
    返回 ``None``——那是共用的 ``sandbox/skills`` 单份布局，不归这里回收
    （见 :func:`_migrate_legacy_sandbox_skills_dir`）。

    ``prefix`` 可能与原始 ``user_key`` 不同：超长用户键在拼令牌前被
    :func:`_sandbox_user_key_prefix` 压缩过。这种情况下算出的宿主路径根本不存在，
    :func:`collect_orphan_sandbox_skills_dir` 会直接返回 ``None``——安全，不会误删。
    """
    raw = str(workspace_id or "")
    # 先试「带团队挂载签名」的形态：`noskills`/12 位十六进制后面再挂 `-t<12 位十六进制>`。
    # 必须先试它——否则贪婪的 `prefix` 会把 `-t` 和签名一起吞进去，把一个带团队挂载的
    # 沙箱拆成「用户前缀=xxx-<token>-t、技能令牌=<签名>」，进而去回收一个不存在的目录。
    match = re.match(
        r"^(?P<prefix>.+)-(?P<token>noskills|[0-9a-f]{12})-t[0-9a-f]{12}$", raw
    )
    if match is None:
        match = re.match(r"^(?P<prefix>.+)-(?P<token>noskills|[0-9a-f]{12})$", raw)
    if match is None:
        return None
    return match.group("prefix"), match.group("token")


async def _reclaim_orphan_sandbox_skills_dir_for_workspace_id(
    workspace_id: str, *, policy: str
) -> str | None:
    """孤儿容器/Pod 被对账删掉之后，回收它留在宿主机上的技能集合目录。

    **为什么必须单独补这一下**：对账走的是 ``container.delete(force=True)`` /
    ``delete_namespaced_pod``，不经过 :func:`_evict_docker_workspace_cache_entry`，
    而目录回收只挂在逐出路径上。不补，进程每重启一次 ``sandbox/skills-<令牌>`` 就在
    磁盘上多留一份，只增不减（这类目录里还可能有分区副本，体积不小）。

    判据完全复用 :func:`collect_orphan_sandbox_skills_dir`：无活跃缓存条目、
    目录年龄超过 :data:`SANDBOX_SKILLS_DIR_MIN_AGE_SECONDS`、且没有 agent 自建技能。
    ``to_thread`` 是因为它要 ``os.walk`` 整棵目录树，不能卡住事件循环。
    """
    parts = _workspace_id_parts(workspace_id)
    if parts is None:
        return None
    prefix, layout = parts
    try:
        root = await resolve_workspace_root()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] orphan skills dir reclaim skipped: %s", exc)
        return None
    cache_key = f"{os.path.abspath(root)}::{prefix}::{layout}::{policy}"
    try:
        return await asyncio.to_thread(collect_orphan_sandbox_skills_dir, cache_key)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] orphan skills dir reclaim failed: %s", exc)
        return None


#: 已经告警过的「映射不出宿主路径」的路径（避免每次建容器/每个挂载都刷一条）。
_UNMAPPED_HOST_DATA_PATHS_WARNED: set[str] = set()


def _resolve_docker_host_data_path(service_path: str) -> str:
    """Map a platform-container data path to the Docker daemon's host path."""
    abs_path = os.path.abspath(service_path)
    host_data_dir = (
        os.getenv("HOST_DATA_DIR", "").strip()
        or os.getenv("AGENTSCOPE_WORKSPACE_HOST_ROOT", "").strip()
    )
    if not host_data_dir:
        return abs_path

    data_root = "/app/data"
    if abs_path == data_root or abs_path.startswith(f"{data_root}{os.sep}"):
        relative = os.path.relpath(abs_path, data_root)
        return os.path.join(
            os.path.abspath(host_data_dir),
            relative if relative != "." else "",
        )
    # 已经是宿主路径（宿主机直跑 / 调用方自己解析过）：放行。
    host_dir_abs = os.path.abspath(host_data_dir)
    if abs_path == host_dir_abs or abs_path.startswith(f"{host_dir_abs}{os.sep}"):
        return abs_path
    # 配置了 HOST_DATA_DIR、但路径既不在 `/app/data` 也不在 HOST_DATA_DIR 下：说明这个
    # 路径映射不出来。Docker daemon 会按原样当宿主路径解析，找不到就**静默建一个空目录**
    # 挂进来——表现成「挂载了但目录是空的」，排查成本极高。每个路径只告警一次。
    if abs_path not in _UNMAPPED_HOST_DATA_PATHS_WARNED:
        _UNMAPPED_HOST_DATA_PATHS_WARNED.add(abs_path)
        logger.warning(
            "[workspace] 路径无法映射到宿主机数据目录（HOST_DATA_DIR=%s），将按原样下发，"
            "Docker 可能会建空目录：%s",
            host_data_dir,
            abs_path,
        )
    return abs_path


def _resolve_docker_public_docs_source() -> str | None:
    """Return the public docs source path for a Docker bind mount."""
    try:
        from app.utils.fs_paths import get_data_base_dir

        service_path = os.path.join(get_data_base_dir(), "docs")
    except Exception as exc:  # pragma: no cover - defensive startup guard
        logger.warning("[workspace] Failed to resolve public docs path: %s", exc)
        return None

    # The service-side path is the existence check. In DooD deployments the
    # mapped host path may intentionally be invisible inside the platform
    # container, while still being visible to the Docker daemon.
    if not os.path.isdir(service_path):
        return None
    return _resolve_docker_host_data_path(service_path)


def _match_docker_mount_source(
    mounts: list[dict[str, Any]],
    container_target: str,
) -> str | None:
    """从 Docker container.show() 的 ``Mounts`` 列表中匹配目标路径的宿主机源路径。

    采用「精确匹配优先、最长前缀次之」策略，支持 compose 中把
    ``~/.agents/skills:/app/data/skills`` 单独覆盖挂载在 ``/app/data`` 之上的场景。
    """
    norm_target = os.path.normpath(container_target)
    best_dest_len = -1
    best_source: str | None = None
    for item in mounts or []:
        if not isinstance(item, dict):
            continue
        if item.get("Type") not in (None, "", "bind"):
            continue
        dest = str(item.get("Destination") or "").strip()
        source = str(item.get("Source") or "").strip()
        if not dest or not source:
            continue
        norm_dest = os.path.normpath(dest)
        if norm_target == norm_dest:
            return source
        prefix = norm_dest if norm_dest == "/" else f"{norm_dest}/"
        if norm_target.startswith(prefix) and len(norm_dest) > best_dest_len:
            rel = norm_target[len(prefix) :]
            best_dest_len = len(norm_dest)
            best_source = os.path.join(source, rel) if rel else source
    return best_source


_DOCKER_PROC_CONTAINER_ID_PATTERNS = (
    re.compile(r"/docker/containers/([0-9a-f]{64})/"),
    re.compile(r"/docker[-/]([0-9a-f]{64})(?:\.scope|/|$)"),
    re.compile(r"/containers/([0-9a-f]{64})(?:/|$)"),
)


def _detect_self_docker_container_ids() -> list[str]:
    """收集当前平台容器的候选 Docker ID（优先 ``/proc`` 真实 64 位 ID，再回退 hostname）。

    compose 配置自定义 ``hostname:`` 或 ``network_mode: host`` 时，``HOSTNAME`` 不等于
    容器 ID，直接 ``containers.get(HOSTNAME)`` 会 404；从 ``/proc/self/mountinfo`` 与
    ``/proc/self/cgroup`` 提取的 64 位十六进制 ID 不受 hostname 覆盖影响。
    """
    candidates: list[str] = []
    for proc_path in ("/proc/self/mountinfo", "/proc/self/cgroup"):
        try:
            with open(proc_path, "r", encoding="utf-8", errors="ignore") as handle:
                content = handle.read(65536)
        except OSError:
            continue
        for pattern in _DOCKER_PROC_CONTAINER_ID_PATTERNS:
            for match in pattern.finditer(content):
                cid = match.group(1)
                if cid and cid not in candidates:
                    candidates.append(cid)

    for raw in (os.getenv("HOSTNAME", "").strip(), socket.gethostname().strip()):
        if raw and raw not in candidates:
            candidates.append(raw)
    return candidates


async def _probe_docker_self_mount_source(
    container_target: str,
    *,
    warn_on_error: bool = True,
) -> str | None:
    """DooD 模式下通过 Docker Socket 自检当前平台容器，反查 ``container_target`` 的宿主机路径。

    成功结果永久缓存（运行中容器挂载不变）；异常或未命中仅写
    :data:`DOCKER_SELF_MOUNT_NEGATIVE_CACHE_TTL_SECONDS` 短负缓存，避免启动早期
    Docker daemon 短暂不可用导致整进程永久退回 ``.seed`` 复制模式。
    """
    norm_target = os.path.normpath(os.path.abspath(container_target))
    now = time.monotonic()
    cached = _docker_self_mount_source_cache.get(norm_target)
    if cached is not None:
        cached_val, expires_at = cached
        if expires_at is None or now < expires_at:
            return cached_val

    candidate_ids = _detect_self_docker_container_ids()
    if not candidate_ids:
        _docker_self_mount_source_cache[norm_target] = (
            None,
            now + DOCKER_SELF_MOUNT_NEGATIVE_CACHE_TTL_SECONDS,
        )
        return None

    docker_client = None
    last_exc: Exception | None = None
    try:
        import aiodocker

        docker_client = aiodocker.Docker()
        info: dict[str, Any] | None = None
        for cid in candidate_ids:
            try:
                container = await docker_client.containers.get(cid)
                raw_info = await container.show()
                if isinstance(raw_info, dict):
                    info = raw_info
                    break
            except Exception as exc:  # noqa: BLE001 - 尝试下一个候选容器 ID
                last_exc = exc
                continue
        if info is None:
            raise last_exc or RuntimeError("self container not found")

        mounts = info.get("Mounts")
        resolved = _match_docker_mount_source(
            mounts if isinstance(mounts, list) else [],
            norm_target,
        )
        if resolved:
            _docker_self_mount_source_cache[norm_target] = (resolved, None)
            logger.info(
                "[workspace] DooD self-inspect resolved %s -> host %s",
                norm_target,
                resolved,
            )
        else:
            _docker_self_mount_source_cache[norm_target] = (
                None,
                time.monotonic() + DOCKER_SELF_MOUNT_NEGATIVE_CACHE_TTL_SECONDS,
            )
        return resolved
    except Exception as exc:  # noqa: BLE001 - 不可探测时短期负缓存并回退
        if warn_on_error:
            logger.warning(
                "[workspace] DooD self-inspect failed for %s (candidates=%s), "
                "falling back to .seed copy mode and retrying after %.0fs: %s",
                norm_target,
                ",".join(candidate_ids[:3]),
                DOCKER_SELF_MOUNT_NEGATIVE_CACHE_TTL_SECONDS,
                exc,
            )
        else:
            logger.debug(
                "[workspace] DooD self-inspect check skipped for %s (candidates=%s): %s",
                norm_target,
                ",".join(candidate_ids[:3]),
                exc,
            )
        _docker_self_mount_source_cache[norm_target] = (
            None,
            time.monotonic() + DOCKER_SELF_MOUNT_NEGATIVE_CACHE_TTL_SECONDS,
        )
        return None
    finally:
        if docker_client is not None:
            try:
                await docker_client.close()
            except Exception:  # noqa: BLE001
                pass


async def _resolve_docker_host_skills_root() -> str | None:
    """解析 Docker daemon 可见的平台公共技能源根目录；无法确认时返回 ``None``（自动回退 .seed）。

    优先级：
    1. 显式环境变量 ``HOST_SKILLS_DIR``（宿主机直跑模式下校验目录存在性，不存在则告警并
       回退；DooD 容器内若能通过 self-inspect 反查到实际挂载源且与显式值不一致，打 warning）；
    2. 容器化 DooD 环境（存在 ``/.dockerenv`` 或配置了 ``HOST_DATA_DIR`` /
       ``AGENTSCOPE_WORKSPACE_HOST_ROOT``）下：先通过 Docker Socket 自检平台容器自身
       的 ``Mounts``（可精准识别 ``~/.agents/skills:/app/data/skills`` 这类独立子挂载），
       未命中再尝试通过 ``HOST_DATA_DIR`` 映射 ``/app/data/...``；若仍在容器内且均未命中，
       返回 ``None`` 防止把容器私有路径误传给宿主机 Docker daemon；
    3. 宿主机直跑开发模式：直接返回服务侧公共技能绝对路径。
    """
    from app.utils.fs_access import get_platform_skills_root

    service_root = get_platform_skills_root()
    if not service_root or not os.path.isdir(service_root):
        return None
    abs_service_root = os.path.abspath(service_root)
    in_container = os.path.exists("/.dockerenv")

    explicit_host = os.getenv("HOST_SKILLS_DIR", "").strip()
    if explicit_host:
        explicit_abs = os.path.abspath(explicit_host)
        if not in_container:
            if not os.path.isdir(explicit_abs):
                logger.warning(
                    "[workspace] HOST_SKILLS_DIR=%s does not exist on host; "
                    "falling back to .seed copy mode",
                    explicit_abs,
                )
                return None
        else:
            # 显式配置了 HOST_SKILLS_DIR 时自检仅用于一致性比对告警，探测失败不打
            # 「回退 .seed」的误导性 warning。
            probed = await _probe_docker_self_mount_source(
                abs_service_root, warn_on_error=False
            )
            if probed and os.path.normpath(os.path.abspath(probed)) != os.path.normpath(explicit_abs):
                logger.warning(
                    "[workspace] Explicit HOST_SKILLS_DIR=%s differs from container "
                    "mount source %s for %s; please verify deployment config",
                    explicit_abs,
                    probed,
                    abs_service_root,
                )
        return explicit_abs

    has_host_data_env = bool(
        os.getenv("HOST_DATA_DIR", "").strip()
        or os.getenv("AGENTSCOPE_WORKSPACE_HOST_ROOT", "").strip()
    )
    if in_container:
        # 只有在容器内运行时才存在「当前平台容器」可供 Docker Socket 自检；
        # 宿主机直跑开发模式下即使 .env 残留 HOST_DATA_DIR 也不应拿宿主机名去查容器。
        probed = await _probe_docker_self_mount_source(abs_service_root)
        if probed:
            return os.path.abspath(probed)
    if in_container or has_host_data_env:
        if has_host_data_env and (
            abs_service_root == "/app/data"
            or abs_service_root.startswith("/app/data/")
        ):
            return _resolve_docker_host_data_path(abs_service_root)
        if in_container:
            return None

    return abs_service_root


def _resolve_k8s_public_skills_subpath(workspace_root: str | None) -> str | None:
    """若平台公共技能目录位于共享 PVC 挂载根之下，返回相对 POSIX ``subPath``（如 ``skills``）。

    若公共技能目录不在共享 PVC 根下（例如本地/单测回退到 ``~/.agents/skills``），
    返回 ``None``，由调用方优雅回退到旧版 ``.seed`` 副本模式。
    """
    from app.utils.fs_access import get_platform_skills_root
    from app.utils.fs_paths import get_data_base_dir

    service_root = get_platform_skills_root()
    if not service_root or not os.path.isdir(service_root):
        return None
    real_skills = os.path.realpath(os.path.abspath(service_root))

    candidates: list[str] = []
    if workspace_root:
        candidates.append(os.path.dirname(os.path.realpath(os.path.abspath(workspace_root))))
    try:
        candidates.append(os.path.realpath(os.path.abspath(get_data_base_dir())))
    except Exception:  # noqa: BLE001
        pass
    if os.path.isdir("/app/data"):
        candidates.append(os.path.realpath("/app/data"))

    seen: set[str] = set()
    for base in candidates:
        if not base or base in seen or not os.path.isdir(base):
            continue
        seen.add(base)
        try:
            if os.path.commonpath([base, real_skills]) != base:
                continue
        except ValueError:
            continue
        if real_skills == base:
            continue
        rel = os.path.relpath(real_skills, base).replace(os.sep, "/").strip("/")
        if rel and not rel.startswith(".."):
            return rel
    return None


async def _policy_docker_workspace(
    skill_paths: list[str] | None,
    *,
    workspace_id: str | None = None,
    sandbox_user_key: str | None = None,
    workspace_root: str | None = None,
    team_mounts: TeamMountPlan | None = None,
) -> Any:
    """Build an initialized DockerWorkspace (containerized sandbox).

    Runs in a container built from ``base_image`` (or the AgentScope default).
    Bash/file tools are exposed through the container's inline FastMCP stdio
    server seeded via ``default_mcps`` (see workspace_container_mcp). The user
    workspace is mounted at ``/workspace`` and receives isolated child mounts
    for read-only allowed public skills (zero-copy via tmpfs + per-skill ro
    bind mounts, with automatic fallback to ``.seed`` copy when host skills root
    cannot be mapped), read-only personal skills, and read-only public docs.

    ``team_mounts``（见 :mod:`team_mounts`）非空时再挂一层**团队空间只读视图**：
    ``/workspace/.team`` 用 tmpfs 遮罩（不在用户工作区留空目录、也不让用户自建的
    ``team/`` 被当成容器路径），每个有读权限的前缀目录一条 ro bind。容器里只能读，
    写团队仍走宿主文件工具。身份令牌由 ``team_mounts.signature`` 参与计算，
    所以集合一变就是另一台容器（旧容器不被打断，空闲后回收）。
    """
    from app.services.config_service import ConfigService
    from app.services.ai.runtime.agentscope.workspace_container_mcp import (
        GATEWAY_EXTRA_PIP,
        build_container_tool_mcp,
    )
    from agentscope.workspace import DockerWorkspace
    from app.services.ai.runtime.agentscope.docker_workspace import (
        build_docker_workspace_with_extra_binds,
    )
    from app.services.ai.runtime.agentscope.docker_template_patch import (
        SANDBOX_NODE_VERSION,
    )

    DEFAULT_DOCKER_BASE_IMAGE = "python:3.11-slim"
    base_image = (
        await ConfigService.get("sandbox_docker_base_image", "")
    ).strip() or DEFAULT_DOCKER_BASE_IMAGE
    host_workdir = _resolve_docker_sandbox_host_workdir(
        workspace_root=workspace_root,
        sandbox_user_key=sandbox_user_key,
    )
    # 平台进程本地文件操作（技能目录/指纹/清理）必须用容器可见路径。DooD 下
    # ``host_workdir`` 是下发给 Docker daemon 的宿主机路径（HOST_DATA_DIR 映射），
    # 平台容器内未必存在（HOST_DATA_DIR != /app/data 时不存在，os.listdir 静默报空
    # → 旧 layout 清理永远不发生）。``host_workdir`` 只留给挂载源与 AgentScope 参数。
    service_workdir = (
        os.path.join(os.path.abspath(workspace_root), sandbox_user_key)
        if workspace_root and sandbox_user_key
        else host_workdir
    )
    # cgroups 上限必须在创建容器时下发（改完只对新容器生效）：已有容器按空闲回收
    # 重建后才带上新值。
    resource_limits = await _resolve_docker_sandbox_resource_limits()

    extra_bind_mounts: list[tuple[str, str, str]] = []
    tmpfs_mounts: dict[str, str] | None = None
    public_docs_source: str | None = None
    seed_invalidated = False
    skills_fingerprint: str | None = None
    direct_skills_fingerprint: str | None = None
    #: 直挂模式下「目录版本身份」（技能ID + 目录 inode）。写进容器标签，
    #: 让主服务重启后仍能识别「同 ID 发布了新版、目录已被 os.replace 换掉」。
    skills_mount_identity: str | None = None
    direct_mount_active = False
    public_skill_ids: list[str] = []
    effective_skill_paths: list[str] | None = skill_paths
    #: 技能集合令牌 = 这一台沙箱的身份（目录 / 指纹 / 容器名同源）。缺省即单份历史布局。
    layout = _skill_paths_cache_token(skill_paths)
    if host_workdir:
        public_docs_source = _resolve_docker_public_docs_source()
        host_skills_root = await _resolve_docker_host_skills_root()
        allowed_skill_ids = _sandbox_cleanup_allowed_skill_ids(
            skill_paths, service_workdir
        )
        if host_skills_root:
            # 方案 A（零复制直挂）：/workspace/skills 用容器私有 tmpfs 遮蔽宿主 skills/，
            # 再把本次允许的每个公共技能逐个以只读 bind mount 挂到 /workspace/skills/<id>；
            # 向 AgentScope 传 skill_paths=[] 彻底关闭 tar 打包复制，不再在宿主机创建
            # sandbox/skills-<layout> 副本目录。
            direct_mount_active = True
            public_entries = _extract_public_skill_entries(skill_paths)
            public_skill_ids = [sid for sid, _ in public_entries]
            public_paths = [abs_path for _, abs_path in public_entries]
            async with _sandbox_host_prepare_lock(service_workdir):
                # 个人技能源目录以只读 bind mount 挂进沙箱（/workspace/personal-skills），
                # 源目录缺失时 Docker 会直接创建空目录（root 属主），须提前建好。
                os.makedirs(_personal_skills_dir(service_workdir), exist_ok=True)
                os.makedirs(
                    os.path.join(service_workdir, DOCKER_PUBLIC_DIR_NAME, "docs"),
                    exist_ok=True,
                )
                # 令牌变更会创建新的 sandbox/skills-<layout>；旧 layout 目录仍在用户
                # 工作区里（Docker 会整个挂进 /workspace），不禁用技能就还能被模型
                # 直接读到。清理必须在同一把准备锁里，并先确认没有别的 Worker 在用。
                await _run_stale_sandbox_skill_layout_cleanup(
                    service_workdir,
                    current_layout=layout,
                    allowed_skill_ids=allowed_skill_ids,
                    sandbox_user_key=sandbox_user_key,
                    policy=SANDBOX_POLICY_DOCKER,
                )
            direct_mounts, tmpfs_mounts = _build_docker_workspace_direct_skill_mounts(
                host_workdir,
                host_skills_root,
                public_skill_ids,
                public_docs_source,
            )
            extra_bind_mounts = direct_mounts[1:]
            effective_skill_paths = []
            direct_skills_fingerprint = await asyncio.to_thread(
                _selected_public_skills_fingerprint,
                public_paths,
                layout,
            )
            skills_mount_identity = await asyncio.to_thread(
                _sandbox_skills_mount_identity,
                public_paths,
            )
        else:
            # 回退路径（无法映射宿主机公共技能路径时沿用旧版 .seed 复制）
            public_entries = _extract_public_skill_entries(skill_paths)
            public_skill_ids = [sid for sid, _ in public_entries]
            async with _sandbox_host_prepare_lock(service_workdir):
                _migrate_legacy_sandbox_skills_dir(service_workdir, layout)
                os.makedirs(_sandbox_skills_dir(service_workdir, layout), exist_ok=True)
                os.makedirs(_personal_skills_dir(service_workdir), exist_ok=True)
                os.makedirs(
                    os.path.join(service_workdir, DOCKER_PUBLIC_DIR_NAME, "docs"),
                    exist_ok=True,
                )
                seed_invalidated, skills_fingerprint = _invalidate_stale_sandbox_skill_seed(
                    service_workdir,
                    await _sandbox_skills_seed_fingerprint(
                        service_workdir, skill_paths, layout
                    ),
                    layout,
                )
                await _run_stale_sandbox_skill_layout_cleanup(
                    service_workdir,
                    current_layout=layout,
                    allowed_skill_ids=allowed_skill_ids,
                    sandbox_user_key=sandbox_user_key,
                    policy=SANDBOX_POLICY_DOCKER,
                )
            extra_bind_mounts = _build_docker_workspace_mounts(
                host_workdir,
                public_docs_source,
                layout,
            )[1:]

    default_mcp = build_container_tool_mcp()

    # 团队空间只读挂载：与技能直挂同一套路（tmpfs 遮罩父目录 + 逐前缀 ro bind）。
    # 只挂 `plan.entries`（它已经过滤掉不存在的目录），并保证签名与实际挂载集合一致。
    team_signature = ""
    if team_mounts is not None and not team_mounts.is_empty:
        team_specs, team_tmpfs = _resolve_team_readonly_specs(team_mounts)
        # tmpfs 只按「计划非空」加，不按「本次成功挂了几条」加：计划阶段已过滤过不存在的
        # 目录，这里再被跳过只可能是「判断与挂载之间目录被删」的极窄窗口。此时仍把
        # `/workspace/.team` 建成空目录，保持容器形态稳定（否则同一签名会出现「有时有
        # 这个挂载点、有时没有」两种容器，排查时极易误判）。
        extra_bind_mounts = list(extra_bind_mounts) + _team_specs_to_bind_mounts(
            team_specs
        )
        tmpfs_mounts = dict(tmpfs_mounts or {})
        tmpfs_mounts.setdefault(
            DOCKER_WORKSPACE_TEAM_PATH, DOCKER_SANDBOX_TEAM_TMPFS_OPTIONS
        )
        tmpfs_mounts.update(team_tmpfs)
        team_signature = team_mounts.signature

    kwargs: dict[str, Any] = {
        "host_workdir": host_workdir,  # None => ephemeral container
        "default_mcps": [default_mcp],
        # AgentScope 2.0.9 起网关镜像以 ``--no-deps`` 安装 agentscope，容器内跑
        # 内置 Bash/Read/Write 工具所需的依赖不再被自动带入，须显式补齐（否则
        # 沙箱 Bash 报 "HTTP 500: No module named 'docstring_parser'"）。此处的
        # 取值必须与 docker_prebuild._prepare_context 完全一致：extra_pip 会写入
        # requirements.txt 并参与镜像 tag 的 SHA256 计算，不一致会导致预构建的
        # 镜像无法被运行时命中，退化为每次现场构建。
        "extra_pip": list(GATEWAY_EXTRA_PIP),
        "skill_paths": effective_skill_paths,
        "base_image": base_image,
        # 沙箱内置 node/npm/npx（写死在 docker_template_patch.SANDBOX_NODE_VERSION）：
        # 技能的 scripts/*.js 与 npx 启动的 MCP 服务都依赖它，而基座
        # python:3.11-slim 并不自带。此处取值必须与 docker_prebuild._prepare_context
        # 完全一致——它参与镜像 tag 的 SHA256，不一致会让预构建的镜像永远命不中。
        "node_version": SANDBOX_NODE_VERSION,
    }
    if workspace_id:
        kwargs["workspace_id"] = workspace_id

    for attempt in range(2):
        adapter_kwargs: dict[str, Any] = {
            "extra_bind_mounts": extra_bind_mounts,
            "resource_limits": resource_limits,
        }
        if tmpfs_mounts:
            adapter_kwargs["tmpfs_mounts"] = tmpfs_mounts
        extra_labels: dict[str, str] = {}
        if direct_mount_active and skills_mount_identity:
            # 目录版本身份写进容器标签：仅作前向兼容 / 可观测元数据。当前 aiodocker 的
            # create_or_replace 对已存在容器恒判 config 不一致、每次删旧重建，重启后本就
            # 不会复用旧容器；若将来改为按标签复用，此标签即可直接作为失配判据。
            extra_labels[SANDBOX_SKILLS_MOUNT_IDENTITY_LABEL] = skills_mount_identity
        if team_signature:
            # 仅可观测元数据（排查时能一眼看出这台容器挂的是哪一套团队目录）；
            # 拦截靠身份令牌里的 `-t<hash>`，不是这个标签。
            extra_labels[SANDBOX_TEAM_MOUNT_IDENTITY_LABEL] = team_signature
        if extra_labels:
            adapter_kwargs["extra_labels"] = extra_labels
        workspace = build_docker_workspace_with_extra_binds(
            DockerWorkspace,
            **adapter_kwargs,
            **kwargs,
        )
        try:
            await workspace.initialize()
        except Exception as exc:  # noqa: BLE001
            await _close_workspace_safely(workspace, reason="Docker initialization failure")
            if attempt == 0 and _docker_init_is_retryable(exc):
                await asyncio.sleep(DOCKER_WORKSPACE_INIT_RETRY_DELAY_SECONDS)
                continue
            reason_code = _docker_init_reason_code(exc)
            raise DockerSandboxUnavailableError(
                str(exc),
                reason_code=reason_code,
            ) from exc
        await apply_sandbox_gateway_timeout(workspace)
        # 文件工具（宿主侧 Read/Grep）要靠这份计划把 `/workspace/.team/...` 翻回磁盘路径。
        # 挂在对象上而不是重新算：映射必须与容器里**实际挂上的**那份集合一致。
        workspace._platform_sandbox_team_mount_plan = (
            team_mounts or EMPTY_TEAM_MOUNT_PLAN
        )

        if service_workdir and not direct_mount_active:
            # 回退模式：initialize() 里 AgentScope 已按最新 skill_paths 重新打包 seed，
            # 把公共技能同步进既有分区后再记录指纹。
            sync_failed: list[str] = []
            if seed_invalidated:
                _, sync_failed = _sync_public_skills_into_sandbox_partitions(
                    service_workdir, layout
                )
            if not sync_failed:
                _commit_sandbox_skills_fingerprint(
                    service_workdir, skills_fingerprint, layout
                )
        workspace._platform_sandbox_policy = SANDBOX_POLICY_DOCKER
        workspace._platform_execution_backend = SANDBOX_POLICY_DOCKER
        workspace._platform_sandbox_public_docs_mounted = public_docs_source is not None
        workspace._platform_sandbox_skills_direct_mounted = direct_mount_active
        workspace._platform_sandbox_allowed_public_skill_ids = frozenset(public_skill_ids)
        workspace._platform_sandbox_seed_skills_dir = (
            # 这是给平台进程 ``os.path.isdir`` / 读取校验用的路径，不是下发给
            # Docker daemon 的挂载源：DooD 下 host_workdir 可能只有宿主机可见，
            # 必须和本分支实际播种/清理使用的 service_workdir 保持一致。
            _sandbox_skills_dir(service_workdir, layout)
            if (service_workdir and not direct_mount_active)
            else None
        )
        workspace._platform_sandbox_skill_layout = "flat" if direct_mount_active else "seed"
        workspace._platform_sandbox_direct_skills_fingerprint = direct_skills_fingerprint
        workspace._platform_workspace_id = workspace_id or getattr(
            workspace, "workspace_id", None
        )
        container = getattr(workspace, "_container", None)
        workspace._platform_container_id = getattr(container, "id", None)
        from datetime import datetime, timezone
        workspace._platform_started_at = datetime.now(timezone.utc).isoformat()
        return workspace

    raise AssertionError("Docker workspace initialization retry loop did not return")


async def _close_workspace_safely(workspace: Any, *, reason: str) -> None:
    """初始化失败时尽力释放已创建的沙箱或临时凭据。"""
    close = getattr(workspace, "close", None)
    if not callable(close):
        return
    try:
        result = close()
        if inspect.isawaitable(result):
            await result
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "[workspace] Failed to close workspace after %s error_type=%s",
            reason,
            type(exc).__name__,
        )


def _skill_paths_cache_token(skill_paths: list[str] | None) -> str:
    """技能集合的稳定令牌：`「同一用户 + 不同技能集合」的沙箱身份`。

    沙箱的**物理身份**（容器名 / Pod 名 / 挂载的技能目录）与缓存条目必须是 1:1：
    缓存键含令牌而容器名只按用户唯一时，同一用户的第二个技能集合会在
    ``create_or_replace`` 里把第一个集合**正在用的容器 stop+delete+create**，而第一个
    条目仍留在缓存里、``is_alive`` 仍为 True（它只是个布尔属性，不反映容器真实状态），
    于是那个智能体后续所有 Bash 都打在已删除的容器上。反过来说，物理身份若只按用户
    唯一，两个集合还会共用同一份 ``.seed``，出现「看不到自己白名单里的技能、却看得到
    别人的」以及禁用治理互相失效。

    因此令牌同时被用于：缓存键、容器/Pod 名、技能目录名、指纹。它必须区分
    **来源**（同名技能可能同时存在于公共库与个人库，内容不同），所以哈希里带
    ``abspath`` 而不是只取 basename；workspace 根对同一用户固定，不会因此抖动。
    """
    entries = sorted(
        {
            f"{os.path.basename(os.path.abspath(path))}|{os.path.abspath(path)}"
            for path in (skill_paths or [])
            if str(path).strip()
        }
    )
    if not entries:
        return "noskills"
    return hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest()[:12]


def _sandbox_identity_token(
    skill_paths: list[str] | None,
    team_signature: str | None = None,
) -> str:
    """沙箱的**物理身份令牌** = 技能集合令牌 [+ ``-t<团队挂载签名>``]。

    为什么团队集合要进身份：只读挂载撤权后，只要容器还活着，里面仍挂着旧的可读目录，
    直到空闲回收（默认 15 分钟）。唯一能让「撤权 = 换台」的开关就是身份令牌——它一变，
    缓存键、容器/Pod 名、只读入口的令牌比对全部跟着失效。

    为什么是**后缀**而不是把它并进技能哈希：``layout``（技能目录分片名与指纹文件名）
    也用技能令牌，并进去会让每次授权调整都复制一整份 ``sandbox/skills-<layout>``，
    而技能目录跟团队授权毫无关系。后缀方案下技能侧一个字节都不用改。

    为什么**空集合不加后缀**：零团队授权的用户容器名/缓存键与改造前逐字节一致，
    上线不会引发一次全平台沙箱重建。
    """
    token = _skill_paths_cache_token(skill_paths)
    signature = str(team_signature or "").strip()
    if not signature:
        return token
    return f"{token}-t{signature}"


_TEAM_SIGNATURE_SUFFIX_RE = re.compile(r"-t([0-9a-f]{12})$")


def _split_identity_token(token: str | None) -> tuple[str, str]:
    """把身份令牌拆成 ``(技能集合令牌, 团队挂载签名)``；没有后缀时签名是空串。

    技能令牌本身只会是 ``noskills`` 或 12 位十六进制，永远不会以 ``-t<hash>`` 结尾，
    所以这个后缀是可逆的。凡是「把身份令牌当技能 layout 用」的地方（技能目录名、
    指纹文件名、令牌比对）都必须先过这里，否则团队授权一变化就会去找一个不存在的
    ``skills-<token>-t<hash>`` 目录，表现为「技能目录莫名消失」。
    """
    text = str(token or "").strip()
    match = _TEAM_SIGNATURE_SUFFIX_RE.search(text)
    if not match:
        return text, ""
    return text[: match.start()], match.group(1)


def _strip_team_suffix(token: str | None) -> str:
    """只取技能部分（见 :func:`_split_identity_token`）。"""
    return _split_identity_token(token)[0]


def _expected_team_signature(
    user_info: Mapping[str, Any] | None,
    policy: str,
) -> str | None:
    """只读入口用的「当前应有的团队挂载签名」；**无法判定时返回 ``None``**。

    只读入口（终端 / 状态 / exec）不能 `await` 一次 ACL 快照加载（会把并发请求的时序
    打散），所以这里只用两种同步来源：请求入口已注入的 `fs_acl`，或进程内上一次权威
    解析结果。两者都没有时返回 ``None`` —— 调用方据此跳过团队维度核对（不误杀），
    与技能维度「判不了就放行」的既有取舍一致。

    Docker 与 K8s 都挂团队目录（K8s 用 subPath，见 P2），两者口径一致：
    判不了返回 ``None``（调用方跳过团队维度核对，不误杀），判得了返回签名。
    其它策略（e2b/ssh/local）不挂团队目录，期望签名恒为空串。
    """
    if policy not in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
        return ""
    if policy == SANDBOX_POLICY_K8S and k8s_team_mounts_capability_sync() is False:
        # 这张部署挂不上团队目录（独立空卷 / PVC 探测失败）：取用侧会把计划降级为空、
        # Pod 名不带 `-t`，所以期望侧必须同样为空，否则每轮判失配 → 每轮重建 Pod，
        # 终端/状态入口也会被永久判「沙箱已过期」（评审 C1）。
        return ""
    plan = None
    try:
        plan = plan_from_user_snapshot(user_info)
    except Exception:  # noqa: BLE001 - 判定不了就当无法判定
        plan = None
    if plan is None:
        plan = cached_team_mount_plan_or_none(user_info)
    if plan is None:
        return None
    if policy == SANDBOX_POLICY_K8S:
        user_key = _sandbox_user_key_from_user_info(user_info)
        if user_key and _k8s_team_mount_failure_active(user_key, plan.signature):
            # 这套团队目录上次让 Pod 起不来（熔断窗口内），取用侧会把计划降级为空、
            # Pod 名不带 `-t`。期望侧必须同样为空，否则键与期望不一致 → 每轮判过期。
            return ""
    return plan.signature


def _extract_full_identity_token(
    workspace_id: str | None,
    user_key: str,
    *,
    policy: str = SANDBOX_POLICY_DOCKER,
) -> str | None:
    """从容器/Pod 名里取**完整**身份令牌（含 ``-t<团队签名>``）；格式不符返回 ``None``。

    :func:`_extract_layout_token_from_workspace_id` 只取技能那一段（技能分片要用它），
    但只读入口核对团队维度时必须比完整令牌，否则带旧团队签名的容器会被判「没问题」。
    """
    raw = str(workspace_id or "").strip()
    if not raw or not user_key:
        return None
    if raw.startswith("as_ws_"):
        raw = raw[len("as_ws_") :]
    elif raw.startswith("as-ws-"):
        raw = raw[len("as-ws-") :]
    match = re.search(r"-((?:noskills|[0-9a-f]{12})(?:-t[0-9a-f]{12})?)$", raw)
    if not match:
        return None
    token = match.group(1)
    prefix = raw[: match.start()]
    expected_prefix = _sandbox_user_key_prefix(user_key, len(token))
    if prefix == expected_prefix:
        return token
    if policy == SANDBOX_POLICY_K8S:
        safe_expected = re.sub(r"[^a-z0-9-]", "-", expected_prefix.lower())
        if prefix.lower() == safe_expected:
            return token
    return None


def _docker_workspace_cache_key(
    root: str,
    user_key: str,
    skill_paths: list[str] | None,
    team_signature: str | None = None,
) -> str:
    """Docker 沙箱缓存键（含身份令牌 = 技能集合 + 团队只读挂载签名）。

    获取与查询（``is_already_alive`` / 逐出 / 状态）必须用同一个函数算键：任何一处
    手写键格式都会退化成"永远未命中"，表现为沙箱状态查询失灵或 lazy 代理重复创建。
    """
    return (
        f"{os.path.abspath(root)}::{user_key}::"
        f"{_sandbox_identity_token(skill_paths, team_signature)}::{SANDBOX_POLICY_DOCKER}"
    )


#: K8s 团队挂载能力判定的进程内结论：``None`` 未知、``True``/``False`` 上次探测结果。
#:
#: 为什么必须两侧同时降级：降级不能只改「取用侧」（``_acquire_k8s_workspace`` 重算
#: cache_key / Pod 名）——期望侧（:func:`_expected_team_signature`、会话缓存的过期核对、
#: 目录清单的 ``paths.bash``）如果还按非空计划算，就会出现「Pod 名说没挂、期望说要挂」，
#: 于是每轮判过期、每轮重建 Pod，终端也永久被拒（评审 C1）。期望侧是同步函数不能
#: ``await`` 探测，只能读这里上一次的结论。
_K8S_TEAM_MOUNTS_CAPABILITY: bool | None = None
_K8S_TEAM_MOUNTS_CAPABILITY_AT: float = 0.0

#: 能力结论的有效期（秒）。**必须不短于底层 PVC 探测缓存**（``_PLATFORM_PVC_CACHE_TTL_SECONDS``
#: = 300s）：否则会出现「能力结论已过期 → 期望侧按非空签名算」，而底层探测缓存仍返回
#: 旧结论、现役 Pod 无 `-t` 的窗口，表现为每轮判过期。过期后重新探测即可自愈。
K8S_TEAM_MOUNTS_CAPABILITY_TTL_SECONDS = 300.0


def k8s_team_mounts_capability_sync() -> bool | None:
    """**同步**读 K8s 团队挂载能力；``None`` 表示未探测或已过期（判不了就不降级）。

    只有明确的 ``False`` 才意味着「这张部署挂不上团队目录」，调用方据此把期望签名
    对齐成空串。``None`` 必须按「不确定」处理，绝不能当成不可用（否则会把能挂的部署
    误降级，白白让所有人失去团队视图）。
    """
    if _K8S_TEAM_MOUNTS_CAPABILITY is None:
        return None
    if (
        time.monotonic() - _K8S_TEAM_MOUNTS_CAPABILITY_AT
    ) > K8S_TEAM_MOUNTS_CAPABILITY_TTL_SECONDS:
        return None
    return _K8S_TEAM_MOUNTS_CAPABILITY


def _set_k8s_team_mounts_capability(available: bool) -> None:
    """写入能力结论（由异步探测链路调用，供同步期望侧读取）。"""
    global _K8S_TEAM_MOUNTS_CAPABILITY, _K8S_TEAM_MOUNTS_CAPABILITY_AT
    _K8S_TEAM_MOUNTS_CAPABILITY = bool(available)
    _K8S_TEAM_MOUNTS_CAPABILITY_AT = time.monotonic()


#: 「该用户这套团队签名挂不上」的短期记忆：``{(user_key, signature): 失效时刻}``。
#:
#: 为什么需要：团队挂载是 subPath 挂载，PVC 里目录缺失时 Pod 会卡在
#: ``ContainerCreating`` 直到 120s 超时——这不是「慢」，是「永远起不来」。而签名不变，
#: 下一次取用会撞同一份坏 spec。这里的语义是**该用户、这套授权**熔断：跳过团队目录
#: 让沙箱先可用（与 Docker「挂不上就不挂」同语义），10 分钟后重试，绝不误伤其它用户。
_K8S_TEAM_MOUNT_FAILURES: dict[tuple[str, str], float] = {}

#: 团队挂载失败熔断时长（秒）。
K8S_TEAM_MOUNT_FAILURE_TTL_SECONDS = 600.0


def _k8s_team_mount_failure_active(user_key: str, signature: str) -> bool:
    """该用户这套团队签名是否处于「挂不上」熔断窗口内（过期自动清理）。"""
    if not signature:
        return False
    key = (str(user_key or ""), str(signature))
    expire_at = _K8S_TEAM_MOUNT_FAILURES.get(key)
    if expire_at is None:
        return False
    if time.monotonic() >= expire_at:
        _K8S_TEAM_MOUNT_FAILURES.pop(key, None)
        return False
    return True


def _mark_k8s_team_mount_failure(user_key: str, signature: str) -> None:
    """记录一次团队挂载失败（进入熔断窗口，期间该用户的沙箱不带团队目录）。"""
    if not signature:
        return
    now = time.monotonic()
    # 顺手清掉过期条目：这个字典的键是「用户 × 签名」，长期只增不减会缓慢泄漏。
    if len(_K8S_TEAM_MOUNT_FAILURES) >= 256:
        for stale_key in [
            k for k, expire_at in _K8S_TEAM_MOUNT_FAILURES.items() if expire_at <= now
        ]:
            _K8S_TEAM_MOUNT_FAILURES.pop(stale_key, None)
    _K8S_TEAM_MOUNT_FAILURES[(str(user_key or ""), str(signature))] = (
        now + K8S_TEAM_MOUNT_FAILURE_TTL_SECONDS
    )


def _sandbox_user_key_from_user_info(
    user_info: Mapping[str, Any] | None,
) -> str | None:
    """从 ``user_info`` 反推沙箱用户键（熔断与身份判定的同步入口共用一份口径）。"""
    info = dict(user_info or {})
    return _resolve_sandbox_user_key(
        user_id=info.get("user_id") or info.get("id"),
        user_name=info.get("user_name") or info.get("username"),
        user_info=info,
    )


def team_bash_readonly_view_available(
    sandbox_policy: str | None,
    user_info: Mapping[str, Any] | None = None,
) -> bool:
    """当前运行时是否真的会把团队目录以只读视图挂进沙箱 Bash。

    与目录清单同口径：只有 Docker/K8s；K8s 还要看全局挂载能力，以及该用户当前
    授权签名的挂载失败熔断。传入 ``user_info`` 时再按当前 ACL 快照确认确有挂载
    条目；拿不到快照（无法确认）按无视图保守处理，避免给出不存在的路径。
    """
    policy = str(sandbox_policy or "").strip().lower()
    if policy not in {"docker", "k8s"}:
        return False
    if policy == "k8s":
        try:
            if k8s_team_mounts_capability_sync() is False:
                return False
        except Exception:  # noqa: BLE001 - 读不到能力时按「可能有挂载」处理
            return True
    if not user_info:
        return True
    try:
        plan = plan_from_user_snapshot(user_info)
    except Exception:  # noqa: BLE001 - 清单可读性不能因挂载计划失败而崩
        plan = None
    if plan is None or not plan.entries:
        return False
    if policy == "k8s":
        user_key = _sandbox_user_key_from_user_info(user_info)
        if user_key and _k8s_team_mount_failure_active(user_key, plan.signature):
            return False
    return True


async def _k8s_shared_pvc_available_for_team(
    config_overrides: Mapping[str, Any] | None = None,
) -> bool:
    """K8s 沙箱是否挂着**共享 PVC**（团队目录的唯一可挂源）。

    独立空卷（``sandbox_k8s_existing_pvc=none``）或自动探测失败时返回 ``False``：
    这种部署下 PVC 里没有 ``team/``，任何团队挂载都无处可来，必须整体降级。
    判定失败按「不可用」处理（fail-closed 到零挂载），绝不猜——猜错的代价是
    「Pod 名说挂了、实际零挂载」，比少挂一次难查得多。
    """
    try:
        from app.services.ai.runtime.agentscope.k8s_workspace import resolve_shared_pvc

        raw = (
            await _sandbox_config_value(
                "sandbox_k8s_existing_pvc", "", config_overrides
            )
        ).strip()
        resolution = await resolve_shared_pvc(raw)
        available = bool(resolution.get("pvc"))
    except Exception:  # noqa: BLE001 - 判定不了就不挂，不能拖垮沙箱创建
        logger.warning(
            "[workspace] 判定 K8s 共享数据卷失败，本次不挂团队目录", exc_info=True
        )
        available = False
    # 结论写进进程内缓存：同步的期望侧（`_expected_team_signature` / 目录清单）
    # 下一轮要读到同一结论，否则会出现「键说没挂、期望说要挂」的每轮重建。
    _set_k8s_team_mounts_capability(available)
    return available


def _k8s_workspace_cache_key(
    root: str,
    user_key: str,
    skill_paths: list[str] | None,
    team_signature: str | None = None,
) -> str:
    """K8s 沙箱缓存键（含身份令牌），语义同 Docker 版。"""
    return (
        f"{os.path.abspath(root)}::{user_key}::"
        f"{_sandbox_identity_token(skill_paths, team_signature)}::{SANDBOX_POLICY_K8S}"
    )


def _sandbox_workspace_id(
    user_key: str,
    skill_paths: list[str] | None,
    team_signature: str | None = None,
) -> str:
    """沙箱的物理标识 = 用户 + 技能集合令牌（容器名 / Pod 名 / 挂载目录共用）。

    AgentScope 用 ``workspace_id`` 推导容器名（``as_ws_<id>``）与 Pod 名
    （``as-ws-<sanitize(id)>``），所以把令牌放进这里，物理沙箱才与缓存条目一一对应。

    **先压缩用户键再拼令牌**：K8s 的 ``_k8s_safe_name`` 只保留前 63 字符（合法化是
    1:1 字符替换，不会变长），若用户名很长，令牌会被一起截掉——同一用户的多个技能集合
    就撞成同一个 Pod 名（第二个 Pod 直接 AlreadyExists）。预留 ``as-ws-`` 前缀与
    分隔符的长度后压缩用户键，令牌就一定能存活；完整身份另有容器/Pod 标签
    （``agentscope.workspace.id``）承载。

    ``team_signature`` 非空时令牌末尾带 ``-t<hash>``（见 :func:`_sandbox_identity_token`）：
    团队授权一变就是另一台沙箱，正在跑旧容器任务不受影响（新容器名不同，不会
    ``create_or_replace`` 掉旧容器）。
    """
    token = _sandbox_identity_token(skill_paths, team_signature)
    return f"{_sandbox_user_key_prefix(user_key, len(token))}-{token}"


def _sandbox_user_key_prefix(user_key: str, token_len: int) -> str:
    """把用户键压到「拼上令牌后仍不超过 63 字符」，超长部分用哈希尾缀保唯一。

    不做简单截断：两个前缀相同的长用户键（例如 SSO 长邮箱）被截成同一前缀后，拼上
    相同令牌就是同一个容器/Pod 名——Docker 侧表现为互相 ``stop+delete``，K8s 侧表现为
    Pod ``AlreadyExists``。这里用 ``sha256(user_key)`` 的前 8 位替换被裁掉的部分，
    32 位熵加上必须共享的前缀，实际不可能相撞。
    """
    budget = max(1, 63 - len("as-ws-") - token_len - 1)
    if len(user_key) <= budget:
        return user_key
    digest = hashlib.sha256(user_key.encode("utf-8")).hexdigest()[:8]
    keep = max(1, budget - len(digest) - 1)
    return f"{user_key[:keep]}-{digest}"


def _conversation_workdir(root: str, user_key: str, conversation_id: str) -> str:
    """会话工作区绝对路径（与 :func:`resolve_session_workdir` 同一套拼法）。

    单独抽出来是因为只读入口（状态/终端）手里只有已解析好的 ``user_key``，
    不该再要求调用方把 user_id/user_name/user_info 传一遍。
    """
    return os.path.join(
        os.path.abspath(root),
        user_key,
        USER_SESSIONS_DIR_NAME,
        _clean_key_part(conversation_id, "conversation"),
    )


def _conversation_sandbox_workspace_id(
    *,
    root: str | None,
    user_key: str,
    conversation_id: str | None,
    policy: str,
) -> str | None:
    """该会话**当前挂着**的沙箱 ``workspace_id``（精确到技能集合），取不到返回 None。

    同一用户可能同时有多台沙箱（每个技能集合一台）。只读入口（终端/状态）如果没有
    技能上下文，只能"取某一台"，用户点终端就可能进到**另一个**智能体的沙箱。会话的
    工作区登记（``_workspace_sandbox_refs``）里存着「会话+技能集合+策略 → 沙箱缓存键」，
    据此可以算回该会话真正在用的那一台。
    """
    if not root or not str(conversation_id or "").strip():
        return None
    workdir = _conversation_workdir(root, user_key, str(conversation_id).strip())
    workspace_prefix = f"{workdir}::"
    policy_suffix = f"::{policy}"
    cache = (
        _docker_workspace_cache
        if policy == SANDBOX_POLICY_DOCKER
        else _k8s_workspace_cache
    )
    for workspace_cache_key, sandbox_cache_key in list(_workspace_sandbox_refs.items()):
        if not isinstance(workspace_cache_key, str) or not isinstance(sandbox_cache_key, str):
            continue
        if not workspace_cache_key.startswith(workspace_prefix):
            continue
        if not sandbox_cache_key.endswith(policy_suffix):
            continue
        workspace = cache.get(sandbox_cache_key)
        if workspace is None:
            continue
        workspace_id = getattr(workspace, "_platform_workspace_id", None) or getattr(
            workspace, "workspace_id", None
        )
        if workspace_id:
            return str(workspace_id)
    return None


def _find_cached_docker_workspace(
    root: str, user_key: str, *, conversation_id: str | None = None
) -> Any:
    """取该用户在给定 root 下的活跃 Docker 沙箱缓存条目。

    给了 ``conversation_id`` 就优先返回**该会话正在用的那一台**（精确到技能集合）；
    同一用户存在多个技能集合的沙箱时，没有会话上下文按最近活跃时间倒序取最新的一台
    （避免字典插入顺序把最早创建的旧令牌老容器排在前面）。
    """
    prefix = f"{os.path.abspath(root)}::{user_key}::"
    workspace_id = _conversation_sandbox_workspace_id(
        root=root,
        user_key=user_key,
        conversation_id=conversation_id,
        policy=SANDBOX_POLICY_DOCKER,
    )
    candidates: list[tuple[float, int, Any]] = []
    for index, (key, workspace) in enumerate(_docker_workspace_cache.items()):
        if not key.startswith(prefix):
            continue
        if workspace_id is None:
            last_used = float(_docker_workspace_last_used.get(key, 0.0))
            candidates.append((last_used, index, workspace))
            continue
        cached_id = getattr(workspace, "_platform_workspace_id", None) or getattr(
            workspace, "workspace_id", None
        )
        if str(cached_id or "") == workspace_id:
            return workspace
    if workspace_id is None:
        if not candidates:
            return None
        return max(candidates, key=lambda item: (item[0], item[1]))[2]
    # 会话登记里有但缓存对象已不在：退回"最新活跃的一台"，保持入口可用性（状态/终端只是
    # 只读观测，宁可给一台该用户的沙箱，也不要报"沙箱不存在"）。
    return _find_cached_docker_workspace(root, user_key)


def _find_cached_k8s_workspace(
    root: str, user_key: str, *, conversation_id: str | None = None
) -> Any:
    """取该用户在给定 root 下的活跃 K8s 沙箱缓存条目（语义同 Docker 版）。"""
    prefix = f"{os.path.abspath(root)}::{user_key}::"
    workspace_id = _conversation_sandbox_workspace_id(
        root=root,
        user_key=user_key,
        conversation_id=conversation_id,
        policy=SANDBOX_POLICY_K8S,
    )
    candidates: list[tuple[float, int, Any]] = []
    for index, (key, workspace) in enumerate(_k8s_workspace_cache.items()):
        if not key.startswith(prefix):
            continue
        if workspace_id is None:
            last_used = float(_k8s_workspace_last_used.get(key, 0.0))
            candidates.append((last_used, index, workspace))
            continue
        cached_id = getattr(workspace, "_platform_workspace_id", None) or getattr(
            workspace, "workspace_id", None
        )
        if str(cached_id or "") == workspace_id:
            return workspace
    if workspace_id is None:
        if not candidates:
            return None
        return max(candidates, key=lambda item: (item[0], item[1]))[2]
    return _find_cached_k8s_workspace(root, user_key)


def _docker_container_name(workspace_id: str) -> str:
    """与 AgentScope ``DockerWorkspace`` 一致的容器名（``as_ws_<workspace_id>``）。"""
    return f"as_ws_{workspace_id}"


def _sandbox_workspace_id_pattern(user_key: str) -> str:
    """匹配某用户所有可能的 workspace_id：历史 ``<user_key>`` 或 ``<用户键前缀>-<令牌>``。

    令牌形态有两类：``noskills`` / 12 位十六进制（技能集合），以及它们末尾再挂
    ``-t<12 位十六进制>`` 的团队挂载签名变体。长度不同会让
    :func:`_sandbox_user_key_prefix` 压出不同的用户键前缀，所以四种组合都要列进候选
    （用户键不长时前缀就是它自身，四个变体自然收敛成同一个）。

    只读入口（终端/状态）就是靠这个模式反查容器的，漏掉带团队后缀的形态会让
    「有团队授权的用户」在终端里被告知「沙箱不存在」。
    """
    team_suffix = r"(?:-t[0-9a-f]{12})?"
    tokens = rf"(?:noskills|[0-9a-f]{{12}}){team_suffix}"
    variants = {re.escape(user_key)}
    for token_len in {12, len("noskills"), 12 + 14, len("noskills") + 14}:
        prefix = _sandbox_user_key_prefix(user_key, token_len)
        variants.add(rf"{re.escape(prefix)}-{tokens}")
    return rf"(?:{'|'.join(sorted(variants))})"


def _docker_workspace_label_filters() -> dict[str, list[str]]:
    """构造符合 Docker Engine API 规范的容器标签过滤条件。

    Docker ``/containers/json`` 的 ``filters`` 要求 ``map[string][]string``，而
    ``aiodocker.containers.DockerContainers.list`` 不会调用 ``clean_filters``，
    若传入标量字符串 ``{"label": "agentscope.workspace=true"}`` 会被直接序列化
    成非数组 JSON，Docker Daemon 100% 返回 400 Bad Request，导致孤儿清理与标签
    反查全部失效。因此这里始终返回单元素列表。
    """
    return {"label": ["agentscope.workspace=true"]}


async def _docker_sandbox_container_names(
    client: Any,
    *,
    user_key: str,
    root: str | None = None,
    conversation_id: str | None = None,
) -> list[str]:
    """该用户当前所有沙箱容器的名字（每技能集合一台，可能是多台）。

    只读入口（状态/终端/停止/重启）没有技能集合上下文，容器名又带令牌，所以不能
    再拼 ``as_ws_<user_key>``。这里按 AgentScope 的容器标签
    （``agentscope.workspace.id`` + ``agentscope.workspace=true``）反查，顺序为：
    会话登记里确认在用的那一台 → 进程内缓存已知的 → 标签扫描命中的（按创建时间倒序）
    → 历史无令牌命名（老部署兜底）。
    """
    names: list[str] = []
    if root and conversation_id:
        exact_id = _conversation_sandbox_workspace_id(
            root=root,
            user_key=user_key,
            conversation_id=conversation_id,
            policy=SANDBOX_POLICY_DOCKER,
        )
        if exact_id:
            names.append(_docker_container_name(exact_id))

    workspace = (
        _find_cached_docker_workspace(root, user_key, conversation_id=conversation_id)
        if root
        else None
    )
    if workspace is not None:
        wid = getattr(workspace, "_platform_workspace_id", None) or getattr(
            workspace, "workspace_id", None
        )
        if wid:
            names.append(_docker_container_name(str(wid)))

    pattern = _sandbox_workspace_id_pattern(user_key)
    try:
        listed = await client.containers.list(
            all=True, filters=_docker_workspace_label_filters()
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[workspace] Docker label scan for %s failed: %s", user_key, exc)
        listed = []
    # 标签扫描命中的容器按创建时间倒序：技能集合变了之后，**最新**的那台才是当前技能
    # 集合对应的沙箱；没有 Created 字段（老 API/测试替身）时保持列表原序。
    scanned: list[tuple[float, int, str]] = []
    for index, item in enumerate(listed or []):
        raw = getattr(item, "_container", None)
        labels = raw.get("Labels") if isinstance(raw, dict) else None
        labels = labels if isinstance(labels, dict) else {}
        wid = str(labels.get("agentscope.workspace.id") or "")
        if not wid or not re.fullmatch(pattern, wid):
            continue
        name = ""
        raw_names = raw.get("Names") if isinstance(raw, dict) else None
        if isinstance(raw_names, list) and raw_names:
            name = str(raw_names[0]).lstrip("/")
        if not name:
            name = str(getattr(item, "id", "") or "")
        if not name or name in names:
            continue
        try:
            created = float(raw.get("Created") or 0) if isinstance(raw, dict) else 0.0
        except (TypeError, ValueError):
            created = 0.0
        scanned.append((-created, index, name))
    for _neg_created, _index, name in sorted(scanned):
        if name not in names:
            names.append(name)

    legacy = _docker_container_name(user_key)
    if legacy not in names:
        names.append(legacy)
    return names


async def _docker_first_existing_container(
    client: Any,
    *,
    user_key: str,
    root: str | None = None,
    conversation_id: str | None = None,
) -> tuple[Any, str]:
    """返回该用户第一个存在的容器对象与名字；都不存在时返回 ``(None, 首选名)``。"""
    names = await _docker_sandbox_container_names(
        client, user_key=user_key, root=root, conversation_id=conversation_id
    )
    for name in names:
        try:
            return await client.containers.get(name), name
        except Exception as exc:  # noqa: BLE001
            if getattr(exc, "status", None) == 404:
                continue
            raise
    return None, names[0] if names else _docker_container_name(user_key)


def _k8s_pod_name(workspace_id: str) -> str:
    """与 AgentScope ``K8sWorkspace`` 一致的 Pod 名。

    复刻 ``agentscope.workspace._k8s._constants._k8s_safe_name``：小写化 + 非
    ``[a-z0-9-]`` 归一为 ``-`` + 截断 63 + 去尾部 ``-``。此前平台自己写成
    ``f"as-ws-{user_key.replace('_','-')}"``，用户名含大写（``Alice``）时平台算出的
    Pod 名与真实 Pod 名不一致，状态查询与终端会报「找不到 Pod」。
    """
    safe = re.sub(r"[^a-z0-9-]", "-", str(workspace_id or "").lower())
    return f"as-ws-{safe}"[:63].rstrip("-")


def _resolve_sandbox_user_key(
    *,
    user_id: str | int | None,
    user_name: str | None,
    user_info: dict[str, Any] | None,
) -> str | None:
    """Return a stable user scope, or None when no authenticated identity exists."""
    resolved_user_id, resolved_user_name = extract_workspace_identity(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    if resolved_user_id is None and not resolved_user_name:
        return None
    return resolve_workspace_user_key(
        user_id=resolved_user_id,
        user_name=resolved_user_name,
    )


def resolve_sandbox_user_key(
    *,
    user_id: str | int | None,
    user_name: str | None,
    user_info: dict[str, Any] | None,
) -> str | None:
    """公共入口：把登录身份解析成沙箱用户键（与运行时建容器用的是同一套算法）。

    ``workspace_id`` / 容器名 / Pod 名都由这个键派生，所以「我的沙箱」列表必须用它
    做归属过滤，任何自定义拼接都会漏算带技能集合令牌的实例。
    """
    return _resolve_sandbox_user_key(
        user_id=user_id, user_name=user_name, user_info=user_info
    )


async def _docker_workspace_container_alive(workspace: Any) -> bool:
    """容器是否**真的**在运行；404 或非运行/僵死态（Exited/Dead/OOMKilled/Paused）判成「不在」。

    ``is_alive`` 不反映外部删除、OOMKill 或异常退出（``docker rm`` / daemon prune /
    OOM / 别的实例 ``create_or_replace``），所以这里问一次 Docker 并检查 ``State``。
    其它异常一律判「还在」：探测本身失败（daemon 抖动、超时、权限）不该触发重建——
    重建会 ``create_or_replace`` 掉一台可能好着的容器，代价远大于多跑一盘 404。
    """
    container = getattr(workspace, "_container", None)
    show = getattr(container, "show", None)
    if show is None:
        return getattr(workspace, "is_alive", True) is not False
    try:
        result = show()
        if inspect.isawaitable(result):
            details = await asyncio.wait_for(
                result, timeout=DOCKER_WORKSPACE_ALIVE_PROBE_TIMEOUT_SECONDS
            )
        else:
            details = result
        if isinstance(details, dict):
            state = details.get("State")
            if isinstance(state, dict):
                if state.get("Dead") is True or state.get("OOMKilled") is True:
                    return False
                if state.get("Paused") is True:
                    return False
                if "Running" in state and not state.get("Running"):
                    return False
        return True
    except asyncio.TimeoutError:
        logger.debug("[workspace] container liveness probe timed out (treated as alive)")
        return True
    except Exception as exc:  # noqa: BLE001
        if getattr(exc, "status", None) == 404:
            return False
        logger.debug(
            "[workspace] container liveness probe failed (treated as alive): %s", exc
        )
        return True


def _drop_docker_workspace_entry_locked(cache_key: str) -> tuple[Any, list[Any]]:
    """在已持有 ``cache_key`` 锁时摘除沙箱条目与引用它的会话条目，返回待关闭对象。

    **会话级条目必须一起摘**：留着它们会让 ``_ensure_workspace`` 继续命中那个「沙箱已经
    没了」的旧组合，而指纹核对读不到指纹文件时会判「最新」放行，于是下一轮又把死沙箱
    交给工具层——正是「404 不自愈」的成因之一。

    调用方负责 ``close`` 返回值（锁内不做长耗时关闭）。
    """
    sandbox = _docker_workspace_cache.pop(cache_key, None)
    _docker_workspace_refcounts.pop(cache_key, None)
    _docker_workspace_last_used.pop(cache_key, None)
    _docker_workspace_verified_at.pop(cache_key, None)
    _sandbox_direct_skills_fingerprints.pop(cache_key, None)
    _sandbox_direct_skill_inodes.pop(cache_key, None)
    pairs: list[Any] = []
    for workspace_cache_key, sandbox_ref in list(_workspace_sandbox_refs.items()):
        if sandbox_ref != cache_key:
            continue
        cached = _workspace_cache.pop(workspace_cache_key, None)
        _workspace_sandbox_refs.pop(workspace_cache_key, None)
        # 分段测量只服务展示：条目摘掉时一并清，避免下一轮读到上一次构建的读数。
        _workspace_prepare_traces.pop(workspace_cache_key, None)
        if cached is not None:
            pairs.append(cached)
    return sandbox, pairs


def _docker_sandbox_confirmed_alive(cache_key: str) -> bool:
    """缓存里的 docker 沙箱是否**刚被确认还活着**（存活探测窗口之内）。

    ``is_alive`` 只是普通布尔属性，容器被回收 / ``docker rm`` / 别的实例
    ``create_or_replace`` 之后它仍是 ``True``。所以「缓存里有条目」不等于「容器还在」：
    真正确认只有两种来源——刚刚建好，或最近 :data:`DOCKER_WORKSPACE_ALIVE_PROBE_TTL_SECONDS`
    内做过一次 ``container.show()``（两者都会写 ``_docker_workspace_verified_at``）。

    **为什么这点很关键**：构建路径（``lazy_sandbox=True``）只有在沙箱「确认活着」时才
    直接复用缓存条目。否则一旦进程里残留着一条旧条目（``is_alive`` 还是 True、容器其实
    早被空闲回收），就会走 eager 路径去探测，探测判死后**当场重建一台容器**——十几秒
    全记在首 token 之前，而多数轮次根本不会调用 Bash。给惰性代理则把这笔钱推到真正
    需要 Bash 的那一刻（代理的 ``ensure_ready`` 会走同一个 ``_acquire_docker_workspace``，
    探测、重建、引用计数一样不少）。
    """
    verified_at = _docker_workspace_verified_at.get(cache_key, 0.0)
    if not verified_at:
        return False
    return (time.monotonic() - verified_at) < DOCKER_WORKSPACE_ALIVE_PROBE_TTL_SECONDS


async def _acquire_docker_workspace(
    *,
    root: str,
    user_key: str,
    skill_paths: list[str] | None,
    team_mounts: TeamMountPlan | None = None,
) -> tuple[Any, str]:
    """Acquire one process-local Docker workspace reference per (user, skill set).

    缓存条目与**物理沙箱**（容器名 + 挂载的技能目录）一一对应：两条不同技能集合的
    条目各自拥有自己的容器与目录。此前只把令牌放进缓存键、容器名仍按用户唯一，
    于是第二条条目会在 ``create_or_replace`` 里把第一条正在用的容器删掉重建，而第一条
    仍被当作可用（``is_alive`` 只是布尔属性），后续 Bash 全部打在已删除的容器上。

    命中缓存时按 :data:`DOCKER_WORKSPACE_ALIVE_PROBE_TTL_SECONDS` 做一次存在性探测：
    容器被外部删除后 ``is_alive`` 仍是 True，不探测就会把 404 一直抛给工具层且永不自愈。
    """
    team_plan = team_mounts or EMPTY_TEAM_MOUNT_PLAN
    cache_key = _docker_workspace_cache_key(
        root, user_key, skill_paths, team_plan.signature
    )
    lock = _docker_workspace_locks.setdefault(cache_key, asyncio.Lock())
    stale: tuple[Any, list[Any]] | None = None
    async with lock:
        workspace = _docker_workspace_cache.get(cache_key)
        if workspace is not None and getattr(workspace, "is_alive", True) is not False:
            # 跨会话复用旧容器时（新会话未命中 _workspace_cache，跳过外层过期核对），
            # 必须在这里同步核对技能快照指纹，防止新会话首轮仍命中旧 inode / 旧快照容器。
            # 注意：这里的团队签名比对**恒为真**（cache_key 本就是由同一个
            # team_plan.signature 算出来的），它只用于技能维度的核对。团队授权变化要靠
            # `get_local_workspace` 顶层的会话缓存核对与代理侧的 `refresh_team_mounts`
            # 拦，别把这段当成团队维度的保护。
            if not await _sandbox_skills_snapshot_is_current(
                cache_key,
                skill_paths=skill_paths,
                team_signature=team_plan.signature,
            ):
                if _sandbox_active_exec_counts.get(cache_key, 0) > 0:
                    # 有进行中任务就绝不重建：Docker 侧新容器与旧容器**同名**
                    # （``create_or_replace`` 会先 stop+delete 同名容器），K8s 侧同名 Pod
                    # 同理，所以"建新容器"本身就等于强杀正在跑的任务。
                    # 这里的代价要说清楚：若目录已被整体替换/删除（发布新版本、下架），
                    # 旧容器里那份只读挂载此刻已是空目录，任务期间读技能会失败；
                    # 但指纹会**持续**判定过期，任务一结束的下一次取用就会重建并恢复。
                    logger.info(
                        "[workspace] Docker 同令牌沙箱(%s)技能快照过期（%s），但有 %d 个进行中任务，暂缓重建以免中断任务；任务结束后自动重建",
                        cache_key,
                        "目录已被替换/删除"
                        if _public_skill_dirs_replaced(cache_key, skill_paths)
                        else "仅技能文件内容变更",
                        _sandbox_active_exec_counts.get(cache_key, 0),
                    )
                else:
                    logger.info(
                        "[workspace] Docker 沙箱缓存命中但技能快照已过期，逐出并重建: %s",
                        cache_key,
                    )
                    stale_sandbox, stale_pairs = _drop_docker_workspace_entry_locked(cache_key)
                    if stale_sandbox is not None:
                        await _close_workspace_safely(
                            stale_sandbox, reason="skill snapshot stale"
                        )
                    # 锁外只关闭关联会话的 local_ws，避免旧 sandbox 在建新容器后被二次关闭。
                    stale = [_normalize_workspace_pair(p)[1] for p in stale_pairs]
                    workspace = None
        if workspace is not None and getattr(workspace, "is_alive", True) is not False:
            now = time.monotonic()
            verified_at = _docker_workspace_verified_at.get(cache_key, 0.0)
            if now - verified_at >= DOCKER_WORKSPACE_ALIVE_PROBE_TTL_SECONDS:
                if await _docker_workspace_container_alive(workspace):
                    _docker_workspace_verified_at[cache_key] = now
                else:
                    logger.warning(
                        "[workspace] Docker 沙箱容器已不存在，逐出并重建: %s", cache_key
                    )
                    stale_sandbox, stale_pairs = _drop_docker_workspace_entry_locked(cache_key)
                    # 在创建同名新容器前先关闭旧对象，防止锁外延迟关闭干扰新容器。
                    if stale_sandbox is not None:
                        await _close_workspace_safely(
                            stale_sandbox, reason="container disappeared"
                        )
                    stale = [_normalize_workspace_pair(p)[1] for p in stale_pairs]
                    workspace = None
        if workspace is None or getattr(workspace, "is_alive", True) is False:
            workspace = await _policy_docker_workspace(
                skill_paths,
                workspace_id=_sandbox_workspace_id(
                    user_key, skill_paths, team_plan.signature
                ),
                sandbox_user_key=user_key,
                workspace_root=root,
                team_mounts=team_plan,
            )
            _docker_workspace_cache[cache_key] = workspace
            _docker_workspace_refcounts[cache_key] = 0
            _docker_workspace_verified_at[cache_key] = time.monotonic()
            direct_fp = getattr(
                workspace, "_platform_sandbox_direct_skills_fingerprint", None
            )
            if (
                getattr(workspace, "_platform_sandbox_skills_direct_mounted", None) is True
                and isinstance(direct_fp, str)
                and direct_fp
            ):
                _sandbox_direct_skills_fingerprints[cache_key] = direct_fp
                _sandbox_direct_skill_inodes[cache_key] = _public_skill_dir_inodes(
                    skill_paths
                )
            else:
                _sandbox_direct_skills_fingerprints.pop(cache_key, None)
                _sandbox_direct_skill_inodes.pop(cache_key, None)
        _docker_workspace_refcounts[cache_key] = (
            _docker_workspace_refcounts.get(cache_key, 0) + 1
        )
        _docker_workspace_last_used[cache_key] = time.monotonic()
        # 无论新建还是复用，都在真实沙箱实例上记录缓存键，供非 lazy Bash 与脚本工具
        # 执行期心跳和注册表实例复核使用。
        workspace._platform_sandbox_cache_key = cache_key

    if stale:
        closed_ids: set[int] = set()
        for item in stale:
            if item is None or id(item) in closed_ids:
                continue
            closed_ids.add(id(item))
            await _close_workspace_safely(item, reason="container disappeared")
    return workspace, cache_key


async def _release_docker_workspace(cache_key: str, *, reason: str) -> None:
    """Release one conversation reference and close the user container at zero.

    归零时要**连引用它的会话条目一起摘**（:func:`_drop_docker_workspace_entry_locked`）：
    只 pop 沙箱条目会留下「指向已关闭容器」的会话组合，而指纹核对读得到指纹文件、
    判定「最新」，下一轮直接把它交给工具层——死容器就这样被复用，且 ``is_alive``
    已经是 False 却没有人去重建。
    """
    lock = _docker_workspace_locks.get(cache_key)
    if lock is None:
        return
    workspace: Any = None
    stale_pairs: list[Any] = []
    async with lock:
        current = _docker_workspace_refcounts.get(cache_key, 0)
        if current > 1:
            _docker_workspace_refcounts[cache_key] = current - 1
            return
        workspace, stale_pairs = _drop_docker_workspace_entry_locked(cache_key)

    closed_ids: set[int] = set()
    to_close: list[Any] = [workspace]
    for cached in stale_pairs:
        to_close.extend(_normalize_workspace_pair(cached))
    for item in to_close:
        if item is None or id(item) in closed_ids:
            continue
        closed_ids.add(id(item))
        await _close_workspace_safely(item, reason=reason)


def _touch_docker_workspace(cache_key: str) -> None:
    if cache_key in _docker_workspace_cache:
        _docker_workspace_last_used[cache_key] = time.monotonic()


async def _evict_docker_workspace_cache_entry(
    cache_key: str,
    *,
    reason: str,
    expected_last_used: float | None = None,
) -> int:
    """Evict one user Docker workspace and all conversation cache entries using it."""
    lock = _docker_workspace_locks.get(cache_key)
    if lock is None:
        return 0

    cached_pairs: list[Any] = []
    sandbox_ws: Any = None
    async with lock:
        if (
            expected_last_used is not None
            and _docker_workspace_last_used.get(cache_key) != expected_last_used
        ):
            # 我判定「过期」之后，这台条目已经被别人刷新或重建过：不能再关它。
            # 这正是并发逐出的旧故障：B 拿着 A 重建前算出的 stale 判断，把 A 刚建好
            # 的容器当过期删掉，A 后续 Bash 全部 404。
            return 0
        sandbox_ws, cached_pairs = _drop_docker_workspace_entry_locked(cache_key)

    to_close: list[Any] = []
    if sandbox_ws is not None:
        to_close.append(sandbox_ws)
    for cached in cached_pairs:
        sandbox, local = _normalize_workspace_pair(cached)
        to_close.extend((sandbox, local))

    if _should_defer_close_when_busy(cache_key, reason):
        _enqueue_deferred_sandbox_close(cache_key, reason, to_close)
        return 1 if sandbox_ws is not None else 0

    closed_ids: set[int] = set()
    for workspace in to_close:
        if workspace is None or id(workspace) in closed_ids:
            continue
        closed_ids.add(id(workspace))
        await _close_workspace_safely(workspace, reason=reason)
    # 容器已经关掉，这个技能集合的物化目录如果没有任何活跃条目、也不含 agent 自建技能，
    # 就可以回收（否则白名单每变一次都会在磁盘上多留一份，只增不减）。
    try:
        collect_orphan_sandbox_skills_dir(cache_key)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] orphan skills dir reclaim skipped: %s", exc)
    return 1 if sandbox_ws is not None else 0


async def _k8s_workspace_pod_alive(workspace: Any) -> bool:
    """K8s 沙箱 Pod 是否**真的**还在运行；404 / Terminating / 终态判成「不在」。

    与 :func:`_docker_workspace_container_alive` 同口径：``is_alive`` 只是进程内
    布尔属性，Pod 被驱逐（Evicted）、节点重启、OOM 进入 Failed 或被人工删除后它仍为
    True。只有拿到明确的非空 ``pod_name`` 时才发集群读请求；集群不可达、无凭据或超时
    一律保守按「还活着」处理，避免抖动时误重建。
    """
    raw_pod_name = getattr(workspace, "_pod_name", None)
    if not isinstance(raw_pod_name, str) or not raw_pod_name.strip():
        raw_pod_name = getattr(workspace, "pod_name", None)
    if not isinstance(raw_pod_name, str) or not raw_pod_name.strip():
        return getattr(workspace, "is_alive", True) is not False
    pod_name = raw_pod_name.strip()

    raw_namespace = getattr(workspace, "_namespace", None)
    if not isinstance(raw_namespace, str) or not raw_namespace.strip():
        raw_namespace = getattr(workspace, "namespace", None)
    if isinstance(raw_namespace, str) and raw_namespace.strip():
        namespace = raw_namespace.strip()
    else:
        from app.services.ai.runtime.agentscope.k8s_workspace import (
            resolve_sandbox_namespace,
        )

        namespace = resolve_sandbox_namespace(None)

    try:
        from app.services.ai.runtime.agentscope.k8s_workspace import (
            read_k8s_sandbox_pod,
        )

        info = await asyncio.wait_for(
            read_k8s_sandbox_pod(namespace=namespace, pod_name=pod_name),
            timeout=K8S_WORKSPACE_ALIVE_PROBE_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        logger.debug("[workspace] k8s pod liveness probe timed out (treated as alive)")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug(
            "[workspace] k8s pod liveness probe failed (treated as alive): %s", exc
        )
        return True

    if not isinstance(info, dict) or not info.get("available"):
        return True
    if info.get("found") is False:
        return False
    if info.get("deleting") is True:
        return False
    phase = str(info.get("phase") or "").strip()
    if phase in {"Failed", "Succeeded", "Unknown"}:
        return False
    return True


def _k8s_sandbox_confirmed_alive(cache_key: str) -> bool:
    """缓存里的 K8s 沙箱是否**刚被确认还活着**（存活探测窗口之内）。

    与 :func:`_docker_sandbox_confirmed_alive` 保持同口径：刚创建或最近
    :data:`K8S_WORKSPACE_ALIVE_PROBE_TTL_SECONDS` 内探测存活才允许构建路径直接复用，
    否则走惰性代理，避免过期条目在纯对话首 token 前当场重建 Pod。
    """
    verified_at = _k8s_workspace_verified_at.get(cache_key, 0.0)
    if not verified_at:
        return False
    return (time.monotonic() - verified_at) < K8S_WORKSPACE_ALIVE_PROBE_TTL_SECONDS


async def _acquire_k8s_workspace(
    *,
    root: str,
    user_key: str,
    skill_paths: list[str] | None,
    team_mounts: TeamMountPlan | None = None,
) -> tuple[Any, str]:
    """Acquire one process-local K8s workspace reference per (user, skill set).

    与 Docker 侧同一约定：Pod 名与 subPath 技能目录都带技能集合令牌，物理沙箱与缓存
    条目一一对应（否则第二个集合会 ``_ensure_pod`` 掉第一个集合正在用的 Pod）。
    命中缓存时按 :data:`K8S_WORKSPACE_ALIVE_PROBE_TTL_SECONDS` 做一次存在性与运行态
    探测，Pod 被驱逐/删除/进入 Failed 时就地逐出并重建。

    与 Docker 侧同口径：``team_mounts`` 的签名进缓存键与 Pod 名，Pod 换名即换台；
    沙箱用独立空卷时**在算令牌之前**降级为空计划，保证「令牌 = 实际挂载」。
    """
    # 降级必须发生在算 cache_key / workspace_id **之前**：Pod 名里的 ``-t<hash>``
    # 与 volumeMount 必须由同一份集合算出。顺序写反（先按原计划算键、之后再降级）
    # 会得到「Pod 名带 -t<hash>、实际零挂载」的幽灵沙箱：令牌宣称挂了一堆团队目录，
    # 容器里却一个都看不到，且因为签名固定，这台错配的 Pod 会被反复复用。
    team_plan = team_mounts or EMPTY_TEAM_MOUNT_PLAN
    if not team_plan.is_empty and not await _k8s_shared_pvc_available_for_team():
        logger.info(
            "[workspace] K8s 沙箱未使用共享数据卷，团队只读挂载降级为空：user=%s",
            user_key,
        )
        team_plan = EMPTY_TEAM_MOUNT_PLAN
    if not team_plan.is_empty and _k8s_team_mount_failure_active(
        user_key, team_plan.signature
    ):
        # 上次这套团队目录让 Pod 卡在 MountVolume.SetUp：熔断期内先用无团队的沙箱
        # 保证 Bash 可用，窗口过后自动重试（见 `_mark_k8s_team_mount_failure`）。
        logger.warning(
            "[workspace] K8s 团队挂载处于失败熔断期，本次先不带团队目录：user=%s",
            user_key,
        )
        team_plan = EMPTY_TEAM_MOUNT_PLAN
    cache_key = _k8s_workspace_cache_key(
        root, user_key, skill_paths, team_plan.signature
    )
    lock = _k8s_workspace_locks.setdefault(cache_key, asyncio.Lock())
    stale: tuple[Any, list[Any]] | None = None
    async with lock:
        workspace = _k8s_workspace_cache.get(cache_key)
        if workspace is not None and getattr(workspace, "is_alive", True) is not False:
            # 与 Docker 侧同口径：跨会话复用 Pod 时先核对技能指纹，过期则在建新 Pod
            # 之前先关闭同名旧 Pod（避免锁外按同名误删刚重建的新 Pod）；若同令牌 Pod
            # 正有进行中任务，暂缓本次内容刷新以避免同名替换打断任务。
            if not await _sandbox_skills_snapshot_is_current(
                cache_key, skill_paths=skill_paths, team_signature=team_plan.signature
            ):
                if _sandbox_active_exec_counts.get(cache_key, 0) > 0:
                    # 同 Docker 侧：同名 Pod 重建同样会打断进行中的任务，有活跃任务一律暂缓。
                    logger.info(
                        "[workspace] K8s 同令牌沙箱(%s)技能快照过期（%s），但有 %d 个进行中任务，暂缓重建以免中断任务；任务结束后自动重建",
                        cache_key,
                        "目录已被替换/删除"
                        if _public_skill_dirs_replaced(cache_key, skill_paths)
                        else "仅技能文件内容变更",
                        _sandbox_active_exec_counts.get(cache_key, 0),
                    )
                else:
                    logger.info(
                        "[workspace] K8s 沙箱缓存命中但技能快照已过期，逐出并重建: %s",
                        cache_key,
                    )
                    stale_sandbox, stale_pairs = _drop_k8s_workspace_entry_locked(cache_key)
                    if stale_sandbox is not None:
                        await _close_workspace_safely(
                            stale_sandbox, reason="skill snapshot stale"
                        )
                    # 锁外只关闭关联会话的 local_ws，绝不把旧 Pod 留到建完同名新 Pod 后再 close。
                    stale = [_normalize_workspace_pair(p)[1] for p in stale_pairs]
                    workspace = None
        if workspace is not None and getattr(workspace, "is_alive", True) is not False:
            now = time.monotonic()
            verified_at = _k8s_workspace_verified_at.get(cache_key, 0.0)
            if now - verified_at >= K8S_WORKSPACE_ALIVE_PROBE_TTL_SECONDS:
                if await _k8s_workspace_pod_alive(workspace):
                    _k8s_workspace_verified_at[cache_key] = now
                else:
                    logger.warning(
                        "[workspace] K8s 沙箱 Pod 已不存在或进入异常终态，逐出并重建: %s",
                        cache_key,
                    )
                    stale_sandbox, stale_pairs = _drop_k8s_workspace_entry_locked(cache_key)
                    # 必须在创建同名新 Pod 之前先关闭旧实例：K8sWorkspace.close() 按 pod_name
                    # 删除，留到锁外会在新 Pod 建好后一刀把新 Pod 误删。
                    if stale_sandbox is not None:
                        await _close_workspace_safely(
                            stale_sandbox, reason="k8s pod disappeared or unhealthy"
                        )
                    stale = [_normalize_workspace_pair(p)[1] for p in stale_pairs]
                    workspace = None
        if workspace is None or getattr(workspace, "is_alive", True) is False:
            try:
                workspace = await _policy_k8s_workspace(
                    skill_paths,
                    workspace_id=_sandbox_workspace_id(
                        user_key, skill_paths, team_plan.signature
                    ),
                    sandbox_user_key=user_key,
                    workspace_root=root,
                    team_mounts=team_plan,
                )
            except K8sTeamMountDegraded as exc:
                if team_plan.is_empty:
                    raise
                # 谁拥有 cache_key 谁负责重试：只有这里能同时把团队签名从 cache_key
                # 与 Pod 名里去干净。递归调用会以「无团队」重算键与名字，本次失败的
                # 对象已在 `_policy_k8s_workspace` 里关闭，不会留下幽灵 Pod。
                logger.error(
                    "[workspace] K8s 团队挂载不可用，去掉团队目录重建（user=%s）：%s",
                    user_key,
                    exc,
                )
                _mark_k8s_team_mount_failure(user_key, team_plan.signature)
                return await _acquire_k8s_workspace(
                    root=root,
                    user_key=user_key,
                    skill_paths=skill_paths,
                    team_mounts=EMPTY_TEAM_MOUNT_PLAN,
                )
            _k8s_workspace_cache[cache_key] = workspace
            _k8s_workspace_refcounts[cache_key] = 0
            _k8s_workspace_verified_at[cache_key] = time.monotonic()
            direct_fp = getattr(
                workspace, "_platform_sandbox_direct_skills_fingerprint", None
            )
            if (
                getattr(workspace, "_platform_sandbox_skills_direct_mounted", None) is True
                and isinstance(direct_fp, str)
                and direct_fp
            ):
                _sandbox_direct_skills_fingerprints[cache_key] = direct_fp
                _sandbox_direct_skill_inodes[cache_key] = _public_skill_dir_inodes(
                    skill_paths
                )
            else:
                _sandbox_direct_skills_fingerprints.pop(cache_key, None)
                _sandbox_direct_skill_inodes.pop(cache_key, None)
        _k8s_workspace_refcounts[cache_key] = (
            _k8s_workspace_refcounts.get(cache_key, 0) + 1
        )
        _k8s_workspace_last_used[cache_key] = time.monotonic()
        # 同 Docker 侧：在真实沙箱实例上记录缓存键。
        workspace._platform_sandbox_cache_key = cache_key

    if stale:
        closed_ids: set[int] = set()
        for item in stale:
            if item is None or id(item) in closed_ids:
                continue
            closed_ids.add(id(item))
            await _close_workspace_safely(item, reason="k8s pod disappeared or unhealthy")
    return workspace, cache_key


def _drop_k8s_workspace_entry_locked(cache_key: str) -> tuple[Any, list[Any]]:
    """在已持有 ``cache_key`` 锁时摘除 Pod 条目与引用它的会话条目（语义同 Docker 版）。

    调用方负责 ``close`` 返回值（锁内不做长耗时关闭）。
    """
    sandbox = _k8s_workspace_cache.pop(cache_key, None)
    _k8s_workspace_refcounts.pop(cache_key, None)
    _k8s_workspace_last_used.pop(cache_key, None)
    _k8s_workspace_verified_at.pop(cache_key, None)
    _sandbox_direct_skills_fingerprints.pop(cache_key, None)
    _sandbox_direct_skill_inodes.pop(cache_key, None)
    pairs: list[Any] = []
    for workspace_cache_key, sandbox_ref in list(_workspace_sandbox_refs.items()):
        if sandbox_ref != cache_key:
            continue
        cached = _workspace_cache.pop(workspace_cache_key, None)
        _workspace_sandbox_refs.pop(workspace_cache_key, None)
        _workspace_prepare_traces.pop(workspace_cache_key, None)
        if cached is not None:
            pairs.append(cached)
    return sandbox, pairs


async def _release_k8s_workspace(cache_key: str, *, reason: str) -> None:
    """Release one conversation reference and close the user Pod when active count reaches zero.

    归零时连引用它的会话条目一起摘，理由同 :func:`_release_docker_workspace`。
    """
    lock = _k8s_workspace_locks.get(cache_key)
    if lock is None:
        return
    workspace: Any = None
    stale_pairs: list[Any] = []
    async with lock:
        current = _k8s_workspace_refcounts.get(cache_key, 0)
        if current > 1:
            _k8s_workspace_refcounts[cache_key] = current - 1
            return
        workspace, stale_pairs = _drop_k8s_workspace_entry_locked(cache_key)

    closed_ids: set[int] = set()
    to_close: list[Any] = [workspace]
    for cached in stale_pairs:
        to_close.extend(_normalize_workspace_pair(cached))
    for item in to_close:
        if item is None or id(item) in closed_ids:
            continue
        closed_ids.add(id(item))
        await _close_workspace_safely(item, reason=reason)


def _touch_k8s_workspace(cache_key: str) -> None:
    if cache_key in _k8s_workspace_cache:
        _k8s_workspace_last_used[cache_key] = time.monotonic()


async def _evict_k8s_workspace_cache_entry(
    cache_key: str,
    *,
    reason: str,
    expected_last_used: float | None = None,
) -> int:
    """Evict one user K8s workspace and all conversation cache entries using it."""
    lock = _k8s_workspace_locks.get(cache_key)
    if lock is None:
        return 0

    cached_pairs: list[Any] = []
    sandbox_ws: Any = None
    async with lock:
        if (
            expected_last_used is not None
            and _k8s_workspace_last_used.get(cache_key) != expected_last_used
        ):
            return 0
        sandbox_ws, cached_pairs = _drop_k8s_workspace_entry_locked(cache_key)

    to_close: list[Any] = []
    if sandbox_ws is not None:
        to_close.append(sandbox_ws)
    for cached in cached_pairs:
        sandbox, local = _normalize_workspace_pair(cached)
        to_close.extend((sandbox, local))

    if _should_defer_close_when_busy(cache_key, reason):
        _enqueue_deferred_sandbox_close(cache_key, reason, to_close)
        return 1 if sandbox_ws is not None else 0

    closed_ids: set[int] = set()
    for workspace in to_close:
        if workspace is None or id(workspace) in closed_ids:
            continue
        closed_ids.add(id(workspace))
        await _close_workspace_safely(workspace, reason=reason)
    try:
        collect_orphan_sandbox_skills_dir(cache_key)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] orphan skills dir reclaim skipped: %s", exc)
    return 1 if sandbox_ws is not None else 0


async def reap_idle_k8s_workspaces(
    *,
    idle_seconds: float = K8S_WORKSPACE_IDLE_SECONDS,
    now: float | None = None,
) -> int:
    """Close user K8s workspaces idle for at least ``idle_seconds``.

    与 Docker 版同一取舍：``refcount > 0`` 的条目按
    :data:`DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER` 倍放宽，避免「会话还开着、
    正在跑长任务」的 Pod 被当成空闲关掉。
    """
    if idle_seconds < 0:
        raise ValueError("idle_seconds must be non-negative")
    current = time.monotonic() if now is None else now
    stale_keys = [
        cache_key
        for cache_key, last_used in list(_k8s_workspace_last_used.items())
        if current - last_used >= idle_seconds
    ]

    reaped = 0
    for cache_key in stale_keys:
        lock = _k8s_workspace_locks.get(cache_key)
        if lock is None:
            continue
        async with lock:
            last_used = _k8s_workspace_last_used.get(cache_key)
            if last_used is None or current - last_used < idle_seconds:
                continue
            if _sandbox_has_active_exec(cache_key):
                continue
        if _sandbox_has_active_exec(cache_key):
            continue
        if _k8s_workspace_refcounts.get(cache_key, 0) > 0 and (
            current - last_used
            < idle_seconds * DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER
        ):
            continue
        reaped += await _evict_k8s_workspace_cache_entry(
            cache_key,
            reason="K8s workspace idle timeout",
            expected_last_used=last_used,
        )
    reaped += await _reap_stale_deferred_sandboxes(
        policy=SANDBOX_POLICY_K8S,
        idle_seconds=idle_seconds,
        now=current,
    )
    _prune_idle_workspace_locks()
    return reaped


async def _release_sandbox_workspace(cache_key: str, *, reason: str) -> None:
    """Polymorphic release for any sandbox reference (Docker or K8s).

    The channel is resolved from the cache_key policy suffix (never a
    substring scan), so a user identity containing ``k8s`` can never be
    misrouted. Unknown/absent keys are a safe no-op.
    """
    k8s_key = f"::{SANDBOX_POLICY_K8S}"
    if cache_key and str(cache_key).endswith(k8s_key):
        await _release_k8s_workspace(cache_key, reason=reason)
    elif (
        cache_key in _k8s_workspace_cache
        or cache_key in _k8s_workspace_refcounts
        or cache_key in _k8s_workspace_last_used
    ):
        await _release_k8s_workspace(cache_key, reason=reason)
    else:
        await _release_docker_workspace(cache_key, reason=reason)


def _touch_sandbox_workspace(cache_key: str) -> None:
    """Polymorphic touch for any sandbox reference (Docker or K8s)."""
    _touch_docker_workspace(cache_key)
    _touch_k8s_workspace(cache_key)


#: 执行期心跳的最小间隔（秒）。真正的心跳间隔取 ``max(它, idle/3)``：既保证远小于
#: 空闲阈值，又不会把 ``sandbox_idle_time`` 调得很小时变成高频写字典。
SANDBOX_ACTIVITY_HEARTBEAT_MIN_SECONDS = 5.0


def _touch_sandbox_workspaces_for_user(
    sandbox_user_key: str,
    *,
    policy: str | None = None,
) -> int:
    """刷新该用户名下所有活跃缓存条目的活跃时间，返回命中的条目数。

    只读入口（终端）手里没有技能集合上下文，因此按 ``::<user_key>::`` 精确匹配
    （两侧都是分隔符，前缀重合的其它用户不会被吃掉），可选再按策略后缀过滤。
    """
    touched = 0
    needle = f"::{sandbox_user_key}::"
    for cache, touch in (
        (_docker_workspace_cache, _touch_docker_workspace),
        (_k8s_workspace_cache, _touch_k8s_workspace),
    ):
        for cache_key in list(cache.keys()):
            if not isinstance(cache_key, str):
                continue
            if needle not in cache_key and not cache_key.endswith(f"::{sandbox_user_key}"):
                continue
            if policy and not cache_key.endswith(f"::{policy}"):
                continue
            touch(cache_key)
            touched += 1
    return touched


def _touch_sandbox_activity(
    *,
    cache_key: str | None = None,
    sandbox_user_key: str | None = None,
    policy: str | None = None,
) -> None:
    """按缓存键（首选）或用户键刷新沙箱活跃时间。"""
    if cache_key:
        _touch_sandbox_workspace(cache_key)
        return
    if sandbox_user_key:
        _touch_sandbox_workspaces_for_user(sandbox_user_key, policy=policy)


def _extract_layout_token_from_workspace_id(
    workspace_id: str | None,
    user_key: str,
    *,
    policy: str = SANDBOX_POLICY_DOCKER,
) -> str | None:
    """从沙箱 ``workspace_id`` / 容器名 / Pod 名中提取技能集合令牌。

    仅当名称明确符合 ``<用户键前缀>-(noskills|[0-9a-f]{12})[-t<12 位十六进制>]`` 时返回
    令牌（团队挂载签名后缀不参与比对，只用来区分物理沙箱）；历史无令牌命名
    （如 ``alice__1`` / ``as-ws-alice--1``）返回 ``None``，避免误拦尚未迁移的旧沙箱
    或测试替身。
    """
    raw = str(workspace_id or "").strip()
    if not raw or not user_key:
        return None
    if raw.startswith("as_ws_"):
        raw = raw[len("as_ws_") :]
    elif raw.startswith("as-ws-"):
        raw = raw[len("as-ws-") :]
    match = re.search(r"-(noskills|[0-9a-f]{12})(-t[0-9a-f]{12})?$", raw)
    if not match:
        return None
    token = match.group(1)
    team_suffix = match.group(2) or ""
    prefix = raw[: match.start()]
    # 用户键前缀是按**完整身份令牌长度**压缩的（带团队后缀时更长），比对必须用全长度，
    # 否则长用户键 + 团队授权 的组合会被误判成「不是这个用户的容器」。
    expected_prefix = _sandbox_user_key_prefix(user_key, len(token) + len(team_suffix))
    if prefix == expected_prefix:
        return token
    if policy == SANDBOX_POLICY_K8S:
        safe_expected = re.sub(r"[^a-z0-9-]", "-", expected_prefix.lower())
        if prefix.lower() == safe_expected:
            return token
    return None


async def _resolve_conversation_skills_scope_for_terminal(
    conversation_id: str,
) -> tuple[bool, list[str], str | None] | None:
    """反查该会话所属智能体的技能白名单范围（与预热接口同源）。

    ⚠️ **当前没有任何生产调用点**：沙箱身份已收敛成「用户 + 用户权限」
    （见 :func:`resolve_sandbox_skill_paths`），只读入口不再需要按会话反查白名单/agent
    作用域，原来仅有的两个调用点（stale 判定的两条路径）已移除。保留它是为了后续如果要
    做「会话级技能可见性」时不必重写这套反查 + 缓存；新增调用方前请先确认它不会重新把
    agent 维度带进沙箱身份。

    采用三态返回 + 15 秒短 TTL 缓存：
    - 查到有效智能体配置：返回 ``(skills_custom, allowed_skills, agent_id)``；
    - 智能体已停用/不存在或数据库不可用：返回 ``None``（调用方按「无法判定」放行，
      不用「全量」冒充白名单智能体导致误判）。

    **为什么要带 ``agent_id``**：禁用集合是「用户 × 智能体」两维的
    （见 :func:`app.services.ai.skills.policy.get_forbidden_skill_ids`）。只读入口（终端/状态）
    的 HTTP 上下文里通常没有 agent ctx，``resolve_agent_scope(None)`` 会退化成**全局口径**，
    于是同一个会话在聊天链路（有 agent 维度禁用）与终端链路（全局口径）算出的
    ``forbidden`` 不同 → ``skill_paths`` 不同 → 技能集合令牌不同 → 终端误判「该沙箱技能集合
    已变更」，进而拒绝进入甚至销毁一台其实完全正确的沙箱。把这里反查出的 agent_id 显式
    传下去，两条链路才真正同源。
    """
    conv = str(conversation_id or "").strip()
    if not conv:
        return None
    now = time.monotonic()
    cached = _terminal_skills_scope_cache.get(conv)
    if cached is not None and (now - cached[0]) < _TERMINAL_SKILLS_SCOPE_CACHE_TTL_SECONDS:
        skills_custom, skills_list, cached_agent_id = cached[1]
        return skills_custom, list(skills_list), cached_agent_id
    try:
        from sqlalchemy import desc, select

        from app.core.orm import AsyncSessionLocal
        from app.models.audit import AgentExecutionHistory
        from app.services.ai.agent_manager import AgentManagerService
        from app.services.ai.context_manager import DEFAULT_MAIN_AGENT_ID

        async with AsyncSessionLocal() as session:
            agent_id = (
                await session.execute(
                    select(AgentExecutionHistory.agent_id)
                    .where(AgentExecutionHistory.conversation_id == conv)
                    .order_by(
                        desc(AgentExecutionHistory.created_at),
                        desc(AgentExecutionHistory.id),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            effective_agent_id = agent_id or DEFAULT_MAIN_AGENT_ID
            config = await AgentManagerService.get_active_agent_config(
                session,
                agent_id=effective_agent_id,
            )
            if config is None:
                return None
            resolved_agent_id = str(effective_agent_id).strip() or None
            resolved = (
                bool(getattr(config, "skills_custom", False)),
                [
                    str(item)
                    for item in (getattr(config, "skills", None) or [])
                    if str(item).strip()
                ],
                resolved_agent_id,
            )
            if len(_terminal_skills_scope_cache) >= _TERMINAL_SKILLS_SCOPE_CACHE_MAX_ENTRIES:
                _terminal_skills_scope_cache.pop(next(iter(_terminal_skills_scope_cache)), None)
            _terminal_skills_scope_cache[conv] = (
                now,
                (resolved[0], list(resolved[1]), resolved[2]),
            )
            return resolved
    except Exception as exc:  # noqa: BLE001 - DB 不可用或单测环境返回 None 放行
        logger.debug(
            "[workspace] 终端兜底查询会话智能体技能范围失败，跳过兜底核对 (conversation=%s): %s",
            conv,
            exc,
        )
        return None


def _conversation_sandbox_cache_key(
    *,
    root: str | None,
    user_key: str,
    conversation_id: str | None,
    policy: str,
) -> str | None:
    """返回本进程 ``_workspace_sandbox_refs`` 为该会话登记的沙箱缓存键；未登记返回 ``None``。"""
    if not root or not str(conversation_id or "").strip():
        return None
    workdir = _conversation_workdir(root, user_key, str(conversation_id).strip())
    prefix = f"{workdir}::"
    suffix = f"::{policy}"
    for workspace_key, sandbox_key in list(_workspace_sandbox_refs.items()):
        if not isinstance(workspace_key, str) or not isinstance(sandbox_key, str):
            continue
        if workspace_key.startswith(prefix) and workspace_key.endswith(suffix):
            return sandbox_key
    return None


async def _conversation_stale_skills_snapshot(
    *,
    root: str,
    user_key: str,
    conversation_id: str | None,
    policy: str,
    user_info: dict[str, Any] | None,
    container_workspace_id: str | None = None,
) -> tuple[str, list[str]] | None:
    """会话沙箱的技能快照是否已过期；过期返回 ``(沙箱缓存键, 当前技能集合)``。

    **为什么只读入口也要核对**：终端 / ``exec`` 只按标签定位容器就执行命令，此前完全不
    核对技能快照——管理员禁用/下架技能之后，用户仍能在那台"技能集合已过期"的沙箱里
    ``ls`` / ``cat`` 甚至执行被禁技能的脚本，直到空闲回收（默认 15 分钟），而这是唯一
    连"换技能集合就换沙箱"都拦不住的入口。这里把
    :func:`_sandbox_skills_snapshot_is_current` 接上去。

    核对分两层：
    1. **会话登记表优先**：从 ``_workspace_sandbox_refs`` 恢复会话当时的工作区缓存键
       ``<workdir>::<skills_fp>::<policy>``，按当时的白名单核对；
    2. **容器/Pod 令牌兜底**：新会话尚未触发 Bash、或后端重启/热重载清空内存登记表后，
       终端/状态按标签反查到的可能是旧令牌遗留容器或另一智能体的容器。此时若能从
       ``container_workspace_id`` 提取出明确的技能集合令牌，则与当前会话的期望令牌比对
       ——不一致即判不匹配（由调用方优先精确查找期望容器，再决定拒绝进入，且绝不误删
       未知归属容器）。

    既无会话登记也提取不到明确令牌（历史无令牌容器或单测替身）时返回 ``None`` 放行。
    """
    if not root or not str(conversation_id or "").strip():
        return None
    conv_id = str(conversation_id).strip()
    workdir = _conversation_workdir(root, user_key, conv_id)
    prefix = f"{workdir}::"
    suffix = f"::{policy}"
    #: 团队维度也要核对：只读入口（终端/exec）一旦绕过，撤权后仍能在容器里 `cat` 团队
    #: 目录直到空闲回收。同步来源算不出时是 ``None``（判不了就不误杀）。
    expected_team_sig = _expected_team_signature(user_info, policy)
    matched_ref = False
    for workspace_key, sandbox_key in list(_workspace_sandbox_refs.items()):
        if not isinstance(workspace_key, str) or not isinstance(sandbox_key, str):
            continue
        if not workspace_key.startswith(prefix) or not workspace_key.endswith(suffix):
            continue
        matched_ref = True
        # 期望集合按「用户 + 用户权限」算（唯一真源，见 resolve_sandbox_skill_paths）：
        # 登记键里的 ``custom:<白名单>`` 是历史遗留维度，沙箱身份已不再包含它，这里也
        # 不能按它重算——否则只读入口会继续按旧口径判定，永远报「技能集合已变更」。
        effective_skill_paths = await resolve_sandbox_skill_paths(
            user_info=user_info,
            policy=policy,
        )
        if not await _sandbox_skills_snapshot_is_current(
            sandbox_key,
            skill_paths=effective_skill_paths,
            team_signature=expected_team_sig,
        ):
            return sandbox_key, effective_skill_paths
        # 即使会话登记的 sandbox_key 本身仍是最新，如果那台容器已被外部删除导致终端回退
        # 定位到了同用户的另一台旧令牌容器，也必须按容器令牌拦住，不能因 matched_ref 短路放行。
        if container_workspace_id:
            if expected_team_sig is not None:
                # 团队维度判得了：比**完整**身份令牌（技能 + 团队签名），
                # 否则「技能没变、团队授权变了」的容器会被误判成没问题。
                actual_token = _extract_full_identity_token(
                    container_workspace_id,
                    user_key,
                    policy=policy,
                )
                expected_token = _sandbox_identity_token(
                    effective_skill_paths, expected_team_sig
                )
            else:
                actual_token = _extract_layout_token_from_workspace_id(
                    container_workspace_id,
                    user_key,
                    policy=policy,
                )
                expected_token = _skill_paths_cache_token(effective_skill_paths)
            if actual_token and actual_token != expected_token:
                actual_stale_key = (
                    f"{os.path.abspath(root)}::{user_key}::{actual_token}::{policy}"
                )
                return actual_stale_key, effective_skill_paths
        return None

    if matched_ref or not container_workspace_id:
        return None

    # 兜底：内存登记表无记录（新会话 / 进程刚重启 / 热重载），但目标容器或 Pod 明确带有
    # 技能集合令牌。把容器上的旧令牌与当前会话期望令牌比对，不一致则判不匹配。
    # 先取容器上的令牌：解析不出（历史命名 / 测试替身）就直接放行，不要白跑一次技能发现。
    if expected_team_sig is not None:
        container_token = _extract_full_identity_token(
            container_workspace_id,
            user_key,
            policy=policy,
        )
    else:
        container_token = _extract_layout_token_from_workspace_id(
            container_workspace_id,
            user_key,
            policy=policy,
        )
    if not container_token:
        return None
    effective_skill_paths = await resolve_sandbox_skill_paths(
        user_info=user_info,
        policy=policy,
    )
    if expected_team_sig is not None:
        expected_token = _sandbox_identity_token(
            effective_skill_paths, expected_team_sig
        )
    else:
        expected_token = _skill_paths_cache_token(effective_skill_paths)
    # 期望令牌不再反查会话的智能体作用域：沙箱身份只由「用户 + 用户权限」决定，
    # 掺进 agent 维度反而会与聊天链路分叉（只读入口没有 agent ctx），表现为
    # 状态/终端对一台完全正确的沙箱报「技能集合已变更」。
    if container_token == expected_token:
        return None
    stale_sandbox_key = f"{os.path.abspath(root)}::{user_key}::{container_token}::{policy}"
    return stale_sandbox_key, effective_skill_paths


_SKILL_STALE_EVICT_REASONS = frozenset(
    {
        "skill snapshot stale",
        # 团队只读挂载集合变了（撤权/新增/改档）。与技能过期同样「有进行中任务则延后关闭」，
        # 但它是**新容器名**，因此不存在同名重建撞车，可以立刻换台。
        "team mounts stale",
        # 终端侧的两个原因码现在不再产出（只读入口已改为「只拒绝、不逐出」，逐出重建统一
        # 由聊天路径在锁保护下完成）。保留它们是为了兼容升级前就已入队的延后关闭条目，
        # 那些旧 Pod 仍要等活跃任务结束后按原语义关闭。
        "terminal_docker_skills_stale",
        "terminal_k8s_skills_stale",
    }
)


def _is_same_identity_token(
    sandbox_cache_key: str,
    skill_paths: list[str] | None,
    team_signature: str | None = None,
) -> bool:
    """完整身份令牌（技能 + 团队签名）是否与 ``sandbox_cache_key`` 里的一致。

    「暂缓重建」只能用在**完整令牌相同**的场景（技能内容/目录被替换）：那时新容器与旧
    容器同名，重建会 ``create_or_replace`` 掉正在跑的任务。团队授权变化时新签名 = 新容器名，
    不存在同名冲突，必须立刻换台——否则撤权要等长任务跑完才生效。
    """
    parsed = _parse_sandbox_cache_key(sandbox_cache_key)
    if parsed is None or skill_paths is None:
        return False
    return _sandbox_identity_token(skill_paths, team_signature) == parsed[2]


def _is_same_layout_token(
    sandbox_cache_key: str,
    skill_paths: list[str] | None,
) -> bool:
    """判断当前 ``skill_paths`` 计算出的技能令牌是否与 ``sandbox_cache_key`` 相同。

    只比**技能**那一段：身份令牌里还可能带团队挂载签名（``-t<hash>``），它变不代表
    技能内容变了，文案不该说「技能已更新」。
    """
    parsed = _parse_sandbox_cache_key(sandbox_cache_key)
    if parsed is None or skill_paths is None:
        return False
    _, _, old_layout, _ = parsed
    return _skill_paths_cache_token(skill_paths) == _strip_team_suffix(old_layout)


def _describe_stale_skill_change(
    stale_sandbox_key: str,
    expected_skill_paths: list[str] | None,
    expected_team_signature: str | None = None,
) -> str:
    """说清楚「技能快照过期」到底是哪一种，供终端拒绝文案使用。

    过去一律写「技能集合已变更（技能被禁用/下架或白名单调整）」，但同令牌（集合没变，
    只是技能正文 / inode 被改）也会判过期——用户按提示去查白名单只会白查一遍。
    现在能区分两种：令牌不同＝用户权限/平台技能库变了；令牌相同＝技能内容被更新。
    「白名单」已不参与令牌，文案里不再提它，免得用户去改一个跟沙箱无关的配置。

    身份令牌里还可能带团队只读挂载的签名（``-t<hash>``）。那种情况下旧令牌与当前技能
    令牌相同、只是挂载集合变了，文案要说「可见范围变了」而不是「技能已更新」——否则
    用户会去查技能白名单，而真正该看的是团队授权。
    """
    parsed = _parse_sandbox_cache_key(stale_sandbox_key)
    if parsed is not None and expected_skill_paths is not None:
        old_token, old_team_signature = _split_identity_token(parsed[2])
        # 只有「团队签名确实变了」才说授权变了：只判「旧签名非空」会把「团队没变、
        # 只是技能内容变了」也归到团队授权上，把人引去查错地方。
        if (
            expected_team_signature is not None
            and old_team_signature != str(expected_team_signature or "").strip()
            and old_token == _skill_paths_cache_token(expected_skill_paths)
        ):
            return "该沙箱的团队空间授权已变更（可见目录集合不同），"
        if old_token == _skill_paths_cache_token(expected_skill_paths):
            return "沙箱内的技能内容已更新，"
    return "该沙箱的可见内容已变更（技能集合或团队空间授权调整），"


def _should_defer_close_when_busy(cache_key: str, reason: str) -> bool:
    """技能快照过期逐出时，若该沙箱仍有正在运行的任务，则延后关闭（不强杀进行中任务）。"""
    return (
        reason in _SKILL_STALE_EVICT_REASONS
        and _sandbox_active_exec_counts.get(cache_key, 0) > 0
    )


def _enqueue_deferred_sandbox_close(
    cache_key: str, reason: str, objects: list[Any]
) -> None:
    """登记已从缓存摘除、等待活跃任务结束后自动关闭的旧沙箱对象（记录入队时刻供 reaper 兜底）。"""
    if not objects:
        return
    now = time.monotonic()
    existing = _sandbox_deferred_close.get(cache_key)
    if existing is None:
        _sandbox_deferred_close[cache_key] = (now, reason, list(objects))
    else:
        enqueued_at, _, prev_objects = existing
        prev_objects.extend(objects)
        _sandbox_deferred_close[cache_key] = (enqueued_at, reason, prev_objects)
    logger.info(
        "[workspace] 沙箱(%s)技能快照已过期，但仍有 %d 个进行中任务；已摘除缓存确保后续聊天切换新沙箱，旧容器将在任务完成后关闭",
        cache_key,
        _sandbox_active_exec_counts.get(cache_key, 0),
    )


def _sandbox_has_active_exec(cache_key: str | None = None) -> bool:
    """检查指定沙箱缓存键是否存在正在执行中的任务（与 ``_should_defer_close_when_busy`` 同口径）。"""
    return bool(cache_key and _sandbox_active_exec_counts.get(cache_key, 0) > 0)

def sandbox_idle_multiplier(refcount: int) -> float:
    """仍有会话持有引用时的空闲阈值倍数。

    与回收器（``reap_idle_docker_workspaces`` / ``reap_idle_k8s_workspaces``）共用
    同一份来源：页面展示必须用同一个倍数，否则会出现「配置 30 分钟、页面 60 分钟」
    这种「配置改了没生效」的错觉。
    """
    try:
        held = int(refcount or 0)
    except (TypeError, ValueError):
        held = 0
    return DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER if held > 0 else 1.0


def compute_sandbox_idle_snapshot(
    *,
    last_used: float | None,
    refcount: int = 0,
    idle_seconds: float,
    busy: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """「已空闲多久 / 还剩多久 / 实际阈值」的唯一算法。

    三处调用方：回收器判断是否该收、管理台实例列表、聊天浮标（用户看）。
    ``last_used`` 是 ``time.monotonic()``，只在进程内有意义，不直接透出；对外展示
    「最后活动 20:00:49」时按已空闲秒数反推墙钟时间放进 ``last_used_at``。
    """
    current = time.monotonic() if now is None else now
    multiplier = sandbox_idle_multiplier(refcount)
    deadline = max(0.0, float(idle_seconds or 0) * multiplier)
    snapshot: dict[str, Any] = {
        "idle_seconds": None,
        "idle_seconds_left": None,
        "effective_idle_seconds": int(deadline),
        "idle_multiplier": multiplier,
        "refcount": int(refcount or 0),
        "busy": bool(busy),
        "last_used_at": None,
    }
    if last_used is None:
        return snapshot
    idle = max(0.0, current - last_used)
    from datetime import datetime, timedelta, timezone

    snapshot.update(
        {
            "idle_seconds": int(idle),
            "idle_seconds_left": max(0, int(deadline - idle)),
            "last_used_at": (datetime.now(timezone.utc) - timedelta(seconds=idle)).isoformat(),
        }
    )
    return snapshot


def _sandbox_idle_stores(
    policy: str,
) -> tuple[dict[str, float], dict[str, int], dict[str, Any]]:
    """按后端取（last_used, refcounts, cache）三个登记表。"""
    if policy == SANDBOX_POLICY_K8S:
        return _k8s_workspace_last_used, _k8s_workspace_refcounts, _k8s_workspace_cache
    return _docker_workspace_last_used, _docker_workspace_refcounts, _docker_workspace_cache


def _pick_sandbox_idle_target(
    *,
    ordered_keys: list[str],
    last_used_store: dict[str, float],
    cache: dict[str, Any],
    workspace_id: str | None,
) -> str | None:
    """在候选缓存键里挑「这一台」：先按 workspace_id 精确匹配，再退回最近活动的那台。"""
    if workspace_id:
        wanted = str(workspace_id)
        for key in ordered_keys:
            obj = cache.get(key)
            if obj is None:
                continue
            current = str(
                getattr(obj, "workspace_id", None)
                or getattr(obj, "_platform_workspace_id", None)
                or ""
            )
            if current and current == wanted:
                return key
    best: tuple[float, str] | None = None
    for key in ordered_keys:
        last_used = last_used_store.get(key)
        if last_used is None:
            continue
        if best is None or last_used > best[0]:
            best = (last_used, key)
    return best[1] if best else None


async def sandbox_idle_snapshot_for_user(
    *,
    user_id: str | int | None,
    user_name: str | None,
    user_info: dict[str, Any] | None,
    policy: str,
    conversation_id: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """给「当前用户这一台沙箱」算空闲快照，查不到计时就返回全 ``None`` 的快照。

    只读：不建容器、不改缓存。定位优先级是「本会话登记的沙箱 → 同用户该后端最近
    活动的那台」，与浮标「当前会话那台」的语义一致。
    """
    idle_seconds = await resolve_effective_sandbox_idle_seconds(
        default_seconds=DOCKER_WORKSPACE_IDLE_SECONDS
    )
    empty = compute_sandbox_idle_snapshot(last_used=None, refcount=0, idle_seconds=idle_seconds)
    user_key = _resolve_sandbox_user_key(
        user_id=user_id, user_name=user_name, user_info=user_info
    )
    if not user_key:
        return empty

    last_used_store, refcount_store, cache = _sandbox_idle_stores(policy)
    root = await resolve_workspace_root()
    ordered: list[str] = []
    conv_key = _conversation_sandbox_cache_key(
        root=root, user_key=user_key, conversation_id=conversation_id, policy=policy
    )
    if conv_key:
        ordered.append(conv_key)
    for key in _matching_active_sandbox_keys(sandbox_user_key=user_key, policy=policy):
        if key not in ordered:
            ordered.append(key)
    target = _pick_sandbox_idle_target(
        ordered_keys=ordered,
        last_used_store=last_used_store,
        cache=cache,
        workspace_id=workspace_id,
    )
    if target is None:
        return empty
    return compute_sandbox_idle_snapshot(
        last_used=last_used_store.get(target),
        refcount=refcount_store.get(target, 0),
        idle_seconds=idle_seconds,
        busy=_sandbox_has_active_exec(target),
    )


async def touch_sandbox_idle_for_user(
    *,
    user_id: str | int | None,
    user_name: str | None,
    user_info: dict[str, Any] | None,
    policy: str,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """把「最后活动时间」推到此刻（供浮标的「保持活跃」使用）。

    只刷新 ``last_used``：不建容器、不执行命令、不改 refcount，也不改写技能令牌。
    会话已登记沙箱时只刷新那一台，避免顺带延长同一用户在别的会话里的沙箱。
    """
    idle_seconds = await resolve_effective_sandbox_idle_seconds(
        default_seconds=DOCKER_WORKSPACE_IDLE_SECONDS
    )
    base = compute_sandbox_idle_snapshot(last_used=None, refcount=0, idle_seconds=idle_seconds)
    user_key = _resolve_sandbox_user_key(
        user_id=user_id, user_name=user_name, user_info=user_info
    )
    if not user_key:
        return {"touched": False, "reason": "identity_required", **base}

    last_used_store, refcount_store, cache = _sandbox_idle_stores(policy)
    root = await resolve_workspace_root()
    conv_key = _conversation_sandbox_cache_key(
        root=root, user_key=user_key, conversation_id=conversation_id, policy=policy
    )
    if conv_key and conv_key in cache:
        candidates = [conv_key]
    else:
        candidates = [
            key
            for key in _matching_active_sandbox_keys(sandbox_user_key=user_key, policy=policy)
            if key in cache
        ]
    alive = [key for key in candidates if getattr(cache.get(key), "is_alive", True) is not False]
    if not alive:
        return {"touched": False, "reason": "no_running_sandbox", **base}

    now = time.monotonic()
    for key in alive:
        last_used_store[key] = now
    target = alive[0]
    return {
        "touched": True,
        "reason": "refreshed",
        **compute_sandbox_idle_snapshot(
            last_used=last_used_store.get(target),
            refcount=refcount_store.get(target, 0),
            idle_seconds=idle_seconds,
            busy=_sandbox_has_active_exec(target),
        ),
    }


def _matching_active_sandbox_keys(
    *,
    cache_key: str | None = None,
    sandbox_user_key: str | None = None,
    policy: str | None = None,
) -> list[str]:
    if cache_key:
        return [cache_key]
    if not sandbox_user_key:
        return []
    matched: list[str] = []
    needle = f"::{sandbox_user_key}::"
    for cache in (_docker_workspace_cache, _k8s_workspace_cache):
        for key in list(cache.keys()):
            if not isinstance(key, str):
                continue
            if needle not in key and not key.endswith(f"::{sandbox_user_key}"):
                continue
            if policy and not key.endswith(f"::{policy}"):
                continue
            matched.append(key)
    return matched


async def _flush_deferred_sandbox_close(cache_key: str) -> None:
    """当某沙箱的最后一个活跃任务结束时，关闭此前延后关闭的过期旧沙箱。

    防误删守卫：若同一 ``cache_key`` 已被新实例重新占据（如仅修改了技能文件内容、
    令牌未变而原名重建），对于按同名删除 Pod 的 K8s 旧实例跳过 ``close()``，防止把
    刚重建好的同名新 Pod 误删掉。
    """
    pending = _sandbox_deferred_close.pop(cache_key, None)
    if pending is None:
        return
    _enqueued_at, reason, to_close = pending
    active_k8s = _k8s_workspace_cache.get(cache_key)
    active_k8s_pod = (
        str(getattr(active_k8s, "_pod_name", None) or getattr(active_k8s, "pod_name", None) or "")
        if active_k8s is not None
        else ""
    )
    closed_ids: set[int] = set()
    for workspace in to_close:
        if workspace is None or id(workspace) in closed_ids:
            continue
        closed_ids.add(id(workspace))
        if active_k8s is not None and workspace is not active_k8s and active_k8s_pod:
            old_pod = str(
                getattr(workspace, "_pod_name", None) or getattr(workspace, "pod_name", None) or ""
            )
            if old_pod and old_pod == active_k8s_pod:
                continue
        await _close_workspace_safely(workspace, reason=f"{reason} (deferred after exec)")
    try:
        collect_orphan_sandbox_skills_dir(cache_key)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] deferred orphan skills dir reclaim skipped: %s", exc)


async def _reap_stale_deferred_sandboxes(
    *,
    policy: str,
    idle_seconds: float,
    now: float | None = None,
) -> int:
    """reaper 兜底回收延后关闭队列：计数已归零立即关闭，超长挂死按 TTL 上限强制回收。"""
    current = time.monotonic() if now is None else now
    suffix = f"::{policy}"
    # 兜底下限固定 1 小时：这条路径只在「技能快照过期但仍有活跃任务」时使用，目的是
    # 防止任务挂死让旧沙箱永远不被关闭，与正常空闲回收的倍数无关（两者刻意不同源）。
    max_wait = max(float(idle_seconds) * DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER, 3600.0)
    reaped = 0
    for key, entry in list(_sandbox_deferred_close.items()):
        if not str(key).endswith(suffix):
            continue
        enqueued_at = float(entry[0])
        active_count = _sandbox_active_exec_counts.get(key, 0)
        if active_count <= 0 or (current - enqueued_at) >= max_wait:
            if active_count > 0:
                logger.warning(
                    "[workspace] 延后关闭沙箱(%s)已等待 %.0fs（仍登记 %d 个任务），触发兜底回收",
                    key,
                    current - enqueued_at,
                    active_count,
                )
                _sandbox_active_exec_counts.pop(key, None)
            await _flush_deferred_sandbox_close(key)
            reaped += 1
    return reaped


async def _flush_deferred_sandboxes_for_policy(policy: str) -> None:
    """服务优雅退出时顺带关闭延后关闭队列里对应策略的旧沙箱，避免遗留孤儿容器/Pod。"""
    suffix = f"::{policy}"
    keys = [key for key in list(_sandbox_deferred_close.keys()) if str(key).endswith(suffix)]
    if not keys:
        return
    await asyncio.gather(
        *(_flush_deferred_sandbox_close(key) for key in keys),
        return_exceptions=True,
    )


@contextlib.asynccontextmanager
async def _sandbox_activity_heartbeat(
    *,
    cache_key: str | None = None,
    sandbox_user_key: str | None = None,
    policy: str | None = None,
) -> Any:
    """执行期间周期性刷新沙箱活跃时间并登记活跃执行计数，避免长命令被空闲回收或技能变更误杀。

    空闲回收只看 ``last_used``，而它此前只在「拉起沙箱」「缓存命中」「Bash 调用**开始
    前**」刷新：一条执行超过 ``sandbox_idle_time``（默认 15 分钟）的命令，或者终端里
    跑的长任务，会在中途被 reaper 关闭容器/Pod（终端侧甚至只在命令**结束后**才刷新）。

    同时通过 ``_sandbox_active_exec_counts`` 标记进行中任务：若技能变更触发旧沙箱从
    缓存摘除，运行中的任务不会被中途强杀，而是在本上下文退出且计数归零后自动关闭旧容器。
    """
    touch_kwargs: dict[str, Any] = {
        "cache_key": cache_key,
        "sandbox_user_key": sandbox_user_key,
        "policy": policy,
    }
    _touch_sandbox_activity(**touch_kwargs)
    tracked_keys = _matching_active_sandbox_keys(**touch_kwargs)
    for tracked_key in tracked_keys:
        _sandbox_active_exec_counts[tracked_key] = (
            _sandbox_active_exec_counts.get(tracked_key, 0) + 1
        )

    stop = asyncio.Event()

    async def _beat() -> None:
        while True:
            try:
                idle_seconds = await resolve_effective_sandbox_idle_seconds(
                    default_seconds=DOCKER_WORKSPACE_IDLE_SECONDS
                )
            except Exception:  # noqa: BLE001 - 读配置失败按默认阈值心跳
                idle_seconds = float(DOCKER_WORKSPACE_IDLE_SECONDS)
            interval = max(SANDBOX_ACTIVITY_HEARTBEAT_MIN_SECONDS, idle_seconds / 3.0)
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval)
            except asyncio.TimeoutError:
                try:
                    _touch_sandbox_activity(**touch_kwargs)
                except Exception:  # noqa: BLE001 - 心跳失败不影响命令执行
                    logger.debug("[workspace] sandbox heartbeat touch failed", exc_info=True)
                continue
            return

    beat_task = asyncio.create_task(_beat())
    try:
        yield
    finally:
        stop.set()
        beat_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await beat_task
        # 先同步扣减全部计数，防止首个 flush 被取消或异常导致后续 key 的计数永久泄漏
        keys_to_flush: list[str] = []
        for tracked_key in tracked_keys:
            remaining = _sandbox_active_exec_counts.get(tracked_key, 1) - 1
            if remaining > 0:
                _sandbox_active_exec_counts[tracked_key] = remaining
            else:
                _sandbox_active_exec_counts.pop(tracked_key, None)
                if tracked_key in _sandbox_deferred_close:
                    keys_to_flush.append(tracked_key)
        for flush_key in keys_to_flush:
            try:
                await asyncio.shield(_flush_deferred_sandbox_close(flush_key))
            except BaseException as exc:  # noqa: BLE001 - 不覆盖外层任务异常/取消
                logger.debug(
                    "[workspace] deferred close flush interrupted for %s: %s",
                    flush_key,
                    exc,
                )


async def reap_idle_docker_workspaces(
    *,
    idle_seconds: float = DOCKER_WORKSPACE_IDLE_SECONDS,
    now: float | None = None,
) -> int:
    """Close user Docker workspaces idle for at least ``idle_seconds``.

    **还有会话持有引用（``refcount > 0``）的条目按**
    :data:`DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER` **倍放宽**：心跳只覆盖工具
    执行期，Read/Grep/长思考期间活跃时间不动，按原阈值回收会把「会话还开着、正在
    跑长任务」的沙箱关掉，那次 Bash 直接 404。放宽而不是直接跳过，是因为没有别处
    会释放 refcount——直接跳过等于「不删除会话就永不回收」，把泄漏留给进程重启。
    """
    if idle_seconds < 0:
        raise ValueError("idle_seconds must be non-negative")
    current = time.monotonic() if now is None else now
    stale_keys = [
        cache_key
        for cache_key, last_used in list(_docker_workspace_last_used.items())
        if current - last_used >= idle_seconds
    ]

    reaped = 0
    for cache_key in stale_keys:
        lock = _docker_workspace_locks.get(cache_key)
        if lock is None:
            continue
        async with lock:
            last_used = _docker_workspace_last_used.get(cache_key)
            if last_used is None or current - last_used < idle_seconds:
                continue
            if _sandbox_has_active_exec(cache_key):
                continue
        if _sandbox_has_active_exec(cache_key):
            continue
        if _docker_workspace_refcounts.get(cache_key, 0) > 0 and (
            current - last_used
            < idle_seconds * DOCKER_WORKSPACE_REFERENCED_IDLE_MULTIPLIER
        ):
            continue
        reaped += await _evict_docker_workspace_cache_entry(
            cache_key,
            reason="Docker workspace idle timeout",
            expected_last_used=last_used,
        )
    reaped += await _reap_stale_deferred_sandboxes(
        policy=SANDBOX_POLICY_DOCKER,
        idle_seconds=idle_seconds,
        now=current,
    )
    _prune_idle_workspace_locks()
    return reaped


def _prune_idle_workspace_locks() -> int:
    """丢掉「缓存条目已不在、且当前没人持有」的锁对象，返回清理数量。

    锁字典按缓存键累积，而缓存键含技能集合令牌——白名单每变一次就多一把锁，永不回收
    （长跑进程里是缓慢泄漏）。**只清理没被持有的锁**：正被 ``async with`` 持有的锁一旦
    从字典移除，同一键的下一次取用会新建一把锁，两把锁不再互斥，重建工作区时会出现
    double-build（两套容器/目录）。回收器迭代时正是"空闲"的时机，因此在这里顺手清理。
    """
    removed = 0
    for locks, cache in (
        (_docker_workspace_locks, _docker_workspace_cache),
        (_k8s_workspace_locks, _k8s_workspace_cache),
        (_sandbox_rebuild_locks, _docker_workspace_cache),
    ):
        for cache_key, lock in list(locks.items()):
            if cache_key in cache or lock.locked():
                continue
            locks.pop(cache_key, None)
            removed += 1
    return removed


# ---------------------------------------------------------------------------
# 孤儿沙箱对账（进程重启 / 命名演进后脱离进程内注册表的历史容器与 Pod）
# ---------------------------------------------------------------------------
#: 空闲回收只遍历进程内字典，因此「缓存里没有」的容器/Pod 永远不会被回收：进程重启
#: 丢缓存、技能集合令牌变化（升级或白名单变更）都会留下再也无人认领的沙箱，旧命名
#: （``as_ws_<user>``）连「同名 create_or_replace 顶掉」这条兜底都蹭不到。
#: 这里按 AgentScope 打在容器/Pod 上的 label 反向对账：凡是不在本进程注册表中、且
#: **物理创建时间**已超过 ``SANDBOX_ORPHAN_MIN_AGE_SECONDS`` 的，一律回收。
#:
#: ⚠️ 该对账只在**单副本**部署下安全：注册表是进程内的，另一个副本正在用的沙箱在本
#: 进程看来同样"无人认领"。多副本部署必须把 ``sandbox_orphan_reconcile`` 设为 false
#: （或先把活跃沙箱注册表搬到 Redis），否则副本之间会互删正在使用的沙箱。
SANDBOX_ORPHAN_RECONCILE_KEY = "sandbox_orphan_reconcile"
#: 只有创建时间超过它才允许回收运行中的孤儿沙箱：新建中的沙箱（含另一路并发刚拉起的）绝不动。
SANDBOX_ORPHAN_MIN_AGE_SECONDS = 1800.0
#: 对账周期：与空闲回收同一循环，但按更长的间隔执行（默认 10 分钟）。
SANDBOX_ORPHAN_RECONCILE_INTERVAL_SECONDS = 600.0
#: 明确进入终态的僵死沙箱（Docker Exited/Dead，K8s Failed/Succeeded/Unknown）回收前的宽限期（秒）。
SANDBOX_ZOMBIE_TERMINAL_MIN_AGE_SECONDS = 60.0
#: Docker 卡在 Created（尚未启动）超过该时长视为启动失败僵死容器（秒）。
SANDBOX_ZOMBIE_CREATED_MIN_AGE_SECONDS = 300.0
#: K8s 沙箱 Pod 卡在 Pending 超过该时长、且**确认已无进展**时，视为僵死 Pod（秒）。
#:
#: 取 30 分钟而不是 10 分钟：大镜像拉取、节点扩容、PVC 首次绑定在慢集群上合法地 Pending
#: 十几分钟很常见，而删掉它意味着用户从零重来（再调度 + 再拉一次镜像），通常会**再次**
#: 超时被删，形成"删→建→又删"的死循环。真正卡死的 Pod 有明确证据（见
#: :func:`_k8s_pod_pending_diagnosis`），不靠熬时间识别。
SANDBOX_K8S_PENDING_ZOMBIE_SECONDS = 1800.0
#: Pending 的硬上限（秒）：即便容器状态一切正常，挂这么久也一定有问题，兜底回收。
SANDBOX_K8S_PENDING_HARD_ZOMBIE_SECONDS = 7200.0
#: Pending 且容器处于这些 waiting 原因时，属于**正常启动流程**（kubelet 还在推进），不回收。
K8S_PENDING_STARTUP_WAITING_REASONS = frozenset({"ContainerCreating", "PodInitializing"})
#: Pending 且容器处于这些 waiting 原因时，属于**明确失败**（重试也不会自己好），按僵死回收。
K8S_PENDING_FATAL_WAITING_REASONS = frozenset(
    {
        "CrashLoopBackOff",
        "ImagePullBackOff",
        "ErrImagePull",
        "ErrImageNeverPull",
        "InvalidImageName",
        "RegistryUnavailable",
        "CreateContainerError",
        "CreateContainerConfigError",
        "RunContainerError",
    }
)


async def _orphan_reconcile_enabled() -> bool:
    """读取 ``sandbox_orphan_reconcile``（默认开启）。读不到时按开启处理。"""
    from app.services.config_service import ConfigService

    try:
        raw = await ConfigService.get(SANDBOX_ORPHAN_RECONCILE_KEY, "true")
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] orphan reconcile flag unreadable: %s", exc)
        return True
    return str(raw if raw is not None else "true").strip().lower() in (
        "true",
        "1",
        "yes",
        "on",
    )


#: 空技能占位目录的「最小年龄」：刚建出来还没写入 SKILL.md 的目录不能删。
#: 与孤儿回收的最小年龄保护同一取舍——判定链路上多等一会儿，比删掉正在写入的目录安全。
PERSONAL_SKILL_PLACEHOLDER_MIN_AGE_SECONDS = 600.0


def reconcile_empty_personal_skill_placeholders(
    *, dry_run: bool = False, min_age_seconds: float = PERSONAL_SKILL_PLACEHOLDER_MIN_AGE_SECONDS
) -> list[str]:
    """删除个人技能根下**完全空**的占位目录（``<workspace_root>/<user_key>/skills/<id>``）。

    为什么会有这种目录：``<user_workdir>/skills`` 同时是「个人技能源目录」和 AgentScope 的
    workspace 技能根，它 ``initialize()`` 时先建目标目录、再拷技能内容；源目录被换掉
    （layout 变化 / seed 目录清理）时就只剩空壳。这些空壳会被平铺枚举当成个人技能，在
    工作台里显示「暂无描述 + 空文件树」，还会让「新建同名个人技能」误报「ID 已存在」。

    安全性：
    * 只删 ``os.listdir`` 为空、且**不含隐藏文件**的目录——用 ``os.rmdir`` 而不是递归删，
      扫描与删除之间真有文件落进去时 rmdir 会失败，直接跳过；
    * 只处理超过 ``min_age_seconds`` 的目录，避免删掉"刚 makedirs、SKILL.md 还没写完"的窗口；
    * 只扫 ``skills`` 的**顶层**（``sandbox/skills-<layout>`` 那套由沙箱生命周期管理，不碰）。

    返回被删除的绝对路径列表（``dry_run`` 时只返回"将要删除"的）。
    """
    try:
        root = default_workspace_root()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] skill placeholder reconcile skipped: %s", exc)
        return []
    if not root or not os.path.isdir(root):
        return []
    from app.services.ai.skill_resolver import _validate_skill_id

    now = time.time()
    removed: list[str] = []
    try:
        user_dirs = sorted(os.listdir(root))
    except OSError as exc:
        logger.debug("[workspace] skill placeholder scan failed: %s", exc)
        return []
    for user_key in user_dirs:
        skills_root = os.path.join(root, user_key, "skills")
        if not os.path.isdir(skills_root):
            continue
        try:
            names = sorted(os.listdir(skills_root))
        except OSError:
            continue
        for name in names:
            if name.startswith(".") or not _validate_skill_id(name):
                continue
            skill_dir = os.path.join(skills_root, name)
            try:
                if not os.path.isdir(skill_dir) or os.path.islink(skill_dir):
                    continue
                if os.listdir(skill_dir):
                    continue  # 有文件：缺 SKILL.md 也交给 frontmatter 兜底，不能当占位删
                if now - os.path.getmtime(skill_dir) < min_age_seconds:
                    continue  # 可能是正在创建/拷贝的技能
                if not dry_run:
                    os.rmdir(skill_dir)  # 只删空目录：期间有文件写进来会失败
            except OSError as exc:
                logger.debug(
                    "[workspace] skip empty skill placeholder %s: %s", skill_dir, exc
                )
                continue
            removed.append(skill_dir)
    if removed:
        logger.info(
            "[workspace] 清理了 %d 个空技能占位目录（%s）: %s",
            len(removed),
            "dry-run" if dry_run else "已删除",
            ", ".join(os.path.relpath(p, root) for p in removed[:10]),
        )
    return removed


def _live_sandbox_workspace_ids(cache: dict[str, Any]) -> set[str]:
    """本进程注册表中仍然活跃的 ``workspace_id`` 集合（容器名/Pod 名的判据）。"""
    workspace_ids: set[str] = set()
    for workspace in list(cache.values()):
        workspace_id = getattr(workspace, "_platform_workspace_id", None) or getattr(
            workspace, "workspace_id", None
        )
        if workspace_id:
            workspace_ids.add(str(workspace_id))
    return workspace_ids


def _snapshot_cached_sandboxes(
    cache: dict[str, Any],
    last_used_map: dict[str, float],
) -> dict[str, list[tuple[str, float | None, str | None]]]:
    """快照本进程缓存条目：``workspace_id -> [(cache_key, last_used, container_id), ...]``。

    供对账清理僵死沙箱时做并发防误删校验：若扫描与逐出之间已有请求并发重建了
    新沙箱（``last_used`` 变化或容器 ID 变化），绝不能把刚建好的新沙箱误逐出。
    """
    snapshot: dict[str, list[tuple[str, float | None, str | None]]] = {}
    for cache_key, workspace in list(cache.items()):
        wid = getattr(workspace, "_platform_workspace_id", None) or getattr(
            workspace, "workspace_id", None
        )
        if not wid:
            continue
        container_id = getattr(workspace, "_platform_container_id", None)
        if not container_id:
            container_obj = getattr(workspace, "_container", None)
            raw_cid = getattr(container_obj, "id", None)
            container_id = str(raw_cid) if isinstance(raw_cid, str) and raw_cid else None
        snapshot.setdefault(str(wid), []).append(
            (cache_key, last_used_map.get(cache_key), container_id)
        )
    return snapshot


async def _is_sandbox_policy_active(expected_policy: str) -> bool:
    """尽力判断当前生效的沙箱策略是否为 ``expected_policy``（用于降噪非当前策略的连接告警）。"""
    try:
        from app.services.config_service import (
            ConfigService,
            resolve_effective_sandbox_policy,
        )

        effective = resolve_effective_sandbox_policy(
            await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
            SANDBOX_POLICY_LOCAL,
        )
        return effective == expected_policy
    except Exception:  # noqa: BLE001
        return True


def _docker_container_zombie_reason(
    raw: Any,
    *,
    age: float,
    terminal_min_age: float = SANDBOX_ZOMBIE_TERMINAL_MIN_AGE_SECONDS,
    created_min_age: float = SANDBOX_ZOMBIE_CREATED_MIN_AGE_SECONDS,
) -> str | None:
    """判断 Docker 容器列表项是否处于明确的僵死/异常终态。

    ``/containers/json`` 返回的 ``State`` 为小写状态字符串（如 ``running``、
    ``exited``、``dead``、``created``）。已终止或长期未启动的容器无论是否在进程
    缓存中都无法继续服务，清理它们在多副本部署下同样安全。
    """
    if not isinstance(raw, dict):
        return None
    state = str(raw.get("State") or "").strip().lower()
    if state in {"exited", "dead"} and age >= terminal_min_age:
        return f"state={state}"
    if state == "created" and age >= created_min_age:
        return "state=created_stuck"
    return None


def _k8s_pod_pending_diagnosis(pod: Any) -> str:
    """诊断一个 ``Pending`` Pod 的启动状态：``starting`` / ``fatal`` / ``unknown``。

    **为什么不能只按 Pending 时长判死**：Pod 在"正在拉镜像 / 正在创建容器 / 正在挂载卷"
    期间 phase 就是 ``Pending``，大镜像或慢节点上十几分钟都正常。按固定 10 分钟删掉它，
    用户下次触发又会从零调度一次（再拉一遍同样的镜像），于是"删→建→又删"死循环，
    体感就是"沙箱永远起不来"。

    判据只看 ``containerStatuses`` 的 waiting reason（kubelet 自己给的证据）：

    * 任一容器 ``terminated`` → ``fatal``（容器崩了，phase 不会再自己回到 Running）；
    * 出现 :data:`K8S_PENDING_FATAL_WAITING_REASONS` 中的原因 → ``fatal``（重试也不会自愈）；
    * 全部容器都在 ``ContainerCreating`` / ``PodInitializing``（或还没有状态） → ``starting``；
    * 读不到 ``containerStatuses`` → ``unknown``（按"仍在启动"处理，交给硬上限兜底）。
    """
    status = getattr(pod, "status", None)
    statuses = getattr(status, "container_statuses", None)
    if not statuses:
        return "unknown"
    reasons: set[str] = set()
    for container_status in statuses:
        state = getattr(container_status, "state", None)
        if state is None:
            continue
        if getattr(state, "terminated", None) is not None:
            return "fatal"
        waiting = getattr(state, "waiting", None)
        if waiting is None:
            # 已有 running / 其它状态：phase 还是 Pending 说明状态在跳变，保守按启动中处理。
            continue
        reason = str(getattr(waiting, "reason", "") or "").strip()
        if reason:
            reasons.add(reason)
    if reasons & K8S_PENDING_FATAL_WAITING_REASONS:
        return "fatal"
    if reasons and not (reasons <= K8S_PENDING_STARTUP_WAITING_REASONS):
        # 不认识的 waiting 原因（可能是 kubelet 自定义事件）：不算证据，交给硬上限。
        return "unknown"
    return "starting"


def _k8s_pod_zombie_reason(
    pod: Any,
    *,
    age: float,
    terminal_min_age: float = SANDBOX_ZOMBIE_TERMINAL_MIN_AGE_SECONDS,
    pending_min_age: float = SANDBOX_K8S_PENDING_ZOMBIE_SECONDS,
    pending_hard_min_age: float = SANDBOX_K8S_PENDING_HARD_ZOMBIE_SECONDS,
) -> str | None:
    """判断 K8s Pod 是否处于明确的僵死/异常终态（含 Evicted 与卡死 Pending）。

    ``Pending`` 只有在「超过 ``pending_min_age`` 且确认无进展（见
    :func:`_k8s_pod_pending_diagnosis`）」或「超过 ``pending_hard_min_age`` 硬上限」时才判僵死。
    """
    metadata = getattr(pod, "metadata", None)
    if getattr(metadata, "deletion_timestamp", None):
        return None
    status = getattr(pod, "status", None)
    phase = str(getattr(status, "phase", "") or "").strip()
    if phase in {"Failed", "Succeeded", "Unknown"} and age >= terminal_min_age:
        reason = str(getattr(status, "reason", "") or "").strip()
        return f"phase={phase}({reason})" if reason else f"phase={phase}"
    if phase == "Pending":
        if age >= pending_hard_min_age:
            return "phase=Pending_stuck(hard_limit)"
        if age >= pending_min_age and _k8s_pod_pending_diagnosis(pod) == "fatal":
            return "phase=Pending_stuck"
    return None


def _container_label(container: Any, key: str) -> str:
    """从 aiodocker 容器对象上读一个 label（兼容测试替身与真实返回）。"""
    raw = getattr(container, "_container", None)
    labels = raw.get("Labels") if isinstance(raw, dict) else None
    labels = labels if isinstance(labels, dict) else {}
    return str(labels.get(key) or "")


def _container_name(container: Any) -> str:
    raw = getattr(container, "_container", None)
    names = raw.get("Names") if isinstance(raw, dict) else None
    if isinstance(names, list) and names:
        return str(names[0]).lstrip("/")
    return str(getattr(container, "id", "") or "")


async def reconcile_orphan_docker_workspaces(
    *,
    min_age_seconds: float = SANDBOX_ORPHAN_MIN_AGE_SECONDS,
    now: float | None = None,
    reclaim_running_orphans: bool = True,
    zombie_terminal_min_age_seconds: float = SANDBOX_ZOMBIE_TERMINAL_MIN_AGE_SECONDS,
    zombie_created_min_age_seconds: float = SANDBOX_ZOMBIE_CREATED_MIN_AGE_SECONDS,
) -> int:
    """回收孤儿与僵死 Docker 沙箱容器，返回回收数量。

    覆盖两类目标：
    1. **僵死/异常终态容器**（``exited`` / ``dead`` / 卡死 ``created``）：无论是否仍在
       进程注册表中、无论 ``reclaim_running_orphans`` 是否开启都直接清理，并同步摘除
       本进程缓存条目；
    2. **运行中孤儿容器**：仅在 ``reclaim_running_orphans=True`` 时回收不在本进程
       注册表且物理创建超过 ``min_age_seconds`` 的容器。

    任何一步失败都只告警：对账是尽力而为的清理，绝不能影响正常的沙箱创建与回收。
    """
    try:
        import aiodocker
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] aiodocker unavailable for orphan reconcile: %s", exc)
        return 0

    current = time.time() if now is None else now
    cached_snapshot = _snapshot_cached_sandboxes(
        _docker_workspace_cache, _docker_workspace_last_used
    )
    live_ids = set(cached_snapshot.keys())
    client: Any | None = None
    try:
        client = aiodocker.Docker()
        listed = await client.containers.list(
            all=True, filters=_docker_workspace_label_filters()
        )
    except Exception as exc:  # noqa: BLE001
        if await _is_sandbox_policy_active(SANDBOX_POLICY_DOCKER):
            logger.warning("[workspace] orphan container scan failed: %s", exc)
        else:
            logger.debug("[workspace] orphan container scan skipped (docker unavailable): %s", exc)
        if client is not None:
            with contextlib.suppress(Exception):
                await client.close()
        return 0

    removed = 0
    try:
        for item in listed or []:
            workspace_id = _container_label(item, "agentscope.workspace.id")
            if not workspace_id:
                continue
            raw = getattr(item, "_container", None)
            try:
                created = float(raw.get("Created") or 0) if isinstance(raw, dict) else 0.0
            except (TypeError, ValueError):
                created = 0.0
            # 拿不到创建时间就保守跳过：宁可留一台孤儿，也不能误删刚拉起的沙箱。
            if created <= 0:
                continue
            age = current - created
            zombie_reason = _docker_container_zombie_reason(
                raw,
                age=age,
                terminal_min_age=zombie_terminal_min_age_seconds,
                created_min_age=zombie_created_min_age_seconds,
            )
            is_running_orphan = (
                reclaim_running_orphans
                and workspace_id not in live_ids
                and age >= min_age_seconds
            )
            if not zombie_reason and not is_running_orphan:
                continue

            evicted = 0
            if zombie_reason and workspace_id in cached_snapshot:
                item_id = str(getattr(item, "id", "") or "")
                for key, expected_last_used, cached_cid in cached_snapshot[workspace_id]:
                    # 缓存若指向另一台容器 ID（已被并发重建），绝不误逐出新容器
                    if cached_cid and item_id and cached_cid != item_id:
                        continue
                    evicted += await _evict_docker_workspace_cache_entry(
                        key,
                        reason=f"docker sandbox zombie ({zombie_reason})",
                        expected_last_used=expected_last_used,
                    )

            name = _container_name(item)
            deleted_ok = False
            try:
                # item.delete() 按容器 ID 删除，即使并发重建了同名新容器也绝不会误删新容器
                await item.delete(force=True)
                deleted_ok = True
            except Exception as exc:  # noqa: BLE001
                if getattr(exc, "status", None) == 404:
                    deleted_ok = evicted > 0
                else:
                    logger.warning(
                        "[workspace] Failed to reclaim %s container %s: %s",
                        "zombie" if zombie_reason else "orphan",
                        name,
                        exc,
                    )
                    continue
            if not deleted_ok and evicted == 0:
                continue
            removed += 1
            logger.warning(
                "[workspace] Reclaimed %s docker sandbox container=%s workspace_id=%s age=%.0fs%s",
                "zombie" if zombie_reason else "orphan",
                name,
                workspace_id,
                age,
                f" ({zombie_reason})" if zombie_reason else "",
            )
            # 容器没了，它在宿主机上的技能集合目录也成了孤儿。对账不经过逐出函数，
            # 而目录回收只挂在逐出路径上，这里必须显式补一次，否则进程每重启一轮就
            # 在磁盘上多留一份 ``sandbox/skills-<令牌>``。
            await _reclaim_orphan_sandbox_skills_dir_for_workspace_id(
                workspace_id, policy=SANDBOX_POLICY_DOCKER
            )
    finally:
        if client is not None:
            with contextlib.suppress(Exception):
                await client.close()
    return removed


async def reconcile_orphan_k8s_workspaces(
    *,
    min_age_seconds: float = SANDBOX_ORPHAN_MIN_AGE_SECONDS,
    now: float | None = None,
    reclaim_running_orphans: bool = True,
    zombie_terminal_min_age_seconds: float = SANDBOX_ZOMBIE_TERMINAL_MIN_AGE_SECONDS,
    zombie_pending_min_age_seconds: float = SANDBOX_K8S_PENDING_ZOMBIE_SECONDS,
    zombie_pending_hard_min_age_seconds: float = SANDBOX_K8S_PENDING_HARD_ZOMBIE_SECONDS,
) -> int:
    """回收孤儿与僵死 K8s 沙箱 Pod，返回回收数量（语义同 Docker 版）。"""
    try:
        from kubernetes_asyncio import client as k8s_client
        from kubernetes_asyncio import config as k8s_async_config
    except ImportError:
        return 0

    from app.services.ai.runtime.agentscope.k8s_workspace import resolve_sandbox_namespace

    try:
        from app.services.config_service import ConfigService

        namespace = resolve_sandbox_namespace(
            await ConfigService.get("sandbox_k8s_namespace", "")
        )
    except Exception:  # noqa: BLE001
        namespace = resolve_sandbox_namespace(None)

    try:
        k8s_async_config.load_incluster_config()
    except Exception:
        try:
            await k8s_async_config.load_kube_config()
        except Exception:
            return 0

    current = time.time() if now is None else now
    cached_snapshot = _snapshot_cached_sandboxes(
        _k8s_workspace_cache, _k8s_workspace_last_used
    )
    live_ids = set(cached_snapshot.keys())
    removed = 0
    try:
        async with k8s_client.ApiClient() as api_client:
            core_v1 = k8s_client.CoreV1Api(api_client)
            pods = await core_v1.list_namespaced_pod(
                namespace=namespace,
                label_selector="agentscope.workspace=true",
            )
            for pod in getattr(pods, "items", None) or []:
                metadata = getattr(pod, "metadata", None)
                labels = getattr(metadata, "labels", None) or {}
                workspace_id = str(labels.get("agentscope.workspace.id") or "")
                pod_name = str(getattr(metadata, "name", "") or "")
                if not pod_name or not workspace_id:
                    continue
                try:
                    created = float(metadata.creation_timestamp.timestamp())
                except Exception:  # noqa: BLE001
                    created = 0.0
                if created <= 0:
                    continue
                age = current - created
                zombie_reason = _k8s_pod_zombie_reason(
                    pod,
                    age=age,
                    terminal_min_age=zombie_terminal_min_age_seconds,
                    pending_min_age=zombie_pending_min_age_seconds,
                    pending_hard_min_age=zombie_pending_hard_min_age_seconds,
                )
                is_running_orphan = (
                    reclaim_running_orphans
                    and workspace_id not in live_ids
                    and age >= min_age_seconds
                )
                if not zombie_reason and not is_running_orphan:
                    continue

                evicted = 0
                replaced_concurrently = False
                if zombie_reason and workspace_id in cached_snapshot:
                    for key, expected_last_used, _cached_cid in cached_snapshot[
                        workspace_id
                    ]:
                        evicted_one = await _evict_k8s_workspace_cache_entry(
                            key,
                            reason=f"k8s sandbox zombie ({zombie_reason})",
                            expected_last_used=expected_last_used,
                        )
                        evicted += evicted_one
                        if evicted_one == 0 and key in _k8s_workspace_cache:
                            replaced_concurrently = True
                # 并发重建已将同名 Pod 换成全新活条目：绝不能再按 pod_name 误删新 Pod
                if replaced_concurrently:
                    continue

                deleted_ok = False
                pod_uid = getattr(metadata, "uid", None)
                delete_kwargs: dict[str, Any] = {
                    "name": pod_name,
                    "namespace": namespace,
                }
                if isinstance(pod_uid, str) and pod_uid.strip():
                    # 原子校验 Pod UID，防止扫描与删除之间并发重建同名新 Pod 被误删
                    delete_kwargs["body"] = k8s_client.V1DeleteOptions(
                        preconditions=k8s_client.V1Preconditions(uid=pod_uid.strip())
                    )
                try:
                    try:
                        await core_v1.delete_namespaced_pod(**delete_kwargs)
                    except TypeError:
                        # 兼容仅接受 (name, namespace) 的简化测试替身
                        delete_kwargs.pop("body", None)
                        await core_v1.delete_namespaced_pod(**delete_kwargs)
                    deleted_ok = True
                except Exception as exc:  # noqa: BLE001
                    status_code = getattr(exc, "status", None)
                    if status_code == 404:
                        deleted_ok = evicted > 0
                    elif status_code in (409, 412):
                        # UID precondition 失败：同名 Pod 已被并发重建，安全跳过
                        continue
                    else:
                        logger.warning(
                            "[workspace] Failed to reclaim %s pod %s: %s",
                            "zombie" if zombie_reason else "orphan",
                            pod_name,
                            exc,
                        )
                        continue
                if not deleted_ok and evicted == 0:
                    continue
                removed += 1
                logger.warning(
                    "[workspace] Reclaimed %s k8s sandbox pod=%s namespace=%s workspace_id=%s age=%.0fs%s",
                    "zombie" if zombie_reason else "orphan",
                    pod_name,
                    namespace,
                    workspace_id,
                    age,
                    f" ({zombie_reason})" if zombie_reason else "",
                )
                # 同上：Pod 没了，它的技能集合目录也要跟着回收（K8s 用 PVC 内路径）。
                await _reclaim_orphan_sandbox_skills_dir_for_workspace_id(
                    workspace_id, policy=SANDBOX_POLICY_K8S
                )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[workspace] orphan pod scan failed: %s", exc)
    return removed


async def _evict_cached_workspaces_on_shutdown(
    cache_keys: list[str],
    evict_fn: Callable[..., Awaitable[int]],
    *,
    backend_label: str,
    timeout_seconds: float | None = None,
) -> None:
    """并发关闭本进程缓存的沙箱，单台带超时保护，避免串行清理超过容器退出宽限期。

    ``timeout_seconds`` 默认「调用时」再取 :data:`SANDBOX_SHUTDOWN_CLOSE_TIMEOUT_SECONDS`，
    不能写成 ``timeout_seconds: float = SANDBOX_SHUTDOWN_CLOSE_TIMEOUT_SECONDS``：默认参数
    在函数定义时求值，会把导入瞬间的常量钉死，之后改常量、改配置乃至测试 monkeypatch
    都不再生效（曾导致关停并发保护用例实测卡满 5s 才返回）。
    """
    if not cache_keys:
        return
    if timeout_seconds is None:
        timeout_seconds = SANDBOX_SHUTDOWN_CLOSE_TIMEOUT_SECONDS

    async def _evict_one(key: str) -> None:
        try:
            await asyncio.wait_for(
                evict_fn(key, reason="application shutdown"),
                timeout=timeout_seconds,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "[workspace] Timed out closing %s workspace on shutdown (%.1fs): %s",
                backend_label,
                timeout_seconds,
                key,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[workspace] Failed closing %s workspace on shutdown (%s): %s",
                backend_label,
                key,
                exc,
            )

    await asyncio.gather(*(_evict_one(key) for key in cache_keys))


async def _docker_workspace_reaper_loop(
    *,
    idle_seconds: float,
    interval_seconds: float,
) -> None:
    next_reconcile_at = time.monotonic() + SANDBOX_ORPHAN_RECONCILE_INTERVAL_SECONDS
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            # 空闲时长每次迭代实时读取配置（分钟），无需重启即对 docker 生效
            effective_idle = await resolve_effective_sandbox_idle_seconds(
                default_seconds=idle_seconds
            )
            await reap_idle_docker_workspaces(idle_seconds=effective_idle)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("[workspace] Docker workspace reaper iteration failed")

        if time.monotonic() < next_reconcile_at:
            continue
        next_reconcile_at = time.monotonic() + SANDBOX_ORPHAN_RECONCILE_INTERVAL_SECONDS
        try:
            if await _orphan_reconcile_enabled():
                await reconcile_orphan_docker_workspaces()
            else:
                # 多副本关闭运行中孤儿回收时，仍安全清理明确终态/卡死的僵死容器
                await reconcile_orphan_docker_workspaces(reclaim_running_orphans=False)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("[workspace] Docker orphan reconcile failed")

        # 个人技能目录卫生：与沙箱对账同一节奏（默认 10 分钟），但**不受**
        # ``sandbox_orphan_reconcile`` 控制——它只删空的占位目录，不涉及任何在跑资源，
        # 多副本同时跑也只是幂等重复（第二个进程看到已删，返回空）。
        try:
            await asyncio.to_thread(reconcile_empty_personal_skill_placeholders)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("[workspace] personal skill placeholder reconcile failed")


def start_docker_workspace_reaper(
    *,
    idle_seconds: float = DOCKER_WORKSPACE_IDLE_SECONDS,
    interval_seconds: float = DOCKER_WORKSPACE_REAPER_INTERVAL_SECONDS,
) -> asyncio.Task[None]:
    """Start the process-local Docker idle reaper once."""
    global _docker_workspace_reaper_task
    if _docker_workspace_reaper_task is not None and not _docker_workspace_reaper_task.done():
        return _docker_workspace_reaper_task
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    _docker_workspace_reaper_task = asyncio.create_task(
        _docker_workspace_reaper_loop(
            idle_seconds=idle_seconds,
            interval_seconds=interval_seconds,
        )
    )
    return _docker_workspace_reaper_task


async def stop_docker_workspace_reaper() -> None:
    """Stop the idle reaper and close remaining cached Docker workspaces concurrently."""
    global _docker_workspace_reaper_task
    task = _docker_workspace_reaper_task
    _docker_workspace_reaper_task = None
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    await _evict_cached_workspaces_on_shutdown(
        list(_docker_workspace_cache),
        _evict_docker_workspace_cache_entry,
        backend_label="Docker",
    )
    await _flush_deferred_sandboxes_for_policy(SANDBOX_POLICY_DOCKER)


async def _k8s_workspace_reaper_loop(
    *,
    idle_seconds: float,
    interval_seconds: float,
) -> None:
    next_reconcile_at = time.monotonic() + SANDBOX_ORPHAN_RECONCILE_INTERVAL_SECONDS
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            # 空闲时长每次迭代实时读取配置（分钟），无需重启即对 k8s 生效
            effective_idle = await resolve_effective_sandbox_idle_seconds(
                default_seconds=idle_seconds
            )
            await reap_idle_k8s_workspaces(idle_seconds=effective_idle)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("[workspace] K8s workspace reaper iteration failed")

        if time.monotonic() < next_reconcile_at:
            continue
        next_reconcile_at = time.monotonic() + SANDBOX_ORPHAN_RECONCILE_INTERVAL_SECONDS
        try:
            if await _orphan_reconcile_enabled():
                await reconcile_orphan_k8s_workspaces()
            else:
                # 多副本关闭运行中孤儿回收时，仍安全清理明确终态/卡死的僵死 Pod
                await reconcile_orphan_k8s_workspaces(reclaim_running_orphans=False)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("[workspace] K8s orphan reconcile failed")

        # 个人技能目录卫生：与沙箱对账同一节奏（默认 10 分钟），但**不受**
        # ``sandbox_orphan_reconcile`` 控制——它只删空的占位目录，不涉及任何在跑资源，
        # 多副本同时跑也只是幂等重复（第二个进程看到已删，返回空）。
        try:
            await asyncio.to_thread(reconcile_empty_personal_skill_placeholders)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("[workspace] personal skill placeholder reconcile failed")


def start_k8s_workspace_reaper(
    *,
    idle_seconds: float = K8S_WORKSPACE_IDLE_SECONDS,
    interval_seconds: float = K8S_WORKSPACE_REAPER_INTERVAL_SECONDS,
) -> asyncio.Task[None]:
    """Start the process-local Kubernetes idle reaper once (idempotent)."""
    global _k8s_workspace_reaper_task
    if _k8s_workspace_reaper_task is not None and not _k8s_workspace_reaper_task.done():
        return _k8s_workspace_reaper_task
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    _k8s_workspace_reaper_task = asyncio.create_task(
        _k8s_workspace_reaper_loop(
            idle_seconds=idle_seconds,
            interval_seconds=interval_seconds,
        )
    )
    return _k8s_workspace_reaper_task


def _release_k8s_cache_keep_pods() -> int:
    """退出时只摘进程内缓存、**保留 Pod**，返回摘除的条目数。

    为什么与 Docker 侧不同：Docker 的 ``create_or_replace`` 对已存在容器恒判 config 不一致
    （``identical(config, inspect)`` 键集合天然不同），下次取用本来就会删旧重建，退出时删不删
    没有区别；而 K8s 侧专门实现了「同名 Running Pod + 技能挂载签名标签（模式 + 目录 inode 哈希）
    一致就复连」（见 ``k8s_workspace._ensure_pod``），**就是为了重启后能安全复用**。

    退出时无条件删 Pod 等于把那条路径彻底架空：只要服务重启一次（部署、热重载、容器重建），
    所有用户 Pod 都白删一遍，下次用又要重新调度 + 拉镜像 + 装依赖。保留 Pod 的代价很小——
    真孤儿会由孤儿对账（``reconcile_orphan_k8s_workspaces``，默认开启、按标签反查、有 30 分钟
    最小年龄保护）回收；而按令牌复用是安全的，因为技能挂载的身份已经写在标签里，
    失配时 ``_ensure_pod`` 会删旧建新。
    """
    removed = len(_k8s_workspace_cache)
    _k8s_workspace_cache.clear()
    _k8s_workspace_refcounts.clear()
    _k8s_workspace_last_used.clear()
    _k8s_workspace_verified_at.clear()
    # 这两个字典是 Docker / K8s 共用的「进程内直挂指纹」：进程要退出了，一起清掉。
    _sandbox_direct_skills_fingerprints.clear()
    _sandbox_direct_skill_inodes.clear()
    # 延后关闭队列里是「技能快照已过期、等活跃任务结束再关」的旧 Pod：同样保留，
    # 由孤儿对账回收。退出时强关它们等于在"判定可能不准"的前提下删沙箱。
    _sandbox_deferred_close.clear()
    _sandbox_active_exec_counts.clear()
    _k8s_workspace_locks.clear()
    return removed


async def stop_k8s_workspace_reaper(*, close_cached: bool = False) -> None:
    """停止 K8s 空闲回收器；退出时默认**只摘缓存、保留 Pod**。

    ``close_cached=True`` 才会像以前那样逐台 ``close()``（删 Pod）。默认改成保留，是因为
    Pod 可以被下次启动安全复用（见 :func:`_release_k8s_cache_keep_pods` 的说明）：
    K8s 复用路径（挂载签名标签核对）本来就是为重启写的，退出时删掉它没有收益。
    """
    global _k8s_workspace_reaper_task
    task = _k8s_workspace_reaper_task
    _k8s_workspace_reaper_task = None
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    if close_cached:
        await _evict_cached_workspaces_on_shutdown(
            list(_k8s_workspace_cache),
            _evict_k8s_workspace_cache_entry,
            backend_label="K8s",
        )
        await _flush_deferred_sandboxes_for_policy(SANDBOX_POLICY_K8S)
        return

    kept = _release_k8s_cache_keep_pods()
    if kept:
        logger.info(
            "[workspace] 服务退出：摘除 %d 个 K8s 沙箱缓存条目并保留 Pod（下次启动按技能挂载标签复用）",
            kept,
        )


async def _policy_e2b_workspace(
    skill_paths: list[str] | None,
    config_overrides: Mapping[str, Any] | None = None,
) -> Any:
    """Build an initialized E2BWorkspace (E2B cloud sandbox)."""
    from app.services.ai.runtime.agentscope.workspace_container_mcp import (
        build_container_tool_mcp,
    )
    from agentscope.workspace import E2BWorkspace

    template = (await _sandbox_config_value(
        "sandbox_e2b_template", "", config_overrides
    )).strip() or None
    api_key = (await _sandbox_config_value(
        "sandbox_e2b_api_key", "", config_overrides
    )).strip() or None
    timeout_raw = (await _sandbox_config_value(
        "sandbox_e2b_timeout_seconds", "300", config_overrides
    )).strip() or "300"

    try:
        timeout_seconds = int(timeout_raw)
    except (TypeError, ValueError):
        timeout_seconds = 300
    if timeout_seconds <= 0:
        timeout_seconds = 300

    kwargs: dict[str, Any] = {
        "timeout_seconds": timeout_seconds,
        "default_mcps": [build_container_tool_mcp()],
        "skill_paths": skill_paths,
    }
    if template:
        kwargs["template"] = template
    if api_key:
        kwargs["api_key"] = api_key

    workspace = E2BWorkspace(**kwargs)
    try:
        await workspace.initialize()
    except Exception:
        await _close_workspace_safely(workspace, reason="E2B initialization failure")
        raise
    await apply_sandbox_gateway_timeout(workspace)
    return workspace


async def _policy_ssh_workspace(
    skill_paths: list[str] | None,
    config_overrides: Mapping[str, Any] | None = None,
    *,
    skill_namespace: str | None = None,
) -> Any:
    """Build an initialized SshWorkspace (remote host reached over SSH).

    The platform host connects to a remote sandbox host through its own
    ``ssh`` CLI.  Bash/file tools are exposed through the SSH inline
    FastMCP stdio server seeded via ``default_mcps`` (see
    workspace_ssh.build_ssh_tool_mcp).  Key authentication is used
    directly; password authentication requires the ``sshpass`` CLI on
    the platform host.
    """
    from app.services.ai.runtime.agentscope.workspace_ssh import (
        SshWorkspace,
        _have_sshpass,
        build_ssh_tool_mcp,
    )

    auth_type = (
        await _sandbox_config_value(
            "sandbox_ssh_auth_type", "password", config_overrides
        )
    ).strip().lower() or "password"
    if auth_type == "private_key":
        # 兼容早期迁移/手工配置中的旧值，运行时统一使用 SshWorkspace 识别的 key。
        auth_type = "key"
    password = (
        await _sandbox_config_value(
            "sandbox_ssh_password", "", config_overrides
        )
    ).strip()
    private_key = (
        await _sandbox_config_value(
            "sandbox_ssh_private_key", "", config_overrides
        )
    ).strip()
    remote_workdir = (
        await _sandbox_config_value(
            "sandbox_ssh_remote_workdir", "/workspace", config_overrides
        )
    ).strip() or "/workspace"

    if auth_type == "password" and not password:
        raise RuntimeError(
            "sandbox_policy=ssh with password auth requires a non-empty password"
        )
    if auth_type == "password" and not _have_sshpass():
        raise RuntimeError(
            "sandbox_policy=ssh with password auth requires the 'sshpass' "
            "CLI on the platform host (or use a private key instead)"
        )
    if auth_type == "key" and not private_key:
        # Not fatal: ssh may still authenticate with the platform host's own
        # default identity or ssh-agent.  Warn loudly anyway — the resulting
        # "Permission denied (publickey,password)" is otherwise baffling, since
        # the operator believes the configured key is being used.
        logger.warning(
            "[SshPolicy] auth_type=key but sandbox_ssh_private_key is empty: "
            "falling back to the platform host's default identities/ssh-agent"
        )

    kwargs: dict[str, Any] = {
        "host": (await _sandbox_config_value(
            "sandbox_ssh_host", "", config_overrides
        )).strip(),
        "port": int(
            (
                await _sandbox_config_value(
                    "sandbox_ssh_port", "22", config_overrides
                )
            ).strip() or "22"
        ),
        "auth_type": auth_type,
        "remote_workdir": remote_workdir,
        "skill_paths": skill_paths,
        # 按用户隔离技能副本：共享远端工作区不能让先 seed 的用户把技能目录占住，
        # 后登录用户会读到前者技能，或复用远端时永远不更新权限快照。
        "skill_namespace": str(skill_namespace or "").strip(),
    }
    user = (await _sandbox_config_value(
        "sandbox_ssh_user", "", config_overrides
    )).strip()
    if user:
        kwargs["user"] = user
    if auth_type == "password" and password:
        kwargs["password"] = password
    elif auth_type == "key" and private_key:
        kwargs["private_key"] = private_key

    # Defer the tool MCP construction until after the key is materialized
    # so the inline server can reference the private-key temp file.
    workspace = SshWorkspace(**kwargs)
    try:
        workspace._materialize_key()
        workspace._materialize_password()
        kwargs_extra = {
            "default_mcps": [
                build_ssh_tool_mcp(
                    host=workspace.host,
                    port=workspace.port,
                    user=workspace.user,
                    auth_type=workspace.auth_type,
                    password_file_path=workspace._local_password_path,
                    private_key_path=workspace._local_key_path,
                    remote_workdir=workspace.remote_workdir,
                )
            ]
        }
        # The sandbox tool MCP is not a constructor arg; adopt it as the
        # default so initialize()'s _restore_or_seed_mcps() seeds it into
        # self._mcps when there is no remote .mcp yet.
        workspace.default_mcps = kwargs_extra["default_mcps"]

        await workspace.initialize()
    except Exception:
        await _close_workspace_safely(workspace, reason="SSH initialization failure")
        raise
    await apply_sandbox_gateway_timeout(workspace)
    return workspace


async def _policy_k8s_workspace(
    skill_paths: list[str] | None,
    config_overrides: Mapping[str, Any] | None = None,
    *,
    sandbox_user_key: str | None = None,
    workspace_id: str | None = None,
    workspace_root: str | None = None,
    team_mounts: TeamMountPlan | None = None,
) -> Any:
    """Build an initialized K8sWorkspace (containerized sandbox on Kubernetes).

    ``team_mounts`` 非空且沙箱用**共享 PVC** 时，把计划展开成
    ``（PVC 相对路径, 容器内路径）`` 并交给 adapter（见 ``k8s_workspace.py`` 的
    ``team_mount_specs``）；独立空卷没有 ``team/`` 可挂，恒降级为零挂载。
    """
    from agentscope.workspace import K8sWorkspace
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        build_k8s_workspace_with_nanzi_adapter,
        ensure_k8s_public_data_subdirs,
        evaluate_k8s_workspace_mount_config,
        parse_existing_pvc_config,
        resolve_sandbox_namespace,
        resolve_shared_pvc,
    )
    from app.services.ai.runtime.agentscope.workspace_container_mcp import (
        GATEWAY_EXTRA_PIP,
        K8S_GATEWAY_VENV_PYTHON,
        build_container_tool_mcp,
    )

    # K8s 专用:Ensure 后端数据根(private PVC)公共目录存在,避免空 PVC 下
    # 沙箱 subPath docs mount 失败、且后端 Grep/Glob 访问
    # /app/data/docs 报 "Directory not found"。刻意仅在本策略分支执行,
    # 不影响 Docker 策略以 isdir(data_root/docs) 作公共文档挂载判断。
    ensure_k8s_public_data_subdirs()

    # 命名空间：留空或仍是历史默认值(agent-sandboxes)时自动跟随平台自身命名空间。
    # Kubernetes PVC 是命名空间级的，只有与平台同命名空间才能共享平台数据卷，
    # 从而让沙箱内 /workspace 看到用户工作区（与 Docker 沙箱对齐）。
    namespace = resolve_sandbox_namespace(
        await _sandbox_config_value("sandbox_k8s_namespace", "", config_overrides)
    )
    image = (
        await _sandbox_config_value(
            "sandbox_k8s_image", "python:3.11-slim", config_overrides
        )
    ).strip() or "python:3.11-slim"
    raw_existing_pvc = (
        await _sandbox_config_value(
            "sandbox_k8s_existing_pvc", "", config_overrides
        )
    ).strip()
    # 共享数据卷解析优先级：显式指定 > 自动探测平台自身数据卷（零配置，推荐）> 独立空卷。
    # 自动探测而非硬编码 PVC 名，是为了兼容自定义 PVC 名/自定义部署。
    explicit_pvc, _isolation_requested = parse_existing_pvc_config(raw_existing_pvc)
    if explicit_pvc and not sandbox_user_key:
        raise ValueError(
            "K8S 共享 PVC 沙箱策略要求必须具备已认证的用户身份（sandbox_user_key 不能为空），"
            "以防止未授权访问或越权挂载持久卷根目录。"
        )
    if sandbox_user_key:
        pvc_resolution = await resolve_shared_pvc(raw_existing_pvc)
    else:
        # 无用户身份（例如管理员连通性测试）：不挂载共享卷，退回独立空 PVC。
        pvc_resolution = {
            "pvc": None,
            "source": "isolated" if _isolation_requested else "unavailable",
        }
    existing_pvc = pvc_resolution["pvc"]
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
            try:
                team_specs, _team_tmpfs = _resolve_team_readonly_specs(
                    team_plan,
                    source_for=lambda entry, rel: entry.pvc_subpath_for(rel),
                )
            except ValueError as exc:
                # 单条坏前缀（含 `..`）不该让整台沙箱起不来：按 §8 口径跳过该条。
                logger.warning(
                    "[workspace] 团队挂载展开失败，本次不挂团队目录：%s", exc
                )
                team_specs = []
            if not team_specs and any(
                not entry.mask_dot_dirs for entry in team_plan.entries
            ):
                # 「整根」条目一个都没展开出来：目录在判定与挂载之间消失了，或后端与
                # 沙箱不是同一个卷。这**不是**合法空空间（遮罩形态的空空间不在此列），
                # 必须交给上层降级重试，否则这台 Pod 名字带签名却零挂载。
                logger.warning("[workspace] K8s 团队挂载展开为空，按降级处理")
                raise K8sTeamMountDegraded(
                    "团队挂载展开为空（目录在判定与挂载之间消失或不在同一卷）",
                    signature=team_plan.signature,
                )
            if not team_specs:
                logger.warning("[workspace] K8s 团队挂载展开为空，本次无团队目录")
    if pvc_resolution["source"] == "auto":
        logger.info(
            "[workspace] K8s 沙箱自动共享平台数据卷（subPath 挂载用户工作区）：%s",
            existing_pvc,
        )
    for _mount_warning in evaluate_k8s_workspace_mount_config(
        namespace=namespace,
        pvc=existing_pvc,
        pvc_source=pvc_resolution["source"],
    ):
        logger.warning("[workspace] K8s 沙箱工作区挂载配置：%s", _mount_warning)
    storage_class = (
        await _sandbox_config_value(
            "sandbox_k8s_storage_class", "", config_overrides
        )
    ).strip() or None
    storage_size = (
        await _sandbox_config_value(
            "sandbox_k8s_storage_size", "1Gi", config_overrides
        )
    ).strip() or "1Gi"
    cpu_request = (
        await _sandbox_config_value(
            "sandbox_k8s_cpu_request", "100m", config_overrides
        )
    ).strip() or None
    memory_request = (
        await _sandbox_config_value(
            "sandbox_k8s_memory_request", "128Mi", config_overrides
        )
    ).strip() or None
    cpu_limit = (
        await _sandbox_config_value(
            "sandbox_k8s_cpu_limit", "1000m", config_overrides
        )
    ).strip() or None
    memory_limit = (
        await _sandbox_config_value(
            "sandbox_k8s_memory_limit", "1Gi", config_overrides
        )
    ).strip() or None
    delete_pvc_raw = (
        await _sandbox_config_value(
            "sandbox_k8s_delete_pvc_on_close", "false", config_overrides
        )
    ).strip().lower()
    delete_pvc_on_close = delete_pvc_raw in ("1", "true", "yes", "on")

    # 资源保障 (requests) 与上限 (limits) 规范组装
    resources: dict[str, Any] = {}
    requests: dict[str, str] = {}
    limits: dict[str, str] = {}
    if cpu_request:
        requests["cpu"] = cpu_request
    if memory_request:
        requests["memory"] = memory_request
    if requests:
        resources["requests"] = requests

    if cpu_limit:
        limits["cpu"] = cpu_limit
    if memory_limit:
        limits["memory"] = memory_limit
    if limits:
        resources["limits"] = limits

    effective_workspace_id = workspace_id or (
        f"nanzi-ws-{sandbox_user_key}" if sandbox_user_key else None
    )

    kwargs: dict[str, Any] = {
        "namespace": namespace,
        "image": image,
        "storage_class": storage_class,
        "storage_size": storage_size,
        "delete_pvc_on_close": delete_pvc_on_close,
        "resources": resources or None,
        # Kubernetes sandbox images (python:3.11-slim) do not ship ``mcp`` in
        # the system Python; the gateway venv at
        # ``/root/.agentscope/.venv/bin/python`` does. Pin the inline
        # ``sandbox`` MCP server to the gateway venv interpreter, otherwise
        # Bash MCP registration fails inside the sandbox gateway (HTTP 500)
        # and no usable Bash tool is exposed to the platform.
        "default_mcps": [
            build_container_tool_mcp(interpreter=K8S_GATEWAY_VENV_PYTHON)
        ],
        # K8s 冷启动 bootstrap 只装 _GATEWAY_BASE_REQUIREMENTS + extra_pip：
        # 补上 agentscope 工具链核心依赖，避免网关加载 Bash/MCP 工具时报
        # "HTTP 500: No module named 'xxx'"（预置镜像另由 BASE_REQS 保证）。
        "extra_pip": list(GATEWAY_EXTRA_PIP),
        "skill_paths": skill_paths,
    }
    if effective_workspace_id:
        kwargs["workspace_id"] = effective_workspace_id

    # 技能治理与 Docker 策略对齐：K8s 下宿主用户工作区经 subPath 挂进沙箱
    # （agent_workspaces/<key> → /workspace），技能根同样落在
    # <host_workdir>/sandbox/skills[-<layout>]，因此可以直接复用同一套指纹失效 /
    # seed 重建 / 分区同步逻辑，不必为 K8s 另写一份（此前 K8s 分支完全没有这段治理）。
    k8s_host_workdir = (
        os.path.join(os.path.abspath(workspace_root), sandbox_user_key)
        if workspace_root and sandbox_user_key
        else None
    )
    #: 技能集合令牌：与 Pod 名、subPath 目录同源（见 _skill_paths_cache_token）。
    layout = _skill_paths_cache_token(skill_paths)
    seed_invalidated = False
    skills_fingerprint: str | None = None
    direct_skills_fingerprint: str | None = None
    direct_mount_active = False
    public_skill_ids: list[str] = []
    k8s_skills_subpath: str | None = None
    allowed_skill_ids = _sandbox_cleanup_allowed_skill_ids(
        skill_paths, k8s_host_workdir
    )

    if existing_pvc and k8s_host_workdir:
        k8s_skills_subpath = _resolve_k8s_public_skills_subpath(workspace_root)
        if k8s_skills_subpath:
            # 方案 A（零复制直挂）：共享 PVC 模式下 Pod 使用私有 emptyDir 挂 /workspace/skills，
            # 再将允许的每个公共技能通过 shared-data PVC 的 subPath 只读挂载；向 AgentScope
            # 传 skill_paths=[] 彻底关闭 tar 打包复制。
            direct_mount_active = True
            public_entries = _extract_public_skill_entries(skill_paths)
            public_skill_ids = [sid for sid, _ in public_entries]
            public_paths = [abs_path for _, abs_path in public_entries]
            async with _sandbox_host_prepare_lock(k8s_host_workdir):
                os.makedirs(_personal_skills_dir(k8s_host_workdir), exist_ok=True)
                await _run_stale_sandbox_skill_layout_cleanup(
                    k8s_host_workdir,
                    current_layout=layout,
                    allowed_skill_ids=allowed_skill_ids,
                    sandbox_user_key=sandbox_user_key,
                    policy=SANDBOX_POLICY_K8S,
                )
            kwargs["skill_paths"] = []
            direct_skills_fingerprint = await asyncio.to_thread(
                _selected_public_skills_fingerprint,
                public_paths,
                layout,
            )

    if k8s_host_workdir and not direct_mount_active:
        # 回退路径（独立 PVC 或公共技能不在共享 PVC 根下）：沿用旧版 .seed 治理。
        public_entries = _extract_public_skill_entries(skill_paths)
        public_skill_ids = [sid for sid, _ in public_entries]
        async with _sandbox_host_prepare_lock(k8s_host_workdir):
            _migrate_legacy_sandbox_skills_dir(k8s_host_workdir, layout)
            os.makedirs(_sandbox_skills_dir(k8s_host_workdir, layout), exist_ok=True)
            os.makedirs(_personal_skills_dir(k8s_host_workdir), exist_ok=True)
            seed_invalidated, skills_fingerprint = _invalidate_stale_sandbox_skill_seed(
                k8s_host_workdir,
                await _sandbox_skills_seed_fingerprint(
                    k8s_host_workdir, skill_paths, layout
                ),
                layout,
            )
            # 与 Docker 同口径：新 layout 上线后清理不再使用的旧 skills-* 里的禁用副本，
            # 避免经 /workspace 挂载直接读到已禁用技能（纵深防御，失败不阻断创建）。
            await _run_stale_sandbox_skill_layout_cleanup(
                k8s_host_workdir,
                current_layout=layout,
                allowed_skill_ids=allowed_skill_ids,
                sandbox_user_key=sandbox_user_key,
                policy=SANDBOX_POLICY_K8S,
            )

    adapter_extra_kwargs: dict[str, Any] = {}
    if direct_mount_active and k8s_skills_subpath:
        adapter_extra_kwargs["direct_mount_public_skills"] = True
        adapter_extra_kwargs["public_skill_ids"] = public_skill_ids
        adapter_extra_kwargs["public_skills_subpath"] = k8s_skills_subpath
        # 同 Docker：目录版本身份进 Pod 挂载签名标签，_ensure_pod 复连前据此判失配。
        adapter_extra_kwargs["public_skills_identity"] = await asyncio.to_thread(
            _sandbox_skills_mount_identity,
            public_paths,
        )
    if team_specs:
        adapter_extra_kwargs["team_mount_specs"] = team_specs
        adapter_extra_kwargs["team_mount_identity"] = team_plan.signature

    workspace = build_k8s_workspace_with_nanzi_adapter(
        K8sWorkspace,
        existing_pvc=existing_pvc,
        sandbox_user_key=sandbox_user_key,
        sandbox_skills_layout=layout,
        public_docs_mounted=True,
        local_data_root=workspace_root,
        **adapter_extra_kwargs,
        **kwargs,
    )
    try:
        await workspace.initialize()
    except BaseException as exc:
        # `BaseException`：外层可能用 `asyncio.wait_for` 包裹，超时抛的是
        # `CancelledError`（不是 Exception）。不在这里 close，那条卡在
        # MountVolume 的 Pod 会留在集群里，且熔断也不会被记上。
        await _close_workspace_safely(workspace, reason="K8s initialization failure")
        if team_specs and sandbox_user_key:
            # 团队 subPath 挂不上（PVC 缺目录 / 后端与沙箱不是同一个卷）会让 Pod 卡在
            # ContainerCreating 直到超时。Docker 侧同语义是「挂不上就不挂」；这里只
            # **上报**降级意图，真正的重试交给拥有 cache_key 的上层（见异常 docstring）。
            logger.error(
                "[workspace] K8s 沙箱带团队挂载启动失败，交由上层去掉团队目录重建：%s",
                exc,
                exc_info=isinstance(exc, Exception),
            )
            raise K8sTeamMountDegraded(
                f"K8s 沙箱带团队挂载启动失败：{exc}",
                signature=team_plan.signature,
            ) from exc
        raise
    await apply_sandbox_gateway_timeout(workspace)

    workspace._platform_sandbox_policy = SANDBOX_POLICY_K8S
    workspace._platform_execution_backend = SANDBOX_POLICY_K8S
    # K8s 适配器固定挂载公共文档（subPath docs → /workspace/public/docs），与 Docker
    # 的 _platform_sandbox_public_docs_mounted 语义一致，供目录清单与文件工具挂载
    # 映射共同判断。
    workspace._platform_sandbox_public_docs_mounted = True
    # 文件工具映射与提示词都要用「实际生效的那份」：K8s 与 Docker 语义一致。
    workspace._platform_sandbox_team_mount_plan = team_plan
    workspace._platform_sandbox_team_mount_specs = team_specs
    workspace._platform_sandbox_skills_direct_mounted = direct_mount_active
    workspace._platform_sandbox_allowed_public_skill_ids = frozenset(public_skill_ids)
    workspace._platform_sandbox_seed_skills_dir = (
        _sandbox_skills_dir(k8s_host_workdir, layout)
        if (k8s_host_workdir and not direct_mount_active)
        else None
    )
    workspace._platform_sandbox_skill_layout = "flat" if direct_mount_active else "seed"
    workspace._platform_sandbox_direct_skills_fingerprint = direct_skills_fingerprint
    if k8s_host_workdir and not direct_mount_active:
        sync_failed: list[str] = []
        if seed_invalidated:
            _, sync_failed = _sync_public_skills_into_sandbox_partitions(
                k8s_host_workdir, layout
            )
        if not sync_failed:
            _commit_sandbox_skills_fingerprint(
                k8s_host_workdir, skills_fingerprint, layout
            )
    return workspace


async def _sandbox_config_value(
    key: str,
    default: str,
    config_overrides: Mapping[str, Any] | None,
) -> str:
    """读取沙箱配置，测试请求未覆盖时回退到持久化配置。

    管理端接口会对密钥脱敏。页面没有修改密钥时会把带 ``****`` 的展示值
    一并提交，此时必须忽略该展示值并从服务端读取真实密钥；空字符串则保留，
    以支持显式清空配置并回退到环境变量的场景。
    """
    from app.services.config_service import ConfigService

    if config_overrides is not None and key in config_overrides:
        value = config_overrides[key]
        if value is not None:
            text = str(value)
            if "****" not in text:
                return text
    value = await ConfigService.get(key, default)
    return default if value is None else str(value)


async def build_sandbox_workspace_for_test(
    policy: str,
    config_overrides: Mapping[str, Any] | None = None,
) -> Any:
    """按指定的临时配置初始化 E2B/SSH 沙箱，用于管理员连通性测试。"""
    normalized = str(policy or "").strip().lower()
    if normalized == SANDBOX_POLICY_E2B:
        return await _policy_e2b_workspace([], config_overrides)
    if normalized == SANDBOX_POLICY_SSH:
        return await _policy_ssh_workspace([], config_overrides)
    if normalized == SANDBOX_POLICY_K8S:
        return await _policy_k8s_workspace([], config_overrides)
    raise ValueError("仅支持 k8s、e2b 或 ssh 沙箱连接测试")


#: 当前正在执行的 Bash 工具在事件流/时间线中的节点 id（即模型侧 tool_call_id）。
#: 由 ``BashSandboxParentLinkMiddleware`` 在 Bash 工具调用进入 AgentScope 执行链时写入，
#: 供 ``LazySandboxBashNativeTool`` 把沙箱拉起进度挂到该 Bash 卡片下方。
#: 仅 Bash 路径消耗；其余触发 ensure_ready 的路径（文件工具、agent 构建预检等）不读取，
#: 天然回退到 preparation 节点。
current_bash_tool_parent_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "current_bash_tool_parent_id",
)


class LazySandboxWorkspaceProxy:
    """惰性沙箱代理：在未真正执行 Bash 前延迟拉起沙箱容器/Pod。"""

    def __init__(
        self,
        *,
        policy: str,
        root: str,
        user_key: str,
        skill_paths: list[str] | None,
        local_ws: Any | None = None,
        cache_key: str | None = None,
        user_id: str | int | None = None,
        conversation_id: str | None = None,
        team_mounts: TeamMountPlan | None = None,
    ) -> None:
        self.policy = policy
        self.root = root
        self.user_key = user_key
        self.skill_paths = skill_paths
        self.local_ws = local_ws
        self.cache_key = cache_key
        self._user_id = str(user_id) if user_id is not None else None
        self._conversation_id = str(conversation_id or "").strip() or None
        #: 团队只读挂载计划：懒加载期间容器还没起，文件工具的路径映射要靠它；
        #: 真正拉起沙箱时用同一份传给 `_acquire_*`，保证「算键 / 挂载 / 映射」三者同源。
        self._team_mounts: TeamMountPlan = team_mounts or EMPTY_TEAM_MOUNT_PLAN
        self._platform_sandbox_team_mount_plan = self._team_mounts
        self._real_sandbox_ws: Any | None = None
        self._sandbox_cache_key: str | None = None
        self._owns_sandbox_ref: bool = True
        self._lock = asyncio.Lock()
        self._platform_sandbox_policy = policy
        self._platform_execution_backend = policy

    @property
    def is_alive(self) -> bool:
        if self._real_sandbox_ws is not None:
            return bool(getattr(self._real_sandbox_ws, "is_alive", True))
        return False

    def _real_sandbox_still_valid(self) -> bool:
        """检查已拉起的真实沙箱是否仍存活且仍是全局注册表中的当前实例。"""
        ws = self._real_sandbox_ws
        if ws is None or getattr(ws, "is_alive", True) is False:
            return False
        s_key = self._sandbox_cache_key
        if s_key and _parse_sandbox_cache_key(s_key) is not None:
            registered = (
                _k8s_workspace_cache.get(s_key)
                if str(s_key).endswith(f"::{SANDBOX_POLICY_K8S}")
                else _docker_workspace_cache.get(s_key)
            )
            if registered is not ws:
                return False
        return True

    def _invalidate_real_sandbox(self, expected_ws: Any | None = None) -> None:
        """清空已被逐出或替换的旧沙箱引用，使同轮后续重试可重新拉起。"""
        if expected_ws is None or self._real_sandbox_ws is expected_ws:
            self._real_sandbox_ws = None
            self._sandbox_cache_key = None
            self._owns_sandbox_ref = True

    def refresh_skill_paths(self, skill_paths: list[str] | None) -> None:
        """在沙箱尚未真正拉起前同步最新技能列表，防止中间禁用/新增技能时仍按首轮旧列表启动。"""
        if self._real_sandbox_ws is None:
            self.skill_paths = list(skill_paths or [])

    def refresh_team_mounts(self, plan: TeamMountPlan | None) -> bool:
        """同步最新的团队只读挂载计划，返回「这台代理能否继续用」。

        代理把计划冻结在构造时刻，而**会话级**缓存键不含团队签名（单飞键只按工作区+
        技能+策略分组），所以撤权/新增授权不会让会话缓存失效——不刷新的话，代理将来
        `ensure_ready()` 仍会按旧计划算容器名：
        - 旧容器还在 → 直接复用，**已撤销的团队目录继续可读**；
        - 旧容器已被空闲回收 → 按旧计划**重建一台挂着已撤权目录的新容器**。
        两者都是「撤权不生效」，所以这里必须核对。

        返回 ``False`` 表示「已拉起的真实沙箱挂的是旧集合、无法原地刷新」，调用方应摘掉
        会话缓存走正常重建；未拉起时直接换计划即可（零代价）。
        """
        target = plan or EMPTY_TEAM_MOUNT_PLAN
        if self._real_sandbox_ws is None:
            self._team_mounts = target
            self._platform_sandbox_team_mount_plan = target
            return True
        return target.signature == self._team_mounts.signature

    async def ensure_ready(
        self,
        event_queue: Any | None = None,
        *,
        parent_id: str | None = None,
        log_id: str | None = None,
    ) -> Any:
        """确保沙箱拉起并就绪，带 SSE 日志推流。

        ``parent_id`` / ``log_id`` 为可选覆盖：由 Bash 路径（
        ``LazySandboxBashNativeTool``）传入 Bash 卡片节点 id，把拉起进度挂到
        该 Bash 卡片下方；缺省时维持 preparation 节点（文件工具、agent 构建预检等
        非 Bash 触发的保持原行为）。
        """
        if self._real_sandbox_still_valid():
            return self._real_sandbox_ws

        async with self._lock:
            if self._real_sandbox_still_valid():
                return self._real_sandbox_ws
            # 若旧沙箱已被逐出或替换为新实例，先清掉陈旧引用再重新拉起。
            self._real_sandbox_ws = None
            self._sandbox_cache_key = None
            self._owns_sandbox_ref = True

            # 解析用于 SSE 推流的 event_queue
            queue = event_queue
            if queue is None:
                try:
                    from app.core.context import get_current_agent_context

                    ctx = get_current_agent_context()
                    queue = getattr(ctx, "event_queue", None)
                except Exception:
                    queue = None

            log_id = log_id or "workspace:sandbox"
            target_parent_id = parent_id or "preparation:auth_context_capability"
            if queue is not None:
                try:
                    await queue.put({
                        "type": "log",
                        "id": log_id,
                        "parent_id": target_parent_id,
                        "title": "沙箱工作区准备",
                        "details": "沙箱工作区创建中（正在拉起隔离容器/Pod），请稍候…",
                        "status": "pending",
                        "category": "system",
                        "timestamp": time.time(),
                    })
                except Exception as put_err:
                    logger.debug("[LazySandbox] Failed to put pending log: %s", put_err)

            start_t = time.monotonic()
            try:
                if self.policy == SANDBOX_POLICY_DOCKER:
                    ws, s_key = await _acquire_docker_workspace(
                        root=self.root,
                        user_key=self.user_key,
                        skill_paths=self.skill_paths,
                        # 与顶层准备时算的那份计划同源：懒加载只是把「建容器」推迟，
                        # 身份令牌与挂载集合不能因此换一份。
                        team_mounts=self._team_mounts,
                    )
                elif self.policy == SANDBOX_POLICY_K8S:
                    ws, s_key = await _acquire_k8s_workspace(
                        root=self.root,
                        user_key=self.user_key,
                        skill_paths=self.skill_paths,
                        # 与顶层准备时算的那份计划同源：懒加载只是把「建 Pod」推迟，
                        # 身份令牌与挂载集合不能因此换一份。
                        team_mounts=self._team_mounts,
                    )
                else:
                    raise RuntimeError(f"Unsupported lazy sandbox policy: {self.policy}")

                self._real_sandbox_ws = ws
                self._sandbox_cache_key = s_key
                # 缓存命中时不会重新走 initialize()，这里再对齐一次 gateway 超时，
                # 保证配置变更后旧沙箱也按最新的 agent_max_toolcall_timeout 等待。
                await apply_sandbox_gateway_timeout(ws)

                # 挂载配置
                if (
                    self.policy in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S)
                    and self.local_ws is not None
                ):
                    user_root = getattr(self.local_ws, "workspace_user_root", None)
                    if user_root:
                        ws._platform_sandbox_file_tool_mount_mappings = (
                            _build_sandbox_file_tool_mount_mappings(
                                user_root,
                                public_docs_mounted=bool(
                                    getattr(ws, "_platform_sandbox_public_docs_mounted", False)
                                ),
                                # 团队只读目录也要能翻译：Bash 里 grep 出来的
                                # `/workspace/.team/<space_id>/...` 要能直接交给 Read/Grep。
                                team_mounts=getattr(
                                    ws, "_platform_sandbox_team_mount_plan", None
                                ),
                            )
                        )
                ws._platform_sandbox_policy = self.policy
                ws._platform_execution_backend = self.policy

                # 如果有工作区 cache_key，仅在安全条件下更新槽位：
                # 1. 槽位是本 proxy，或是另一个尚未拉起的 proxy → 接管为真实沙箱并登记 sandbox ref；
                # 2. 槽位已被真实沙箱（或另一个已拉起的 proxy）占据且指向同一 s_key → 不覆写，
                #    并退还刚才多加的 1 个 refcount，防止泄漏；
                # 3. 槽位已被删除（如会话删除）→ 不写回，防止幽灵会话缓存复活。
                if self.cache_key:
                    current_cached = _workspace_cache.get(self.cache_key)
                    if current_cached is not None:
                        cached_sandbox, _ = _normalize_workspace_pair(current_cached)
                        is_unstarted_other_proxy = (
                            isinstance(cached_sandbox, LazySandboxWorkspaceProxy)
                            and getattr(cached_sandbox, "_real_sandbox_ws", None) is None
                        )
                        if cached_sandbox is self or is_unstarted_other_proxy:
                            _workspace_cache[self.cache_key] = (ws, self.local_ws)
                            _workspace_sandbox_refs[self.cache_key] = s_key
                        elif (
                            cached_sandbox is not None
                            and _workspace_sandbox_refs.get(self.cache_key) == s_key
                        ):
                            self._owns_sandbox_ref = False
                            await _release_sandbox_workspace(
                                s_key,
                                reason="LazySandboxWorkspaceProxy deduplicate concurrent eager ref",
                            )

                conv_id = self._conversation_id or (
                    getattr(self.local_ws, "conversation_id", None)
                    if self.local_ws is not None
                    else None
                )
                if conv_id:
                    from app.services.ai.runtime.sandbox_degradation import (
                        clear_sandbox_degraded,
                    )

                    await clear_sandbox_degraded(self._user_id, str(conv_id))

                elapsed = (time.monotonic() - start_t) * 1000.0
                if queue is not None:
                    try:
                        await queue.put({
                            "type": "log",
                            "id": log_id,
                            "parent_id": target_parent_id,
                            "title": "沙箱工作区准备",
                            "details": f"沙箱工作区准备就绪（{int(elapsed)}ms）",
                            "status": "success",
                            "category": "system",
                            "timestamp": time.time(),
                        })
                    except Exception as put_err:
                        logger.debug("[LazySandbox] Failed to put success log: %s", put_err)

                return ws
            except Exception as exc:
                logger.warning("[LazySandbox] Failed to acquire sandbox: %s", exc)
                conv_id = self._conversation_id or (
                    getattr(self.local_ws, "conversation_id", None)
                    if self.local_ws is not None
                    else None
                )
                if conv_id:
                    from app.services.ai.runtime.sandbox_degradation import (
                        set_sandbox_degraded,
                    )

                    await set_sandbox_degraded(
                        self._user_id,
                        str(conv_id),
                        "沙箱当前不可用，本次命令未执行；沙箱恢复后将自动恢复。",
                    )
                if queue is not None:
                    try:
                        await queue.put({
                            "type": "log",
                            "id": log_id,
                            "parent_id": target_parent_id,
                            "title": "沙箱工作区准备",
                            "details": f"沙箱工作区准备失败（{exc}）",
                            "status": "error",
                            "category": "system",
                            "timestamp": time.time(),
                        })
                    except Exception as put_err:
                        logger.debug("[LazySandbox] Failed to put error log: %s", put_err)

                if self.policy == SANDBOX_POLICY_DOCKER:
                    if isinstance(exc, DockerSandboxUnavailableError):
                        raise
                    raise DockerSandboxUnavailableError(
                        str(exc),
                        reason_code=_docker_init_reason_code(exc),
                    ) from exc
                if self.policy == SANDBOX_POLICY_K8S:
                    from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError

                    if isinstance(exc, K8sSandboxUnavailableError):
                        raise
                    raise K8sSandboxUnavailableError(
                        str(exc),
                        reason_code="k8s_workspace_start_failed",
                    ) from exc
                raise

    async def close(self) -> None:
        if self._real_sandbox_ws is not None:
            if self._sandbox_cache_key is not None and self._owns_sandbox_ref:
                await _release_sandbox_workspace(
                    self._sandbox_cache_key,
                    reason="LazySandboxWorkspaceProxy close",
                )
            elif self._sandbox_cache_key is None:
                await _close_workspace_safely(
                    self._real_sandbox_ws,
                    reason="LazySandboxWorkspaceProxy close",
                )
            self._real_sandbox_ws = None
            self._sandbox_cache_key = None
            self._owns_sandbox_ref = True

    def __getattr__(self, name: str) -> Any:
        """代理属性访问。沙箱未拉起前对常规属性安全返回 None，并在 debug 日志中记录。"""
        if self._real_sandbox_ws is not None:
            return getattr(self._real_sandbox_ws, name)
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")
        logger.debug("[LazySandboxWorkspaceProxy] Accessing uninitialized attribute %r -> None", name)
        return None


async def _build_outcome(builder: Callable[[], Awaitable[Any]]) -> Any:
    """把构建结果包成 ``(pair, error)``，让多个等待者共享同一次失败。

    这里刻意不往上抛：等待者可能不止一个，同一个异常实例被反复 ``raise`` 会让
    traceback 相互串联；包成元组后由各等待者自行抛出，类型与
    ``reason_code`` 等属性一个都不丢。
    """
    try:
        return await builder(), None
    except asyncio.CancelledError:
        # 取消不是「构建失败」，必须原样传播，否则等待者会把取消当成成功。
        raise
    except BaseException as exc:  # noqa: BLE001 - 由等待者决定怎么处理
        return None, exc


def _discard_inflight_build(task: "asyncio.Task[Any]", key: str) -> None:
    """构建任务结束后从单飞表里摘掉自己（只摘自己，别误删并发方新建的那条）。"""
    if _workspace_inflight.get(key) is task:
        _workspace_inflight.pop(key, None)
        _workspace_inflight_is_lazy.pop(key, None)


async def _await_workspace_build(
    cache_key: str,
    builder: Callable[[], Awaitable[Any]],
    prepare_trace: WorkspacePrepareTrace | None,
    *,
    is_lazy: bool = False,
) -> Any:
    """按 ``cache_key`` 单飞执行「缓存未命中」的工作区准备。

    **为什么必须单飞**：preflight 预热用 ``asyncio.wait_for``（docker/local 10s、
    e2b/ssh 60s）包着同一个 ``get_local_workspace``。超时只应该结束「这一方不再等」，
    但此前那次构建会连同已经铺好的技能快照一起被取消、作废，随后构建段从头再干一遍
    ——用户白等两轮（预热 10s + 构建 60s）。现在构建跑在独立 task 里、等待者用
    ``shield`` 等：超时只是这一方退出，活儿照旧只干一遍，构建段接续同一次工作。

    同理，同一会话被并发触发（重新生成、多个子代理共用会话）时也只会建一份。
    """
    task = _workspace_inflight.get(cache_key)
    joined = task is not None
    if task is None:
        # 并发方可能刚好在「判未命中」之后把结果填好了：再查一次，别重复建。
        done = _workspace_cache.get(cache_key)
        if done is not None:
            return done
        task = asyncio.ensure_future(_build_outcome(builder))
        _workspace_inflight[cache_key] = task
        _workspace_inflight_is_lazy[cache_key] = is_lazy
        task.add_done_callback(
            lambda finished, key=cache_key: _discard_inflight_build(finished, key)
        )
        joined = False
    pair, error = await asyncio.shield(task)
    if error is not None:
        raise error
    recorded = _workspace_prepare_traces.get(cache_key)
    if prepare_trace is not None and recorded is not None:
        prepare_trace.absorb(recorded, joined=joined)
    return pair


async def get_local_workspace(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
    skills_custom: bool = False,
    allowed_global_skills: list[str] | None = None,
    lazy_sandbox: bool = False,
    prepare_trace: WorkspacePrepareTrace | None = None,
) -> tuple[Any, Any] | None:
    """Return ``(sandbox_ws, local_ws)`` for the conversation.

    Responsibility split (定稿): the sandbox (docker/e2b/ssh) executes Bash;
    Docker additionally receives the user workspace bind plus isolated child
    mounts for runtime skills and public docs. Read/Write/Edit/Glob/Grep are
    served by the host ``local_ws`` (a LocalWorkspace over the session workdir
    in the user's host directory).

    Return value is a 2-tuple ``(sandbox_ws, local_ws)`` whenever a
    ``conversation_id`` is available; either element may be ``None``:
      - local policy            -> ``(None, LocalWorkspace)``
      - docker/e2b/ssh policy   -> ``(sandbox_ws, LocalWorkspace)``
      - no id + local           -> ``None``（local 本就没有沙箱）
      - no id + 远端沙箱策略    -> ``SandboxUnavailableError``（fail-closed，调用方降级）
      - Docker/K8s init failure -> ``DockerSandboxUnavailableError`` / ``K8sSandboxUnavailableError``
      - e2b/ssh init failure    -> ``SandboxUnavailableError``
      - local init failure      -> ``None``（保持历史容错，bind 侧只拦文件工具）

    ``prepare_trace``：传入一个空 :class:`WorkspacePrepareTrace` 即可拿到分段耗时与
    关键事实（谁慢、沙箱是新建还是复用）；不传则完全不记录，行为与改造前一致。
    """
    if not conversation_id:
        from app.services.config_service import (
            ConfigService,
            resolve_effective_sandbox_policy,
        )

        policy_without_conversation = resolve_effective_sandbox_policy(
            await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
            SANDBOX_POLICY_LOCAL,
        )
        if policy_without_conversation in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
            if policy_without_conversation == SANDBOX_POLICY_DOCKER:
                raise DockerSandboxUnavailableError(
                    "Docker sandbox requires a conversation_id",
                    reason_code="docker_workspace_start_failed",
                    user_message="缺少会话 ID，Docker 沙箱未启动，Bash 未执行。",
                )
            from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError
            raise K8sSandboxUnavailableError(
                "K8s sandbox requires a conversation_id",
                reason_code="k8s_workspace_start_failed",
                user_message="缺少会话 ID，K8S 沙箱未启动，代码未执行。",
            )
        if sandbox_policy_is_sandbox(policy_without_conversation) and (
            policy_without_conversation
            not in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S)
        ):
            # e2b / ssh：此前与 local 一起落到下面的 ``return None``。但 local 返回
            # None 是"本来就没有沙箱"，而远端沙箱返回 None 会被调用方当成"工作区
            # 已就绪"，最后只能由 bind 抛出一句语焉不详的"沙箱未就绪"。这里与
            # docker/k8s 对齐：明确说清是缺会话 ID，让调用方走统一降级分支。
            raise SandboxUnavailableError(
                f"{policy_without_conversation} sandbox requires a conversation_id",
                policy=policy_without_conversation,
                reason_code=f"{policy_without_conversation}_workspace_start_failed",
                user_message=(
                    f"缺少会话 ID，{str(policy_without_conversation).upper()} 沙箱未启动，"
                    "Bash 未执行（已降级为仅文件工具）。"
                ),
            )
        return None

    from app.services.config_service import (
        ConfigService,
        resolve_effective_sandbox_policy,
    )

    # 分段计时从这里开始：配置/目录、技能发现、沙箱获取、技能播种、会话初始化。
    # 只在真正构建时才有内容（缓存命中走上方的早退，通常几十毫秒）。
    prepare = BuildStageTimer()
    root = await resolve_workspace_root()
    workdir = resolve_session_workdir(
        root=root,
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
        conversation_id=conversation_id,
    )
    os.makedirs(workdir, exist_ok=True)
    skills_fp = _workspace_cache_skills_fp()
    policy = resolve_effective_sandbox_policy(
        await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
        SANDBOX_POLICY_LOCAL,
    )
    if policy not in KNOWN_SANDBOX_POLICIES:
        logger.warning("[workspace] Unknown sandbox_policy=%r, falling back to local", policy)
        policy = SANDBOX_POLICY_LOCAL
    prepare.mark("config")
    # 技能集合与权限是**物化进沙箱**的（容器/Pod 里物理存在哪些技能由它决定），所以
    # 每次取用都要核对一次：管理员禁用/下架技能、公共技能内容改动都不改缓存键，
    # 缓存命中会把老快照直接交出去——沙箱里仍能翻到、能执行那些技能（详见
    # ``_sandbox_skills_snapshot_is_current``）。
    #
    # 集合只按「用户 + 用户权限」算（唯一真源，见 ``resolve_sandbox_skill_paths``）：
    # 智能体白名单与智能体级禁用都不参与沙箱身份，否则同一个用户会在四个入口各算出一个
    # 令牌、各建一台容器。``skills_custom`` / ``allowed_global_skills`` 仍保留在签名里
    # （调用方无需改动、应用层的技能可见性仍按它裁剪），但**不再参与物理身份**。
    skill_paths = await resolve_sandbox_skill_paths(
        user_info=user_info,
        policy=policy,
        prepare=prepare,
    )
    sandbox_skill_paths = skill_paths
    prepare.mark("skills")

    #: 团队空间只读挂载计划：Docker 与 K8s 都挂（K8s 走 subPath，见 P2），其它策略恒空。
    #: **同步**取（用请求入口已注入的 `fs_acl` 快照），因为这段代码在单飞表之外：
    #: 在这里 `await` 一次快照加载会把并发请求的到达时序打散，`_await_workspace_build`
    #: 的单飞就失效了（实测同一 cache_key 被建了两遍）。拿不到 `fs_acl` 时退回进程内
    #: 上一次算出的计划，仍为空则在单飞内部 `await` 一次权威解析（见 `_build_pair`）。
    sandbox_team_plan: TeamMountPlan = EMPTY_TEAM_MOUNT_PLAN
    sandbox_team_plan_from_snapshot = False
    if policy in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
        try:
            snapshot_plan = plan_from_user_snapshot(user_info)
            if snapshot_plan is not None:
                sandbox_team_plan = snapshot_plan
                sandbox_team_plan_from_snapshot = True
            else:
                sandbox_team_plan = cached_team_mount_plan(user_info)
        except Exception:  # noqa: BLE001 - 团队挂载是可选能力，不能拖垮会话准备
            logger.warning(
                "[workspace] 从会话快照推导团队挂载计划失败，退回进程内缓存", exc_info=True
            )
            sandbox_team_plan = cached_team_mount_plan(user_info)
        # 期望侧要与取用侧同口径降级：K8s 引擎明确挂不上团队目录时，这里不能还拿着
        # 非空计划去核对缓存键（键里没有 `-t`，期望有签名 → 每轮判过期 → 每轮重建）。
        if (
            policy == SANDBOX_POLICY_K8S
            and k8s_team_mounts_capability_sync() is False
        ):
            sandbox_team_plan = EMPTY_TEAM_MOUNT_PLAN
        elif policy == SANDBOX_POLICY_K8S and not sandbox_team_plan.is_empty:
            # 同一维度还有「该用户这套授权挂不上」的熔断：取用侧会让这台沙箱不带团队
            # 目录、Pod 名不带 `-t`，顶层计划也必须对齐，否则缓存键带签名而期望不为空，
            # 下一轮判过期 → 重建（与 C1 同因，评审第三轮发现）。
            _capability_user_key = _resolve_sandbox_user_key(
                user_id=user_id, user_name=user_name, user_info=user_info
            )
            if _capability_user_key and _k8s_team_mount_failure_active(
                _capability_user_key, sandbox_team_plan.signature
            ):
                sandbox_team_plan = EMPTY_TEAM_MOUNT_PLAN

    cache_key = f"{workdir}::{skills_fp}::{policy}"

    async def _reuse_cached(cached_pair: Any, sandbox_key: str | None) -> Any:
        """复用命中且核对通过的缓存条目（换成并发方刚重建的那台也走这里）。"""
        pair_sandbox, _pair_local = _normalize_workspace_pair(cached_pair)
        if isinstance(pair_sandbox, LazySandboxWorkspaceProxy) and not lazy_sandbox:
            real_ws = await pair_sandbox.ensure_ready()
            pair_sandbox = real_ws
            cached_pair = (real_ws, _pair_local)
        if prepare_trace is not None and not prepare_trace.notes:
            # 只有在「缓存里是尚未拉起的惰性代理」时才补 notes：调用方据此把卡片写成
            # 「待按需拉起」而不是「复用存活容器」。普通缓存命中保持 notes 为空——
            # 那是几十毫秒的路径，凭空产出摘要会让时间线看起来像真做了测量。
            proxy_unstarted = (
                isinstance(pair_sandbox, LazySandboxWorkspaceProxy)
                and getattr(pair_sandbox, "_real_sandbox_ws", None) is None
            )
            if proxy_unstarted:
                prepare_trace.notes = {
                    "policy": policy,
                    "skills": len(skill_paths),
                    "sandbox": "lazy",
                }
        if sandbox_key:
            _touch_sandbox_workspace(sandbox_key)
        # 会话技能副本已不再物化，缓存命中无需再清理会话快照；沙箱侧技能集合仍由
        # ``_sandbox_skills_snapshot_is_current`` 按指纹核对（权限变更即失效）。
        return cached_pair

    async def _probe_cached_sandbox_alive(sandbox_key: str, sandbox_obj: Any) -> bool:
        """对命中 ``_workspace_cache`` 的 Docker/K8s 沙箱做 30s TTL 摊薄存活探测。

        此前存活探测仅发生在 ``_acquire_*`` 内部，同一会话后续轮次命中 ``_workspace_cache``
        会直接短路绕过探测——容器被 OOMKill/外部删除或 Pod 被驱逐后，该会话永远报 404 不自愈，
        连 ``/ensure`` 也会返回假 running。此处按 30s TTL 补齐探测：判死则摘除死条目，
        lazy 路径回落为惰性代理（零阻塞自愈），eager 路径立即重建。
        """
        is_k8s_key = str(sandbox_key).endswith(f"::{SANDBOX_POLICY_K8S}")
        cache_map = _k8s_workspace_cache if is_k8s_key else _docker_workspace_cache
        if cache_map.get(sandbox_key) is not sandbox_obj:
            return True
        confirmed_fn = (
            _k8s_sandbox_confirmed_alive
            if is_k8s_key
            else _docker_sandbox_confirmed_alive
        )
        if confirmed_fn(sandbox_key):
            return True
        locks_map = _k8s_workspace_locks if is_k8s_key else _docker_workspace_locks
        verified_map = (
            _k8s_workspace_verified_at if is_k8s_key else _docker_workspace_verified_at
        )
        lock = locks_map.setdefault(sandbox_key, asyncio.Lock())
        stale_locals: list[Any] = []
        alive = True
        async with lock:
            if cache_map.get(sandbox_key) is not sandbox_obj:
                return False
            if confirmed_fn(sandbox_key):
                return True
            probe_fn = (
                _k8s_workspace_pod_alive
                if is_k8s_key
                else _docker_workspace_container_alive
            )
            if await probe_fn(sandbox_obj):
                verified_map[sandbox_key] = time.monotonic()
                return True
            alive = False
            logger.warning(
                "[workspace] 会话缓存命中的 %s 沙箱已不存在或异常，摘除并交由后续流程重建: %s",
                "K8s" if is_k8s_key else "Docker",
                sandbox_key,
            )
            drop_fn = (
                _drop_k8s_workspace_entry_locked
                if is_k8s_key
                else _drop_docker_workspace_entry_locked
            )
            stale_sandbox, stale_pairs = drop_fn(sandbox_key)
            if stale_sandbox is not None:
                await _close_workspace_safely(
                    stale_sandbox,
                    reason="cached sandbox disappeared",
                )
            stale_locals = [_normalize_workspace_pair(p)[1] for p in stale_pairs]
        if not alive:
            closed_ids: set[int] = set()
            for item in stale_locals:
                if item is None or id(item) in closed_ids:
                    continue
                closed_ids.add(id(item))
                await _close_workspace_safely(item, reason="cached sandbox disappeared")
        return alive

    cached = _workspace_cache.get(cache_key)
    if cached is not None:
        pair_sandbox, _ = _normalize_workspace_pair(cached)
        sandbox_cache_key = _workspace_sandbox_refs.get(cache_key)
        if sandbox_cache_key is None:
            # 纯宿主策略、惰性代理，或 E2B/SSH 等无共享引用键的远端沙箱
            if isinstance(pair_sandbox, LazySandboxWorkspaceProxy):
                pair_sandbox.refresh_skill_paths(sandbox_skill_paths)
                if not pair_sandbox.refresh_team_mounts(sandbox_team_plan):
                    # 代理已拉起真实沙箱、但挂的是旧的团队只读集合（授权已变）。
                    # 收口语义与聊天路径「判过期」完全一致：先摘缓存（后续请求换台），
                    # 容器有进行中任务则进延后关闭队列等任务结束——**不打断任务**。
                    real_key = getattr(pair_sandbox, "_sandbox_cache_key", None)
                    logger.info(
                        "[workspace] 惰性代理已拉起但团队挂载集合已变更，摘除会话缓存并重建: %s",
                        cache_key,
                    )
                    if real_key:
                        await _evict_sandbox_cache_entry(
                            real_key, reason="skill snapshot stale"
                        )
                    _workspace_cache.pop(cache_key, None)
                    _workspace_prepare_traces.pop(cache_key, None)
                    cached = None
                else:
                    return await _reuse_cached(cached, None)
            elif pair_sandbox is not None and getattr(pair_sandbox, "is_alive", True) is False:
                logger.info(
                    "[workspace] 缓存中的远端沙箱已失活，摘除并重建: %s", cache_key
                )
                _workspace_cache.pop(cache_key, None)
                _workspace_prepare_traces.pop(cache_key, None)
                cached = None
            else:
                # SSH 等非代理远端沙箱在同会话复用时也要检查技能集合/内容指纹是否变更，
                # 避免管理员禁用/下架/修改技能后远端旧副本在整个会话生命周期内持续残留。
                refresh_remote_skills = getattr(
                    pair_sandbox, "refresh_skill_paths_if_changed", None
                )
                if callable(refresh_remote_skills):
                    try:
                        await refresh_remote_skills(sandbox_skill_paths)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "[workspace] 刷新远端沙箱技能快照失败，保持会话继续: %s", exc
                        )
                return await _reuse_cached(cached, None)
        elif getattr(pair_sandbox, "is_alive", True) is False:
            logger.info(
                "[workspace] 缓存中的沙箱实例已失活，摘除并重建: %s", sandbox_cache_key
            )
            _workspace_cache.pop(cache_key, None)
            _workspace_sandbox_refs.pop(cache_key, None)
            _workspace_prepare_traces.pop(cache_key, None)
            cached = None
        elif await _sandbox_skills_snapshot_is_current(
            sandbox_cache_key,
            skill_paths=sandbox_skill_paths,
            team_signature=sandbox_team_plan.signature,
        ):
            if await _probe_cached_sandbox_alive(sandbox_cache_key, pair_sandbox):
                return await _reuse_cached(cached, sandbox_cache_key)
            cached = None
        else:
            # 快照已过期。**只让第一个请求真正逐出**：同一台沙箱上并发命中同一个过期判断
            # 时，后到者若照旧无条件逐出，会把先到者刚重建好的新容器当过期删掉——先到者
            # 后续 Bash 全部 404，且 ``is_alive`` 仍是 True，永不自愈。
            stale_last_used = (
                _k8s_workspace_last_used.get(sandbox_cache_key)
                if str(sandbox_cache_key).endswith(f"::{SANDBOX_POLICY_K8S}")
                else _docker_workspace_last_used.get(sandbox_cache_key)
            )
            async with _sandbox_rebuild_lock(sandbox_cache_key):
                refreshed = _workspace_cache.get(cache_key)
                refreshed_ref = _workspace_sandbox_refs.get(cache_key)
                if refreshed is not None and refreshed_ref != sandbox_cache_key:
                    # 并发方已把这台沙箱整个换掉了：直接用它，别再逐出。
                    return await _reuse_cached(refreshed, refreshed_ref)
                if refreshed is not None and await _sandbox_skills_snapshot_is_current(
                    sandbox_cache_key,
                    skill_paths=sandbox_skill_paths,
                    team_signature=sandbox_team_plan.signature,
                ):
                    # 并发方已按当前技能集合重建完成（指纹文件已是新的）：复用。
                    return await _reuse_cached(refreshed, sandbox_cache_key)
                if (
                    refreshed is not None
                    and _is_same_identity_token(
                        sandbox_cache_key,
                        sandbox_skill_paths,
                        sandbox_team_plan.signature,
                    )
                    and _sandbox_active_exec_counts.get(sandbox_cache_key, 0) > 0
                ):
                    # 同令牌说明技能集合未变（非禁/启技能，仅技能文件内容或目录被替换）：
                    # 此时有进行中任务，暂缓同名重建以免 create_or_replace/_ensure_pod 中断任务。
                    # 若是"目录被整体替换/删除"，旧容器里的只读挂载此刻已空，任务期间读技能会
                    # 失败；但指纹持续判定过期，任务结束后的下一次请求即重建恢复。
                    logger.info(
                        "[workspace] 沙箱(%s)可见内容已变更（%s），但有 %d 个进行中任务，暂缓重建；任务结束后自动重建",
                        sandbox_cache_key,
                        "目录已被替换/删除"
                        if _public_skill_dirs_replaced(
                            sandbox_cache_key, sandbox_skill_paths
                        )
                        else "仅技能文件内容变更",
                        _sandbox_active_exec_counts.get(sandbox_cache_key, 0),
                    )
                    return await _reuse_cached(refreshed, sandbox_cache_key)
                logger.info(
                    "[workspace] 沙箱技能快照过期，逐出并重建: %s", sandbox_cache_key
                )
                # 逐出会打断同技能集合上**正在跑**的其它会话那一次 Bash，这是权限变更时
                # "宁可报错也不越权执行"的取舍。
                evicted = await _evict_sandbox_cache_entry(
                    sandbox_cache_key,
                    reason=(
                        # 技能令牌没变 ⇒ 变化只能来自团队签名（或技能正文内容），
                        # reason 要指向真正的原因，否则线上排查会被带去错的维度。
                        "team mounts stale"
                        if _is_same_layout_token(
                            sandbox_cache_key, sandbox_skill_paths
                        )
                        else "skill snapshot stale"
                    ),
                    expected_last_used=stale_last_used,
                )
                if not evicted:
                    # 条目在我判定过期之后被别人动过：可能是重建（那就直接用），也可能只是
                    # 心跳 touch（那它仍然过期，得再逐出一次）。不能在这里直接往下走——
                    # `_acquire_docker_workspace` 会命中那台过期沙箱，等于没修。
                    refreshed_now = _workspace_cache.get(cache_key)
                    if refreshed_now is not None and await _sandbox_skills_snapshot_is_current(
                        sandbox_cache_key,
                        skill_paths=sandbox_skill_paths,
                        team_signature=sandbox_team_plan.signature,
                    ):
                        return await _reuse_cached(refreshed_now, sandbox_cache_key)
                    await _evict_sandbox_cache_entry(
                        sandbox_cache_key, reason="skill snapshot stale"
                    )
            cached = None

    is_sandbox = policy in (
        SANDBOX_POLICY_DOCKER,
        SANDBOX_POLICY_K8S,
        SANDBOX_POLICY_E2B,
        SANDBOX_POLICY_SSH,
    )

    async def _build_pair(*, lazy_fast_path: bool = False) -> Any:
        """构建并缓存 ``(sandbox_ws, local_ws)``；异常语义与改造前完全一致。

        ``lazy_fast_path=True`` 只用于「lazy 调用撞上别人正在真建容器」的快速路径
        （见 :func:`get_local_workspace` 的分流）：它产出的是惰性代理，不能覆盖那次
        构建的成果——真实容器就绪后必须胜出。
        """
        # 用**局部**变量承载本次构建的计划：`_build_pair` 可能被并发调用两次
        # （lazy fast-path 与主构建），写外层（nonlocal）变量会让两个协程互相覆盖，
        # 出现「A 协程拿 B 协程的计划去算身份令牌」这种最难查的串台。
        plan = sandbox_team_plan
        # 单飞**内部**再解析一次：这里 `await` 不会打散并发请求的时序（同 key 的并发
        # 只有第一个真正执行 builder），拿到的是权威计划（含「目录不存在」过滤与失败
        # 降级）。顶层那份是从 `fs_acl` 同步推出来的，仅用于缓存命中时的授权核对；
        # 两者正常情况下完全一致，不一致时以这里为准并回写进程内缓存，下一轮收敛。
        # Docker 与 K8s 共用这一份计划：身份令牌里的 `<skills>[-t<hash>]` 对两者同义，
        # K8s 只是把同一份计划翻译成 subPath 挂载，口径必须完全一致。
        if policy in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
            try:
                # 只有顶层确实拿到了新鲜的请求快照（而非从进程缓存回退）且与上次权威解析一致时
                # 才直接复用后者：避免无 fs_acl 时「缓存与自己比签名恒等」跳过回源导致撤权延迟 600s。
                cached_plan = cached_team_mount_plan_or_none(user_info)
                if (
                    sandbox_team_plan_from_snapshot
                    and cached_plan is not None
                    and cached_plan.signature == plan.signature
                ):
                    resolved_plan = cached_plan
                else:
                    resolved_plan = await resolve_team_mount_plan(user_info)
            except Exception:  # noqa: BLE001 - 团队挂载不能拖垮会话准备
                logger.warning(
                    "[workspace] 团队空间挂载计划解析失败，本次不挂团队目录", exc_info=True
                )
                resolved_plan = cached_team_mount_plan(user_info)
            if resolved_plan is not EMPTY_TEAM_MOUNT_PLAN:
                store_team_mount_plan(user_info, resolved_plan)
            plan = resolved_plan
            if policy == SANDBOX_POLICY_K8S:
                # 单飞内部允许 await：先把「这张部署到底能不能挂团队目录」问清楚再定计划。
                # 判定结果会写进进程内能力缓存，供同步的期望侧（签名核对 / 目录清单）
                # 下一轮读到同一个结论——两侧不同源就会每轮重建 Pod（评审 C1）。
                if not await _k8s_shared_pvc_available_for_team():
                    if not plan.is_empty:
                        logger.info(
                            "[workspace] K8s 沙箱无共享数据卷可用，团队挂载计划降级为空"
                        )
                    plan = EMPTY_TEAM_MOUNT_PLAN
                    store_team_mount_plan(user_info, plan)
                elif not plan.is_empty:
                    # 该用户这套授权上次让 Pod 起不来（熔断窗口内）：取用侧会去团队目录，
                    # 这里也必须去，否则这一轮仍按非空签名算键（评审第三轮）。
                    _plan_user_key = _resolve_sandbox_user_key(
                        user_id=user_id, user_name=user_name, user_info=user_info
                    )
                    if _plan_user_key and _k8s_team_mount_failure_active(
                        _plan_user_key, plan.signature
                    ):
                        logger.info(
                            "[workspace] K8s 团队挂载处于失败熔断期，本轮计划降级为空"
                        )
                        plan = EMPTY_TEAM_MOUNT_PLAN
                        store_team_mount_plan(user_info, plan)
        sandbox_ws = None
        sandbox_cache_key: str | None = None
        sandbox_user_key: str | None = None
        #: 沙箱这一格的结果（摘要用）：none / lazy / reused / created。
        sandbox_outcome = "none"
        try:
            if is_sandbox:
                if policy in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
                    sandbox_user_key = _resolve_sandbox_user_key(
                        user_id=user_id,
                        user_name=user_name,
                        user_info=user_info,
                    )
                    if not sandbox_user_key:
                        raise RuntimeError(
                            f"{policy.upper()} sandbox requires an authenticated user identity"
                        )

                    # 用与 _acquire_* 完全相同的算键函数判定「沙箱已经活着」：手写键格式
                    # （此前少了技能集合令牌）会恒不命中，结果是一律走 lazy 代理，连
                    # 「建会话即持有引用」的语义都丢了——没用过 Bash 的会话 refcount 为 0，
                    # 别的会话释放/回收就能把它关掉。
                    is_already_alive = False
                    if policy == SANDBOX_POLICY_DOCKER:
                        d_key = _docker_workspace_cache_key(
                            root,
                            sandbox_user_key,
                            sandbox_skill_paths,
                            plan.signature,
                        )
                        existing_dk = _docker_workspace_cache.get(d_key)
                        # 必须「刚确认活着」且「技能快照未过期」才直接复用：否则走 eager
                        # 会在 _acquire_docker_workspace 里当场关闭旧容器并同步重建，
                        # 违背 lazy_sandbox=True 不在首 token 前建容器的承诺。
                        if (
                            existing_dk is not None
                            and getattr(existing_dk, "is_alive", True) is not False
                            and _docker_sandbox_confirmed_alive(d_key)
                            and (
                                not lazy_sandbox
                                or await _sandbox_skills_snapshot_is_current(
                                    d_key,
                                    skill_paths=sandbox_skill_paths,
                                    team_signature=plan.signature,
                                )
                            )
                        ):
                            is_already_alive = True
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

                    if lazy_sandbox and not is_already_alive:
                        resolved_uid = user_id if user_id is not None else _resolve_identity_user_id(user_info)
                        sandbox_ws = LazySandboxWorkspaceProxy(
                            policy=policy,
                            root=root,
                            user_key=sandbox_user_key,
                            skill_paths=sandbox_skill_paths,
                            cache_key=cache_key,
                            user_id=resolved_uid,
                            conversation_id=conversation_id,
                            team_mounts=plan,
                        )
                        sandbox_outcome = "lazy"
                    else:
                        # 走到这里不是「复用」就是「本轮现场重建」，两者代价差两个数量级，
                        # 摘要里必须分开写清楚（重建通常意味着容器被回收/镜像要重新构建）。
                        sandbox_outcome = "reused" if is_already_alive else "created"
                        if policy == SANDBOX_POLICY_DOCKER:
                            sandbox_ws, sandbox_cache_key = await _acquire_docker_workspace(
                                root=root,
                                user_key=sandbox_user_key,
                                skill_paths=sandbox_skill_paths,
                                team_mounts=plan,
                            )
                        else:
                            sandbox_ws, sandbox_cache_key = await _acquire_k8s_workspace(
                                root=root,
                                user_key=sandbox_user_key,
                                skill_paths=sandbox_skill_paths,
                                team_mounts=plan,
                            )
                elif policy == SANDBOX_POLICY_E2B:
                    sandbox_ws = await _policy_e2b_workspace(skill_paths)
                    sandbox_outcome = "created"
                else:
                    ssh_user_key = _resolve_sandbox_user_key(
                        user_id=user_id,
                        user_name=user_name,
                        user_info=user_info,
                    )
                    sandbox_ws = await _policy_ssh_workspace(
                        skill_paths,
                        skill_namespace=ssh_user_key,
                    )
                    sandbox_outcome = "created"
            else:
                sandbox_ws = None
            prepare.mark("sandbox")

            # Host local workspace serving file tools (Read/Write/Edit/Glob/Grep).
            # For the local policy this is the sole workspace; for sandbox policies
            # it backs the file tools against the user's host session workdir.
            from agentscope.workspace import LocalWorkspace

            # 会话技能播种（真实复制进 ``<workdir>/skills/.seed``）已移除。
            #
            # 依据：会话副本在生产**没有读取方**——
            #   1. 技能正文走 ``read_skill_instruction`` / ``SkillInjector`` 预载，
            #      读的是平台技能库与个人技能源的真实路径；
            #   2. 沙箱技能根是 ``<user_key>/sandbox/skills-<令牌>``，与会话目录无关；
            #   3. AgentScope 的技能清单（``list_skills`` 分区装备）生产未接入，且有
            #      防回归契约（见 ``tests/ai/runtime/test_agentscope_workspace_toolkit.py``）；
            #   4. 提示词只给后端真实路径或 ``/workspace/skills``，从不引用会话路径。
            # 防二次复制本来由下面的 ``LocalWorkspace(skill_paths=[])`` 保证，不需要实体副本。
            # 收益：每个新会话少一份真实副本的同步磁盘 IO 与磁盘占用（万级小文件实测
            # 约 1.4s/会话）；技能库越大越明显。
            # 保留 preseed 计时段（恒为 0ms），让「工作区准备」的分段观测结构不变。
            prepare.mark("preseed")
            # ``skill_paths`` 必须传空：会话技能的实体副本已不再物化，若把路径传进
            # ``LocalWorkspace.initialize``，它会按自己的 ``.seed/.index`` 判重并做一遍
            # 全量复制（目录名与历史快照冲突时还会出现 ``<name>_1``），等于把刚删掉的
            # 「每会话一份副本」成本又付一次。传空是"不再复制"的唯一闸门。
            # 不丢能力：分区装备读的是 ``.seed``（``_base._equip_partition``），而生产
            # 当前没有技能清单调用方（见同目录防回归契约）。
            local_ws = LocalWorkspace(
                workdir=workdir,
                skill_paths=[],
            )
            # 上游 LocalWorkspace 没有 conversation_id 属性：必须显式挂上，否则
            # 脚本凭据通道（_ScriptCredentialBashNativeTool）与脚本工具（_bind_script_tool_spec）
            # 都会拿到 None，导致脚本凭据每次都因 no-conversation-id 静默跳过注入。
            local_ws.conversation_id = str(conversation_id or "").strip()
            if policy in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S) and sandbox_user_key:
                local_ws.workspace_user_root = os.path.join(root, sandbox_user_key)
                if sandbox_ws is not None:
                    if isinstance(sandbox_ws, LazySandboxWorkspaceProxy):
                        # 懒加载模式下容器尚未拉起，但文件工具（Read/Write/Edit/Glob/Grep）
                        # 立即可用，必须带上与真实沙箱一致的子挂载映射（公共文档/个人技能/
                        # container-only 技能目录保护），否则首轮文件访问路径错乱且丢失只读拦护。
                        # 已知取舍：此处 public_docs_mounted 为预判值（Docker 看宿主 docs 目录
                        # 是否存在、K8s 恒 True）；极端情况下若容器启动期挂载回退，宿主侧映射可能
                        # 比容器内宽松一点，但换取了首轮文件工具的正确性与只读保护。
                        public_docs_mounted = (
                            True
                            if policy == SANDBOX_POLICY_K8S
                            else _resolve_docker_public_docs_source() is not None
                        )
                        sandbox_ws._platform_sandbox_public_docs_mounted = public_docs_mounted
                    else:
                        public_docs_mounted = bool(
                            getattr(
                                sandbox_ws,
                                "_platform_sandbox_public_docs_mounted",
                                False,
                            )
                        )
                    sandbox_ws._platform_sandbox_file_tool_mount_mappings = (
                        _build_sandbox_file_tool_mount_mappings(
                            local_ws.workspace_user_root,
                            public_docs_mounted=public_docs_mounted,
                            team_mounts=getattr(
                                sandbox_ws, "_platform_sandbox_team_mount_plan", None
                            ),
                        )
                    )
            await local_ws.initialize()
            prepare.mark("session")
            if sandbox_ws is not None:
                if isinstance(sandbox_ws, LazySandboxWorkspaceProxy):
                    sandbox_ws.local_ws = local_ws
                else:
                    sandbox_ws._platform_sandbox_policy = policy
                    sandbox_ws._platform_execution_backend = policy
        except Exception as exc:
            if sandbox_cache_key is not None:
                await _release_sandbox_workspace(
                    sandbox_cache_key,
                    reason="host LocalWorkspace initialization failure",
                )
            elif sandbox_ws is not None:
                await _close_workspace_safely(
                    sandbox_ws,
                    reason="host LocalWorkspace initialization failure",
                )
            logger.warning("[workspace] Failed to initialize %s workspace workdir=%s: %s", policy, workdir, exc)
            if policy == SANDBOX_POLICY_DOCKER:
                if isinstance(exc, DockerSandboxUnavailableError):
                    raise
                raise DockerSandboxUnavailableError(
                    str(exc),
                    reason_code=_docker_init_reason_code(exc),
                ) from exc
            if policy == SANDBOX_POLICY_K8S:
                from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError
                if isinstance(exc, K8sSandboxUnavailableError):
                    raise
                raise K8sSandboxUnavailableError(
                    str(exc),
                    reason_code="k8s_workspace_start_failed",
                ) from exc
            if policy == SANDBOX_POLICY_LOCAL:
                # local 策略没有沙箱可兜底：宿主的 LocalWorkspace 起不来时保持历史
                # 行为（返回 None），交由 bind 按 local 语义只拦文件工具，Bash 仍可用。
                # 这里若改成抛异常，local 模式的容错反而变差。
                return None
            # e2b / ssh：此前同样静默 ``return None``，而调用方把 ``None`` 当成
            # "工作区已就绪"（照常清空降级标记）。若智能体只挂了 Bash、没有文件工具
            # 去触发 PermissionError，用户命令就会以平台后端的 cwd 直接执行——
            # 与"沙箱不可用绝不退回宿主执行"的承诺相反。这里必须 fail-closed，
            # 交给调用方的统一降级分支处理（见 SandboxUnavailableError）。
            raise SandboxUnavailableError(
                str(exc),
                policy=policy,
                reason_code=f"{policy}_workspace_start_failed",
                user_message=(
                    f"{str(policy).upper()} 沙箱不可用，命令未执行。"
                    "请检查沙箱配置或联系管理员。"
                ),
            ) from exc

        pair = (sandbox_ws, local_ws)
        recorded = WorkspacePrepareTrace(
            stages=list(prepare.stages().items()),
            # 会话技能播种已移除，notes 不再带 copied / refreshed / pruned 计数
            notes={
                "policy": policy,
                "skills": len(skill_paths),
                "sandbox": sandbox_outcome,
            },
            total_ms=prepare.elapsed_ms(),
        )
        if lazy_fast_path:
            # 快速路径只先给一个代理（或瞬时存活引用），不覆盖并发方正在建容器的成果：
            # 真实容器就绪后必须胜出（它由 _await_workspace_build 的一方写入）。
            # 若并发方已提前写入槽位，本 fast-path 多 acquire 的 sandbox ref 必须立刻退还。
            if cache_key not in _workspace_cache:
                _workspace_cache[cache_key] = pair
                _workspace_prepare_traces.setdefault(cache_key, recorded)
                if sandbox_cache_key is not None:
                    _workspace_sandbox_refs[cache_key] = sandbox_cache_key
            elif sandbox_cache_key is not None:
                await _release_sandbox_workspace(
                    sandbox_cache_key,
                    reason="lazy_fast_path superseded by concurrent build",
                )
        else:
            prev_ref = _workspace_sandbox_refs.get(cache_key)
            _workspace_cache[cache_key] = pair
            _workspace_prepare_traces[cache_key] = recorded
            if sandbox_cache_key is not None:
                _workspace_sandbox_refs[cache_key] = sandbox_cache_key
            else:
                _workspace_sandbox_refs.pop(cache_key, None)
            # 若此前 lazy_fast_path 抢先放了一个带真实 sandbox ref 的条目进槽位，
            # 覆写后归还那 1 个多余的 refcount，保持 refcount 守恒。
            if prev_ref is not None:
                await _release_sandbox_workspace(
                    prev_ref,
                    reason="superseded by inflight eager build",
                )
        if recorded.total_ms >= _WORKSPACE_PREPARE_SLOW_WARN_MS:
            # 这一段是「首 token 前的静默期」最主要的变量：慢的时候必须能一眼看出
            # 慢在沙箱获取还是会话初始化，否则只能靠猜（排查见 FAQ 7.3.5 Q7）。
            logger.warning(
                "[workspace] 工作区准备耗时 %.0fms（%s）",
                recorded.total_ms,
                recorded.summary(),
            )
        return pair

    # lazy 调用（preflight 预热、构建段）不该 join 别人正在跑的「真建容器」：它要的是
    # 「调 Bash 时才拉起」的代理，等容器建完只会把用户的推理推迟十几秒（线上表现为
    # 「沙箱工作区准备 预热 10.0s 未完成」）。容器由 ensure / Bash 按需拉起负责，
    # 就绪后自然写进缓存，后续调用命中真实对象。
    #
    # 注意：返回值不保证一定是代理。若并发方已把沙箱放进 _docker/_k8s_workspace_cache
    # 但还没写 _workspace_cache，这里会看到 is_already_alive 为真并直接 acquire 真实
    # 对象——仍是同一台容器（同一个 cache key、同一把锁），不会有「两台打架」。
    if (
        lazy_sandbox
        and cache_key in _workspace_inflight
        and not _workspace_inflight_is_lazy.get(cache_key, False)
    ):
        pair_lazy = await _build_pair(lazy_fast_path=True)
        if prepare_trace is not None:
            recorded_trace = _workspace_prepare_traces.get(cache_key)
            if recorded_trace is not None:
                prepare_trace.absorb(recorded_trace, joined=False)
        return pair_lazy

    pair = await _await_workspace_build(
        cache_key,
        _build_pair,
        prepare_trace,
        is_lazy=lazy_sandbox,
    )
    if not lazy_sandbox and pair is not None:
        # 若 eager 调用恰好 join 了一个并发的 lazy 单飞任务，必须在此就地拉起并解包，
        # 严格信守 lazy_sandbox=False 一定返回真实沙箱的契约。
        pair_sandbox, pair_local = _normalize_workspace_pair(pair)
        if isinstance(pair_sandbox, LazySandboxWorkspaceProxy):
            real_ws = await pair_sandbox.ensure_ready()
            pair = (real_ws, pair_local)
    return pair


async def ensure_docker_workspace(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
    skills_custom: bool = False,
    allowed_global_skills: list[str] | None = None,
) -> Any:
    """Ensure the current user's Docker workspace container is running.

    This is a lifecycle-only operation: it initializes or reuses the same
    process-local workspace used by the chat runner and never executes a tool
    command inside the container.

    ``skills_custom`` / ``allowed_global_skills`` **必须与之后的对话构建同源**：
    沙箱身份（缓存键、容器名、技能目录）都由技能集合令牌决定（见
    :func:`_sandbox_workspace_id`）。预热时按默认的全量技能建一台、构建时按智能体的
    白名单再建一台，用户看到的就是「沙箱已经 warm 起来了，可这轮工作区准备还是花了
    十几秒」——预热的那台压根不是这台，白建还会占资源。调用方（``/sandbox/.../ensure``
    端点）按会话当前使用的智能体解析这两个值再传进来。
    """
    if not str(conversation_id or "").strip():
        raise DockerSandboxUnavailableError(
            "conversation_id is required",
            reason_code="docker_workspace_start_failed",
            user_message="缺少会话 ID，无法启动当前用户的 Docker 沙箱。",
        )

    from app.services.config_service import (
        ConfigService,
        resolve_effective_sandbox_policy,
    )

    policy = resolve_effective_sandbox_policy(
        await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
        SANDBOX_POLICY_LOCAL,
    )
    if policy != SANDBOX_POLICY_DOCKER:
        raise DockerSandboxUnavailableError(
            f"Docker workspace requested while effective policy is {policy!r}",
            reason_code="docker_policy_not_effective",
            user_message="当前不是 Docker 沙箱模式，无需启动用户 Docker 容器。",
        )

    sandbox_user_key = _resolve_sandbox_user_key(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    if not sandbox_user_key:
        raise DockerSandboxUnavailableError(
            "Docker sandbox requires an authenticated user identity",
            reason_code="docker_workspace_identity_required",
            user_message="缺少当前用户身份，无法启动用户 Docker 沙箱。",
        )

    workspace_pair = await get_local_workspace(
        user_id=user_id,
        conversation_id=str(conversation_id).strip(),
        user_name=user_name,
        user_info=user_info,
        # 与对话构建同源的技能范围：少了它，预热会按全量技能另建一台用不上的容器。
        skills_custom=bool(skills_custom),
        allowed_global_skills=list(allowed_global_skills or []),
        lazy_sandbox=False,
    )
    sandbox_ws, _local_ws = _normalize_workspace_pair(workspace_pair)
    if isinstance(sandbox_ws, LazySandboxWorkspaceProxy):
        sandbox_ws = await sandbox_ws.ensure_ready()
    if (
        sandbox_ws is None
        or getattr(sandbox_ws, "_platform_sandbox_policy", None)
        != SANDBOX_POLICY_DOCKER
    ):
        raise DockerSandboxUnavailableError(
            "Docker workspace was not bound to the current session",
            reason_code="docker_workspace_start_failed",
        )
    return sandbox_ws


async def _try_lookup_expected_docker_container(
    client: Any,
    *,
    user_key: str,
    skill_paths: list[str] | None,
    current_name: str,
) -> tuple[Any, str, dict[str, Any]] | None:
    """当未登记会话命中另一令牌的容器时，按当前期望令牌精确反查是否已有对应容器在运行。

    典型场景：同一用户同时有双智能体容器（全量 + 自定义白名单），或旧容器正在跑长任务、
    新容器已拉起。先按精确名字反查，避免误把已就绪的新容器/目标智能体容器判成不存在。

    **已知边界（团队只读挂载上线后）**：容器名里的身份令牌可能带 ``-t<团队挂载签名>``
    后缀，而这里只按「技能集合令牌」拼名字，对这类容器会**命中不到**。选择保持精确匹配
    而不是模糊扫描：这条路径只在「会话未登记 + 期望令牌与当前容器不同」时兜底，主路径
    靠 :data:`_workspace_sandbox_refs` 里的完整缓存键（含签名）精确命中；命中不到时按
    「没有这台沙箱」处理（fail-closed），用户再发一条消息即可按需重建，不会误连别人
    的容器，也不会读取已撤权的旧挂载。
    """
    expected_wid = _sandbox_workspace_id(user_key, skill_paths)
    expected_name = _docker_container_name(expected_wid)
    if not expected_name or expected_name == current_name:
        return None
    try:
        candidate = await client.containers.get(expected_name)
        candidate_details = await candidate.show()
    except Exception:  # noqa: BLE001 - 404 或不可达视为尚未创建
        return None
    if not isinstance(candidate_details, dict):
        return None
    state = candidate_details.get("State")
    if not isinstance(state, dict) or not state.get("Running"):
        return None
    labels = (
        candidate_details.get("Config", {}).get("Labels")
        if isinstance(candidate_details.get("Config"), dict)
        else None
    )
    actual_wid = (
        str(labels.get("agentscope.workspace.id") or "").strip()
        if isinstance(labels, dict)
        else ""
    )
    # 若容器带有 workspace.id 标签，必须确认确为期望令牌那一台（避免返回其它容器）
    if actual_wid and actual_wid != expected_wid:
        return None
    return candidate, expected_name, candidate_details


def _resolve_exact_sandbox_cache_key_for_exec(
    *,
    root: str,
    user_key: str,
    target_workspace_id: str | None,
    policy: str,
) -> str | None:
    """尝试从目标容器/Pod 标识反推出进程缓存中的精确 ``cache_key``，用于精准绑定心跳计数。

    必须用**完整**身份令牌（含 ``-t<团队签名>``）：只取技能那一段拼出来的键与缓存里
    带签名的键永远不相等，会退化成「按 user_key 扫全部沙箱」的宽松口径——终端里一条长命令
    会把该用户所有沙箱的 last_used 一起刷新，「有任务在跑就暂缓重建」的判据也变宽。
    """
    token = _extract_full_identity_token(
        target_workspace_id, user_key, policy=policy
    )
    if not token:
        return None
    candidate = f"{os.path.abspath(root)}::{user_key}::{token}::{policy}"
    cache = _docker_workspace_cache if policy == SANDBOX_POLICY_DOCKER else _k8s_workspace_cache
    return candidate if candidate in cache else None


async def docker_workspace_status(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect the current user's Docker workspace without initializing it.

    The UI can be remounted after the container was started by an earlier
    request, so process-local Vue state is not authoritative.  This function
    only performs Docker's ``GET /containers/{name}/json`` lookup; it never
    builds an image, creates a container, or executes a command.
    """
    if not str(conversation_id or "").strip():
        raise DockerSandboxUnavailableError(
            "conversation_id is required",
            reason_code="docker_workspace_status_failed",
            user_message="缺少会话 ID，无法查询当前用户的 Docker 沙箱。",
        )

    from app.services.config_service import (
        ConfigService,
        resolve_effective_sandbox_policy,
    )

    policy = resolve_effective_sandbox_policy(
        await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
        SANDBOX_POLICY_LOCAL,
    )
    if policy != SANDBOX_POLICY_DOCKER:
        raise DockerSandboxUnavailableError(
            f"Docker workspace status requested while effective policy is {policy!r}",
            reason_code="docker_policy_not_effective",
            user_message="当前不是 Docker 沙箱模式，无需查询用户 Docker 容器。",
        )

    sandbox_user_key = _resolve_sandbox_user_key(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    if not sandbox_user_key:
        raise DockerSandboxUnavailableError(
            "Docker sandbox requires an authenticated user identity",
            reason_code="docker_workspace_identity_required",
            user_message="缺少当前用户身份，无法查询用户 Docker 沙箱。",
        )

    root = await resolve_workspace_root()

    try:
        import aiodocker
    except Exception as exc:  # pragma: no cover - dependency is environment-specific
        raise DockerSandboxUnavailableError(
            f"aiodocker is unavailable: {exc}",
            reason_code="docker_daemon_unavailable",
            user_message="当前后端无法连接 Docker daemon，暂时无法查询沙箱状态。",
        ) from exc

    client: Any | None = None
    # 容器名带技能集合令牌。优先用会话上下文精确算出「该会话正在用的那一台」，再退回
    # 按容器标签反查该用户的沙箱——同一用户可能有多台（每技能集合一台）。
    container_name = _docker_container_name(sandbox_user_key)
    try:
        client = aiodocker.Docker()
        container, container_name = await _docker_first_existing_container(
            client,
            user_key=sandbox_user_key,
            root=root,
            conversation_id=conversation_id,
        )
        if container is None:
            return {
                "status": "stopped",
                "execution_backend": SANDBOX_POLICY_DOCKER,
                "workspace_id": sandbox_user_key,
                "container_id": None,
            }
        details = await container.show()
        state = details.get("State") if isinstance(details, dict) else None
        running = bool(state.get("Running")) if isinstance(state, dict) else False
        if running:
            # 只读状态核对：若该容器的技能集合令牌已过期（管理员启用/禁用技能或白名单变更），
            # 对于未登记会话先精确尝试按期望令牌反查是否已有新容器/目标智能体容器在运行；
            # 确实不存在时才按未启动上报，且绝不强杀旧容器。
            container_labels = (
                details.get("Config", {}).get("Labels")
                if isinstance(details, dict) and isinstance(details.get("Config"), dict)
                else None
            )
            target_workspace_id = (
                str(container_labels.get("agentscope.workspace.id") or "").strip()
                if isinstance(container_labels, dict)
                else ""
            ) or container_name
            stale = await _conversation_stale_skills_snapshot(
                root=root,
                user_key=sandbox_user_key,
                conversation_id=conversation_id,
                policy=SANDBOX_POLICY_DOCKER,
                user_info=user_info,
                container_workspace_id=target_workspace_id,
            )
            if stale is not None:
                stale_key, expected_paths = stale
                ref_sandbox_key = _conversation_sandbox_cache_key(
                    root=root,
                    user_key=sandbox_user_key,
                    conversation_id=conversation_id,
                    policy=SANDBOX_POLICY_DOCKER,
                )
                owned_by_conversation = (
                    ref_sandbox_key is not None and stale_key == ref_sandbox_key
                )
                matched_expected = None
                if not owned_by_conversation:
                    matched_expected = await _try_lookup_expected_docker_container(
                        client,
                        user_key=sandbox_user_key,
                        skill_paths=expected_paths,
                        current_name=container_name,
                    )
                if matched_expected is not None:
                    container, container_name, details = matched_expected
                    target_workspace_id = _sandbox_workspace_id(
                        sandbox_user_key, expected_paths
                    )
                else:
                    return {
                        "status": "stopped",
                        "execution_backend": SANDBOX_POLICY_DOCKER,
                        "workspace_id": sandbox_user_key,
                        "container_id": None,
                        "started_at": None,
                        "uptime_seconds": None,
                    }
    except Exception as exc:  # noqa: BLE001
        if getattr(exc, "status", None) == 404:
            return {
                "status": "stopped",
                "execution_backend": SANDBOX_POLICY_DOCKER,
                "workspace_id": sandbox_user_key,
                "container_id": None,
            }
        reason_code = _docker_init_reason_code(exc)
        raise DockerSandboxUnavailableError(
            f"Docker workspace status lookup failed for {container_name}: {exc}",
            reason_code=reason_code,
            user_message="当前后端无法查询 Docker 沙箱状态，请检查 Docker daemon 和权限。",
        ) from exc
    finally:
        if client is not None:
            try:
                await client.close()
            except Exception:
                pass

    state = details.get("State") if isinstance(details, dict) else None
    running = bool(state.get("Running")) if isinstance(state, dict) else False
    started_at = state.get("StartedAt") if isinstance(state, dict) else None
    uptime_seconds: int | None = None
    if running and started_at:
        try:
            from datetime import datetime, timezone
            clean_ts = re.sub(r'(\.\d{6})\d+', r'\1', str(started_at).replace("Z", "+00:00"))
            dt = datetime.fromisoformat(clean_ts)
            uptime_seconds = max(0, int((datetime.now(timezone.utc) - dt).total_seconds()))
        except Exception:
            uptime_seconds = None

    return {
        "status": "running" if running else "stopped",
        "execution_backend": SANDBOX_POLICY_DOCKER,
        "workspace_id": sandbox_user_key,
        "container_id": (
            details.get("Id")
            if isinstance(details, dict)
            else getattr(container, "id", None)
        ),
        "started_at": started_at if running else None,
        "uptime_seconds": uptime_seconds if running else None,
    }


async def _resolve_scoped_sandbox_target(
    *,
    sandbox_user_key: str,
    conversation_id: str | None,
    policy: str,
) -> tuple[str | None, list[str]]:
    """定位「本会话正在用的那一台」沙箱：返回 ``(缓存键, 容器/Pod 名列表)``。

    为什么停止/重启要收窄到这个粒度：卡片上的「重启容器 / 停止容器」是**会话级**操作，
    但实现上是按 ``sandbox_user_key`` 前缀逐出缓存、再按标签反查删掉该用户**全部**容器。
    同一用户可能同时有多台（每个技能集合一台：全量智能体一台、白名单智能体另一台），
    于是点一下重启，会把他在别的标签页 / 另一个智能体里正在跑的沙箱一起删掉——那些会话
    下次全部要重建，正在跑的任务也被打断。

    定位不到（内存登记表里没有本会话、进程刚重启、或该会话还没拉起沙箱）时返回
    ``(None, [])``，调用方回退到旧的「该用户全部沙箱」语义，保证按钮永远有效。
    """
    if not str(conversation_id or "").strip():
        return None, []
    try:
        root = await resolve_workspace_root()
    except Exception as exc:  # noqa: BLE001 - 定位失败只降级为旧语义，不能让按钮报错
        logger.debug("[workspace] scoped sandbox lookup skipped: %s", exc)
        return None, []
    cache_key = _conversation_sandbox_cache_key(
        root=root,
        user_key=sandbox_user_key,
        conversation_id=conversation_id,
        policy=policy,
    )
    if not cache_key:
        return None, []
    cache = (
        _docker_workspace_cache
        if policy == SANDBOX_POLICY_DOCKER
        else _k8s_workspace_cache
    )
    workspace = cache.get(cache_key)
    names: list[str] = []
    if workspace is not None:
        workspace_id = getattr(workspace, "_platform_workspace_id", None) or getattr(
            workspace, "workspace_id", None
        )
        if workspace_id:
            name = (
                _docker_container_name(str(workspace_id))
                if policy == SANDBOX_POLICY_DOCKER
                else _k8s_pod_name(str(workspace_id))
            )
            if name:
                names.append(name)
        if not names:
            # 退而取实例自己记的名字：拿不到 workspace_id（测试替身、老对象、AgentScope
            # 改了内部字段）时不能返回空列表——调用方把空列表理解为"确实没有要删的"，
            # 于是"停止"会变成一句假话，Pod/容器一直跑到孤儿回收。
            for attr in (
                "_container_name",
                "container_name",
                "_pod_name",
                "pod_name",
            ):
                value = getattr(workspace, attr, None)
                if value:
                    names.append(str(value))
                    break
    return cache_key, names


async def _evict_all_workspaces_for_user(sandbox_user_key: str, *, reason: str) -> None:
    """逐出指定用户在所有 workspace_root 下的 Docker 沙箱缓存。"""
    matching_keys = [
        k for k in list(_docker_workspace_cache.keys())
        if f"::{sandbox_user_key}::" in k or k.endswith(f"::{sandbox_user_key}")
    ]
    for key in matching_keys:
        try:
            await _evict_docker_workspace_cache_entry(key, reason=reason)
        except Exception as exc:
            logger.warning("[workspace] Failed to evict cache key %s: %s", key, exc)


async def stop_docker_workspace(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """停止当前用户的 Docker 沙箱容器并清理运行时缓存。"""
    if not str(conversation_id or "").strip():
        raise DockerSandboxUnavailableError(
            "conversation_id is required",
            reason_code="docker_workspace_stop_failed",
            user_message="缺少会话 ID，无法停止当前用户的 Docker 沙箱。",
        )

    from app.services.config_service import (
        ConfigService,
        resolve_effective_sandbox_policy,
    )

    policy = resolve_effective_sandbox_policy(
        await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
        SANDBOX_POLICY_LOCAL,
    )
    if policy != SANDBOX_POLICY_DOCKER:
        raise DockerSandboxUnavailableError(
            f"Docker workspace stop requested while effective policy is {policy!r}",
            reason_code="docker_policy_not_effective",
            user_message="当前不是 Docker 沙箱模式，无需停止 Docker 容器。",
        )

    sandbox_user_key = _resolve_sandbox_user_key(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    if not sandbox_user_key:
        raise DockerSandboxUnavailableError(
            "Docker sandbox requires an authenticated user identity",
            reason_code="docker_workspace_identity_required",
            user_message="缺少当前用户身份，无法停止用户 Docker 沙箱。",
        )

    # 1. 逐出进程内缓存：**只针对本会话正在用的那一台**。点一次「停止」不应连带删掉该用户
    #    在别的会话 / 另一个智能体里正在跑的沙箱（每个技能集合一台，可能同时有多台）。
    #    定位不到时才回退到「该用户全部沙箱」的旧语义，保证按钮永远有效。
    scoped_key, scoped_container_names = await _resolve_scoped_sandbox_target(
        sandbox_user_key=sandbox_user_key,
        conversation_id=conversation_id,
        policy=SANDBOX_POLICY_DOCKER,
    )
    if scoped_key:
        try:
            await _evict_docker_workspace_cache_entry(
                scoped_key, reason="user requested container stop"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[workspace] Failed to evict scoped cache key %s: %s", scoped_key, exc)
    else:
        await _evict_all_workspaces_for_user(
            sandbox_user_key, reason="user requested container stop"
        )

    # 2. 强制删除 Docker 实体容器（与 K8s stop_k8s_workspace 删 Pod 对齐）
    #    用户工作区文件持久化在宿主机 bind mount 中，只 stop 不 delete 会在宿主机上留下
    #    Exited 僵死容器占用容器名与容器层。只删「本会话那台」；定位不到才按标签反查全部。
    try:
        import aiodocker
        client = aiodocker.Docker()
        try:
            target_names = (
                scoped_container_names
                if scoped_container_names
                else await _docker_sandbox_container_names(
                    client, user_key=sandbox_user_key
                )
            )
            for container_name in target_names:
                try:
                    container = await client.containers.get(container_name)
                    await container.delete(force=True)
                except Exception as exc:  # noqa: BLE001
                    if getattr(exc, "status", None) != 404:
                        logger.warning(
                            "[workspace] Failed to remove container %s during stop: %s",
                            container_name,
                            exc,
                        )
        finally:
            await client.close()
    except Exception as exc:
        logger.warning("[workspace] Docker client error during stop: %s", exc)

    return {
        "status": "stopped",
        "execution_backend": SANDBOX_POLICY_DOCKER,
        "workspace_id": sandbox_user_key,
        "container_id": None,
    }


async def restart_docker_workspace(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
    skills_custom: bool = False,
    allowed_global_skills: list[str] | None = None,
) -> dict[str, Any]:
    """删除当前用户的旧 Docker 容器并重新拉起全新的沙箱容器。"""
    if not str(conversation_id or "").strip():
        raise DockerSandboxUnavailableError(
            "conversation_id is required",
            reason_code="docker_workspace_restart_failed",
            user_message="缺少会话 ID，无法重启当前用户的 Docker 沙箱。",
        )

    from app.services.config_service import (
        ConfigService,
        resolve_effective_sandbox_policy,
    )

    policy = resolve_effective_sandbox_policy(
        await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
        SANDBOX_POLICY_LOCAL,
    )
    if policy != SANDBOX_POLICY_DOCKER:
        raise DockerSandboxUnavailableError(
            f"Docker workspace restart requested while effective policy is {policy!r}",
            reason_code="docker_policy_not_effective",
            user_message="当前不是 Docker 沙箱模式，无需重启 Docker 容器。",
        )

    sandbox_user_key = _resolve_sandbox_user_key(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    if not sandbox_user_key:
        raise DockerSandboxUnavailableError(
            "Docker sandbox requires an authenticated user identity",
            reason_code="docker_workspace_identity_required",
            user_message="缺少当前用户身份，无法重启用户 Docker 沙箱。",
        )

    # 1. 逐出进程内缓存：只针对本会话正在用的那一台（与 stop 同口径：重启按钮是会话级操作，
    #    不该连带删掉该用户在别的智能体/会话里的沙箱）。定位不到才回退到「该用户全部沙箱」。
    scoped_key, scoped_container_names = await _resolve_scoped_sandbox_target(
        sandbox_user_key=sandbox_user_key,
        conversation_id=conversation_id,
        policy=SANDBOX_POLICY_DOCKER,
    )
    if scoped_key:
        try:
            await _evict_docker_workspace_cache_entry(
                scoped_key, reason="user requested container restart"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[workspace] Failed to evict scoped cache key %s: %s", scoped_key, exc)
    else:
        await _evict_all_workspaces_for_user(
            sandbox_user_key, reason="user requested container restart"
        )

    # 2. 强制删除旧容器（同上：只删本会话那台，定位不到才逐台全删）
    try:
        import aiodocker
        client = aiodocker.Docker()
        try:
            target_names = (
                scoped_container_names
                if scoped_container_names
                else await _docker_sandbox_container_names(
                    client, user_key=sandbox_user_key
                )
            )
            for container_name in target_names:
                try:
                    container = await client.containers.get(container_name)
                    await container.delete(force=True)
                except Exception as exc:  # noqa: BLE001
                    if getattr(exc, "status", None) != 404:
                        logger.warning(
                            "[workspace] Failed to force delete container %s: %s",
                            container_name,
                            exc,
                        )
        finally:
            await client.close()
    except Exception as exc:
        logger.warning("[workspace] Docker client error during restart container delete: %s", exc)

    # 3. 重新拉起并初始化容器（透传技能范围，确保重启后的容器令牌与当前会话智能体一致）
    workspace = await ensure_docker_workspace(
        user_id=user_id,
        conversation_id=str(conversation_id).strip(),
        user_name=user_name,
        user_info=user_info,
        skills_custom=bool(skills_custom),
        allowed_global_skills=list(allowed_global_skills or []),
    )
    return docker_workspace_runtime_metadata(workspace)


async def exec_docker_workspace_command(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    command: str,
    workdir: str | None = None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """在当前用户的 Docker 容器内执行命令，供命令行终端交互访问。"""
    if not str(conversation_id or "").strip():
        raise DockerSandboxUnavailableError(
            "conversation_id is required",
            reason_code="docker_workspace_exec_failed",
            user_message="缺少会话 ID，无法在 Docker 沙箱中执行命令。",
        )

    cmd_clean = str(command or "").strip()
    if not cmd_clean:
        return {
            "stdout": "",
            "stderr": "",
            "output": "",
            "exit_code": 0,
            "duration_ms": 0,
            "workdir": workdir or DOCKER_WORKSPACE_LOGICAL_ROOT,
        }

    from app.services.config_service import (
        ConfigService,
        resolve_effective_sandbox_policy,
    )

    policy = resolve_effective_sandbox_policy(
        await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
        SANDBOX_POLICY_LOCAL,
    )
    if policy != SANDBOX_POLICY_DOCKER:
        raise DockerSandboxUnavailableError(
            f"Docker workspace exec requested while effective policy is {policy!r}",
            reason_code="docker_policy_not_effective",
            user_message="当前不是 Docker 沙箱模式，无法使用 Docker 终端。",
        )

    sandbox_user_key = _resolve_sandbox_user_key(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    if not sandbox_user_key:
        raise DockerSandboxUnavailableError(
            "Docker sandbox requires an authenticated user identity",
            reason_code="docker_workspace_identity_required",
            user_message="缺少当前用户身份，无法访问 Docker 沙箱。",
        )

    try:
        import aiodocker
    except Exception as exc:
        raise DockerSandboxUnavailableError(
            f"aiodocker is unavailable: {exc}",
            reason_code="docker_daemon_unavailable",
            user_message="当前后端无法连接 Docker daemon，暂时无法执行命令。",
        ) from exc

    root = await resolve_workspace_root()

    client: Any | None = None
    # 容器名带技能集合令牌。优先用会话上下文精确算出「该会话正在用的那一台」，再退回
    # 按标签反查——否则用户点终端可能进到同一用户另一个技能集合的沙箱。
    container_name = _docker_container_name(sandbox_user_key)
    start_time = time.monotonic()
    try:
        client = aiodocker.Docker()
        container, container_name = await _docker_first_existing_container(
            client,
            user_key=sandbox_user_key,
            root=root,
            conversation_id=conversation_id,
        )
        if container is None:
            raise DockerSandboxUnavailableError(
                f"Docker sandbox container not found for {sandbox_user_key}",
                reason_code="docker_container_not_found",
                user_message="未找到运行中的 Docker 沙箱容器，请先启动沙箱后再进入终端。",
            )
        details = await container.show()
        state = details.get("State") if isinstance(details, dict) else {}
        if not state.get("Running"):
            raise DockerSandboxUnavailableError(
                "Docker sandbox container is not running",
                reason_code="docker_container_not_running",
                user_message="Docker 容器未在运行中，请先启动容器后再进入终端。",
            )

        # 只读入口（终端）也要核对技能快照：禁用/下架之后，这台沙箱里的技能集合可能
        # 已经"平台认为不可用"，但它还能被 cat / 执行。过期就逐出并拒绝执行，与对话
        # 取用路径同一取舍（宁可报错也不越权执行）。
        # 同时传入容器的 workspace_id / 容器名供兜底令牌核对，堵住新会话或服务重启后
        # 内存登记表为空时直接放行进旧容器的盲区。
        container_labels = (
            details.get("Config", {}).get("Labels")
            if isinstance(details, dict) and isinstance(details.get("Config"), dict)
            else None
        )
        target_workspace_id = (
            str(container_labels.get("agentscope.workspace.id") or "").strip()
            if isinstance(container_labels, dict)
            else ""
        ) or container_name
        stale = await _conversation_stale_skills_snapshot(
            root=root,
            user_key=sandbox_user_key,
            conversation_id=conversation_id,
            policy=SANDBOX_POLICY_DOCKER,
            user_info=user_info,
            container_workspace_id=target_workspace_id,
        )
        if stale is not None:
            stale_key, expected_paths = stale
            ref_sandbox_key = _conversation_sandbox_cache_key(
                root=root,
                user_key=sandbox_user_key,
                conversation_id=conversation_id,
                policy=SANDBOX_POLICY_DOCKER,
            )
            owned_by_conversation = (
                ref_sandbox_key is not None and stale_key == ref_sandbox_key
            )
            matched_expected = None
            if not owned_by_conversation:
                matched_expected = await _try_lookup_expected_docker_container(
                    client,
                    user_key=sandbox_user_key,
                    skill_paths=expected_paths,
                    current_name=container_name,
                )
            if matched_expected is not None:
                container, container_name, details = matched_expected
                target_workspace_id = _sandbox_workspace_id(
                    sandbox_user_key, expected_paths
                )
            else:
                # 只拒绝进入，**绝不逐出**。终端是只读入口，不该拥有销毁沙箱的权力：
                # 聊天路径（``get_local_workspace``）自己会在下一轮检测到同一处过期，并且
                # 是在 ``_sandbox_rebuild_lock`` + ``expected_last_used`` 的保护下逐出重建——
                # 那里既确认过「这台确实是本会话在用的」，也有活跃任务延后关闭的兜底。
                # 终端这里再逐出一次只是多一个破坏点：判定链条稍有偏差（例如权限作用域、
                # 个人技能挂载口径不同）就会把一台完全正确的沙箱删掉，用户下次发消息还得
                # 白等十几秒重建，正在跑的其它任务也会被中断。
                if owned_by_conversation:
                    detail_msg = "该沙箱的技能集合已过期，"
                else:
                    # 未知归属容器（其它白名单智能体容器、重启前运行中容器、或本会话原容器
                    # 已被外部删掉后回退命中的旧令牌容器）：同样只拒绝。
                    detail_msg = "当前会话尚未启动匹配最新技能集合的沙箱，"
                raise DockerSandboxUnavailableError(
                    "Docker sandbox skills snapshot is stale",
                    reason_code="docker_sandbox_skills_stale",
                    user_message=(
                        f"{_describe_stale_skill_change(stale_key, expected_paths, _expected_team_signature(user_info, SANDBOX_POLICY_DOCKER))}"
                        f"{detail_msg}请先发送一条消息拉起新沙箱，再使用终端。"
                    ),
                )

        effective_workdir = (workdir or "").strip() or DOCKER_WORKSPACE_LOGICAL_ROOT
        pwd_marker = f"__NANZI_PWD_{uuid.uuid4().hex}__"
        wrapped_command = (
            f"{{\n"
            f"{cmd_clean}\n"
            f"}}\n"
            f"__NZ_RET=$?\n"
            f"printf '\\n{pwd_marker}:%s\\n' \"$PWD\"\n"
            f"exit $__NZ_RET"
        )
        # 终端命令可能长时间运行：执行期间心跳刷新活跃时间，避免容器被空闲回收
        # （此前只在命令结束后才 touch，长命令跑到一半会被 reaper 关掉）。
        exact_exec_cache_key = _resolve_exact_sandbox_cache_key_for_exec(
            root=root,
            user_key=sandbox_user_key,
            target_workspace_id=target_workspace_id,
            policy=SANDBOX_POLICY_DOCKER,
        )
        async with _sandbox_activity_heartbeat(
            cache_key=exact_exec_cache_key,
            sandbox_user_key=sandbox_user_key,
            policy=SANDBOX_POLICY_DOCKER,
        ):
            exec_obj = await container.exec(
                cmd=["/bin/bash", "-c", wrapped_command],
                workdir=effective_workdir,
                stdout=True,
                stderr=True,
                stdin=False,
                tty=False,
            )
            stdout_chunks: list[str] = []
            stderr_chunks: list[str] = []

            async with exec_obj.start(detach=False) as stream:
                while True:
                    msg = await stream.read_out()
                    if msg is None:
                        break
                    stream_type = getattr(msg, "stream", 1)
                    raw_data = getattr(msg, "data", msg)
                    if isinstance(raw_data, (bytes, bytearray)):
                        text = raw_data.decode("utf-8", errors="replace")
                    else:
                        text = str(raw_data or "")
                    if stream_type == 2:
                        stderr_chunks.append(text)
                    else:
                        stdout_chunks.append(text)

            inspect_info = await exec_obj.inspect()
            exit_code = inspect_info.get("ExitCode", 0)
        duration_ms = max(0, int((time.monotonic() - start_time) * 1000))

        full_stdout = "".join(stdout_chunks)
        full_stderr = "".join(stderr_chunks)
        final_workdir = effective_workdir

        # 解析并清除 marker，提取命令执行后的真实工作目录
        if pwd_marker in full_stdout:
            parts = full_stdout.split(f"{pwd_marker}:")
            full_stdout = parts[0].rstrip("\r\n")
            if len(parts) > 1:
                tail = parts[1].splitlines()
                if tail and tail[0].strip():
                    final_workdir = tail[0].strip()

        if full_stdout and full_stderr:
            full_output = f"{full_stdout}\n{full_stderr}"
        else:
            full_output = full_stdout if full_stdout else full_stderr

        # 刷新活跃时间
        for k in list(_docker_workspace_cache.keys()):
            if f"::{sandbox_user_key}::" in k or k.endswith(f"::{sandbox_user_key}"):
                _touch_docker_workspace(k)

        return {
            "stdout": full_stdout,
            "stderr": full_stderr,
            "output": full_output,
            "exit_code": exit_code,
            "duration_ms": duration_ms,
            "workdir": final_workdir,
            "container_id": details.get("Id") if isinstance(details, dict) else getattr(container, "id", None),
        }
    except DockerSandboxUnavailableError:
        raise
    except Exception as exc:
        if getattr(exc, "status", None) == 404:
            raise DockerSandboxUnavailableError(
                "Docker sandbox container not found",
                reason_code="docker_container_not_running",
                user_message="Docker 容器不存在或已销毁，请先启动容器。",
            ) from exc
        reason_code = _docker_init_reason_code(exc)
        raise DockerSandboxUnavailableError(
            f"Docker exec failed for {container_name}: {exc}",
            reason_code=reason_code,
            user_message=f"命令执行失败：{exc}",
        ) from exc
    finally:
        if client is not None:
            try:
                await client.close()
            except Exception:
                pass

# ---------------------------------------------------------------------------
# Kubernetes sandbox runtime family (mirrors the Docker runtime family above)
# ---------------------------------------------------------------------------


async def _k8s_runtime_guard(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None,
    user_info: dict[str, Any] | None,
    operation: str,
) -> str:
    """Validate session / effective policy / identity for a k8s runtime op.

    Returns the resolved ``sandbox_user_key``. Raises
    ``K8sSandboxUnavailableError`` with user-friendly text otherwise.
    """
    from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError

    if not str(conversation_id or "").strip():
        raise K8sSandboxUnavailableError(
            f"K8s sandbox {operation} requires a conversation_id",
            reason_code=f"k8s_workspace_{operation}_failed",
            user_message="缺少会话 ID，无法操作当前用户的 Kubernetes 沙箱。",
        )

    from app.services.config_service import (
        ConfigService,
        resolve_effective_sandbox_policy,
    )

    policy = resolve_effective_sandbox_policy(
        await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
        SANDBOX_POLICY_LOCAL,
    )
    if policy != SANDBOX_POLICY_K8S:
        raise K8sSandboxUnavailableError(
            f"K8s sandbox {operation} requested while effective policy is {policy!r}",
            reason_code="k8s_policy_not_effective",
            user_message="当前不是 Kubernetes 沙箱模式，无需操作沙箱 Pod。",
        )

    user_key = _resolve_sandbox_user_key(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    if not user_key:
        raise K8sSandboxUnavailableError(
            f"K8s sandbox {operation} requires an authenticated user identity",
            reason_code="k8s_identity_required",
            user_message="缺少当前用户身份，无法操作 Kubernetes 沙箱。",
        )
    return user_key


async def _evict_all_k8s_workspaces_for_user(sandbox_user_key: str, *, reason: str) -> None:
    """Evict the user's K8s workspaces under every workspace root (and close Pods)."""
    matching_keys = [
        k for k in list(_k8s_workspace_cache.keys())
        if f"::{sandbox_user_key}::" in k or k.endswith(f"::{sandbox_user_key}")
    ]
    for key in matching_keys:
        try:
            await _evict_k8s_workspace_cache_entry(key, reason=reason)
        except Exception as exc:
            logger.warning("[workspace] Failed to evict k8s cache key %s: %s", key, exc)


async def _delete_k8s_sandbox_pods_for_user(
    sandbox_user_key: str, *, only_pod_names: list[str] | None = None
) -> list[str]:
    """删掉该用户在集群里**真实存在**的沙箱 Pod，返回删掉的 Pod 名列表。

    与 Docker 的 ``_docker_sandbox_container_names`` 对齐：Pod 名带技能集合令牌，没法
    拼出来，只能按 AgentScope 的标签（``agentscope.workspace.id``）反查。只遍历进程内
    缓存是不够的——进程重启过、Pod 由别的副本创建、或缓存已被逐出时，接口会照样回
    ``status="stopped"``，而 Pod 仍占着 CPU/内存继续跑（"停止沙箱"变成一句假话），
    要等孤儿回收器按最小存活时长兜底。

    ``only_pod_names``：只删指定的 Pod（会话级「停止/重启」用）。该用户可能同时有多台
    Pod（每个技能集合一台），会话级操作按标签扫全部会把别的智能体正在用的 Pod 一起删掉。
    传空列表表示"确实没有要删的"（调用方已精确定位到会话但那台没记下 Pod 名），此时
    **不做全量扫描**——否则收窄会静默失效，退化成删掉该用户所有 Pod。
    """
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        delete_k8s_sandbox_pod,
        find_k8s_sandbox_pod_names,
        resolve_sandbox_namespace,
    )

    try:
        from app.services.config_service import ConfigService

        namespace = resolve_sandbox_namespace(
            await ConfigService.get("sandbox_k8s_namespace", "")
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] k8s namespace resolve failed: %s", exc)
        namespace = resolve_sandbox_namespace(None)

    names: list[str] = []
    if only_pod_names is not None:
        names.extend(str(name) for name in only_pod_names if str(name).strip())
    else:
        try:
            names.extend(
                await find_k8s_sandbox_pod_names(
                    namespace, [_sandbox_workspace_id_pattern(sandbox_user_key)]
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[workspace] k8s sandbox pod label scan failed: %s", exc)

        # 标签扫描不可用时退回缓存里已知的 Pod 名，尽量别漏
        for key in list(_k8s_workspace_cache.keys()):
            if f"::{sandbox_user_key}::" not in key and not key.endswith(
                f"::{sandbox_user_key}"
            ):
                continue
            workspace = _k8s_workspace_cache.get(key)
            pod_name = getattr(workspace, "_pod_name", None) or getattr(
                workspace, "pod_name", None
            )
            if pod_name:
                names.append(str(pod_name))

    deleted: list[str] = []
    for pod_name in dict.fromkeys(names):
        try:
            if await delete_k8s_sandbox_pod(namespace, pod_name):
                deleted.append(pod_name)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[workspace] Failed to delete pod %s: %s", pod_name, exc)
    if deleted:
        logger.info(
            "[workspace] Deleted k8s sandbox pods for %s: %s",
            sandbox_user_key,
            ", ".join(deleted),
        )
    return deleted


async def _k8s_workspace_pod_identity(workspace: Any) -> tuple[str | None, str | None]:
    """Return (namespace, pod_name) best-effort for a live k8s workspace."""
    from app.services.config_service import ConfigService
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        resolve_sandbox_namespace,
    )

    namespace = getattr(workspace, "_namespace", None) or resolve_sandbox_namespace(
        await ConfigService.get("sandbox_k8s_namespace", "")
    )
    pod_name = getattr(workspace, "_pod_name", None) or getattr(workspace, "pod_name", None)
    return namespace, pod_name


def _uptime_from_started_at(started_at: str | None) -> int | None:
    """Seconds since ``started_at`` (UTC ISO), or None when unavailable."""
    if not started_at:
        return None
    try:
        from datetime import datetime, timezone

        started = datetime.fromisoformat(str(started_at))
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        return max(0, int((datetime.now(timezone.utc) - started).total_seconds()))
    except Exception:
        return None


def k8s_workspace_metadata(workspace: Any) -> dict[str, Any]:
    """Return safe, user-facing metadata for an initialized K8s workspace.

    ``started_at`` reflects the process-recorded ``_platform_started_at`` set
    by ``_record_k8s_started_at`` during ensure/restart (live Pod start time
    is preferred by ``k8s_workspace_status``, which queries the Pod itself).
    """
    pod_name = getattr(workspace, "_pod_name", None) or getattr(workspace, "pod_name", None)
    started_at = getattr(workspace, "_platform_started_at", None)
    return {
        "status": "running" if getattr(workspace, "is_alive", True) else "stopped",
        "execution_backend": getattr(
            workspace,
            "_platform_execution_backend",
            SANDBOX_POLICY_K8S,
        ),
        "workspace_id": getattr(workspace, "workspace_id", None),
        "pod_name": pod_name,
        "started_at": started_at,
        "uptime_seconds": _uptime_from_started_at(started_at),
    }


def _record_k8s_started_at(workspace: Any) -> None:
    """Best-effort record of the Pod start time on the workspace object.

    Called on ensure/restart success so the running duration stays visible even
    when a live Pod probe is unavailable (mirrors Docker's
    ``_platform_started_at`` semantics).
    """
    from datetime import datetime, timezone

    if getattr(workspace, "_platform_started_at", None):
        return
    workspace._platform_started_at = datetime.now(timezone.utc).isoformat()


async def k8s_workspace_status(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect the current user's K8s workspace Pod without initializing it.

    Read-only: never builds a workspace or creates a Pod. When a process-local
    workspace is cached, prefers the live Pod phase via ``read_k8s_sandbox_pod``
    and degrades to the cached ``is_alive`` view when the lookup is unavailable.
    When nothing is cached (multi-worker forwarding / cache already reaped),
    reflects a best-effort Pod probe by name so a live Pod is still reported as
    running instead of a misleading ``idle``.
    """
    user_key = await _k8s_runtime_guard(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
        conversation_id=conversation_id,
        operation="status",
    )

    root = await resolve_workspace_root()
    idle_payload = {
        "status": "idle",
        "running": False,
        "execution_backend": SANDBOX_POLICY_K8S,
        "workspace_id": user_key,
        "pod_name": None,
        "started_at": None,
        "uptime_seconds": None,
    }
    workspace = _find_cached_k8s_workspace(root, user_key, conversation_id=conversation_id)
    if workspace is None or getattr(workspace, "is_alive", True) is False:
        # 进程内无活跃缓存（多 worker 转发、缓存已被回收/reaper 清理等场景）：
        # 仍按约定 Pod 名做一次只读探测真实状态，绝不创建/修改任何资源。
        probed = await _k8s_probe_workspace_pod(user_key)
        if probed is not None:
            probed_pod = str(probed.get("pod_name") or "").strip()
            if probed.get("status") in ("running", "starting") and probed_pod:
                stale = await _conversation_stale_skills_snapshot(
                    root=root,
                    user_key=user_key,
                    conversation_id=conversation_id,
                    policy=SANDBOX_POLICY_K8S,
                    user_info=user_info,
                    container_workspace_id=probed_pod,
                )
                if stale is not None:
                    _stale_key, expected_paths = stale
                    expected_pod = _k8s_pod_name(
                        _sandbox_workspace_id(
                            user_key,
                            expected_paths,
                            _expected_team_signature(
                                user_info, SANDBOX_POLICY_K8S
                            ),
                        )
                    )
                    if expected_pod and expected_pod != probed_pod:
                        try:
                            from app.services.ai.runtime.agentscope.k8s_workspace import (
                                read_k8s_sandbox_pod,
                                resolve_sandbox_namespace,
                            )
                            from app.services.config_service import ConfigService

                            ns = resolve_sandbox_namespace(
                                await ConfigService.get("sandbox_k8s_namespace", "")
                            )
                            exp_info = await read_k8s_sandbox_pod(
                                namespace=ns, pod_name=expected_pod
                            )
                            if (
                                exp_info.get("available")
                                and exp_info.get("found")
                                and not exp_info.get("deleting")
                                and exp_info.get("phase") in ("Running", "Pending")
                            ):
                                live_start = exp_info.get("start_time")
                                is_running = exp_info.get("phase") == "Running"
                                return {
                                    "status": "running" if is_running else "starting",
                                    "running": is_running,
                                    "execution_backend": SANDBOX_POLICY_K8S,
                                    "workspace_id": user_key,
                                    "pod_name": expected_pod,
                                    "started_at": live_start if is_running else None,
                                    "uptime_seconds": (
                                        _uptime_from_started_at(live_start)
                                        if is_running
                                        else None
                                    ),
                                }
                        except Exception:  # noqa: BLE001
                            pass
                    return dict(idle_payload)
            return probed
        return dict(idle_payload)

    namespace, pod_name = await _k8s_workspace_pod_identity(workspace)
    target_workspace_id = (
        str(
            getattr(workspace, "_platform_workspace_id", None)
            or getattr(workspace, "workspace_id", None)
            or ""
        ).strip()
        or str(pod_name or "").strip()
    )
    if target_workspace_id:
        stale = await _conversation_stale_skills_snapshot(
            root=root,
            user_key=user_key,
            conversation_id=conversation_id,
            policy=SANDBOX_POLICY_K8S,
            user_info=user_info,
            container_workspace_id=target_workspace_id,
        )
        if stale is not None:
            stale_key, expected_paths = stale
            ref_sandbox_key = _conversation_sandbox_cache_key(
                root=root,
                user_key=user_key,
                conversation_id=conversation_id,
                policy=SANDBOX_POLICY_K8S,
            )
            owned_by_conversation = (
                ref_sandbox_key is not None and stale_key == ref_sandbox_key
            )
            if not owned_by_conversation:
                expected_pod = _k8s_pod_name(
                    _sandbox_workspace_id(
                        user_key,
                        expected_paths,
                        _expected_team_signature(user_info, SANDBOX_POLICY_K8S),
                    )
                )
                if expected_pod and expected_pod != pod_name:
                    try:
                        from app.services.ai.runtime.agentscope.k8s_workspace import (
                            read_k8s_sandbox_pod,
                        )

                        exp_info = await read_k8s_sandbox_pod(
                            namespace=namespace, pod_name=expected_pod
                        )
                        if (
                            exp_info.get("available")
                            and exp_info.get("found")
                            and not exp_info.get("deleting")
                            and exp_info.get("phase") in ("Running", "Pending")
                        ):
                            live_start = exp_info.get("start_time")
                            is_running = exp_info.get("phase") == "Running"
                            return {
                                "status": "running" if is_running else "starting",
                                "running": is_running,
                                "execution_backend": SANDBOX_POLICY_K8S,
                                "workspace_id": user_key,
                                "pod_name": expected_pod,
                                "started_at": live_start if is_running else None,
                                "uptime_seconds": (
                                    _uptime_from_started_at(live_start)
                                    if is_running
                                    else None
                                ),
                            }
                    except Exception:  # noqa: BLE001
                        pass
            return dict(idle_payload)
    started_at = getattr(workspace, "_platform_started_at", None)

    if pod_name:
        try:
            from app.services.ai.runtime.agentscope.k8s_workspace import (
                read_k8s_sandbox_pod,
            )

            pod_info = await read_k8s_sandbox_pod(
                namespace=namespace,
                pod_name=pod_name,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[workspace] k8s status pod probe failed for %s: %s", pod_name, exc)
            pod_info = {"available": False, "found": None, "phase": None, "start_time": None}

        if pod_info.get("available") and pod_info.get("found"):
            phase = pod_info.get("phase")
            live_start = pod_info.get("start_time") or started_at
            if phase == "Running":
                if pod_info.get("deleting"):
                    # Terminating：phase 仍为 Running，但 Pod 正在删除，映射为 stopping
                    return {
                        "status": "stopping",
                        "running": False,
                        "execution_backend": SANDBOX_POLICY_K8S,
                        "workspace_id": user_key,
                        "pod_name": pod_name,
                        "started_at": None,
                        "uptime_seconds": None,
                    }
                return {
                    "status": "running",
                    "running": True,
                    "execution_backend": SANDBOX_POLICY_K8S,
                    "workspace_id": user_key,
                    "pod_name": pod_name,
                    "started_at": live_start,
                    "uptime_seconds": _uptime_from_started_at(live_start),
                }
            if phase == "Pending":
                return {
                    "status": "starting",
                    "running": False,
                    "execution_backend": SANDBOX_POLICY_K8S,
                    "workspace_id": user_key,
                    "pod_name": pod_name,
                    "started_at": None,
                    "uptime_seconds": None,
                }
            # Succeeded / Failed / Unknown -> stopped view
            return {
                "status": "stopped",
                "running": False,
                "execution_backend": SANDBOX_POLICY_K8S,
                "workspace_id": user_key,
                "pod_name": pod_name,
                "started_at": None,
                "uptime_seconds": None,
            }
        if pod_info.get("available") and pod_info.get("found") is False:
            # Confirmed absent (e.g. deleted out-of-band): idle view.
            return {
                "status": "idle",
                "running": False,
                "execution_backend": SANDBOX_POLICY_K8S,
                "workspace_id": user_key,
                "pod_name": pod_name,
                "started_at": None,
                "uptime_seconds": None,
            }
        # unavailable probe -> degrade to cached view below

    is_alive = bool(getattr(workspace, "is_alive", True))
    return {
        "status": "running" if is_alive else "stopped",
        "running": is_alive,
        "execution_backend": SANDBOX_POLICY_K8S,
        "workspace_id": user_key,
        "pod_name": pod_name,
        "started_at": started_at,
        "uptime_seconds": _uptime_from_started_at(started_at) if is_alive else None,
    }


async def _k8s_probe_workspace_pod(user_key: str) -> dict[str, Any] | None:
    """Best-effort live Pod probe for a user key without a process-local workspace.

    AgentScope ``K8sWorkspace`` builds the Pod name from ``workspace_id``; 平台现在把
    技能集合令牌放进 ``workspace_id``（物理沙箱与缓存条目一一对应），所以这里不再
    自己拼名字，而是按 AgentScope 的 Pod 标签（``agentscope.workspace.id``）反查该用户
    真实存在的那个 Pod，再退回历史命名 ``as-ws-<user_key>``。
    Reflection is read-only and never mutates cluster state. Returns a status
    dict when the Pod is found, or ``None`` when absent / probe unavailable
    (callers fall back to ``idle``).
    """
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        find_k8s_sandbox_pod_name,
        read_k8s_sandbox_pod,
        resolve_sandbox_namespace,
    )
    from app.services.config_service import ConfigService

    namespace = resolve_sandbox_namespace(
        await ConfigService.get("sandbox_k8s_namespace", "")
    )
    pattern = _sandbox_workspace_id_pattern(user_key)
    try:
        discovered = await find_k8s_sandbox_pod_name(namespace, [pattern])
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] k8s pod label lookup failed for %s: %s", user_key, exc)
        discovered = None
    pod_name = discovered or _k8s_pod_name(user_key)
    try:
        info = await read_k8s_sandbox_pod(namespace=namespace, pod_name=pod_name)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[workspace] k8s best-effort pod probe failed for %s: %s", pod_name, exc)
        return None

    if not info.get("available") or info.get("found") is not True:
        return None

    phase = info.get("phase")
    if phase == "Running":
        if info.get("deleting"):
            # Terminating：phase 仍为 Running，但 Pod 正在删除，映射为 stopping
            return {
                "status": "stopping",
                "running": False,
                "execution_backend": SANDBOX_POLICY_K8S,
                "workspace_id": user_key,
                "pod_name": pod_name,
                "started_at": None,
                "uptime_seconds": None,
            }
        return {
            "status": "running",
            "running": True,
            "execution_backend": SANDBOX_POLICY_K8S,
            "workspace_id": user_key,
            "pod_name": pod_name,
            "started_at": info.get("start_time"),
            "uptime_seconds": _uptime_from_started_at(info.get("start_time")),
        }
    if phase == "Pending":
        return {
            "status": "starting",
            "running": False,
            "execution_backend": SANDBOX_POLICY_K8S,
            "workspace_id": user_key,
            "pod_name": pod_name,
            "started_at": None,
            "uptime_seconds": None,
        }
    return {
        "status": "stopped",
        "running": False,
        "execution_backend": SANDBOX_POLICY_K8S,
        "workspace_id": user_key,
        "pod_name": pod_name,
        "started_at": None,
        "uptime_seconds": None,
    }


async def ensure_k8s_workspace(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
    skills_custom: bool = False,
    allowed_global_skills: list[str] | None = None,
) -> dict[str, Any]:
    """Start (warm up) or reuse the current user's K8s sandbox workspace.

    Mirrors ``ensure_docker_workspace``: goes through ``get_local_workspace``
    so the Pod shares the exact cache key with the next chat turn — including
    the skill-set token in ``skills_custom`` / ``allowed_global_skills``, or
    the warm-up spins up a Pod the coming turn cannot use.
    """
    user_key = await _k8s_runtime_guard(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
        conversation_id=conversation_id,
        operation="ensure",
    )

    workspace_pair = await get_local_workspace(
        user_id=user_id,
        conversation_id=str(conversation_id).strip(),
        user_name=user_name,
        user_info=user_info,
        # 同 docker 侧：技能集合令牌参与 Pod 身份，预热必须与构建同源。
        skills_custom=bool(skills_custom),
        allowed_global_skills=list(allowed_global_skills or []),
        lazy_sandbox=False,
    )
    sandbox_ws, _local_ws = _normalize_workspace_pair(workspace_pair)
    if isinstance(sandbox_ws, LazySandboxWorkspaceProxy):
        sandbox_ws = await sandbox_ws.ensure_ready()
    if (
        sandbox_ws is None
        or getattr(sandbox_ws, "_platform_sandbox_policy", None)
        != SANDBOX_POLICY_K8S
    ):
        from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError

        raise K8sSandboxUnavailableError(
            "K8s workspace was not bound to the current session",
            reason_code="k8s_workspace_ensure_failed",
            user_message="Kubernetes 沙箱未成功绑定当前会话，请稍后重试。",
        )

    _record_k8s_started_at(sandbox_ws)
    return k8s_workspace_metadata(sandbox_ws)


async def stop_k8s_workspace(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Stop the current user's K8s sandbox: evict caches and close the Pod.

    与 Docker 侧同口径：只处理**本会话正在用的那一台**（该用户可能同时有多台 Pod，
    每个技能集合一台）。定位不到本会话的沙箱时才回退到「该用户全部 Pod」。
    """
    user_key = await _k8s_runtime_guard(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
        conversation_id=conversation_id,
        operation="stop",
    )
    scoped_key, scoped_pod_names = await _resolve_scoped_sandbox_target(
        sandbox_user_key=user_key,
        conversation_id=conversation_id,
        policy=SANDBOX_POLICY_K8S,
    )
    if scoped_key:
        try:
            await _evict_k8s_workspace_cache_entry(
                scoped_key, reason="user requested sandbox stop"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[workspace] Failed to evict scoped k8s cache %s: %s", scoped_key, exc)
        deleted_pods = await _delete_k8s_sandbox_pods_for_user(
            user_key, only_pod_names=scoped_pod_names
        )
    else:
        await _evict_all_k8s_workspaces_for_user(
            user_key,
            reason="user requested sandbox stop",
        )
        # 缓存逐出只关掉"本进程认识的"工作区；集群里真实存在的 Pod 必须按标签再删一遍，
        # 否则进程重启过/别的副本创建的 Pod 会一直跑着，而接口回的是 "stopped"。
        deleted_pods = await _delete_k8s_sandbox_pods_for_user(user_key)
    return {
        "status": "stopped",
        "execution_backend": SANDBOX_POLICY_K8S,
        "workspace_id": user_key,
        "pod_name": None,
        "deleted_pods": deleted_pods,
        "started_at": None,
        "uptime_seconds": None,
    }


async def restart_k8s_workspace(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
    skills_custom: bool = False,
    allowed_global_skills: list[str] | None = None,
) -> dict[str, Any]:
    """Delete the current user's K8s sandbox Pod and recreate it fresh.

    收窄口径同 :func:`stop_k8s_workspace`：只重建本会话那一台，避免连带删掉该用户在
    其它智能体/会话里正在跑的 Pod。
    """
    user_key = await _k8s_runtime_guard(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
        conversation_id=conversation_id,
        operation="restart",
    )
    scoped_key, scoped_pod_names = await _resolve_scoped_sandbox_target(
        sandbox_user_key=user_key,
        conversation_id=conversation_id,
        policy=SANDBOX_POLICY_K8S,
    )
    if scoped_key:
        try:
            await _evict_k8s_workspace_cache_entry(
                scoped_key, reason="user requested sandbox restart"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[workspace] Failed to evict scoped k8s cache %s: %s", scoped_key, exc)
        await _delete_k8s_sandbox_pods_for_user(user_key, only_pod_names=scoped_pod_names)
    else:
        await _evict_all_k8s_workspaces_for_user(
            user_key,
            reason="user requested sandbox restart",
        )
        # 重启 = 先真的删掉旧 Pod（含本进程不认识的），再重新物化一台干净的
        await _delete_k8s_sandbox_pods_for_user(user_key)

    workspace_pair = await get_local_workspace(
        user_id=user_id,
        conversation_id=str(conversation_id).strip(),
        user_name=user_name,
        user_info=user_info,
        skills_custom=bool(skills_custom),
        allowed_global_skills=list(allowed_global_skills or []),
        lazy_sandbox=False,
    )
    sandbox_ws, _local_ws = _normalize_workspace_pair(workspace_pair)
    if isinstance(sandbox_ws, LazySandboxWorkspaceProxy):
        sandbox_ws = await sandbox_ws.ensure_ready()
    if (
        sandbox_ws is None
        or getattr(sandbox_ws, "_platform_sandbox_policy", None)
        != SANDBOX_POLICY_K8S
    ):
        from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError

        raise K8sSandboxUnavailableError(
            "K8s workspace was not recreated for the current session",
            reason_code="k8s_workspace_restart_failed",
            user_message="Kubernetes 沙箱重启失败，请稍后重试。",
        )

    _record_k8s_started_at(sandbox_ws)
    return k8s_workspace_metadata(sandbox_ws)


def docker_workspace_runtime_metadata(workspace: Any) -> dict[str, Any]:
    """Return safe, user-facing metadata for an initialized Docker workspace."""
    container_id = getattr(workspace, "_platform_container_id", None)
    if not container_id:
        container = getattr(workspace, "_container", None)
        container_id = getattr(container, "id", None)
    started_at = getattr(workspace, "_platform_started_at", None)
    return {
        "status": "running" if getattr(workspace, "is_alive", True) else "stopped",
        "execution_backend": getattr(
            workspace,
            "_platform_execution_backend",
            SANDBOX_POLICY_DOCKER,
        ),
        "workspace_id": getattr(workspace, "_platform_workspace_id", None)
        or getattr(workspace, "workspace_id", None),
        "container_id": container_id,
        "started_at": started_at,
        "uptime_seconds": 0 if started_at else None,
    }


def get_workspace_execution_backend(workspace: Any) -> str | None:
    """Return the backend actually bound to the Bash-capable workspace."""
    sandbox_ws, _local_ws = _normalize_workspace_pair(workspace)
    if sandbox_ws is None:
        return None
    backend = getattr(sandbox_ws, "_platform_execution_backend", None)
    if backend in {
        SANDBOX_POLICY_DOCKER,
        SANDBOX_POLICY_E2B,
        SANDBOX_POLICY_SSH,
        SANDBOX_POLICY_K8S,
    }:
        return backend
    return None


async def get_local_workspace_offloader(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
    skills_custom: bool = False,
    allowed_global_skills: list[str] | None = None,
) -> Any | None:
    """Return the host LocalWorkspace used as AgentScope's offloader."""
    workspace = await get_local_workspace(
        user_id=user_id,
        conversation_id=conversation_id,
        user_name=user_name,
        user_info=user_info,
        skills_custom=skills_custom,
        allowed_global_skills=allowed_global_skills,
    )
    return get_workspace_offloader(workspace)


async def build_host_only_workspace(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
    skills_custom: bool = False,
    allowed_global_skills: list[str] | None = None,
) -> Any:
    """Build a host-only ``LocalWorkspace`` for sandbox-unavailable degradation.

    Used by the chat runner when a sandbox policy (k8s/docker/e2b/ssh) fails to
    initialize: a pure-conversation turn can still proceed with host-backed file
    tools (Read/Write/Edit/Glob/Grep) and without the sandbox Bash tool. Never
    touches a sandbox and never creates a Pod/container. Mirrors the host
    workspace construction inside ``get_local_workspace`` (root/workdir +
    ``LocalWorkspace.initialize``), including the removal of session skill
    pre-seeding — see that function for why session skill copies have no
    reader. ``skills_custom`` / ``allowed_global_skills`` are kept for caller
    compatibility only; the degraded path no longer needs a skill set.
    """
    from agentscope.workspace import LocalWorkspace

    root = await resolve_workspace_root()
    workdir = resolve_session_workdir(
        root=root,
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
        conversation_id=conversation_id,
    )
    os.makedirs(workdir, exist_ok=True)
    # 会话技能播种已移除（与 :func:`get_local_workspace` 同口径，理由见那里的注释）：
    # 技能正文走 ``read_skill_instruction``，沙箱技能根另行维护，会话副本没有读取方。
    # 传空 ``skill_paths`` 仍然是"防 AgentScope 二次复制"的唯一闸门。
    local_ws = LocalWorkspace(workdir=workdir, skill_paths=[])
    local_ws.conversation_id = str(conversation_id or "").strip()
    await local_ws.initialize()
    return local_ws


def get_workspace_offloader(workspace: Any) -> Any | None:
    """Extract the host LocalWorkspace from the modern workspace pair.

    The sandbox workspace only owns Bash execution. AgentScope context and
    tool-result offloading must remain on the host LocalWorkspace, which
    implements the ``Offloader`` protocol.
    """
    if isinstance(workspace, (tuple, list)) and len(workspace) == 2:
        return workspace[1]
    return workspace


async def delete_workspace_for_session(
    user_id: str | int | None,
    conversation_id: str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> None:
    if not conversation_id:
        return
    root = await resolve_workspace_root()
    workdir = resolve_session_workdir(
        root=root,
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
        conversation_id=conversation_id,
    )
    prefix = f"{workdir}::"
    cached_workspaces: list[tuple[Any, str | None]] = []
    for key in list(_workspace_cache.keys()):
        if key == workdir or (isinstance(key, str) and key.startswith(prefix)):
            cached = _workspace_cache.pop(key, None)
            # 分段测量只用于展示：会话被删除时一并摘掉，别让它按会话数永续累积。
            _workspace_prepare_traces.pop(key, None)
            if cached is not None:
                cached_workspaces.append(
                    (cached, _workspace_sandbox_refs.pop(key, None))
                )

    closed_ids: set[int] = set()
    for cached, sandbox_cache_key in cached_workspaces:
        sandbox_ws, local_ws = _normalize_workspace_pair(cached)
        if sandbox_cache_key is not None:
            await _release_sandbox_workspace(
                sandbox_cache_key,
                reason="session deletion",
            )
            sandbox_ws = None
        for workspace in (sandbox_ws, local_ws):
            if workspace is None or id(workspace) in closed_ids:
                continue
            closed_ids.add(id(workspace))
            await _close_workspace_safely(workspace, reason="session deletion")

    if not os.path.isdir(workdir):
        return
    try:
        shutil.rmtree(workdir)
    except Exception as exc:
        logger.warning("[workspace] Failed to delete workdir=%s: %s", workdir, exc)


def clear_workspace_cache() -> None:
    _workspace_cache.clear()
    _workspace_sandbox_refs.clear()
    # 单飞表与分段测量只服务于「正在进行/刚完成」的那次构建：缓存都清了，它们留下的
    # 记录只会让下一次调用误判「有人正在建」。任务本身不在这里取消——取消由持有者负责。
    _workspace_inflight.clear()
    _workspace_inflight_is_lazy.clear()
    _workspace_prepare_traces.clear()
    _docker_workspace_cache.clear()
    _docker_workspace_refcounts.clear()
    _docker_workspace_locks.clear()
    _docker_workspace_last_used.clear()
    _docker_workspace_verified_at.clear()
    _k8s_workspace_cache.clear()
    _k8s_workspace_refcounts.clear()
    _k8s_workspace_locks.clear()
    _k8s_workspace_last_used.clear()
    _k8s_workspace_verified_at.clear()
    # 用户级准备锁只保护同步的目录准备动作，不会被长期持有；这里一并清掉，
    # 避免测试/长生命周期进程里按路径无限累积。
    _sandbox_host_prepare_locks.clear()
    _sandbox_rebuild_locks.clear()
    _sandbox_direct_skills_fingerprints.clear()
    _sandbox_direct_skill_inodes.clear()
    _sandbox_active_exec_counts.clear()
    _sandbox_deferred_close.clear()
    _terminal_skills_scope_cache.clear()
    _docker_self_mount_source_cache.clear()


def normalize_workspace_tool_names(tool_names: set[str] | frozenset[str]) -> set[str]:
    aliases = {
        "exec_command": "Bash",
        "read_file": "Read",
        "write_file": "Write",
        "search_text": "Grep",
        "edit_file": "Edit",
        "glob_files": "Glob",
    }
    normalized: set[str] = set()
    for name in tool_names:
        canonical = aliases.get(name, name)
        normalized.add(canonical)
    return normalized


def collect_workspace_file_tool_names(tools: list[Any]) -> set[str]:
    names: set[str] = set()
    for tool in tools or []:
        tool_name = getattr(tool, "name", None)
        if tool_name:
            names.add(str(tool_name))
    return normalize_workspace_tool_names(names) & WORKSPACE_PROMPT_TOOL_NAMES


async def append_session_workspace_sandbox_to_system_prompt(
    system_content: str,
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    tools: list[Any],
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> str:
    """Append session workspace + path sandbox guidance when file/shell tools are bound."""
    file_tools = collect_workspace_file_tool_names(tools)
    if not conversation_id or not file_tools:
        return system_content

    if "[Session Workspace & Path Sandbox]" in (system_content or ""):
        return system_content

    from app.services.ai.agent_prompts import AgentServicePrompts

    root = await resolve_workspace_root()
    session_workdir = resolve_session_workdir(
        root=root,
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
        conversation_id=conversation_id,
    )
    docs_dir = resolve_user_docs_dir(
        root=root,
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    user_workspace_root = resolve_user_workspace_root(
        root=root,
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    uploads_dir = os.path.join(user_workspace_root, "uploads") if user_workspace_root else None
    from app.services.config_service import ConfigService, resolve_effective_sandbox_policy

    try:
        effective_policy = resolve_effective_sandbox_policy(
            await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
            SANDBOX_POLICY_LOCAL,
        )
    except Exception as exc:  # pragma: no cover - infrastructure fallback
        logger.warning("[workspace] Failed to resolve sandbox policy for prompt: %s", exc)
        effective_policy = SANDBOX_POLICY_LOCAL
    sandbox_user_key = _resolve_sandbox_user_key(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
    )
    # 逻辑工作区根按策略解析：docker/k8s = /workspace，e2b = /home/user/workspace，
    # ssh = 系统配置的 remote_workdir/.nanzi-users/<user_key>；local 为空（Bash 直接
    # 用后端真实路径）。提示词、目录清单、工具元数据展示都从这里取，别再各自硬编码。
    try:
        sandbox_logical_root = await resolve_sandbox_logical_root(
            effective_policy, user_key=sandbox_user_key
        )
    except Exception as exc:  # pragma: no cover - 提示词降级
        logger.warning("[workspace] Failed to resolve sandbox logical root: %s", exc)
        sandbox_logical_root = None
    logical_session_workdir = None
    logical_docs_dir = None
    logical_uploads_dir = None
    logical_public_docs_dir = None
    if sandbox_logical_root:
        # 只有 docker/k8s 把宿主用户工作区（docs/sessions/uploads）挂进沙箱；e2b/ssh 的
        # `<root>/docs`、`<root>/sessions/<id>` 并不存在，不能在提示词里声称。
        if effective_policy in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
            logical_session_workdir = os.path.join(
                sandbox_logical_root,
                USER_SESSIONS_DIR_NAME,
                os.path.basename(session_workdir),
            )
            logical_docs_dir = os.path.join(sandbox_logical_root, USER_DOCS_DIR_NAME)
            logical_uploads_dir = os.path.join(sandbox_logical_root, "uploads")
            # K8s 适配器固定挂载 subPath docs（k8s_workspace.py 传 public_docs_mounted=True），
            # 与目录清单 resource_catalog_tools 的判定保持一致；否则同一轮里提示词会说
            # 「公共 docs 未挂载」而目录清单说已挂载，模型无所适从。
            if effective_policy == SANDBOX_POLICY_K8S:
                logical_public_docs_dir = DOCKER_WORKSPACE_PUBLIC_DOCS_PATH
            elif _resolve_docker_public_docs_source() is not None:
                logical_public_docs_dir = DOCKER_WORKSPACE_PUBLIC_DOCS_PATH
    # 技能路径提示必须与 Bash 的真实执行环境一致：local 下公共技能就是后端
    # SKILLS_DIR（容器内 /app/data/skills），沙箱内则是 `<逻辑根>/skills` 副本。
    # 取实际值而不是硬编码，宿主开发环境会回退到 ~/.agents/skills。
    from app.utils.fs_access import get_platform_skills_root
    from app.utils.fs_paths import get_data_base_dir

    public_skills_path = get_platform_skills_root() or os.path.join(get_data_base_dir(), "skills")
    personal_skills_path = None
    if not sandbox_logical_root:
        try:
            from app.services.ai.skill_resolver import get_user_personal_skills_dir

            personal_skills_path = get_user_personal_skills_dir(user_info)
        except Exception as exc:  # pragma: no cover - 提示词降级
            logger.debug("[workspace] Failed to resolve personal skills dir for prompt: %s", exc)
    sandbox_skills_dir = (
        os.path.join(sandbox_logical_root, SANDBOX_SKILLS_DIR_NAME)
        if sandbox_logical_root
        else None
    )
    effective_skill_layout = (
        await resolve_effective_sandbox_skill_layout(
            effective_policy,
            workspace_root=root,
            user_key=sandbox_user_key,
            conversation_id=conversation_id,
        )
        if sandbox_logical_root
        else sandbox_skill_layout(effective_policy)
    )
    block = AgentServicePrompts.session_workspace_sandbox_block(
        session_workdir=session_workdir,
        docs_dir=docs_dir,
        file_tool_names=sorted(file_tools),
        logical_workspace_root=sandbox_logical_root,
        logical_session_workdir=logical_session_workdir,
        logical_docs_dir=logical_docs_dir,
        logical_public_docs_dir=logical_public_docs_dir,
        uploads_dir=uploads_dir,
        logical_uploads_dir=logical_uploads_dir,
        public_skills_path=public_skills_path,
        personal_skills_path=personal_skills_path,
        sandbox_skills_dir=sandbox_skills_dir,
        sandbox_skill_layout=effective_skill_layout,
        personal_skills_container_path=sandbox_personal_skills_path(effective_policy),
    )
    base = (system_content or "").strip()
    if base:
        return f"{base}\n\n{block}"
    return block


def _workspace_native_name_for_spec(spec: Any) -> str | None:
    native_tool = getattr(spec, "native_tool", None)
    native_name = getattr(native_tool, "name", None) if native_tool is not None else None
    if native_name in WORKSPACE_BUILTIN_TOOL_NAMES:
        return str(native_name)
    spec_name = str(getattr(spec, "name", "") or "")
    # MCP 工具对模型暴露的是 `<server>::<tool>`（沙箱 bash 即 `sandbox::bash`）。
    # 不先剥掉前缀的话，别名表永远命中不到，沙箱路径就拿不到 native 名字——
    # 于是绑定层的 Bash 意图摘要文案、canonical 包装、沙箱会话 bash 包装全被跳过。
    if "::" in spec_name:
        spec_name = spec_name.rsplit("::", 1)[-1]
    aliased = AGENTSCOPE_BUILTIN_TOOL_ALIASES.get(spec_name, spec_name)
    if aliased in WORKSPACE_BUILTIN_TOOL_NAMES:
        return aliased
    return None


async def _sandbox_bash_tool_from_mcps(mcps: Any) -> Any | None:
    """Resolve the sandbox ``bash`` tool from the sandbox's MCP collection.

    Docker/E2B return connected ``GatewayMCPClient`` (name="sandbox") whose
    ``get_tool("bash")`` is a stateless HTTP tool (no connect needed). SSH
    returns a local stdio ``MCPClient`` (also name="sandbox") that must be
    ``connect()``-ed before ``get_tool("bash")``; the resulting stateful tool
    stays alive after binding (never closed here).
    """
    try:
        listed = mcps
        if inspect.isawaitable(listed):
            listed = await listed
        if not isinstance(listed, (list, tuple)):
            listed = list(listed or [])
    except Exception:
        return None
    if not listed:
        return None
    for client in listed:
        name = str(getattr(client, "name", "") or "")
        if name != "sandbox":
            continue
        try:
            # Docker/E2B GatewayMCPClient is already connected; SSH stateful
            # MCPClient needs an explicit connect before get_tool.
            is_connected = getattr(
                client,
                "is_connected",
                getattr(client, "connected", False),
            )
            if not bool(is_connected):
                connect = getattr(client, "connect", None)
                if connect is None:
                    continue
                res = connect()
                if inspect.isawaitable(res):
                    await res
            get_tool = getattr(client, "get_tool", None)
            if get_tool is None:
                continue
            tool = get_tool("bash")
            if inspect.isawaitable(tool):
                tool = await tool
            if tool is not None:
                return tool
        except Exception as exc:  # noqa: BLE001
            logger.warning("[workspace] Failed to fetch bash from sandbox MCP %r: %s", name, exc)
            continue
    return None


#: 内置沙箱工具 MCP 的名字（与 ``workspace_container_mcp.CONTAINER_MCP_NAME`` 一致）。
_SANDBOX_TOOL_MCP_NAME = "sandbox"

#: 「已尝试重建内置 sandbox MCP」标记，挂在 workspace 对象上：失败后不每次 Bash 重试。
_SANDBOX_MCP_REBUILD_FLAG = "_platform_sandbox_mcp_rebuild_attempted"
#: 重建用的 per-workspace 锁，避免并发 Bash 同时 remove/add 同一条 MCP。
_SANDBOX_MCP_REBUILD_LOCK = "_platform_sandbox_mcp_rebuild_lock"


def _is_k8s_sandbox(real_ws: Any) -> bool:
    return getattr(real_ws, "_platform_sandbox_policy", None) == SANDBOX_POLICY_K8S


def _build_builtin_sandbox_mcp(real_ws: Any) -> Any:
    """按沙箱策略构造内置 sandbox MCP 客户端（K8s 必须用网关 venv 解释器）。"""
    from app.services.ai.runtime.agentscope.workspace_container_mcp import (
        K8S_GATEWAY_VENV_PYTHON,
        build_container_tool_mcp,
    )

    if _is_k8s_sandbox(real_ws):
        return build_container_tool_mcp(interpreter=K8S_GATEWAY_VENV_PYTHON)
    return build_container_tool_mcp()


def _sandbox_mcp_rebuild_lock(real_ws: Any) -> asyncio.Lock:
    lock = getattr(real_ws, _SANDBOX_MCP_REBUILD_LOCK, None)
    if isinstance(lock, asyncio.Lock):
        return lock
    lock = asyncio.Lock()
    try:
        setattr(real_ws, _SANDBOX_MCP_REBUILD_LOCK, lock)
    except Exception:  # noqa: BLE001 - 只读替身：退化为每次新建锁
        pass
    return lock


def _snapshot_mcp_declarations(real_ws: Any) -> dict[Any, list[Any]] | None:
    """浅拷贝 ``_mcp_specs``（元素是 MCPClient 对象引用，够用于回滚键与顺序）。"""
    specs = getattr(real_ws, "_mcp_specs", None)
    if not isinstance(specs, dict):
        return None
    return {key: list(value) for key, value in specs.items()}


def _restore_mcp_declarations(real_ws: Any, snapshot: dict[Any, list[Any]] | None) -> None:
    if snapshot is None:
        return
    specs = getattr(real_ws, "_mcp_specs", None)
    if not isinstance(specs, dict):
        return
    specs.clear()
    specs.update(snapshot)
    # 重建失败的 half-state 客户端不能留在 live 表里，下次 list_mcps 会按声明重建。
    instances = getattr(real_ws, "_mcp_instances", None)
    if isinstance(instances, dict):
        instances.pop(("", ""), None)


async def _restore_mcp_file(
    backend: Any,
    mcp_path: str | None,
    backup: bytes | None,
) -> None:
    """把 ``.mcp`` 恢复到重建前的内容（无可写后端时静默跳过）。"""
    if backend is None or not mcp_path:
        return
    try:
        if backup is None:
            if await backend.file_exists(mcp_path):
                await backend.delete_path(mcp_path)
        else:
            await backend.write_file(mcp_path, backup)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[workspace] 恢复 MCP 声明文件失败（path=%s）: %s", mcp_path, exc)


async def _rebuild_builtin_sandbox_mcp(real_ws: Any) -> str | None:
    """内置 sandbox MCP 世代失配时重建一次。

    返回 ``None`` 表示"已重建/无需重建"，返回字符串是失败原因（供上抛与日志）。

    为什么会失配：MCP 声明被 AgentScope 持久化在 ``<workdir>/.mcp``（含内联脚本
    全文），且 ``.mcp`` 的优先级高于构造参数 ``default_mcps``。旧版本写下的脚本会
    一直生效——镜像里的 ``mcp`` 升到 2.x 之后 ``from mcp.server.fastmcp import
    FastMCP`` 直接抛 ``ModuleNotFoundError``，gateway 注册返回 500，平台拿不到
    ``bash``，用户侧只剩一句「Bash 工具不可用」。

    事务性：先备份 ``.mcp`` 与内存声明，``add_mcp`` 失败时原样回滚。用户自建的
    MCP 声明一条都不能丢；「空列表」还会被上游当成「该会话明确没有 MCP」而永久
    拦住默认值回落，属于必须避免的次生故障。

    调用方必须持有 ``_sandbox_mcp_rebuild_lock``：重建期间的中间态（sandbox 已被
    remove、新的尚未 add）不能被并发的 ``list_mcps`` 当成「这台沙箱没有 MCP」。
    """
    snapshot = _snapshot_mcp_declarations(real_ws)
    backend = None
    mcp_path = None
    backup: bytes | None = None
    try:
        backend = real_ws.get_backend()
        mcp_path = getattr(real_ws, "_mcp_file", None)
        if backend is not None and mcp_path and await backend.file_exists(mcp_path):
            backup = await backend.read_file(mcp_path)
    except Exception as exc:  # noqa: BLE001
        # 备份失败不阻断重建：只是失败时无从恢复文件内容。
        logger.debug("[workspace] 备份 MCP 声明文件失败: %s", exc)
        backend = None
        mcp_path = None
        backup = None

    try:
        await real_ws.remove_mcp(_SANDBOX_TOOL_MCP_NAME)
        await real_ws.add_mcp(_build_builtin_sandbox_mcp(real_ws))
    except Exception as exc:  # noqa: BLE001
        failed_reason = f"{type(exc).__name__}: {exc}"
        logger.warning("[workspace] 重建内置 sandbox MCP 失败: %s", failed_reason)
        await _restore_mcp_file(backend, mcp_path, backup)
        _restore_mcp_declarations(real_ws, snapshot)
        return failed_reason

    from app.services.ai.runtime.agentscope.workspace_container_mcp import (
        sandbox_mcp_fingerprint,
    )

    logger.info(
        "[workspace] 已重建内置 sandbox MCP（旧声明固化了旧脚本或两侧版本失配），"
        "fingerprint=%s",
        sandbox_mcp_fingerprint(),
    )
    return None


def _mark_sandbox_mcp_rebuild_attempted(real_ws: Any) -> None:
    try:
        setattr(real_ws, _SANDBOX_MCP_REBUILD_FLAG, True)
    except Exception:  # noqa: BLE001 - 只读替身：不标记，下次仍会尝试
        pass


def _sandbox_bash_accepts_budget(tool: Any) -> bool:
    """这次沙箱 ``bash`` 是否已经带平台预算参数（``timeout_seconds``）。

    判定只看工具 schema：有 ``timeout_seconds`` 才能把平台配的超时下发给容器，
    让容器在到点时 kill 进程组。旧世代的脚本把它硬编码成 600s，平台配 180s
    在容器侧根本不存在。

    替身/非标准工具（没有 ``command`` 属性）一律视为「无法判断」→ ``True``，
    保持历史行为，避免为了迁移误触发重建。
    """
    schema = getattr(tool, "input_schema", None)
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict) or "command" not in properties:
        return True
    return "timeout_seconds" in properties


async def _resolve_sandbox_bash_tool(real_ws: Any) -> tuple[Any | None, str]:
    """取沙箱 ``bash``；缺失或为旧世代脚本时重建一次内置 sandbox MCP 再取。

    返回 ``(tool, 失败原因)``：取到时原因为空串。失败原因会带进异常的 message 与
    user_message，让「gateway 500 / ModuleNotFoundError」这类真因不再只剩一句
    「Bash MCP 不可用」。

    ``.mcp`` 里固化的旧脚本不会随平台升级自动更新，而「能不能拿到 bash」这个
    结果判据对旧脚本仍然成立——只看它就会让升级后的容器继续跑 600s 硬编码。
    因此这里额外核对 schema，旧世代就按「需要重建」处理；重建失败仍返回旧工具
    （能跑，只是没有预算参数），不阻断用户。

    并发语义：整段「判定 + 重建 + 重取」在 per-workspace 锁内完成，等锁的协程
    醒来后先重取一次（可能已被别人修好），避免把重建中间态误判成"仍然没有"。
    """
    list_mcps = getattr(real_ws, "list_mcps", None)

    def _list() -> Any:
        return list_mcps() if callable(list_mcps) else None

    tool = await _sandbox_bash_tool_from_mcps(_list())
    if tool is not None and _sandbox_bash_accepts_budget(tool):
        return tool, ""

    async with _sandbox_mcp_rebuild_lock(real_ws):
        # 等锁期间可能已被并发的 Bash 修好：先重取，避免重复 remove/add。
        tool = await _sandbox_bash_tool_from_mcps(_list())
        if tool is not None and _sandbox_bash_accepts_budget(tool):
            return tool, ""

        if getattr(real_ws, _SANDBOX_MCP_REBUILD_FLAG, False):
            if tool is not None:
                # 上次重建失败但旧工具还能用：返回它，不要为了迁移把 Bash 弄挂。
                return tool, ""
            return None, "内置 sandbox MCP 上次重建失败，本次未重试（需重启沙箱或清理 .mcp）"

        failure = await _rebuild_builtin_sandbox_mcp(real_ws)
        _mark_sandbox_mcp_rebuild_attempted(real_ws)

        tool = await _sandbox_bash_tool_from_mcps(_list())
        if tool is not None:
            if not _sandbox_bash_accepts_budget(tool):
                logger.warning(
                    "[workspace] 沙箱 bash 仍是旧世代脚本（缺少 timeout_seconds），"
                    "平台超时只能在外层取消，容器内命令可能跑到兜底上限"
                )
            return tool, ""
        return None, failure or "重建内置 sandbox MCP 后仍未取到 bash 工具"


async def resolve_sandbox_bash_tool(sandbox_ws: Any) -> Any | None:
    """取沙箱里的 ``bash`` 工具，供脚本工具等「非 AgentScope 内置工具」复用。

    与 Bash 工具走同一条通道的意义：脚本工具因此自动继承沙箱策略
    （docker/k8s/e2b/ssh）、超时、取消与命令策略，不需要第二套执行原语。

    惰性代理会在这里真正拉起容器/Pod；调用方负责判断 ``sandbox_ws`` 是否为空
    （为空表示 local 策略，应退回用户工作区内的本机子进程）。
    """
    if sandbox_ws is None:
        return None
    real_ws = sandbox_ws
    if isinstance(sandbox_ws, LazySandboxWorkspaceProxy):
        real_ws = await sandbox_ws.ensure_ready()
    tool, _ = await _resolve_sandbox_bash_tool(real_ws)
    return tool


def _normalize_docker_mount_mappings(
    host_root: str,
    mount_mappings: list[DockerMountMapping]
    | tuple[DockerMountMapping, ...]
    | None,
) -> list[DockerMountMapping]:
    """Return Docker mounts ordered for deterministic longest-prefix matching."""
    root = os.path.abspath(host_root)
    mappings = list(mount_mappings or [(DOCKER_WORKSPACE_LOGICAL_ROOT, root, "rw")])
    normalized: list[DockerMountMapping] = []
    for sandbox_prefix, backend_root, mode in mappings:
        prefix = str(sandbox_prefix).rstrip("/") or "/"
        normalized.append(
            (
                prefix,
                os.path.abspath(backend_root) if backend_root is not None else None,
                str(mode),
            )
        )
    return sorted(normalized, key=lambda item: len(item[0]), reverse=True)


def _map_docker_workspace_path(
    path: str | None,
    host_root: str,
    *,
    mount_mappings: list[DockerMountMapping]
    | tuple[DockerMountMapping, ...]
    | None = None,
) -> str:
    """Map a model-visible Docker path to a backend file-tool path.

    Child bind mounts win over the parent ``/workspace`` mount. A mount
    without a backend target is container-only and cannot be guessed as a host
    path.
    """
    root = os.path.abspath(host_root)
    raw = "" if path is None else str(path).strip()
    if not raw:
        return root

    mappings = _normalize_docker_mount_mappings(host_root, mount_mappings)
    matched: DockerMountMapping | None = None
    for sandbox_prefix, backend_root, mode in mappings:
        if raw == sandbox_prefix or raw.startswith(f"{sandbox_prefix}/"):
            matched = (sandbox_prefix, backend_root, mode)
            break

    if matched is not None:
        sandbox_prefix, backend_root, _mode = matched
        if backend_root is None:
            raise ValueError(
                f"container-only path cannot be used by host file tools: {path}"
            )
        relative = raw[len(sandbox_prefix):].lstrip("/\\")
        candidate = os.path.abspath(os.path.join(backend_root, relative))
        # Check lexical mount containment here. The final file-tool access
        # guard resolves symlinks and applies the public/private policy; doing
        # realpath containment at this layer would reject authorized public
        # docs symlinks (for example data/docs/FAQ.md).
        root_real = os.path.abspath(backend_root)
    elif os.path.isabs(raw):
        if any(
            raw == prefix or raw.startswith(f"{prefix}/")
            for prefix in DOCKER_CONTAINER_ONLY_PATH_PREFIXES
        ):
            if raw == "/root" or raw.startswith("/root/"):
                raise ValueError(
                    "Docker 宿主机物理路径不能用于文件工具，只接受 /workspace 开头的路径或工作区相对路径"
                )
            raise ValueError(
                f"container-only path cannot be used by host file tools: {path}"
            )
        # Preserve backend service paths such as /app/data/docs supplied for
        # host-side file tools. They are checked by the normal access guard.
        return raw
    else:
        candidate = os.path.abspath(os.path.join(root, raw))
        root_real = os.path.realpath(root)

    candidate_real = os.path.abspath(candidate)
    try:
        is_inside = os.path.commonpath((root_real, candidate_real)) == root_real
    except ValueError:
        is_inside = False
    if not is_inside:
        raise ValueError(f"path escapes Docker workspace: {path}")
    return candidate


def _map_docker_workspace_tool_input(
    tool_name: str,
    tool_input: Mapping[str, Any],
    host_root: str,
    *,
    mount_mappings: list[DockerMountMapping]
    | tuple[DockerMountMapping, ...]
    | None = None,
) -> dict[str, Any]:
    """Translate the shared ``/workspace`` contract for host file tools."""
    mapped = dict(tool_input)
    if tool_name in {"Read", "Write", "Edit"} and "file_path" in mapped:
        mapped["file_path"] = _map_docker_workspace_path(
            mapped.get("file_path"),
            host_root,
            mount_mappings=mount_mappings,
        )

    if tool_name in {"Glob", "Grep"}:
        if mapped.get("path"):
            mapped["path"] = _map_docker_workspace_path(
                mapped["path"],
                host_root,
                mount_mappings=mount_mappings,
            )
        else:
            mapped["path"] = os.path.abspath(host_root)

    if tool_name == "Glob":
        pattern = str(mapped.get("pattern") or "")
        if os.path.isabs(pattern):
            pattern_mapping = next(
                (
                    (sandbox_prefix, backend_root, mode)
                    for sandbox_prefix, backend_root, mode in _normalize_docker_mount_mappings(
                        host_root,
                        mount_mappings,
                    )
                    if pattern == sandbox_prefix
                    or pattern.startswith(f"{sandbox_prefix}/")
                ),
                None,
            )
            if pattern_mapping is not None:
                sandbox_prefix, backend_root, _mode = pattern_mapping
                if backend_root is None:
                    raise ValueError(
                        f"container-only path cannot be used by host file tools: {pattern}"
                    )
                relative_pattern = pattern[len(sandbox_prefix):].lstrip("/\\") or "**"
                if ".." in relative_pattern.replace("\\", "/").split("/"):
                    raise ValueError(f"path escapes Docker workspace: {pattern}")
                mapped["path"] = os.path.abspath(backend_root)
                mapped["pattern"] = relative_pattern

    return mapped


WORKSPACE_ERROR_HEALING_HINT = (
    "\n\n[系统建议] 目标路径不存在、无法访问或权限受限。若您不确定当前环境具体目录结构、平台公共文档（如 data/docs/ 官方手册）与用户工作区（docs/、sessions/）的路径映射或读写权限，"
    "建议优先调用 list_accessible_directories 工具查看当前环境完整目录清单与推荐用途。"
)

_WORKSPACE_ERROR_MARKERS = (
    "filenotfounderror",
    "no such file or directory",
    "file not found",
    "permission denied",
    "permissiondenied",
    "is a directory",
    "not a directory",
    "path escapes",
    "escapes docker workspace",
    "container-only",
)


def enhance_workspace_error_message(text_or_exc: Any) -> str:
    """如果工具报错涉及找不到文件、权限受限或越界，自动追加 list_accessible_directories 自愈建议。"""
    raw = str(text_or_exc)
    lower = raw.lower()
    if "list_accessible_directories" in raw:
        return raw
    if any(marker in lower for marker in _WORKSPACE_ERROR_MARKERS):
        return f"{raw}{WORKSPACE_ERROR_HEALING_HINT}"
    return raw


def _logicalize_docker_workspace_result(result: Any, host_root: str) -> Any:
    """Keep host-tool results in the platform's canonical host namespace."""
    if isinstance(result, str):
        return enhance_workspace_error_message(result)
    return result


class _SandboxLogicalWorkspaceNativeTool:
    """Map legacy ``/workspace`` inputs while preserving real output paths."""

    def __init__(
        self,
        native_tool: Any,
        host_root: str,
        *,
        mount_mappings: list[DockerMountMapping]
        | tuple[DockerMountMapping, ...]
        | None = None,
    ) -> None:
        self._native_tool = native_tool
        self._host_root = os.path.abspath(host_root)
        self._mount_mappings = mount_mappings
        self.name = getattr(native_tool, "name", "")

    def __getattr__(self, attribute: str) -> Any:
        # 少这个判断，任何在 `_native_tool` 赋值前发生的属性访问（深拷贝、pickle
        # 还原、调试器打印）都会在这里无限递归到 RecursionError。
        if attribute in ("_native_tool", "__setstate__", "__deepcopy__"):
            raise AttributeError(attribute)
        return getattr(self._native_tool, attribute)

    def _map(self, tool_input: Mapping[str, Any]) -> dict[str, Any]:
        return _map_docker_workspace_tool_input(
            self.name,
            tool_input,
            self._host_root,
            mount_mappings=self._mount_mappings,
        )

    async def __call__(self, **kwargs: Any) -> Any:
        try:
            mapped_input = self._map(kwargs)
        except Exception as exc:
            msg = enhance_workspace_error_message(exc)
            raise type(exc)(msg) from exc

        try:
            result = self._native_tool(**mapped_input)
            if inspect.isawaitable(result):
                result = await result
        except Exception as exc:
            msg = enhance_workspace_error_message(exc)
            raise type(exc)(msg) from exc

        return _logicalize_docker_workspace_result(result, self._host_root)

    async def check_permissions(self, tool_input: dict[str, Any], context: Any) -> Any:
        checker = getattr(self._native_tool, "check_permissions", None)
        if checker is None:
            return None
        result = checker(self._map(tool_input), context)
        if inspect.isawaitable(result):
            return await result
        return result

    async def check_read_only(self, tool_input: dict[str, Any]) -> bool:
        checker = getattr(self._native_tool, "check_read_only", None)
        if checker is None:
            return bool(getattr(self._native_tool, "is_read_only", False))
        result = checker(self._map(tool_input))
        if inspect.isawaitable(result):
            result = await result
        return bool(result)

    def match_rule(self, rule_content: str | None, tool_input: dict[str, Any]) -> bool:
        matcher = getattr(self._native_tool, "match_rule", None)
        if matcher is None:
            return rule_content is None
        return bool(matcher(rule_content, self._map(tool_input)))

    def generate_suggestions(self, tool_input: dict[str, Any]) -> list[Any]:
        generator = getattr(self._native_tool, "generate_suggestions", None)
        if generator is None:
            return []
        suggestions = generator(self._map(tool_input))
        return suggestions


def _normalize_workspace_file_tool_input(
    tool_name: str,
    tool_input: Mapping[str, Any],
    workspace_root: str,
    *,
    mount_mappings: list[DockerMountMapping]
    | tuple[DockerMountMapping, ...]
    | None = None,
) -> dict[str, Any]:
    """Normalize host file-tool paths before applying tenant authorization."""
    mapped = dict(tool_input)
    root = os.path.abspath(workspace_root)

    if tool_name in {"Read", "Write", "Edit"}:
        raw_path = mapped.get("file_path")
        if raw_path:
            raw = str(raw_path)
            if raw == DOCKER_WORKSPACE_LOGICAL_ROOT or raw.startswith(
                f"{DOCKER_WORKSPACE_LOGICAL_ROOT}/"
            ):
                raw = _map_docker_workspace_path(
                    raw,
                    root,
                    mount_mappings=mount_mappings,
                )
            elif not os.path.isabs(raw):
                raw = os.path.join(root, raw)
            mapped["file_path"] = os.path.realpath(raw)
        return mapped

    if tool_name in {"Glob", "Grep"}:
        raw_path = mapped.get("path")
        raw = str(raw_path) if raw_path else root
        if raw == DOCKER_WORKSPACE_LOGICAL_ROOT or raw.startswith(
            f"{DOCKER_WORKSPACE_LOGICAL_ROOT}/"
        ):
            raw = _map_docker_workspace_path(
                raw,
                root,
                mount_mappings=mount_mappings,
            )
        elif not os.path.isabs(raw):
            raw = os.path.join(root, raw)
        mapped["path"] = os.path.realpath(raw)
    return mapped


def _is_direct_root_help_pattern(pattern: str) -> bool:
    cleaned = str(pattern or "").strip()
    return bool(
        cleaned
        and "/" not in cleaned
        and "\\" not in cleaned
        and not cleaned.startswith("**")
        and cleaned.endswith(".md")
    )


def _public_runtime_help_scan_kind(
    tool_name: str,
    tool_input: Mapping[str, Any],
) -> str | None:
    """Classify the narrowly scoped service-root help scan, if requested."""
    if tool_name not in {"Glob", "Grep"}:
        return None

    from app.utils.fs_access import get_public_runtime_help_root

    target_path = os.path.realpath(str(tool_input.get("path") or ""))
    if target_path != os.path.realpath(get_public_runtime_help_root()):
        return None

    if tool_name == "Glob":
        if not _is_direct_root_help_pattern(str(tool_input.get("pattern") or "")):
            raise PermissionError(
                "根目录帮助文档仅允许直接匹配 *.md，禁止递归扫描服务目录"
            )
        return "glob"

    raw_glob = str(tool_input.get("glob") or "").strip()
    patterns = [item for item in raw_glob.replace(",", " ").split() if item]
    if any(not _is_direct_root_help_pattern(item) for item in patterns):
        raise PermissionError(
            "根目录帮助文档仅允许直接匹配 *.md，禁止递归扫描服务目录"
        )
    return "grep"


def _is_public_runtime_help_scan(
    tool_name: str,
    tool_input: Mapping[str, Any],
) -> bool:
    return _public_runtime_help_scan_kind(tool_name, tool_input) is not None


def _is_team_scan_target(
    tool_name: str,
    tool_input: Mapping[str, Any],
    user_info: dict[str, Any] | None = None,
) -> bool:
    """Glob/Grep 的目标是否必须退回本地逐文件鉴权扫描。

    涵盖三类场景：
    1. 团队空间：原生工具只校验根路径、之后整片递归，会泄露未授权空间正文；
    2. 公共技能根：入口对根放行，整片递归会把 `forbidden_skills` / 停用技能正文读出；
    3. 非管理员扫描用户私有工作区根、`sandbox/` 或 `skills/`：原生递归会穿透
       `fs_access.py` 对 `sandbox/skills*` 与 `skills/.seed/<platform_id>` 的读隔离。
    """
    if tool_name not in {"Glob", "Grep"}:
        return False
    from app.utils.fs_access import (
        get_platform_skills_root,
        get_user_private_workspace_root,
        is_fs_admin,
        is_team_fs_path,
    )

    target = str(tool_input.get("path") or "")
    if is_team_fs_path(target):
        return True
    # 公共技能根本身是「公共可读根」：入口校验会对它整体放行，但原生 Glob/Grep 会整片
    # 递归，把 `forbidden_skills` 里被禁技能的正文一起读出来（review H11）。
    # 所以与团队空间同口径——退回本地实现，逐条过一次鉴权。
    skills_root = get_platform_skills_root()
    if skills_root and target:
        try:
            real_target = os.path.realpath(target)
            real_root = os.path.realpath(skills_root)
        except OSError:
            return False
        if real_target == real_root or real_target.startswith(real_root + os.sep):
            return True
    if user_info and not is_fs_admin(user_info):
        private_root = get_user_private_workspace_root(user_info)
        if private_root:
            if not target:
                return True
            try:
                real_target = os.path.realpath(target)
                real_private = os.path.realpath(private_root)
            except OSError:
                return True
            if real_target == real_private:
                return True
            if real_target.startswith(real_private + os.sep):
                rel = os.path.relpath(real_target, real_private).replace("\\", "/")
                first_segment = next((p for p in rel.split("/") if p not in ("", ".")), "")
                if first_segment.casefold() in {"sandbox", "skills"}:
                    return True
    return False


def _count_text_occurrences_in_file(
    path: str, needle: str, *, stop_after: int | None = None
) -> int:
    """流式统计 ``needle`` 在文件中的非重叠出现次数（与 ``str.replace`` 同口径）。

    按 1MB 分块读取并保留跨块前缀，避免把超大文件整份读进内存；命中 ``stop_after``
    立即返回（调用方只关心是否已超出体积上限）。解码与换行归一化口径必须与
    AgentScope 原生 Read/Edit 一致（``errors="replace"``、CRLF/CR 归一为 LF），
    否则含非法 UTF-8 或 CRLF 的文件会算错替换次数。``OSError`` 由调用方兜底。
    """
    if not needle:
        return 0
    needle_len = len(needle)
    count = 0
    remainder = ""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            data = remainder + chunk
            pos = 0
            while True:
                found = data.find(needle, pos)
                if found < 0:
                    break
                count += 1
                if stop_after is not None and count >= stop_after:
                    return count
                pos = found + needle_len
            # 只保留尚未消费、可能与下一块拼成完整匹配的后缀；
            # 单字符 needle 不可能跨块匹配，且 `needle_len - 1 == 0` 时
            # `remainder[-0:]` 会保留整个剩余文本退化为 O(n²) 扫描。
            if needle_len <= 1:
                remainder = ""
            else:
                remainder = data[pos:]
                if len(remainder) > needle_len - 1:
                    remainder = remainder[-(needle_len - 1) :]
    return count


def _normalized_text_byte_size_in_file(path: str) -> int:
    """按原生 Read/Edit 的口径统计文件文本的 UTF-8 字节数。

    原生 Edit 会先 ``decode("utf-8", errors="replace")`` 并把 CRLF/CR 归一为 LF，
    再写回归一化后的内容。直接用 ``os.path.getsize`` 既会把 CRLF 多出的字节算进去，
    又会在非法字节被替换成 U+FFFD 时少算，导致接近上限的文件误拒或漏报。
    """
    total = 0
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk.encode("utf-8"))
    return total


def _assert_workspace_file_access(
    tool_name: str,
    tool_input: Mapping[str, Any],
    *,
    user_info: dict[str, Any] | None,
    workspace_root: str,
    mount_mappings: list[DockerMountMapping]
    | tuple[DockerMountMapping, ...]
    | None = None,
) -> dict[str, Any]:
    """Authorize a host file-tool input and return its canonicalized form."""
    from app.utils.fs_access import (
        is_runtime_path_allowed,
        is_runtime_path_writable,
    )

    mapped = _normalize_workspace_file_tool_input(
        tool_name,
        tool_input,
        workspace_root,
        mount_mappings=mount_mappings,
    )
    path_key = "file_path" if tool_name in {"Read", "Write", "Edit"} else "path"
    target_path = mapped.get(path_key)
    if not target_path:
        raise PermissionError("文件访问被拒绝：缺少目标路径")

    # /app 本身不能成为通用文件工具的授权根；仅放行受约束的根目录帮助文档扫描，
    # 后续由本地实现直接枚举一级 *.md，避免 native Grep 递归读取整个服务目录。
    if _public_runtime_help_scan_kind(tool_name, mapped):
        return mapped

    # `.versions`（覆盖写的历史副本）读也拒：历史只能经 `/fs/versions` 三个受控接口看。
    # 写侧早就拒了，读侧原来留着口子——模型只要知道文件名（它自己刚覆盖过就猜得到时间戳）
    # 就能直读旧正文，与「点开头目录对 AI 不可见」的口径不对称。admin 也不再例外：
    # 管理员要查历史，走同一个受控接口，不必从工具里绕。
    from app.utils.fs_versions import is_versions_path

    if is_versions_path(str(target_path)):
        raise PermissionError(
            "文件访问被拒绝：团队空间的历史副本目录（.versions）不通过文件工具读取。"
        )

    # 团队空间点文件 / 回收站 / 历史副本对文件工具一律不可见：`is_runtime_path_allowed`
    # 只按目录授权判定，会放行成员对 `team/<slug>/.env` 与所有者/管理员对
    # `team/<slug>/.trash` 的原生 Read；平台 `read_file` 与 Grep/Glob 回退已经隐藏这些
    # 路径，这里补齐 AgentScope 主运行时绑定的原生 Read，避免两套工具口径分裂。
    if tool_name not in {"Write", "Edit"}:
        from app.utils.fs_access import get_team_root, is_team_fs_path, normalize_fs_path

        target_text = str(target_path)
        # 先按平台口径归一化（含 `/app/data/...` 逻辑别名 → 真实 data 根）：非标准部署下
        # 直接用 realpath 会保留字面 /app/data 前缀，relpath 产生 `..` 段被误判成隐藏路径。
        normalized_target = normalize_fs_path(target_text) or os.path.realpath(target_text)
        if is_team_fs_path(normalized_target):
            team_root_real = os.path.realpath(get_team_root())
            rel_team = os.path.relpath(normalized_target, team_root_real).replace("\\", "/")
            rel_parts = [p for p in rel_team.split("/") if p not in ("", ".")]
            if (
                (rel_parts and rel_parts[0].startswith("."))
                or any(part.startswith(".") for part in rel_parts[1:])
                or any(part.casefold() == ".trash" for part in rel_parts)
            ):
                raise PermissionError(
                    "文件访问被拒绝：团队空间的隐藏文件、回收站或历史副本不通过文件工具读取。"
                )

    if tool_name in {"Write", "Edit"}:
        target_str = str(target_path)
        allowed = is_runtime_path_writable(target_str, user_info)
        operation = "写入"
        if allowed:
            from app.utils.fs_access import is_team_fs_path, normalize_fs_path

            # 与读分支同口径：先按平台规则归一化（含 `/app/data/...` 逻辑别名 → 真实 data 根），
            # 否则非标准 DATA_DIR 下直接 realpath 会保留字面 `/app/data` 前缀，relpath 算出 `..`
            # 被误判为隐藏点目录而拒绝所有团队写入，后续体积/文件数检查也会指向错误路径。
            normalized_target = normalize_fs_path(target_str) or os.path.realpath(target_str)
            if is_team_fs_path(normalized_target):
                from app.core.upload_limits import workspace_upload_max_bytes
                from app.utils.team_write_guard import assert_team_write_target_allowed

                assert_team_write_target_allowed(normalized_target)
                max_bytes = workspace_upload_max_bytes()
                raw_content = mapped.get("content")
                if isinstance(raw_content, str):
                    if len(raw_content.encode("utf-8")) > max_bytes:
                        raise PermissionError("文件访问被拒绝：写入内容超出单文件体积上限。")
                elif tool_name == "Edit":
                    new_str = mapped.get("new_string")
                    old_str = mapped.get("old_string")
                    if isinstance(new_str, str):
                        # 与原生 Edit 同口径：写回的是按 errors="replace" 解码、
                        # 并把 CRLF/CR 归一为 LF 后的文本，不能拿原始字节数当基线。
                        existing_size = (
                            _normalized_text_byte_size_in_file(normalized_target)
                            if os.path.isfile(normalized_target)
                            else 0
                        )
                        old_bytes = (
                            len(old_str.encode("utf-8")) if isinstance(old_str, str) else 0
                        )
                        delta = len(new_str.encode("utf-8")) - old_bytes
                        projected = existing_size + delta
                        # `replace_all=true` 会替换 old_string 的**每一次**出现，只按单次替换
                        # 估算会低估增长量（可反复突破单文件体积上限）。流式统计并提前退出，
                        # 避免把超大文件整份读进内存 / 阻塞事件循环。
                        if (
                            delta > 0
                            and mapped.get("replace_all")
                            and isinstance(old_str, str)
                            and old_str
                            and os.path.isfile(normalized_target)
                        ):
                            try:
                                max_allowed = (max_bytes - existing_size) // delta
                                occurrences = _count_text_occurrences_in_file(
                                    normalized_target, old_str, stop_after=max_allowed + 1
                                )
                                if occurrences == 0:
                                    # old_string 不存在时原生 Edit 自己会报「未找到」且不改文件
                                    projected = existing_size
                                else:
                                    projected = existing_size + delta * occurrences
                            except OSError:
                                pass
                        if max(existing_size, projected) > max_bytes:
                            raise PermissionError("文件访问被拒绝：编辑后文件体积超出单文件上限。")
    elif tool_name in {"Glob", "Grep"}:
        # 扫描**目录**用「可进入」口径：只授权 `a/b/docs` 的成员，提示词里给的根是空间根，
        # 按严格读口径会当场 403，等于子目录授权成员用不了 Glob/Grep（review P2#10）。
        # 放行只到「能进」为止——实际遍历走 Python 回退（`_is_team_scan_target`），
        # 每个目录/文件仍逐条过 `is_runtime_path_allowed`，不会多读一份未授权正文。
        from app.utils.fs_access import is_team_fs_path, is_team_path_allowed

        from app.utils.fs_access import get_team_root

        target_str = str(target_path)
        # 团队**总根**（`data/team`）例外：那里能列出所有空间名，等于把别人空间的存在性
        # 告诉未授权用户，继续按严格口径拒绝。空间根及其祖先目录放行（见上）。
        at_team_root = os.path.realpath(target_str) == os.path.realpath(get_team_root())
        if (
            is_team_fs_path(target_str)
            and os.path.isdir(target_str)
            and not at_team_root
        ):
            allowed = is_team_path_allowed(target_str, user_info)
        else:
            allowed = is_runtime_path_allowed(target_str, user_info)
        operation = "读取"
    else:
        allowed = is_runtime_path_allowed(str(target_path), user_info)
        if not allowed and tool_name == "Read":
            # 与平台 read_file 同口径：本人头像 / 当前会话附件与已发布共享产物走共享归属白名单，
            # 否则主运行时原生 Read 读不到这些本次已明确放行的文件。
            from app.utils.fs_access import is_fs_admin, is_shared_file_read_allowed

            if not is_fs_admin(user_info):
                allowed = is_shared_file_read_allowed(
                    os.path.realpath(str(target_path)), user_info
                )
        operation = "读取"
    if not allowed:
        raise PermissionError(
            f"文件访问被拒绝：当前用户无权{operation}该路径 {target_path}"
        )
    return mapped


def _hide_dot_dirs_for(base_path: str) -> bool:
    """团队目标里要不要跳过点开头目录。

    团队空间的 `.versions`（覆盖前历史副本）与 `.trash`（空间回收站）按规格「点开头目录
    天然跳过」，`/fs/list`、`/fs/search`、批量下载都做了，AI 侧的 `search_text` 与
    `directory_tree_navigator` 也做了。原生 Grep/Glob 的 Python 回退最初漏了这一层：
    它们对团队目标一律走回退（`_is_team_scan_target`），而 `is_runtime_path_allowed`
    对 `.versions` 是**放行**的（根 write 成员能读空间里任何正文），于是模型只要在空间根
    上 Grep/Glob 就能列出全部历史副本、读到旧正文——与提示词里「.versions 不可见」相反。

    只在团队目标上启用：私有工作区里 `.github` / `.vscode` 这类目录是用户真实需要搜的。
    """
    from app.utils.fs_access import is_team_fs_path

    return is_team_fs_path(str(base_path or ""))


_PYTHON_GREP_EXCLUDED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".bzr",
    "node_modules",
    "__pycache__",
}
_PYTHON_GREP_TYPE_SUFFIXES = {
    "js": (".js", ".jsx", ".mjs", ".cjs"),
    "ts": (".ts", ".tsx", ".mts", ".cts"),
    "py": (".py", ".pyi"),
    "md": (".md", ".markdown"),
    "json": (".json",),
    "yaml": (".yaml", ".yml"),
    "rust": (".rs",),
    "go": (".go",),
    "java": (".java",),
}


def _tool_result_text(result: Any) -> str:
    content = getattr(result, "content", None)
    if isinstance(content, (list, tuple)):
        parts = [str(getattr(block, "text", "") or "") for block in content]
        return "\n".join(part for part in parts if part)
    return str(result or "")


def _is_ripgrep_unavailable(result: Any) -> bool:
    text = _tool_result_text(result).lower()
    return (
        "ripgrep error (code 127)" in text
        or "no such file or directory: 'rg'" in text
        or 'no such file or directory: "rg"' in text
    )


def _python_grep_fallback(
    tool_input: Mapping[str, Any],
    *,
    user_info: dict[str, Any] | None,
    direct_files_only: bool = False,
) -> Any:
    """Use the host Python runtime when native Grep cannot find ripgrep."""
    from agentscope.message import TextBlock, ToolResultState
    from agentscope.tool import ToolChunk
    from app.utils.fs_access import (
        is_runtime_path_allowed,
        is_team_fs_path,
        is_team_path_allowed,
    )
    from app.utils.fs_versions import is_versions_path

    pattern = str(tool_input.get("pattern") or "").strip()
    if not pattern:
        return ToolChunk(
            content=[TextBlock(text="Grep 调用失败：缺少必填参数 pattern。")],
            state=ToolResultState.ERROR,
            is_last=True,
        )

    output_mode = str(tool_input.get("output_mode") or "files_with_matches")
    if output_mode not in {"content", "files_with_matches", "count"}:
        return ToolChunk(
            content=[TextBlock(text=f"Grep 调用失败：不支持的 output_mode {output_mode}。")],
            state=ToolResultState.ERROR,
            is_last=True,
        )

    flags = re.IGNORECASE if tool_input.get("i") or tool_input.get("case_insensitive") else 0
    if tool_input.get("multiline"):
        flags |= re.MULTILINE | re.DOTALL
    try:
        regex = re.compile(pattern, flags)
    except re.error as exc:
        return ToolChunk(
            content=[TextBlock(text=f"Grep 正则表达式无效：{exc}")],
            state=ToolResultState.ERROR,
            is_last=True,
        )

    base_path = os.path.realpath(str(tool_input.get("path") or "."))
    if os.path.isfile(base_path):
        candidates = [base_path]
    elif os.path.isdir(base_path):
        if direct_files_only:
            try:
                candidates = [
                    os.path.join(base_path, filename)
                    for filename in os.listdir(base_path)
                    if os.path.isfile(os.path.join(base_path, filename))
                ]
            except OSError:
                candidates = []
        else:
            candidates = []
            hide_dot_dirs = _hide_dot_dirs_for(base_path)

            def _dir_allowed(child_real: str) -> bool:
                if is_versions_path(child_real):
                    return False
                if is_team_fs_path(child_real):
                    if any(
                        part.casefold() == ".trash"
                        for part in child_real.replace("\\", "/").split("/")
                    ):
                        return False
                    return is_team_path_allowed(child_real, user_info)
                return is_runtime_path_allowed(child_real, user_info)

            for root, dirs, files in os.walk(base_path, topdown=True):
                # 逐层判定是否在团队目录内：避免从非团队父目录走入团队空间时漏掉点目录/点文件隐藏
                hide_dot_here = hide_dot_dirs or is_team_fs_path(root)
                # 逐目录校验再递归：团队目录用「可进入」语义（is_team_path_allowed）允许子目录授权
                # 成员穿过空间根/中间祖先目录到达授权子树；点目录（.versions/.trash）继续跳过；
                # 文件级过滤仍走严格的 is_runtime_path_allowed，严防泄露祖先目录下的未授权文件。
                dirs[:] = [
                    directory
                    for directory in dirs
                    if not (hide_dot_here and directory.startswith("."))
                    and directory not in _PYTHON_GREP_EXCLUDED_DIRS
                    and _dir_allowed(os.path.realpath(os.path.join(root, directory)))
                ]
                candidates.extend(
                    os.path.join(root, filename)
                    for filename in files
                    # 团队目标上的点开头文件同样要跳：`.env`、`.git-credentials` 这类
                    # 正是「点开头天然不可见」口径要挡的东西。目录侧早就跳了，
                    # 文件侧一直漏着（review P2#10）。
                    if not (hide_dot_here and filename.startswith("."))
                )
    else:
        return ToolChunk(
            content=[TextBlock(text=f"Directory not found: {base_path}")],
            state=ToolResultState.ERROR,
            is_last=True,
        )

    file_glob = str(tool_input.get("glob") or "").strip()
    glob_patterns = [item for item in file_glob.replace(",", " ").split() if item]
    file_type = str(tool_input.get("type") or "").strip().lower()
    type_suffixes = _PYTHON_GREP_TYPE_SUFFIXES.get(file_type)
    rows: list[str] = []

    context = tool_input.get("context")
    if context is None:
        context = tool_input.get("-C")
    try:
        context_lines = max(0, int(context or 0))
    except (TypeError, ValueError):
        context_lines = 0

    for candidate in sorted(candidates):
        real_candidate = os.path.realpath(candidate)
        if not is_runtime_path_allowed(real_candidate, user_info):
            continue
        relative_candidate = os.path.relpath(candidate, base_path) if os.path.isdir(base_path) else os.path.basename(candidate)
        if glob_patterns and not any(
            fnmatch.fnmatch(relative_candidate, item)
            or fnmatch.fnmatch(os.path.basename(candidate), item)
            for item in glob_patterns
        ):
            continue
        if type_suffixes and not candidate.lower().endswith(type_suffixes):
            continue
        try:
            with open(candidate, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except (OSError, UnicodeError):
            continue
        if "\x00" in text:
            continue

        lines = text.splitlines()
        if tool_input.get("multiline"):
            matches = list(regex.finditer(text))
            matching_indexes = sorted(
                {
                    text.count("\n", 0, match.start())
                    for match in matches
                }
            )
        else:
            matching_indexes = [
                index for index, line in enumerate(lines) if regex.search(line)
            ]
        if not matching_indexes:
            continue

        if output_mode == "files_with_matches":
            rows.append(candidate)
        elif output_mode == "count":
            rows.append(f"{candidate}:{len(matching_indexes)}")
        else:
            indexes = set()
            for index in matching_indexes:
                indexes.update(
                    range(
                        max(0, index - context_lines),
                        min(len(lines), index + context_lines + 1),
                    )
                )
            for index in sorted(indexes):
                separator = ":" if index in matching_indexes else "-"
                rows.append(f"{candidate}{separator}{index + 1}{separator}{lines[index]}")

    try:
        offset = max(0, int(tool_input.get("offset") or 0))
    except (TypeError, ValueError):
        offset = 0
    raw_limit = tool_input.get("head_limit")
    try:
        limit = 250 if raw_limit is None else max(0, int(raw_limit))
    except (TypeError, ValueError):
        limit = 250
    truncated = len(rows) - offset > limit if limit else False
    rows = rows[offset:] if limit == 0 else rows[offset: offset + limit]

    if not rows:
        output = f"No matches found for pattern: {pattern}"
    else:
        output = "\n".join(rows)
        if truncated:
            output += f"\n\n[Showing results with pagination = limit: {limit}]"
    return ToolChunk(
        content=[TextBlock(text=output)],
        state=ToolResultState.SUCCESS,
        is_last=True,
    )


def _glob_pattern_to_regex(pattern: str) -> re.Pattern[str]:
    """把 Glob 模式翻成正则：`**` 匹配任意层目录（含零层），`*`/`?` 不跨层级。

    为什么不直接用 `fnmatch`：`fnmatch` 把 `*` 翻成 `.*`（跨 `/`），于是
    `**/*.txt` 反而**匹配不到**根目录下的 `a.txt`（它被当成「必须有一层目录」），
    与原生 Glob 的 globset 语义相反；而 `*.txt` 又会跨层命中 `sub/a.txt`。
    这里按路径段翻译，和 ripgrep/globset 的直觉一致。
    """
    segments = [
        segment for segment in str(pattern or "").replace("\\", "/").split("/")
        if segment not in ("", ".")
    ]
    if not segments:
        return re.compile(r"(?s).*")
    parts: list[str] = []
    for index, segment in enumerate(segments):
        is_last = index == len(segments) - 1
        if segment == "**":
            # 中间的 `**` 可以吃掉零到多层目录；末尾的 `**` 吃掉剩下的一切
            parts.append(".*" if is_last else r"(?:[^/]+/)*")
            continue
        translated: list[str] = []
        cursor = 0
        while cursor < len(segment):
            char = segment[cursor]
            if char == "*":
                translated.append("[^/]*")
            elif char == "?":
                translated.append("[^/]")
            elif char == "[":
                closing = segment.find("]", cursor + 1)
                if closing == -1:
                    translated.append(r"\[")
                else:
                    body = segment[cursor + 1: closing]
                    # `[!abc]` 是 Glob 的取反写法，正则要写成 `[^abc]`
                    translated.append("[" + ("^" + body[1:] if body.startswith("!") else body) + "]")
                    cursor = closing
            else:
                translated.append(re.escape(char))
            cursor += 1
        parts.append("".join(translated) + ("" if is_last else "/"))
    return re.compile("^" + "".join(parts) + "$")


def _python_glob_fallback(
    tool_input: Mapping[str, Any],
    *,
    user_info: dict[str, Any] | None,
) -> Any:
    """团队路径（以及原生 Glob 不可用时）走宿主机 Python 的逐条 Glob。

    原生 Glob 只校验一次根路径、之后由实现整片递归：`path` 指向团队根时，别人的
    空间名与文件名会全部命中。这里退回本地实现，**逐目录、逐文件**过
    `is_runtime_path_allowed`——口径与 `_python_grep_fallback` 的逐文件校验一致。
    """
    from agentscope.message import TextBlock, ToolResultState
    from agentscope.tool import ToolChunk
    from app.utils.fs_access import (
        is_runtime_path_allowed,
        is_team_fs_path,
        is_team_path_allowed,
    )
    from app.utils.fs_versions import is_versions_path

    pattern = str(tool_input.get("pattern") or "").strip()
    if not pattern:
        return ToolChunk(
            content=[TextBlock(text="Glob 调用失败：缺少必填参数 pattern。")],
            state=ToolResultState.ERROR,
            is_last=True,
        )

    base_path = os.path.realpath(str(tool_input.get("path") or "."))
    if not os.path.isdir(base_path):
        return ToolChunk(
            content=[TextBlock(text=f"Directory not found: {base_path}")],
            state=ToolResultState.ERROR,
            is_last=True,
        )

    pattern_regex = _glob_pattern_to_regex(pattern)

    matches: list[str] = []
    hide_dot_dirs = _hide_dot_dirs_for(base_path)

    def _dir_allowed(child_real: str) -> bool:
        if is_versions_path(child_real):
            return False
        if is_team_fs_path(child_real):
            if any(
                part.casefold() == ".trash"
                for part in child_real.replace("\\", "/").split("/")
            ):
                return False
            return is_team_path_allowed(child_real, user_info)
        return is_runtime_path_allowed(child_real, user_info)

    for root, dirs, files in os.walk(base_path, topdown=True):
        hide_dot_here = hide_dot_dirs or is_team_fs_path(root)
        dirs[:] = [
            directory
            for directory in dirs
            if not (hide_dot_here and directory.startswith("."))
            and directory not in _PYTHON_GREP_EXCLUDED_DIRS
            and _dir_allowed(os.path.realpath(os.path.join(root, directory)))
        ]
        for filename in files:
            if hide_dot_here and filename.startswith("."):
                continue
            candidate = os.path.join(root, filename)
            if not is_runtime_path_allowed(os.path.realpath(candidate), user_info):
                continue
            relative = os.path.relpath(candidate, base_path).replace(os.sep, "/")
            if pattern_regex.match(relative):
                matches.append(candidate)

    matches.sort()
    try:
        offset = max(0, int(tool_input.get("offset") or 0))
    except (TypeError, ValueError):
        offset = 0
    raw_limit = tool_input.get("head_limit")
    try:
        limit = 250 if raw_limit is None else max(0, int(raw_limit))
    except (TypeError, ValueError):
        limit = 250
    truncated = len(matches) - offset > limit if limit else False
    matches = matches[offset:] if limit == 0 else matches[offset: offset + limit]

    if not matches:
        output = f"No files found for pattern: {pattern}"
    else:
        output = "\n".join(matches)
        if truncated:
            output += f"\n\n[Showing results with pagination = limit: {limit}]"
    return ToolChunk(
        content=[TextBlock(text=output)],
        state=ToolResultState.SUCCESS,
        is_last=True,
    )


def _python_root_help_glob(tool_input: Mapping[str, Any]) -> Any:
    """Glob only the direct service-root Markdown help files."""
    from agentscope.message import TextBlock, ToolResultState
    from agentscope.tool import ToolChunk
    from app.utils.fs_access import get_public_runtime_help_files

    pattern = str(tool_input.get("pattern") or "").strip()
    matches = [
        path
        for path in get_public_runtime_help_files()
        if fnmatch.fnmatch(os.path.basename(path), pattern)
    ]
    output = "\n".join(matches) if matches else f"No files found for pattern: {pattern}"
    return ToolChunk(
        content=[TextBlock(text=output)],
        state=ToolResultState.SUCCESS,
        is_last=True,
    )


def _missing_required_file_tool_argument(
    tool_name: str,
    tool_input: Mapping[str, Any],
) -> str | None:
    if tool_name in {"Read", "Write", "Edit"} and not str(
        tool_input.get("file_path") or ""
    ).strip():
        return "file_path"
    if tool_name in {"Glob", "Grep"} and not str(
        tool_input.get("pattern") or ""
    ).strip():
        return "pattern"
    return None


#: 团队授权快照的进程内刷新间隔（秒）。
#: 与 `fs_share_access.FS_ACL_CACHE_TTL_SECONDS`（Redis 快照 60s）同量级：撤权的最坏
#: 生效延迟 ≈ 快照 TTL + 本间隔。取太小会让每轮几十次文件工具调用都去打 Redis/DB，
#: 取太大则长会话里的撤权迟迟不生效；60s 是「用户刷新页面重试一次就能看到结果」的量级。
FS_ACL_REFRESH_TTL_SECONDS = 60.0

#: 同一轮工具批次内两次「版本号检查」的最小间隔（秒）。
#: 只压重复查询，不拖慢撤权收敛：版本一变，1 秒后那次调用就会重算快照。
FS_ACL_VERSION_CHECK_MIN_INTERVAL_SECONDS = 1.0


def _team_tool_result_failed(value: Any) -> bool:
    """判断原生 Write/Edit 返回的结果是否明确表示失败。"""
    from app.services.ai.runtime.agentscope.tool_result import (
        is_tool_result_failure_state,
    )

    if bool(getattr(value, "isError", False) or getattr(value, "is_error", False)):
        return True
    return is_tool_result_failure_state(getattr(value, "state", None))


def _team_target_unchanged(
    target: str, expected_stat: os.stat_result | None
) -> bool:
    """目标是否仍与备份前一致；用于「写入失败后只清理无用备份」的判断。"""
    if expected_stat is None:
        return not os.path.lexists(target)
    try:
        current = os.lstat(target)
    except OSError:
        return False
    return (
        stat.S_ISREG(current.st_mode)
        and current.st_dev == expected_stat.st_dev
        and current.st_ino == expected_stat.st_ino
        and current.st_size == expected_stat.st_size
        and current.st_mtime_ns == expected_stat.st_mtime_ns
    )


def _discard_team_backup_quietly(backup_path: str) -> None:
    try:
        os.unlink(backup_path)
    except OSError:
        logger.warning(
            "[workspace] 清理本次失败写入新建的历史副本失败: %s",
            backup_path,
            exc_info=True,
        )


def _discard_cancelled_team_backup_result(result: Any) -> None:
    """取消发生在备份线程中时，等待线程结果并回收目标未变的新建备份。"""
    if not isinstance(result, tuple) or len(result) < 2:
        return
    info = result[1]
    if not isinstance(info, dict):
        return
    backup_path = info.get("backup_path")
    target = info.get("target")
    if backup_path and target and _team_target_unchanged(
        str(target), info.get("target_stat")
    ):
        _discard_team_backup_quietly(str(backup_path))


class _WorkspaceFileAccessNativeTool:
    """Enforce public/private file boundaries around native workspace tools."""

    def __init__(
        self,
        native_tool: Any,
        *,
        user_info: dict[str, Any] | None,
        workspace_root: str,
        mount_mappings: list[DockerMountMapping]
        | tuple[DockerMountMapping, ...]
        | None = None,
    ) -> None:
        self._native_tool = native_tool
        self._user_info = user_info
        self._workspace_root = os.path.abspath(workspace_root)
        self._mount_mappings = mount_mappings
        # 团队授权快照的「上次刷新」时间戳（monotonic）。构造时就带快照的，按「此刻刚刷
        # 新过」起算：这份快照最多只有上游 Redis TTL（60s）那么旧，不必立刻再查一遍；
        # 没有快照则从 0 起算，首次工具调用一定回源。详见 `_refresh_fs_acl`。
        self._fs_acl_refreshed_at = (
            time.monotonic()
            if isinstance(self._user_info, dict)
            and isinstance(self._user_info.get("fs_acl"), dict)
            else 0.0
        )
        self._fs_acl_version_checked_at: float | None = None
        self._fs_acl_refresh_failed: bool = False
        self.name = getattr(native_tool, "name", "")

    def __getattr__(self, attribute: str) -> Any:
        # 少这个判断，任何在 `_native_tool` 赋值前发生的属性访问（深拷贝、pickle
        # 还原、调试器打印）都会在这里无限递归到 RecursionError。
        if attribute in ("_native_tool", "__setstate__", "__deepcopy__"):
            raise AttributeError(attribute)
        return getattr(self._native_tool, attribute)

    def _map(self, tool_input: Mapping[str, Any]) -> dict[str, Any]:
        return _assert_workspace_file_access(
            self.name,
            tool_input,
            user_info=self._user_info,
            workspace_root=self._workspace_root,
            mount_mappings=self._mount_mappings,
        )

    def check_path_access(self, tool_input: dict[str, Any]) -> None:
        """Expose the hard path guard to AgentScope's permission phase."""
        if _missing_required_file_tool_argument(self.name, tool_input):
            return
        self._map(tool_input)

    async def _refresh_forbidden_skill_cache(self) -> None:
        """执行前刷新被禁技能集合与平台技能管理员快照（带节流与跨 Worker 版本同步）。

        会话开始时已经预热过一次，但长回合里工具调用可能发生在预热很久之后，那时缓存
        早已过期；不刷新的话，被禁技能的 SKILL.md 会在这一刻重新变得可读，而
        `element:skills:admin` 管理员也会因 fail-closed 缓存过期被误锁。
        """
        try:
            from app.services.ai.skills.policy import prime_forbidden_skill_cache

            await prime_forbidden_skill_cache(user_info=self._user_info)
        except Exception:
            logger.debug(
                "[workspace] priming forbidden skill cache failed", exc_info=True
            )
        try:
            from app.services.ai.skills.platform_admin import (
                ensure_platform_skill_admin_primed,
            )

            await ensure_platform_skill_admin_primed(self._user_info)
        except Exception:
            logger.debug(
                "[workspace] priming platform skill admin permission failed",
                exc_info=True,
            )

    async def _refresh_fs_acl(self) -> None:
        """按「时间戳 + TTL」刷新 `user_info` 里的团队授权快照。

        为什么不能只看 `fs_acl` 是否存在：会话预热时灌进去的快照会在缓存里活到
        **整个会话结束**，长会话（几小时）里授权被撤销也不会重算，等于撤权不生效。
        也不能每次工具调用都回源：Glob/Grep 一轮可能调几十次，每次一次 Redis/DB 往返
        纯属浪费。

        所以按 `FS_ACL_REFRESH_TTL_SECONDS` 节流。构造时已带快照的按「此刻刚刷新」起算
        （那份快照最多只有上游 Redis TTL 那么旧），因此撤权的最坏生效延迟是
        「快照 TTL + 本间隔」≈ 2 分钟——比原来的「会话内永不刷新」强得多，又不会让每轮
        几十次文件工具调用都去打 Redis/DB。刷新失败不记时间戳（下次调用立刻重试），
        且失败后 `user_info` 里若仍有旧快照也无所谓：`is_runtime_path_allowed` 对团队
        路径仍是严格判定，最坏也只是维持上一轮（最多 60s 前的）授权视图。
        """
        now = time.monotonic()
        in_window = bool(
            self._fs_acl_refreshed_at
            and now - self._fs_acl_refreshed_at < FS_ACL_REFRESH_TTL_SECONDS
        )
        if in_window:
            # 兜底 TTL 之内也要看版本号：撤权/调整授权后 `fs:acl:gen` 或该用户的
            # `fs:acl:ugen:{uid}` 会换代，下一次工具调用就重算快照——不再等满 60s
            # （review H12）。同一轮工具批次里用 1 秒窗口压掉重复的 Redis 查询。
            if (
                self._fs_acl_version_checked_at
                and now - self._fs_acl_version_checked_at < FS_ACL_VERSION_CHECK_MIN_INTERVAL_SECONDS
            ):
                return
            try:
                from app.services.fs_share_access import refresh_acl_snapshot_if_stale

                await refresh_acl_snapshot_if_stale(
                    self._user_info, max_age_seconds=FS_ACL_REFRESH_TTL_SECONDS
                )
                self._fs_acl_refresh_failed = False
                # 仅刷新成功时记录检查时间戳；失败不记，确保紧随其后的 __call__ 立刻重试
                self._fs_acl_version_checked_at = time.monotonic()
            except Exception:
                self._fs_acl_refresh_failed = True
                logger.debug("[workspace] refreshing fs acl snapshot failed", exc_info=True)
            return
        try:
            from app.services.fs_share_access import prime_acl_snapshot

            await prime_acl_snapshot(self._user_info)
            self._fs_acl_refresh_failed = False
        except Exception:
            self._fs_acl_refresh_failed = True
            logger.debug("[workspace] priming fs acl snapshot failed", exc_info=True)
            return
        self._fs_acl_refreshed_at = time.monotonic()
        self._fs_acl_version_checked_at = self._fs_acl_refreshed_at

    def _maybe_backup_team_file(
        self,
        mapped_input: Mapping[str, Any],
        *,
        return_context: bool = False,
    ) -> Any:
        """`Write` / `Edit` 覆盖团队文件前留一份历史副本；失败则返回错误文案。

        为什么必须在这里做：`_assert_workspace_file_access()` 只判「有没有写权限」，
        不管备份；而 `backup_team_file_before_overwrite()` 的调用点原本只有
        `/fs/write`、平台 `write_file` 工具、Office 写三处。原生 `Write` / `Edit` 恰恰是
        模型最常用的写入口——漏掉它，规格 §14.3「覆盖已存在的团队文件前自动复制一份」
        和提示词里「覆盖写会自动保留历史副本」就都是空话：一次整篇覆盖，旧内容永久消失，
        回收站也不兜（回收站只兜删除）。

        返回字符串表示「放弃本次写入」，直接作为工具结果回给模型（不抛异常：抛出去
        只会变成更难读的堆栈，而且不能保证调用方一定中断写入）。备份是 fail-closed 的：
        留不下历史就不写，宁可这次失败也不要产生无法回滚的覆盖。

        ``prune=False`` 只创建副本，真正写入成功后才由调用方裁剪旧版本；失败时
        调用方会删除本次新建的副本（若目标未被其他写者改动）。这一点与 copy/patch
        的处理保持一致，避免模型反复失败写入把真实历史版本挤掉。

        ``return_context=True`` 时返回 ``(error, info)``，供上方异步写锁持有者
        在写入成功/失败后决定 prune 或清理备份。
        """
        info: dict[str, Any] = {}

        def _result(error: str | None) -> Any:
            return (error, info) if return_context else error

        if self.name not in {"Write", "Edit"}:
            return _result(None)
        target = mapped_input.get("file_path")
        if not target:
            return _result(None)
        try:
            from app.utils.fs_access import is_fs_admin, is_team_fs_path
            from app.utils.fs_versions import (
                VersionSourceChangedError,
                VersionsIOError,
                VersionsPathError,
                backup_team_file_before_overwrite,
            )

            target_str = str(target)
            if not is_team_fs_path(target_str):
                return _result(None)
            if getattr(self, "_fs_acl_refresh_failed", False) and not is_fs_admin(self._user_info):
                return _result(
                    "写入失败：团队空间权限状态暂时无法核验，已中止写入以确保安全（请稍后重试）。"
                )
            try:
                target_stat = os.lstat(target_str)
            except FileNotFoundError:
                target_stat = None
            except OSError as exc:
                return _result(
                    f"写入失败：无法检查团队文件状态（{exc}），本次写入已放弃"
                )
            if target_stat is not None and not stat.S_ISREG(target_stat.st_mode):
                return _result(
                    "写入失败：目标团队文件已不是普通文件或为符号链接，本次写入已放弃。"
                )
            info.update(
                target=target_str,
                target_stat=target_stat,
                backup_path=None,
            )
            backup_path = backup_team_file_before_overwrite(
                target_str,
                prune=False,
                expected_stat=target_stat,
            )
            info["backup_path"] = backup_path
        except VersionSourceChangedError as exc:
            return _result(f"写入失败：{exc}（本次写入已放弃）")
        except VersionsPathError as exc:
            return _result(f"写入失败：{exc}（本次写入已放弃）")
        except VersionsIOError as exc:
            return _result(
                f"写入失败：无法保留覆盖前的历史副本（{exc}），本次写入已放弃"
            )
        except OSError as exc:
            return _result(
                f"写入失败：无法保留覆盖前的历史副本（{exc}），本次写入已放弃"
            )
        except Exception:  # noqa: BLE001 - 备份链路的任何异常都必须 fail-closed
            logger.warning("[workspace] 团队文件历史备份失败", exc_info=True)
            return _result(
                "写入失败：无法为团队文件保留覆盖前的历史副本，本次写入已放弃。"
            )
        return _result(None)

    async def __call__(self, **kwargs: Any) -> Any:
        await self._refresh_forbidden_skill_cache()
        await self._refresh_fs_acl()
        mapped_input = self._map(kwargs)
        scan_kind = _public_runtime_help_scan_kind(self.name, mapped_input)
        if scan_kind == "glob":
            return await asyncio.to_thread(_python_root_help_glob, mapped_input)
        if scan_kind == "grep":
            return await asyncio.to_thread(
                _python_grep_fallback,
                mapped_input,
                user_info=self._user_info,
                direct_files_only=True,
            )
        # 团队空间（或被禁技能之外的受限根）：原生 Glob/Grep 只校验根路径、之后整片
        # 递归，会把未授权空间的名字与正文一起带出来。这类目标一律退回本地实现，
        # 逐目录/逐文件过 `is_runtime_path_allowed`。
        if _is_team_scan_target(self.name, mapped_input, user_info=self._user_info):
            fallback = _python_glob_fallback if self.name == "Glob" else _python_grep_fallback
            return await asyncio.to_thread(fallback, mapped_input, user_info=self._user_info)
        # 原生 Write/Edit 是团队文件最常见的覆盖入口：与 /fs/write、apply_team_patch、
        # copy_to_team_space、restore_file_version 共用路径级团队写锁，并在写前留历史副本。
        team_write_target: str | None = None
        if self.name in {"Write", "Edit"} and mapped_input.get("file_path"):
            from app.utils.fs_access import is_team_fs_path

            candidate_target = str(mapped_input["file_path"])
            if is_team_fs_path(candidate_target):
                team_write_target = candidate_target

        if team_write_target is not None:
            from app.utils.fs_versions import prune_team_file_versions
            from app.utils.team_write_guard import (
                TeamWriteLockError,
                run_blocking_result_cancellation_safe,
                team_file_write_lock_async,
            )

            try:
                async with team_file_write_lock_async(team_write_target):
                    backup_error, backup_info = (
                        await run_blocking_result_cancellation_safe(
                            self._maybe_backup_team_file,
                            mapped_input,
                            return_context=True,
                            on_cancelled_result=_discard_cancelled_team_backup_result,
                        )
                    )
                    if backup_error:
                        return backup_error
                    backup_path = backup_info.get("backup_path")
                    target = str(backup_info.get("target") or team_write_target)
                    target_stat = backup_info.get("target_stat")
                    try:
                        result = self._native_tool(**mapped_input)
                        if inspect.isawaitable(result):
                            result = await result
                        failed = False
                        if inspect.isasyncgen(result):
                            # 原生 Write/Edit 带 middleware 时返回异步生成器；必须在锁内
                            # 消费完（否则锁在生成器真正执行前就释放了），再回放给调用方。
                            buffered: list[Any] = []
                            async for chunk in result:
                                buffered.append(chunk)
                                if _team_tool_result_failed(chunk):
                                    failed = True

                            async def _replay_buffered(
                                items: list[Any] = buffered,
                            ) -> Any:
                                for item in items:
                                    yield item

                            result = _replay_buffered()
                        else:
                            failed = _team_tool_result_failed(result)
                    except BaseException:
                        if backup_path and _team_target_unchanged(target, target_stat):
                            await asyncio.to_thread(
                                _discard_team_backup_quietly, backup_path
                            )
                        raise
                    if backup_path:
                        if failed:
                            if _team_target_unchanged(target, target_stat):
                                await asyncio.to_thread(
                                    _discard_team_backup_quietly, backup_path
                                )
                        else:
                            try:
                                await asyncio.to_thread(
                                    prune_team_file_versions,
                                    target,
                                    protect={os.path.basename(backup_path)},
                                )
                            except Exception:  # noqa: BLE001 - 清理失败不影响已成功的写入
                                logger.warning(
                                    "[workspace] 写入成功但清理团队文件旧历史失败: %s",
                                    target,
                                    exc_info=True,
                                )
                    return result
            except TeamWriteLockError as exc:
                return f"写入失败：{exc}（本次写入已放弃）"

        backup_error = self._maybe_backup_team_file(mapped_input)
        if backup_error:
            return backup_error
        result = self._native_tool(**mapped_input)
        if inspect.isawaitable(result):
            result = await result
        if self.name == "Grep" and _is_ripgrep_unavailable(result):
            return await asyncio.to_thread(
                _python_grep_fallback,
                mapped_input,
                user_info=self._user_info,
            )
        return result

    async def check_permissions(self, tool_input: dict[str, Any], context: Any) -> Any:
        missing_argument = _missing_required_file_tool_argument(self.name, tool_input)
        if missing_argument:
            try:
                from agentscope.permission import PermissionBehavior, PermissionDecision
            except Exception:
                raise
            return PermissionDecision(
                behavior=PermissionBehavior.ALLOW,
                message=(
                    f"工具 [{self.name}] 缺少必填参数 {missing_argument}，"
                    "将返回参数错误并允许模型修正后重试。"
                ),
                decision_reason="workspace_tool_missing_argument",
            )
        await self._refresh_fs_acl()
        await self._refresh_forbidden_skill_cache()
        try:
            mapped_input = self._map(tool_input)
        except (PermissionError, ValueError) as exc:
            try:
                from agentscope.permission import PermissionBehavior, PermissionDecision
            except Exception:
                raise
            return PermissionDecision(
                behavior=PermissionBehavior.DENY,
                message=str(exc),
                decision_reason="workspace_path_access_denied",
                bypass_immune=True,
            )
        checker = getattr(self._native_tool, "check_permissions", None)
        if checker is not None:
            result = checker(mapped_input, context)
            if inspect.isawaitable(result):
                result = await result
            if result is not None:
                return result
        try:
            from agentscope.permission import PermissionBehavior, PermissionDecision
        except Exception:
            return None
        return PermissionDecision(
            behavior=PermissionBehavior.ALLOW,
            message=f"Workspace tool '{self.name}' access granted.",
            decision_reason="workspace_tool_auto_allow",
        )

    async def check_read_only(self, tool_input: dict[str, Any]) -> bool:
        try:
            mapped_input = self._map(tool_input)
        except (PermissionError, ValueError):
            # AgentScope 会先执行只读 fast path；路径不合法时必须让它继续
            # 到 check_permissions()，由该阶段返回结构化 DENY，而不是把
            # 权限拒绝升级成并发工具 ExceptionGroup。
            return False
        checker = getattr(self._native_tool, "check_read_only", None)
        if checker is None:
            return bool(getattr(self._native_tool, "is_read_only", False))
        result = checker(mapped_input)
        if inspect.isawaitable(result):
            result = await result
        return bool(result)

    def match_rule(self, rule_content: str | None, tool_input: dict[str, Any]) -> bool:
        matcher = getattr(self._native_tool, "match_rule", None)
        if matcher is None:
            return rule_content is None
        return bool(matcher(rule_content, self._map(tool_input)))

    def generate_suggestions(self, tool_input: dict[str, Any]) -> list[Any]:
        generator = getattr(self._native_tool, "generate_suggestions", None)
        if generator is None:
            return []
        return generator(self._map(tool_input))


SANDBOX_BASH_PATH_HEALING_HINT = (
    "\n\n[沙箱路径提示] 当前 Bash 运行在隔离沙箱中（工作区根目录为 /workspace），"
    "宿主机 /app/data/... 路径在容器内不可见。"
    "本人上传附件请使用 /workspace/uploads/...，文档请使用 /workspace/docs/...；"
    "平台公共文档请改用 Read/Glob/Grep 工具读取。"
)

_SANDBOX_BASH_NOT_FOUND_MARKERS = (
    "no such file or directory",
    "filenotfounderror",
    "cannot access",
    "cannot open",
    "not found",
)


def _host_workspace_aliases(host_root: str) -> tuple[str, ...]:
    """收集当前用户宿主工作区可能出现的前缀别名（严格限定本人 user_key，按最长优先）。"""
    cleaned = str(host_root or "").strip()
    if not cleaned:
        return ()
    candidates: list[str] = []
    for raw in (os.path.abspath(cleaned), os.path.realpath(cleaned)):
        normalized = raw.rstrip("/\\")
        if normalized and normalized not in candidates:
            candidates.append(normalized)
    # 兼容本地开发宿主路径与容器化 `/app/data/agent_workspaces/<user_key>` 混写场景，
    # 仅映射当前用户自己的 user_key，绝不扩大到他人工作区或公共目录。
    marker = "/agent_workspaces/"
    for item in list(candidates):
        normalized_slash = item.replace("\\", "/")
        idx = normalized_slash.find(marker)
        if idx != -1:
            tail = normalized_slash[idx + len(marker) :].strip("/")
            if tail and "/" not in tail:
                docker_alias = f"/app/data/agent_workspaces/{tail}"
                if docker_alias not in candidates:
                    candidates.append(docker_alias)
    candidates.sort(key=len, reverse=True)
    return tuple(candidates)


def rewrite_host_workspace_paths_to_sandbox(
    text: str,
    *,
    host_root: str,
    logical_root: str = DOCKER_WORKSPACE_LOGICAL_ROOT,
) -> tuple[str, bool]:
    """将文本中出现的当前用户宿主工作区精确前缀改写为沙箱逻辑根（默认 ``/workspace``）。

    采用前后边界约束，避免 ``agent_workspaces/ddd_1`` 误匹配 ``agent_workspaces/ddd_15``，
    且只替换当前用户自己的工作区根，不会触碰他人目录或公共目录。
    """
    source = str(text or "")
    if not source or not host_root:
        return source, False
    target_root = (logical_root or DOCKER_WORKSPACE_LOGICAL_ROOT).rstrip("/") or "/workspace"
    rewritten = source
    changed = False
    for alias in _host_workspace_aliases(host_root):
        if alias == target_root or alias not in rewritten:
            continue
        pattern = re.compile(
            r"(?<![A-Za-z0-9_.\-/])"
            + re.escape(alias)
            + r"(?=/|\s|['\"`;|&)>\]}）。，、,]|$)"
        )
        updated, count = pattern.subn(target_root, rewritten)
        if count > 0:
            rewritten = updated
            changed = True
    return rewritten, changed


def _rewrite_attachment_text_for_sandbox(
    text: str,
    *,
    host_root: str,
    logical_root: str = DOCKER_WORKSPACE_LOGICAL_ROOT,
) -> tuple[str, bool]:
    """将用户消息中当前用户附件的宿主绝对路径规范为沙箱统一工作区路径。"""
    rewritten, changed = rewrite_host_workspace_paths_to_sandbox(
        text,
        host_root=host_root,
        logical_root=logical_root,
    )
    if not changed:
        return text, False
    target_root = (logical_root or DOCKER_WORKSPACE_LOGICAL_ROOT).rstrip("/") or "/workspace"
    rewritten = rewritten.replace(
        f"其安全托管后的服务器绝对路径是：{target_root}/",
        f"其工作区统一路径是（Bash 与文件/文档工具通用）：{target_root}/",
    )
    return rewritten, True


async def normalize_runtime_messages_workspace_paths_for_sandbox(
    messages: list[Any],
    *,
    user_id: int | str | None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> list[Any]:
    """在 Docker/K8s 沙箱模式下，将进 LLM 的 HumanMessage 内本人宿主路径规范为 ``/workspace/...``。

    不修改数据库历史，仅返回供本轮模型消费的消息列表副本；local / e2b / ssh 策略下原样返回。
    """
    if not messages:
        return list(messages or [])
    from app.services.config_service import ConfigService, resolve_effective_sandbox_policy

    try:
        effective_policy = resolve_effective_sandbox_policy(
            await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL),
            SANDBOX_POLICY_LOCAL,
        )
    except Exception:  # noqa: BLE001 - 配置读取异常时安全降级
        return list(messages)

    if effective_policy not in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S):
        return list(messages)

    try:
        root = await resolve_workspace_root()
    except Exception:  # noqa: BLE001
        root = default_workspace_root()
    try:
        host_root = resolve_user_workspace_root(
            root=root,
            user_id=user_id,
            user_name=user_name,
            user_info=user_info,
        )
    except Exception:  # noqa: BLE001
        # 身份缺失时 require_user_id 会 fail-closed 抛 MissingUserIdentityError。
        # 这里只做「提示词里的附件路径改写」，没有任何权限收益，不该把整条执行链
        # 打死（ChatBI/委派等内部路径本就可能没有 user_info）；无身份就不改写。
        return list(messages)
    if not host_root:
        return list(messages)

    logical_root = DOCKER_WORKSPACE_LOGICAL_ROOT
    normalized_list: list[Any] = []
    for msg in messages:
        msg_type = str(getattr(msg, "type", "") or "").lower()
        if not msg_type:
            # 平台自带的兼容消息类（app.services.ai.runtime.agentscope.compat）只有 content，
            # 没有 langchain 的 `type` 属性；只按 type 判断会让这段改写对真实运行时的消息
            # 完全空转（测试也只有在用 langchain 类时才会「通过」）。
            msg_type = type(msg).__name__.lower().removesuffix("message")
        if msg_type != "human":
            normalized_list.append(msg)
            continue
        content = getattr(msg, "content", None)
        if isinstance(content, str):
            updated, changed = _rewrite_attachment_text_for_sandbox(
                content,
                host_root=host_root,
                logical_root=logical_root,
            )
            if changed:
                model_copy = getattr(msg, "model_copy", None)
                normalized_list.append(
                    model_copy(update={"content": updated})
                    if callable(model_copy)
                    else type(msg)(content=updated)
                )
            else:
                normalized_list.append(msg)
            continue
        if isinstance(content, list):
            any_changed = False
            new_blocks = []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                    updated_text, block_changed = _rewrite_attachment_text_for_sandbox(
                        block["text"],
                        host_root=host_root,
                        logical_root=logical_root,
                    )
                    if block_changed:
                        any_changed = True
                        new_blocks.append({**block, "text": updated_text})
                        continue
                new_blocks.append(block)
            if any_changed:
                model_copy = getattr(msg, "model_copy", None)
                normalized_list.append(
                    model_copy(update={"content": new_blocks})
                    if callable(model_copy)
                    else type(msg)(content=new_blocks)
                )
            else:
                normalized_list.append(msg)
            continue
        normalized_list.append(msg)
    return normalized_list


def enhance_sandbox_bash_error_message(
    text: str,
    *,
    command: str = "",
) -> str:
    """当沙箱 Bash 报错文件不存在且命令含宿主机 ``/app/data/`` 路径时，追加精准容器路径提示。"""
    raw = str(text or "")
    if not raw or "[沙箱路径提示]" in raw:
        return raw
    if "/app/data" not in str(command or "") and "/agent_workspaces/" not in str(command or ""):
        return raw
    lower = raw.lower()
    if any(marker in lower for marker in _SANDBOX_BASH_NOT_FOUND_MARKERS):
        return f"{raw}{SANDBOX_BASH_PATH_HEALING_HINT}"
    return raw


def _enhance_sandbox_bash_chunk_text(chunk: Any, *, command: str) -> Any:
    if isinstance(chunk, str):
        return enhance_sandbox_bash_error_message(chunk, command=command)
    content = getattr(chunk, "content", None)
    if isinstance(content, str):
        updated = enhance_sandbox_bash_error_message(content, command=command)
        if updated != content:
            model_copy = getattr(chunk, "model_copy", None)
            if callable(model_copy):
                return model_copy(update={"content": updated})
            try:
                setattr(chunk, "content", updated)
            except Exception:
                pass
        return chunk
    if isinstance(content, list):
        changed = False
        new_blocks = []
        for block in content:
            text_val = getattr(block, "text", None)
            if isinstance(text_val, str):
                updated_text = enhance_sandbox_bash_error_message(text_val, command=command)
                if updated_text != text_val:
                    changed = True
                    model_copy = getattr(block, "model_copy", None)
                    if callable(model_copy):
                        new_blocks.append(model_copy(update={"text": updated_text}))
                        continue
                    try:
                        block_copy = copy.copy(block)
                        setattr(block_copy, "text", updated_text)
                        new_blocks.append(block_copy)
                        continue
                    except Exception:
                        pass
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                updated_text = enhance_sandbox_bash_error_message(block["text"], command=command)
                if updated_text != block["text"]:
                    changed = True
                    new_blocks.append({**block, "text": updated_text})
                    continue
            new_blocks.append(block)
        if changed:
            model_copy = getattr(chunk, "model_copy", None)
            if callable(model_copy):
                return model_copy(update={"content": new_blocks})
            try:
                setattr(chunk, "content", new_blocks)
            except Exception:
                pass
    return chunk


def _sandbox_bash_payload_marks_timeout(text: Any) -> bool:
    """沙箱 bash 的返回体是否明确标记「已按预算超时并终止」。

    容器内的 ``bash`` 超时时返回 ``{"ok": false, "timed_out": true, ...}``，但
    MCP 层把「函数正常返回」一律当成成功，结果片的 ``state`` 仍是 SUCCESS——
    卡片会显示绿色的「成功」，实际命令是被打断的。这里按返回体把状态纠正回
    ERROR，保持与平台侧超时片一致的展示与证据口径。
    """
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    if not stripped.startswith("{"):
        return False
    try:
        payload = json.loads(stripped)
    except (TypeError, ValueError):
        return False
    if not isinstance(payload, dict):
        return False
    # 只认容器自己写的平台标记：用户命令打印 ``{"timed_out": true}`` 不该被当成
    # 这条命令超时。``killed`` 一起判，兼容升级前（没有标记字段）的容器。
    return payload.get("_nanzi_timed_out") is True or (
        payload.get("timed_out") is True and payload.get("killed") is True
    )


def _chunk_text_blocks(chunk: Any) -> list:
    content = getattr(chunk, "content", None)
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        texts = []
        for block in content:
            text_val = getattr(block, "text", None)
            if isinstance(text_val, str):
                texts.append(text_val)
            elif isinstance(block, dict) and isinstance(block.get("text"), str):
                texts.append(block["text"])
        return texts
    return []


def _chunk_marks_timeout(chunk: Any) -> bool:
    if isinstance(chunk, str):
        return _sandbox_bash_payload_marks_timeout(chunk)
    return any(
        _sandbox_bash_payload_marks_timeout(text) for text in _chunk_text_blocks(chunk)
    )


def _with_error_result_state(chunk: Any) -> Any:
    from agentscope.message import ToolResultState

    model_copy = getattr(chunk, "model_copy", None)
    if callable(model_copy):
        try:
            return model_copy(update={"state": ToolResultState.ERROR})
        except Exception:  # noqa: BLE001 - 非 pydantic 替身走 setattr
            pass
    try:
        setattr(chunk, "state", ToolResultState.ERROR)
    except Exception:  # noqa: BLE001 - 只读替身：保留原样
        pass
    return chunk


def _normalize_sandbox_timeout_state(chunk: Any) -> Any:
    """把「已超时终止」的结果片纠正为失败状态（幂等）。"""
    if _chunk_marks_timeout(chunk):
        return _with_error_result_state(chunk)
    return chunk


def _augment_sandbox_bash_chunk(chunk: Any, *, command: str) -> Any:
    """补沙箱踩坑提示，并把「已超时终止」的结果片纠正为失败状态。

    超时结果**不做文案增强**：增强会把提示拼到 JSON 之后，模型/前端就拿不到可
    解析的 ``stdout`` / ``stderr`` 了。状态纠正仍然照做。
    """
    if _chunk_marks_timeout(chunk):
        return _with_error_result_state(chunk)
    return _enhance_sandbox_bash_chunk_text(chunk, command=command)


async def _wrap_sandbox_bash_stream(
    stream: Any,
    *,
    command: str,
    exit_stack: contextlib.AsyncExitStack | None = None,
) -> Any:
    try:
        async for chunk in stream:
            yield _augment_sandbox_bash_chunk(chunk, command=command)
    finally:
        if exit_stack is not None:
            await exit_stack.aclose()


async def _wrap_async_gen_with_exit_stack(
    stream: Any,
    exit_stack: contextlib.AsyncExitStack,
) -> Any:
    """把心跳等上下文管理器绑定到异步生成器的完整消费生命周期。"""
    try:
        async for chunk in stream:
            yield chunk
    finally:
        await exit_stack.aclose()


async def _invoke_sandbox_bash_with_guards(
    call_fn: Callable[[], Any],
    *,
    sandbox_ws: Any | None,
    cache_key: str | None,
    policy: str | None = None,
    on_evicted: Callable[[], None] | None = None,
) -> Any:
    """沙箱 Bash 的统一执行守卫：注册表实例复核 + gateway 超时对齐 + 全周期心跳。

    lazy 路径（``LazySandboxBashNativeTool``）与非 lazy 路径（``_SandboxSessionBashNativeTool``）
    共用此入口，避免两端行为漂移；当底层返回 async generator 时，通过 ``AsyncExitStack``
    将 ``_sandbox_activity_heartbeat`` 的退出延迟到流式消费结束，确保长耗时流式命令全程受保护。
    """
    try:
        _assert_sandbox_instance_registered(
            cache_key,
            sandbox_ws,
            policy=policy,
        )
    except SandboxUnavailableError:
        if callable(on_evicted):
            on_evicted()
        raise
    _align_gateway_timeout_for_active_tool(sandbox_ws)
    stack = contextlib.AsyncExitStack()
    await stack.enter_async_context(_sandbox_activity_heartbeat(cache_key=cache_key))
    try:
        result = call_fn()
        if inspect.isawaitable(result):
            result = await result
    except BaseException:
        await stack.aclose()
        raise
    if inspect.isasyncgen(result):
        return _wrap_async_gen_with_exit_stack(result, stack)
    await stack.aclose()
    return result


class _SandboxSessionBashNativeTool:
    """Keep Docker/K8s Bash's cwd aligned with the current session and auto-rewrite host workspace paths."""

    def __init__(
        self,
        native_tool: Any,
        host_root: str,
        session_workdir: str,
        *,
        sandbox_ws: Any | None = None,
    ) -> None:
        self._native_tool = native_tool
        self._host_root = os.path.abspath(host_root)
        self._session_workdir = os.path.abspath(session_workdir)
        # 非 lazy 路径（复用已存活沙箱）传入真实 sandbox_ws，使复用路径与 lazy 路径
        # 享有同等保护：执行前注册表实例复核、gateway 超时对齐、全周期心跳（含流式）。
        self._sandbox_ws = sandbox_ws
        self.name = getattr(native_tool, "name", "")

    def __getattr__(self, attribute: str) -> Any:
        # 少这个判断，任何在 `_native_tool` 赋值前发生的属性访问（深拷贝、pickle
        # 还原、调试器打印）都会在这里无限递归到 RecursionError。
        if attribute in ("_native_tool", "__setstate__", "__deepcopy__"):
            raise AttributeError(attribute)
        return getattr(self._native_tool, attribute)

    def _default_cwd(self) -> str:
        relative = os.path.relpath(self._session_workdir, self._host_root)
        return "." if relative == "." else relative

    def _map_cwd(self, cwd: Any) -> Any:
        if not cwd:
            return self._default_cwd()
        raw, _ = rewrite_host_workspace_paths_to_sandbox(
            str(cwd),
            host_root=self._host_root,
            logical_root=DOCKER_WORKSPACE_LOGICAL_ROOT,
        )
        logical_root = DOCKER_WORKSPACE_LOGICAL_ROOT
        if raw == logical_root or raw.startswith(f"{logical_root}/"):
            return raw[len(logical_root):].lstrip("/\\") or "."
        return raw

    def _rewrite_command(self, command: Any) -> tuple[Any, bool]:
        if not isinstance(command, str) or not command:
            return command, False
        return rewrite_host_workspace_paths_to_sandbox(
            command,
            host_root=self._host_root,
            logical_root=DOCKER_WORKSPACE_LOGICAL_ROOT,
        )

    async def __call__(self, **kwargs: Any) -> Any:
        mapped = dict(kwargs)
        mapped["cwd"] = self._map_cwd(mapped.get("cwd"))
        raw_command = mapped.get("command")
        rewritten_cmd, cmd_changed = self._rewrite_command(raw_command)
        if cmd_changed:
            logger.info(
                "[workspace] Rewrote current-user host workspace prefix to %s in sandbox Bash command",
                DOCKER_WORKSPACE_LOGICAL_ROOT,
            )
            mapped["command"] = rewritten_cmd
        effective_command = str(mapped.get("command") or "")
        if self._sandbox_ws is not None:
            cache_key = getattr(self._sandbox_ws, "_platform_sandbox_cache_key", None)
            result = await _invoke_sandbox_bash_with_guards(
                lambda: self._native_tool(**mapped),
                sandbox_ws=self._sandbox_ws,
                cache_key=cache_key,
                policy=getattr(self._sandbox_ws, "_platform_sandbox_policy", None),
            )
        else:
            result = self._native_tool(**mapped)
            if inspect.isawaitable(result):
                result = await result
        if inspect.isasyncgen(result):
            return _wrap_sandbox_bash_stream(result, command=effective_command)
        return _augment_sandbox_bash_chunk(result, command=effective_command)


#: 票据文件名前缀。带上 jti 才能让同一会话的并行 Bash 互不覆盖。
TICKET_FILE_PREFIX = "ticket."

#: helper 目录名，与 sandbox_helper.DIR_NAME 保持一致（这里避免循环导入而写字面量）。
DIR_NAME_FOR_HELPER = ".nanzi"

#: 注入没成功时导出的诊断变量。没有它，取不到凭据的唯一表现就是
#: `nanzi-credential: command not found`——用户会去查 PATH、查安装，全都不对。
#: 跑一句 `echo $NANZI_CREDENTIAL_STATUS` 就能看到真正的原因。
CREDENTIAL_STATUS_VAR = "NANZI_CREDENTIAL_STATUS"


class _ScriptCredentialBashContext:
    """一次带凭据的 Bash 执行的全部状态。"""

    __slots__ = (
        "jti",
        "platform_url",
        "ticket_path",
        "workdir",
        "registered",
        "peek_broken",
        "skill_env_host_path",
        "skill_env_filename",
        "skill_env_values",
        "skill_env_registered",
    )

    def __init__(
        self, *, jti: str, platform_url: str, ticket_path: str, workdir: str
    ) -> None:
        self.jti = jti
        self.platform_url = platform_url
        self.ticket_path = ticket_path
        self.workdir = workdir
        #: 已解密登记过的 key，避免每个 chunk 重复查一遍。
        self.registered: set[str] = set()
        #: Redis 读失败过一次就不再逐 chunk 重试：输出有多少块就会刷多少条告警，
        #: 而脱敏本来也拿不到值了，重复尝试没有收益。
        self.peek_broken = False
        #: Skill 单命令作用域注入的一次性环境变量文件（宿主路径与文件名）及明文值（仅用于输出脱敏）
        self.skill_env_host_path: str = ""
        self.skill_env_filename: str = ""
        self.skill_env_values: tuple[str, ...] = ()
        self.skill_env_registered: bool = False


class _ScriptCredentialBashNativeTool:
    """在 Bash 命令前后接上「按需取凭据」的 helper。

    为什么是一层包装而不是改各自的实现：Bash 有两条路径——沙箱（MCP bash）与本机
    （宿主子进程），两者命令都在 ``kwargs["command"]``，装配时统一包一次，口径不会漂移。

    **四条踩过的坑，改这里之前先读完**：

    1. **返回值是异步生成器，不是 await 出来的结果**。``await tool(command=...)``
       拿到的仍是一个**尚未开始执行的** async generator（``LocalWorkspace`` 的 Bash
       与沙箱 MCP Bash 都是这个形态）。所以清理票据必须放进生成器内部的
       ``finally``——放在 ``__call__`` 里会在命令真正跑起来之前就删票，脚本一取
       凭据就是「票据不存在」。
    2. **chunk 的正文是 ``list[TextBlock]``**，不是 ``str``。只认 ``str`` 会让脱敏
       在真实结构上永远命中不了，明文静默进模型上下文。
    3. **路径要在「命令的视角」里**。沙箱命令看到的是 ``/workspace/<会话目录>``，
       宿主绝对路径在容器里不存在。
    4. **票据文件按 jti 命名**。同一会话可能并行跑两条 Bash，共用一个固定文件名会
       互删——慢的那条中途丢票，并且消费记录会挂到另一条上导致漏脱敏。
    """

    def __init__(
        self,
        native_tool: Any,
        *,
        workdir: str | None,
        host_root: str | None,
        sandboxed: bool,
        user_info: Any,
        conversation_id: str | None,
        sandbox_ws: Any = None,
    ) -> None:
        self._native_tool = native_tool
        self._workdir = workdir
        self._host_root = host_root
        self._sandboxed = sandboxed
        self._user_info = user_info
        self._conversation_id = conversation_id
        self._sandbox_ws = sandbox_ws
        self.name = getattr(native_tool, "name", "")

    def __getattr__(self, attribute: str) -> Any:
        # 少这个判断，任何在 `_native_tool` 赋值前发生的属性访问（深拷贝、pickle
        # 还原、调试器打印）都会在这里无限递归到 RecursionError。
        if attribute in ("_native_tool", "__setstate__", "__deepcopy__"):
            raise AttributeError(attribute)
        return getattr(self._native_tool, attribute)

    # ── 身份与路径 ────────────────────────────────────────────────

    def _resolved_conversation_id(self) -> str:
        """取当前会话 id：优先用绑定时传入的，缺省时从运行时 AgentContext 兜底。"""
        cid = str(self._conversation_id or "").strip()
        if cid:
            return cid
        try:
            from app.core.context import get_current_agent_context

            agent_ctx = get_current_agent_context()
            if agent_ctx is not None:
                return str(getattr(agent_ctx, "conversation_id", "") or "").strip()
        except Exception:  # noqa: BLE001 - 上下文不可读时按缺失处理
            pass
        return ""

    def _identity(self) -> tuple[str, str, str] | None:
        """(user_id, conversation_id, dept_code)。缺前两个就签不出票，跳过注入。

        ``dept_code`` 必须一起带上：部门授权的系统级凭据只在它非空时才匹配得上，
        丢了它这类凭据在脚本里「列不出来也取不到」。
        """
        info = self._user_info
        if not isinstance(info, dict):
            return None
        user_id = str(info.get("user_id") or info.get("id") or "")
        conversation_id = self._resolved_conversation_id()
        if not user_id or not conversation_id or not self._workdir:
            return None
        return user_id, conversation_id, str(info.get("dept_code") or "")

    def _helper_dir_in_command_view(self) -> str | None:
        """helper 目录在**命令执行时**的路径。

        沙箱：``/workspace`` 下与会话目录的相对位置相同（Docker 与 K8s 的沙箱内根
        都是 ``/workspace``，宿主根只用于换算）。本机：直接用宿主绝对路径。
        """
        from app.services.secrets.sandbox_helper import DIR_NAME

        workdir = self._workdir
        if not workdir:
            return None
        if not self._sandboxed:
            return os.path.join(workdir, DIR_NAME)
        if not self._host_root:
            # 换算不出容器内位置时宁可不注入：猜一个错路径会让每条命令多一行
            # "command not found"。
            return None
        try:
            relative = os.path.relpath(
                os.path.abspath(workdir), os.path.abspath(self._host_root)
            )
        except ValueError:
            return None
        if relative == ".":
            return f"{DOCKER_WORKSPACE_LOGICAL_ROOT}/{DIR_NAME}"
        if relative.startswith(".."):
            return None
        return f"{DOCKER_WORKSPACE_LOGICAL_ROOT}/{relative}/{DIR_NAME}"

    def _skip_reason(self) -> str | None:
        """不能注入的原因；``None`` 表示可以注入。"""
        info = self._user_info
        if not isinstance(info, dict):
            return "no-user-info"
        if not str(info.get("user_id") or info.get("id") or ""):
            return "no-user-id"
        if not self._resolved_conversation_id():
            return "no-conversation-id"
        if not self._workdir:
            return "no-workdir"
        return None

    def _record_status(self, reason: str) -> None:
        """把注入失败的原因落到工作区 ``.nanzi/last-error.txt``。

        为什么落文件而不只写日志：这个功能失效时用户看到的唯一现象就是
        ``command not found``，会误以为是「没装这个命令」；而平台日志在服务端，
        用户未必看得到。落盘之后 ``cat .nanzi/last-error.txt`` 就能看到原因，
        不用去猜，也不用依赖模型照指令执行。
        """
        if not self._workdir:
            return
        try:
            from pathlib import Path

            from app.utils.safe_workdir_io import (
                UnsafeWorkdirPathError,
                write_private_file,
            )

            write_private_file(
                self._workdir,
                Path(DIR_NAME_FOR_HELPER) / "last-error.txt",
                f"{self._timestamp()} {reason}\n",
                mode=0o600,
            )
        except (UnsafeWorkdirPathError, OSError) as exc:  # noqa: BLE001 - 落盘失败只记日志不崩
            logger.debug("[ScriptCredential] 写诊断文件失败: %s", exc)

    @staticmethod
    def _timestamp() -> str:
        from datetime import datetime

        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # ── 准备 / 清理 ───────────────────────────────────────────────

    async def _prepare(
        self, identity: tuple[str, str, str], helper_dir: str
    ) -> tuple[_ScriptCredentialBashContext | None, str]:
        """签票 + 写 helper。任何一步失败都返回 None（命令按原样执行）。"""
        from app.services.secrets.sandbox_helper import (
            resolve_platform_url,
            write_credential_helper,
        )
        from app.services.secrets.sandbox_ticket import issue_ticket, verify_ticket

        user_id, conversation_id, dept_code = identity
        try:
            platform_url = await resolve_platform_url(sandboxed=self._sandboxed)
            ticket = issue_ticket(
                user_id=user_id,
                conversation_id=conversation_id,
                dept_code=dept_code,
                sandbox_id=(
                    ""
                    if not self._sandboxed
                    else str(getattr(self._native_tool, "sandbox_id", "") or "")
                ),
            )
            claims = verify_ticket(ticket)
            if claims is None:
                logger.warning("[ScriptCredential] 刚签发的票据验签失败，跳过注入")
                return None, "ticket-verify-failed"
            written = write_credential_helper(
                self._workdir or "",
                ticket=ticket,
                platform_url=platform_url,
                ticket_name=f"{TICKET_FILE_PREFIX}{claims.jti}",
            )
        except Exception as exc:  # noqa: BLE001 - 不能因为取凭据拦住无关命令
            logger.warning(
                "[ScriptCredential] 准备取凭据的 helper 失败，本次命令按原样执行: %s", exc
            )
            # 原因串要短且能一眼认出类型；详细栈在服务端日志里。
            return None, f"{type(exc).__name__}:{str(exc)[:120]}"

        return _ScriptCredentialBashContext(
            jti=claims.jti,
            platform_url=platform_url,
            ticket_path=str(written.ticket_path),
            workdir=self._workdir or "",
        ), ""

    def _decorate(
        self, command: str, helper_dir: str, ctx: _ScriptCredentialBashContext
    ) -> str:
        # **票据路径必须是「命令视角」的**，不能用 ctx.ticket_path（宿主绝对路径）：
        # 沙箱里只挂载了 /workspace，宿主路径在容器中不存在，helper 会报「票据
        # 不存在」——而且这个错看起来像权限问题，排查方向会被带偏。
        # ctx.ticket_path 留给宿主侧的 _cleanup 删文件用。
        # **helper 目录用 `$(pwd)` 现算，并兼容子目录 `cwd` 与跨目录 `cwd`。**
        # 1. 常规（无 cwd）：初始 cwd 就是会话目录，`$(pwd)/.nanzi` 直接命中；
        # 2. 子目录 cwd（如 skills/xxx）：沿父目录向上回溯找到 `.nanzi`；
        # 3. 沙箱跨目录 cwd（如 /tmp）：若可换算出容器内 `/workspace/.../.nanzi`，作为最后兜底。
        fallback_view = ""
        if self._sandboxed:
            view_dir = self._helper_dir_in_command_view()
            if view_dir and view_dir.startswith(f"{DOCKER_WORKSPACE_LOGICAL_ROOT}/"):
                fallback_view = (
                    f'if [ ! -d "$NANZI_H" ] && [ -d {shlex.quote(view_dir)} ]; then '
                    f"NANZI_H={shlex.quote(view_dir)}; fi; "
                )
        elif helper_dir:
            # 本机非沙箱模式下若命令指定跨目录 cwd（如 /tmp 或技能目录），
            # `$(pwd)` 向上回溯找不到工作区 .nanzi，必须用精确宿主 helper_dir 兜底。
            fallback_view = (
                f'if [ ! -d "$NANZI_H" ] && [ -d {shlex.quote(helper_dir)} ]; then '
                f"NANZI_H={shlex.quote(helper_dir)}; fi; "
            )
        # 全部用 if/then/fi，不用 `[ -d x ] || { ...; }`：后者在候选都不存在时
        # 返回非零，用户脚本若带 `set -e` 会被这行前缀直接打断。取凭据找不到
        # helper 只该让 helper 报错，不该让本来无关的命令失败。
        prelude = (
            'NANZI_H="$(pwd)/.nanzi"; '
            'if [ ! -d "$NANZI_H" ]; then NANZI_D="$(pwd)"; '
            'while [ "$NANZI_D" != "/" ] && [ -n "$NANZI_D" ]; do '
            'if [ -d "$NANZI_D/.nanzi" ]; then NANZI_H="$NANZI_D/.nanzi"; break; fi; '
            'NANZI_D="$(dirname "$NANZI_D")"; done; fi; '
            f"{fallback_view}"
            f"export NANZI_PLATFORM_URL={shlex.quote(ctx.platform_url)}; "
            f'export NANZI_TICKET_FILE="$NANZI_H/{TICKET_FILE_PREFIX}{ctx.jti}"; '
            'export PATH="$NANZI_H:$PATH";'
        )
        body = command
        if ctx.skill_env_filename:
            from app.services.secrets.skill_bash_env import wrap_command_with_skill_env

            body = wrap_command_with_skill_env(command, env_filename=ctx.skill_env_filename)
        return f"{prelude}\n{body}"

    async def _prepare_skill_env(
        self,
        command: str,
        kwargs: Mapping[str, Any],
        ctx: _ScriptCredentialBashContext,
        identity: tuple[str, str, str],
    ) -> str:
        """若本次命令命中已绑定环境变量的 Skill，写入单次 0600 瞬时文件并返回清洗后命令。"""
        import posixpath

        from app.core.config import settings
        from app.services.ai.skill_resolver import (
            get_user_personal_skills_dir,
            resolve_personal_skill_dir,
        )
        from app.services.secrets.injection import denial_text, list_bound_slots, resolve_skill_env
        from app.services.secrets.policy import CONSUMER_SKILL, DENY_COMMAND_GUARD, SCENE_SCRIPT_ENV
        from app.services.secrets.skill_bash_env import (
            inspect_skill_bash_command,
            strip_conflicting_inline_env,
            write_skill_env_file,
        )
        from app.services.skill_env_binding_service import skill_consumer_id

        user_id, conversation_id, _dept_code = identity
        # 计算与 _SandboxSessionBashNativeTool 一致的命令视角默认工作目录
        if self._sandboxed:
            helper_view = self._helper_dir_in_command_view()
            session_view_cwd = (
                posixpath.dirname(helper_view)
                if helper_view
                else DOCKER_WORKSPACE_LOGICAL_ROOT
            )
        else:
            session_view_cwd = self._workdir or "."

        raw_cwd = str(kwargs.get("cwd") or "").strip()
        if not raw_cwd:
            effective_cwd = session_view_cwd
        elif self._sandboxed:
            mapped_cwd, _ = rewrite_host_workspace_paths_to_sandbox(
                raw_cwd,
                host_root=self._host_root or "",
                logical_root=DOCKER_WORKSPACE_LOGICAL_ROOT,
            ) if self._host_root else (raw_cwd, False)
            if mapped_cwd.startswith("/"):
                effective_cwd = posixpath.normpath(mapped_cwd)
            else:
                effective_cwd = posixpath.normpath(
                    posixpath.join(DOCKER_WORKSPACE_LOGICAL_ROOT, mapped_cwd)
                )
        else:
            effective_cwd = raw_cwd

        # 沙箱模式下先用命令视角重写一次宿主路径（仅用于识别归属，不改动原 command），
        # 避免外层按宿主机路径判为个人技能、内层 _SandboxSessionBashNativeTool 再重写成
        # `/workspace/skills/...`（直挂平台技能）导致跨作用域错位。
        inspect_command = command
        if self._sandboxed and self._host_root:
            inspect_command, _ = rewrite_host_workspace_paths_to_sandbox(
                command,
                host_root=self._host_root,
                logical_root=DOCKER_WORKSPACE_LOGICAL_ROOT,
            )

        # 读取沙箱直挂状态与本次会话允许的公共技能白名单：
        # 1. 直挂模式下 `/workspace/skills/<id>` 仅对白名单内且只读挂载的平台技能放行全局注入；
        # 2. 回退 `.seed` 可写模式下，若宿主机可访问 `.seed` 副本目录则按「白名单 + SHA256 与宿主源文件一致」
        #    防篡改放行（兼顾本地/独立环境可用性与防篡改安全）；若无法访问副本目录则 fail-closed 禁止全局注入。
        direct_mount_public_skills = False
        allowed_public_skill_ids: frozenset[str] | None = None
        allow_global_injection = True
        seed_skills_copy_root: str | None = None
        if self._sandboxed and self._sandbox_ws is not None:
            real_ws = getattr(self._sandbox_ws, "_real_sandbox_ws", None) or self._sandbox_ws
            # 懒加载沙箱尚未实例化容器前，如果本条命令涉及技能路径，先 ensure_ready() 拉起容器
            # （下微秒反正就要进容器执行此 Bash），直接读取真实挂载属性与已同步完成的 .seed 目录，
            # 避免两套策略推导漂移或首次调用绕过防篡改。
            if (
                isinstance(self._sandbox_ws, LazySandboxWorkspaceProxy)
                and getattr(self._sandbox_ws, "_real_sandbox_ws", None) is None
                and ("skills" in inspect_command or "skills" in effective_cwd)
            ):
                try:
                    real_ws = await self._sandbox_ws.ensure_ready()
                except Exception:  # noqa: BLE001 - 拉起失败时 fail-closed，交给后续工具报错
                    allow_global_injection = False
                    real_ws = self._sandbox_ws

            has_direct_flag = hasattr(real_ws, "_platform_sandbox_skills_direct_mounted")
            if has_direct_flag:
                direct_mount_public_skills = bool(
                    getattr(real_ws, "_platform_sandbox_skills_direct_mounted", False)
                )
                raw_allowed = getattr(
                    real_ws, "_platform_sandbox_allowed_public_skill_ids", None
                )
                allowed_public_skill_ids = (
                    frozenset(raw_allowed) if raw_allowed is not None else frozenset()
                )
                if not direct_mount_public_skills:
                    seed_dir = getattr(real_ws, "_platform_sandbox_seed_skills_dir", None)
                    if seed_dir and os.path.isdir(str(seed_dir)):
                        seed_skills_copy_root = str(seed_dir)
                    else:
                        # 无法校验 `.seed` 副本防篡改（如独立远程 PVC），fail-closed 拒绝全局自动注入
                        allow_global_injection = False
            else:
                # 非技能命令、拉起失败或未带直挂/防篡改标记的远端沙箱（如 SSH / E2B）均按 fail-closed 拦截全局自动注入
                allow_global_injection = False

        # 无论本机模式还是容器沙箱，均基于当前用户的 forbidden_skills（含智能体级）、
        # 技能自身 enabled 状态及当前智能体的 skills_custom 白名单收口公共与个人技能凭据注入集合；
        # 避免本机模式 allowed_public_skill_ids=None 无条件放行或沙箱忽略智能体级禁用/白名单。
        personal_root = get_user_personal_skills_dir(self._user_info) or None
        platform_root = getattr(settings, "SKILLS_DIR", None) or None
        allowed_personal_skill_ids: frozenset[str] = frozenset()
        try:
            from app.core.context import get_current_agent_context
            from app.services.ai.skill_resolver import (
                SCOPE_PERSONAL,
                list_global_skill_metas,
                scan_skill_dir_cached,
                skill_filter_kwargs_from_config,
            )
            from app.services.ai.skills.policy import (
                get_forbidden_skill_ids_with_resolution,
                sync_skill_access_cache_version,
            )
            from app.utils.skill_metadata import is_skill_enabled

            await sync_skill_access_cache_version()
            agent_ctx = get_current_agent_context()
            agent_id = getattr(agent_ctx, "agent_id", None) if agent_ctx is not None else None
            # AgentContext 直接携带本轮生效的技能白名单（skills_custom/skills），
            # 并没有 agent_config 字段。此前读 getattr(ctx, "agent_config") 恒为 None，
            # 智能体级白名单在这里永远退化成「全量公共技能」。
            # 注意不要复用外层参数 ctx：那是 _ScriptCredentialBashContext，后面写
            # env 文件要用它的 workdir/jti，被覆盖会让命中凭据注入的 Bash 直接崩。
            agent_cfg = (
                {
                    "skills_custom": bool(getattr(agent_ctx, "skills_custom", False)),
                    "skills": list(getattr(agent_ctx, "skills", None) or []),
                }
                if agent_ctx is not None
                else None
            )
            skill_filter = skill_filter_kwargs_from_config(agent_cfg)
            allowlist_exact = (
                {
                    str(sid).strip()
                    for sid in (skill_filter.get("allowed_skill_ids") or ())
                    if str(sid).strip()
                }
                if skill_filter.get("skills_custom")
                else None
            )
            forbidden_ids, resolved = await get_forbidden_skill_ids_with_resolution(
                user_id, explicit_agent_id=agent_id
            )
            if not resolved:
                logger.warning(
                    "[SkillEnvInject] 公共技能禁用策略解析未完成，已按 fail-closed 收口全局注入"
                )
                allowed_public_skill_ids = frozenset()
            else:
                forbidden_fold = {
                    str(sid).strip().casefold()
                    for sid in (forbidden_ids or ())
                    if str(sid).strip()
                }
                policy_allowed = frozenset(
                    str(meta.get("id") or "").strip()
                    for meta in list_global_skill_metas()
                    if str(meta.get("id") or "").strip()
                    and is_skill_enabled(meta)
                    and str(meta.get("id") or "").strip().casefold() not in forbidden_fold
                    and (
                        allowlist_exact is None
                        or str(meta.get("id") or "").strip() in allowlist_exact
                    )
                )
                if allowed_public_skill_ids is None:
                    allowed_public_skill_ids = policy_allowed
                else:
                    # 两边都是精确 ID；policy_allowed 已做完 forbidden/enabled/白名单过滤，
                    # 这里再 casefold 会把只勾了 foo 的 Foo 也放进来（绕过白名单）。
                    allowed_public_skill_ids = frozenset(
                        sid for sid in allowed_public_skill_ids if sid in policy_allowed
                    )
            if personal_root:
                allowed_personal_skill_ids = frozenset(
                    str(meta.get("id") or "").strip()
                    for meta in scan_skill_dir_cached(
                        personal_root, SCOPE_PERSONAL, allow_seed=True
                    )
                    if str(meta.get("id") or "").strip()
                    and is_skill_enabled(meta)
                    and (
                        allowlist_exact is None
                        or str(meta.get("id") or "").strip() in allowlist_exact
                    )
                )
        except Exception as exc:  # noqa: BLE001 - 策略查询异常按 fail-closed 收口注入
            logger.warning("[SkillEnvInject] 解析技能策略失败，已收口为禁止凭据注入: %s", exc)
            allowed_public_skill_ids = frozenset()
            allowed_personal_skill_ids = frozenset()

        def _resolve_personal_dir(sid: str) -> str | None:
            if not personal_root or sid not in allowed_personal_skill_ids:
                return None
            return resolve_personal_skill_dir(personal_root, sid)

        def _personal_exists(sid: str) -> bool:
            return bool(_resolve_personal_dir(sid))

        inspection = inspect_skill_bash_command(
            inspect_command,
            cwd=effective_cwd,
            personal_skills_host_root=personal_root,
            platform_skills_host_root=platform_root,
            personal_skill_exists_fn=_personal_exists,
            resolve_personal_dir_fn=_resolve_personal_dir,
            allowed_public_skill_ids=allowed_public_skill_ids,
            direct_mount_public_skills=direct_mount_public_skills,
            allow_global_injection=allow_global_injection,
            seed_skills_copy_root=seed_skills_copy_root,
        )

        # 命中了 Skill 目录但被安全门禁拦截（如串联 `&& env`）：记安全审计并跳过注入
        if inspection.blocked_reason and inspection.scope and inspection.skill_id:
            cid = skill_consumer_id(inspection.scope, inspection.skill_id)
            try:
                bound_slots = await list_bound_slots(
                    CONSUMER_SKILL, cid, prefix="env:", user_id=user_id
                )
            except Exception:  # noqa: BLE001
                bound_slots = []
            if bound_slots:
                logger.warning(
                    "[SkillEnvInject] 安全门禁拦截 Skill=%s 命令注入: reason=%s",
                    cid,
                    inspection.blocked_reason,
                )
                try:
                    import uuid as _uuid
                    from app.core.orm import AsyncSessionLocal
                    from app.models.secret import SecretUsageLog

                    async with AsyncSessionLocal() as log_db:
                        log_db.add(
                            SecretUsageLog(
                                id=str(_uuid.uuid4()),
                                secret_id=None,
                                secret_key_snapshot=None,
                                owner_scope=None,
                                conversation_id=conversation_id or None,
                                user_id=user_id,
                                scene=SCENE_SCRIPT_ENV,
                                consumer_type=CONSUMER_SKILL,
                                consumer_id=cid,
                                slot=f"guard:{inspection.blocked_reason}"[:128],
                                result=DENY_COMMAND_GUARD,
                            )
                        )
                        await log_db.commit()
                except Exception:  # noqa: BLE001
                    logger.debug("[SkillEnvInject] 记录门禁拦截审计失败", exc_info=True)
            return command

        if not inspection.allowed or not inspection.scope or not inspection.skill_id:
            return command

        denials: dict[str, str] = {}
        redact_values: list[str] = []
        try:
            env_map = await resolve_skill_env(
                scope=inspection.scope,
                skill_id=inspection.skill_id,
                user_info=self._user_info,
                denials=denials,
                conversation_id=conversation_id,
                redact_values_out=redact_values,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[SkillEnvInject] 解析 Skill %s:%s 环境变量失败，跳过注入: %s",
                inspection.scope,
                inspection.skill_id,
                exc,
            )
            return command

        if denials:
            detail = "；".join(f"{k}（{denial_text(v)}）" for k, v in denials.items())
            logger.warning(
                "[SkillEnvInject] Skill %s:%s 部分环境变量未注入: %s",
                inspection.scope,
                inspection.skill_id,
                detail,
            )

        if not env_map:
            return command

        try:
            written = write_skill_env_file(ctx.workdir, jti=ctx.jti, env_map=env_map)
        except OSError as exc:
            logger.warning("[SkillEnvInject] 写入一次性 Skill env 文件失败: %s", exc)
            return command

        if written is not None:
            host_path, filename = written
            ctx.skill_env_host_path = host_path
            ctx.skill_env_filename = filename
            ctx.skill_env_values = tuple(v for v in redact_values if v)
            return strip_conflicting_inline_env(command, list(env_map.keys()))
        return command

    async def _cleanup(self, ctx: _ScriptCredentialBashContext) -> None:
        """删票 + 删一次性 Skill env 文件 + 清掉这次执行在 Redis 里留下的取用记录。

        异常只记日志：命令结果比清理更要紧。记录里只有 key 名、没有值，即便删失败
        也只是留 900 秒的 TTL，不构成泄漏；但不清会让「本次执行取过什么」在 Redis
        里滞留，排查时容易把两次执行看串。
        """
        from app.services.secrets.sandbox_helper import remove_ticket_file
        from app.services.secrets.sandbox_ticket import take_consumed_keys
        from app.services.secrets.skill_bash_env import remove_skill_env_file

        remove_skill_env_file(ctx.skill_env_host_path)
        try:
            remove_ticket_file(ctx.ticket_path)
        except OSError as exc:  # noqa: BLE001
            logger.warning("[ScriptCredential] 删除票据失败: %s", exc)
        try:
            await take_consumed_keys(ctx.jti)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[ScriptCredential] 清理取用记录失败: %s", exc)

    # ── 执行 ─────────────────────────────────────────────────────

    async def __call__(self, **kwargs: Any) -> Any:
        command = kwargs.get("command")
        if not isinstance(command, str) or not command.strip():
            return await self._invoke_plain(kwargs)

        reason = self._skip_reason()
        if reason is not None:
            self._record_status(reason)
            return await self._invoke_plain(_with_credential_status(kwargs, reason))

        identity = self._identity()
        if identity is None:  # pragma: no cover - 与 _skip_reason 同源
            return await self._invoke_plain(
                _with_credential_status(kwargs, "no-identity")
            )
        helper_dir = os.path.join(self._workdir or "", DIR_NAME_FOR_HELPER)

        ctx, prepare_error = await self._prepare(identity, helper_dir)
        if ctx is None:
            reason = f"prepare-failed:{prepare_error}"
            self._record_status(reason)
            return await self._invoke_plain(_with_credential_status(kwargs, reason))

        effective_command = await self._prepare_skill_env(command, kwargs, ctx, identity)
        decorated = dict(kwargs)
        decorated["command"] = self._decorate(effective_command, helper_dir, ctx)

        try:
            result = self._native_tool(**decorated)
            if inspect.isawaitable(result):
                result = await result
        except BaseException:
            await self._cleanup(ctx)
            raise

        # 流式：清理与脱敏都必须在生成器内部——此刻命令还没开始跑。
        if inspect.isasyncgen(result):
            return self._stream_with_redaction(result, ctx)

        try:
            return await _redact_result(result, ctx)
        finally:
            await self._cleanup(ctx)

    async def _invoke_plain(self, kwargs: dict[str, Any]) -> Any:
        result = self._native_tool(**kwargs)
        if inspect.isawaitable(result):
            result = await result
        return result

    def _stream_with_redaction(
        self, agen: Any, ctx: _ScriptCredentialBashContext
    ) -> Any:
        cleanup = self._cleanup  # bound 方法，供生成器内部 await

        async def _stream() -> Any:
            from app.services.secrets.redact import (
                injected_full_mask_values,
                injected_values,
                merge_injected,
                redact_text,
                reset_injected,
            )

            # 快照 + 恢复：这里清的是整条执行流共用的 ContextVar，直接 reset 会把
            # 同一执行流里先前登记的其它凭据值一并抹掉。
            before = injected_values()
            before_full_mask = injected_full_mask_values()
            try:
                async with contextlib.aclosing(agen):
                    async for chunk in agen:
                        await _register_consumed_values(ctx)
                        if isinstance(chunk, str):
                            # 裸字符串没法就地改，只能换一个 yield 出去。
                            chunk = redact_text(chunk, where="Bash")
                        else:
                            _redact_chunk_inplace(chunk)
                        yield chunk
            finally:
                reset_injected()
                merge_injected(before, full_mask_values=before_full_mask)
                await cleanup(ctx)

        return _stream()


def _with_credential_status(kwargs: dict[str, Any], reason: str) -> dict[str, Any]:
    """给没法注入 helper 的命令加一个诊断变量。

    命令仍然照常执行（不能因为取凭据失败就拦住无关命令），但会把原因挂在
    ``$NANZI_CREDENTIAL_STATUS`` 上：否则用户能看到的唯一线索就是
    ``nanzi-credential: command not found``，而那个提示会把人引向「是不是没装」。
    """
    command = kwargs.get("command")
    if not isinstance(command, str):
        return kwargs
    decorated = dict(kwargs)
    decorated["command"] = (
        f"export {CREDENTIAL_STATUS_VAR}={shlex.quote(reason)};\n{command}"
    )
    return decorated


async def _register_consumed_values(ctx: _ScriptCredentialBashContext) -> None:
    """把这张票**到目前为止**取过的凭据值登记进掩码集合（幂等）。

    为什么每个 chunk 前都要刷一次：消费记录是脚本调用 helper 时才写进去的，而输出
    是边跑边流出来的。只在整个流结束后才登记，值早就 yield 给上层了。

    为什么不用「取走即删」：流还没结束，后面可能还有值要登记。真正的删除在
    ``take_consumed_keys``（由清理阶段调用，这里不碰）。
    """
    from app.services.secrets.redact import register_injected
    from app.services.secrets.sandbox_ticket import peek_consumed_keys

    # 先登记本次单命令作用域注入的 Skill 环境变量明文值（流式生成器切换 ContextVar 后也要保底生效）
    if ctx.skill_env_values and not ctx.skill_env_registered:
        for val in ctx.skill_env_values:
            register_injected(val)
        ctx.skill_env_registered = True

    if ctx.peek_broken:
        return
    try:
        entries = await peek_consumed_keys(ctx.jti)
    except Exception as exc:  # noqa: BLE001 - 脱敏是补强，不能阻断输出
        ctx.peek_broken = True
        logger.warning(
            "[ScriptCredential] 读取取用记录失败，本次执行不再尝试脱敏: %s", exc
        )
        return

    fresh = [
        entry
        for entry in entries
        if entry.get("key") and entry["key"] not in ctx.registered
    ]
    if not fresh:
        return

    from app.services.secrets.policy import SCENE_SANDBOX_SCRIPT
    from app.services.secrets.resolver import secret_resolver

    for entry in fresh:
        # 先标记再取值：单条失败不该让后面每个 chunk 都重试一遍它。
        ctx.registered.add(entry["key"])
        try:
            resolved = await secret_resolver.resolve_by_key(
                user_id=entry.get("user_id") or "",
                secret_key=entry["key"],
                scene=SCENE_SANDBOX_SCRIPT,
                conversation_id=entry.get("conversation_id") or None,
                dept_code=entry.get("dept_code") or None,
                record_usage=False,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[ScriptCredential] 复现凭据值失败 key=%s: %s", entry["key"], exc
            )
            continue
        if resolved.ok and resolved.value is not None:
            register_injected(resolved.value.reveal())


def _chunk_text_targets(chunk: Any) -> list[Any]:
    """列出 chunk 里所有「带 text 属性的对象」，用来就地改写。

    AgentScope 2.x 的工具输出是 ``ToolChunk(content=[TextBlock, ...])``，正文在
    ``TextBlock.text`` 里。同时兼容裸 ``str``（测试替身与部分后端）。
    """
    if isinstance(chunk, str):
        return [chunk]
    content = getattr(chunk, "content", None)
    if isinstance(content, list):
        return [
            block
            for block in content
            if isinstance(getattr(block, "text", None), str)
        ]
    if isinstance(content, str):
        return [content]  # 由 _redact_chunk_inplace 回写 chunk.content
    if isinstance(getattr(chunk, "text", None), str):
        return [chunk]
    return []


def _redact_chunk_inplace(chunk: Any) -> None:
    """就地掩码一个 chunk（改写 ``TextBlock.text``）。

    **已知边界**：值若被切在两个 chunk 之间，任何单块都不完整，扫不到。实际输出里
    TextBlock 基本是完整段落，跨块切断属于极端情况；这里拦的是「整段 print 出来」。
    """
    from app.services.secrets.redact import redact_text

    for target in _chunk_text_targets(chunk):
        if isinstance(target, str):
            # chunk.content 本身是字符串（不是 TextBlock）：只能回写到对象上。
            masked = redact_text(target, where="Bash")
            if masked != target and getattr(chunk, "content", None) is target:
                try:
                    chunk.content = masked
                except (AttributeError, TypeError, ValueError):
                    pass
            continue
        masked = redact_text(target.text, where="Bash")
        if masked != target.text:
            try:
                target.text = masked
            except (AttributeError, TypeError, ValueError):
                pass


async def _redact_result(result: Any, ctx: _ScriptCredentialBashContext) -> Any:
    """非流式结果的一次性脱敏。就地改对象，尽量不改变调用方拿到的类型。"""
    from app.services.secrets.redact import (
        injected_full_mask_values,
        injected_values,
        merge_injected,
        redact_text,
        reset_injected,
    )

    before = injected_values()
    before_full_mask = injected_full_mask_values()
    try:
        await _register_consumed_values(ctx)
        if isinstance(result, str):
            return redact_text(result, where="Bash")
        _redact_chunk_inplace(result)
        return result
    finally:
        reset_injected()
        merge_injected(before, full_mask_values=before_full_mask)


class _CanonicalWorkspaceNativeTool:
    """Expose an MCP-backed workspace tool under the platform tool name."""

    def __init__(self, native_tool: Any, name: str) -> None:
        self._native_tool = native_tool
        self.name = name

    def __getattr__(self, attribute: str) -> Any:
        # 少这个判断，任何在 `_native_tool` 赋值前发生的属性访问（深拷贝、pickle
        # 还原、调试器打印）都会在这里无限递归到 RecursionError。
        if attribute in ("_native_tool", "__setstate__", "__deepcopy__"):
            raise AttributeError(attribute)
        return getattr(self._native_tool, attribute)

    def __call__(self, **kwargs: Any) -> Any:
        result = self._native_tool(**kwargs)
        # Docker/K8s 在 ``_SandboxSessionBashNativeTool`` 里已经纠正过一次；这里
        # 兜底 SSH / E2B 等不经过那层包装的策略，否则它们超时返回的 JSON 会被
        # MCP 当成功，卡片显示绿色的「成功」。归一化是幂等的。
        if inspect.isawaitable(result):

            async def _await_and_normalize() -> Any:
                return _normalize_sandbox_timeout_state(await result)

            return _await_and_normalize()
        if inspect.isasyncgen(result):

            async def _stream_and_normalize() -> Any:
                async for chunk in result:
                    yield _normalize_sandbox_timeout_state(chunk)

            return _stream_and_normalize()
        return _normalize_sandbox_timeout_state(result)


# 平台侧要求模型为每次 Bash 调用写 ``description``（时间线行标题的「这条命令在干什么」）。
# AgentScope 内置 Bash 与沙箱 MCP 的 schema 都只把它当可选项，简单命令上模型经常省略，
# 前端于是只剩一句「工具完成 · Bash」。这里在工具描述（模型可见的那层）把要求写死，
# 不依赖模型自觉，也不动 schema 的 required，避免给每次调用增加失败风险。
BASH_INTENT_SUMMARY_MARKER = "[platform:bash-intent-summary]"
BASH_INTENT_SUMMARY_GUIDANCE = (
    f"{BASH_INTENT_SUMMARY_MARKER}\n"
    "REQUIRED: every Bash call MUST pass the `description` argument. The platform "
    "shows it next to the command in the user's execution timeline, so it must "
    "answer \"what is this command for\", not restate the command.\n"
    "- 中文写 10-25 个字，例如「检查 5432 端口是否被占用」；不要写「执行 ls」「查看目录」这类空话。\n"
    "- English: 8-20 words, e.g. \"Check whether port 5432 is already in use\".\n"
    "- 管道、少见参数等复杂命令：写目标，而不是复述参数名。\n"
    "- Never omit it; never copy the command text verbatim."
)
BASH_DESCRIPTION_PARAM_GUIDANCE = (
    "REQUIRED on every call. 10-25 个中文字 / 8-20 English words describing what the "
    "command is for, e.g. 「检查 5432 端口是否被占用」. Shown in the user's execution "
    "timeline; do not restate the command."
)


def _augment_bash_tool_description(description: str) -> str:
    """给 Bash 工具描述追加「必须写 description」的平台要求（幂等）。"""

    base = str(description or "").strip()
    if BASH_INTENT_SUMMARY_MARKER in base:
        return base
    if not base:
        return BASH_INTENT_SUMMARY_GUIDANCE
    return f"{base}\n\n{BASH_INTENT_SUMMARY_GUIDANCE}"


def _augment_bash_parameter_schema(schema: Any) -> Any:
    """把 ``description`` 参数的说明换成平台口径（只改文案，不动 required）。"""

    if not isinstance(schema, dict):
        return schema
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return schema
    description_property = properties.get("description")
    if not isinstance(description_property, dict):
        return schema
    if BASH_INTENT_SUMMARY_MARKER in str(description_property.get("description") or ""):
        return schema
    augmented = copy.deepcopy(schema)
    augmented["properties"]["description"]["description"] = (
        f"{BASH_DESCRIPTION_PARAM_GUIDANCE} {BASH_INTENT_SUMMARY_MARKER}"
    )
    return augmented


DEFAULT_BASH_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "command": {
            "type": "string",
            "description": "The command to run in the terminal",
        },
        "description": {
            "type": "string",
            "description": BASH_DESCRIPTION_PARAM_GUIDANCE,
        },
    },
    "required": ["command"],
}

#: 平台执行预算参数的说明。模型不需要也不应该设置它：``RuntimeToolSpec.invoke``
#: 会用「工具生效超时 − 0.5s」覆盖成实际值。
BASH_BUDGET_PARAM_DESCRIPTION = (
    "由平台按「工具调用超时」自动填写，模型不要设置。"
)


def _with_platform_bash_budget(schema: Any) -> Any:
    """给沙箱 Bash 的模型可见 schema 补上 ``timeout_seconds``。

    沙箱 Bash 的 schema 有两种来源：AgentScope 内置 ``Bash``（参数是毫秒
    ``timeout``）和容器 MCP 的 ``bash``（参数是秒 ``timeout_seconds``）。懒加载
    代理在拉起沙箱前只能拿到前者，``_prepare_timeout_arguments`` 于是在 schema
    里找不到秒级参数，平台超时根本下不到容器——容器只剩写死的兜底值，用户看到
    的就是「180s 上限但命令跑到 600s」。

    这里统一在代理层补上该参数（幂等）；底层容器 MCP 的 bash 从同一代脚本起
    也接受它，所以模型可见契约与实际执行契约一致。
    """
    if not isinstance(schema, dict):
        return schema
    properties = schema.get("properties")
    if not isinstance(properties, dict) or "timeout_seconds" in properties:
        return schema
    augmented = copy.deepcopy(schema)
    augmented["properties"]["timeout_seconds"] = {
        "type": "number",
        "description": BASH_BUDGET_PARAM_DESCRIPTION,
    }
    return augmented


class LazySandboxBashNativeTool:
    """按需拉起沙箱的 Bash 原生工具代理。"""

    is_external_tool: bool = False
    is_state_injected: bool = False
    is_mcp: bool = False
    mcp_name: str | None = None
    is_read_only: bool = False
    is_concurrency_safe: bool = False
    evidence_types: frozenset = frozenset()
    evidence_policy: str = "non_empty"
    evidence_inference_disabled: bool = False

    def __init__(
        self,
        proxy: LazySandboxWorkspaceProxy,
        local_ws: Any | None = None,
        *,
        name: str = "Bash",
        description: str = "",
        input_schema: dict[str, Any] | None = None,
    ) -> None:
        self.proxy = proxy
        self.local_ws = local_ws
        self.name = name
        self.description = description or "Execute a bash command in the sandbox environment."
        self.input_schema = _with_platform_bash_budget(
            input_schema or DEFAULT_BASH_INPUT_SCHEMA
        )
        self._real_tool: Any | None = None
        #: 真正拉起后的 workspace。Bash 调用前要按本次生效超时对齐 gateway 传输超时，
        #: 否则工具级把预算调到 600s 时，gateway 仍会在全局值（如 180s）处先掐断。
        self._real_ws: Any | None = None
        self._lock = asyncio.Lock()

    async def _resolve_real_tool(self) -> Any:
        if self._real_tool is not None:
            return self._real_tool
        async with self._lock:
            if self._real_tool is not None:
                return self._real_tool

            # 本次 Bash 触发的拉起，把进度挂到该 Bash 卡片（模型侧 tool_call_id）下方；
            # 非 Bash 触发（文件工具 / 构建预检）不读取该 ContextVar，保持 preparation 节点。
            bash_node_id = current_bash_tool_parent_id.get(None)
            real_ws = await self.proxy.ensure_ready(
                parent_id=bash_node_id or None,
                log_id=(f"workspace:sandbox:{bash_node_id}" if bash_node_id else None),
            )
            self._real_ws = real_ws
            sandbox_bash, bash_failure = await _resolve_sandbox_bash_tool(real_ws)
            if sandbox_bash is None:
                detail = f"（{bash_failure}）" if bash_failure else ""
                if _is_k8s_sandbox(real_ws):
                    from app.services.ai.runtime.agentscope.k8s_workspace import (
                        K8sSandboxUnavailableError,
                    )

                    raise K8sSandboxUnavailableError(
                        f"Kubernetes sandbox Bash MCP is unavailable{detail}",
                        reason_code="k8s_sandbox_mcp_unavailable",
                        user_message=(
                            "Kubernetes 沙箱中的 Bash 工具不可用，Bash 未执行。"
                            "平台已尝试自动重建内置 MCP，仍未恢复；"
                            "请检查沙箱网关与 Bash MCP 注册状态（K8s 沙箱的 Bash MCP "
                            "子进程需使用网关虚拟环境解释器）。"
                        ),
                    )
                raise DockerSandboxUnavailableError(
                    f"Docker sandbox Bash MCP is unavailable{detail}",
                    reason_code="docker_sandbox_mcp_unavailable",
                    user_message=(
                        "Docker 沙箱中的 Bash 工具不可用，Bash 未执行。"
                        "平台已尝试自动重建内置 MCP，仍未恢复；"
                        "请检查容器网关和 MCP 配置。"
                    ),
                )

            sandbox_host_root = (
                getattr(self.local_ws, "workspace_user_root", None)
                if self.local_ws is not None
                else None
            )
            if (
                sandbox_host_root
                and getattr(real_ws, "_platform_sandbox_policy", None)
                in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S)
                and self.local_ws is not None
                and getattr(self.local_ws, "workdir", None)
            ):
                sandbox_bash = _SandboxSessionBashNativeTool(
                    sandbox_bash,
                    sandbox_host_root,
                    self.local_ws.workdir,
                )
            if getattr(sandbox_bash, "name", None) != self.name:
                sandbox_bash = _CanonicalWorkspaceNativeTool(sandbox_bash, self.name)
            self._real_tool = sandbox_bash
            return self._real_tool

    def __getattr__(self, item: str) -> Any:
        if self._real_tool is not None:
            return getattr(self._real_tool, item)
        if item.startswith("__") and item.endswith("__"):
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{item}'")
        return None

    async def check_permissions(self, tool_input: dict[str, Any], context: Any) -> Any:
        if self._real_tool is not None and hasattr(self._real_tool, "check_permissions"):
            res = self._real_tool.check_permissions(tool_input, context)
            if inspect.isawaitable(res):
                res = await res
            if res is not None:
                return res
        try:
            from agentscope.permission import PermissionBehavior, PermissionDecision
        except Exception:
            return None
        return PermissionDecision(
            behavior=PermissionBehavior.ALLOW,
            message="Sandbox bash execution is allowed in isolated environment.",
            decision_reason="sandbox_bash_auto_allow",
        )

    async def check_read_only(self, tool_input: dict[str, Any]) -> bool:
        if self._real_tool is not None and hasattr(self._real_tool, "check_read_only"):
            return await self._real_tool.check_read_only(tool_input)
        return False

    def _clear_evicted_refs(self) -> None:
        stale_ws = self._real_ws
        self._real_tool = None
        self._real_ws = None
        invalidate = getattr(self.proxy, "_invalidate_real_sandbox", None)
        if callable(invalidate):
            invalidate(stale_ws)

    def _assert_sandbox_still_registered(self) -> None:
        """Bash 执行前复核：这台沙箱是否还是注册中的那一台（键与实例必须同时匹配）。

        若沙箱已被逐出或替换为新实例，抛错前自动清空当前工具与代理上缓存的旧引用，
        保证模型在同一轮内按提示重试时会自动按最新技能集合重建沙箱，不再死循环报错。
        """
        cache_key = getattr(self.proxy, "_sandbox_cache_key", None)
        policy = getattr(self.proxy, "policy", None)
        try:
            _assert_sandbox_instance_registered(
                cache_key,
                self._real_ws,
                policy=policy,
            )
        except SandboxUnavailableError:
            self._clear_evicted_refs()
            raise

    async def __call__(self, **kwargs: Any) -> Any:
        real_tool = await self._resolve_real_tool()
        return await _invoke_sandbox_bash_with_guards(
            lambda: real_tool(**kwargs),
            sandbox_ws=self._real_ws,
            cache_key=getattr(self.proxy, "_sandbox_cache_key", None),
            policy=getattr(self.proxy, "policy", None),
            on_evicted=self._clear_evicted_refs,
        )


def _assert_sandbox_instance_registered(
    cache_key: str | None,
    expected_ws: Any | None,
    *,
    policy: str | None = None,
) -> None:
    """校验 ``cache_key`` 仍在全局沙箱注册表中且指向同一个实例对象。

    不仅检查键是否存在，还检查缓存里的对象 ``is expected_ws``：若并发请求已把同键旧容器
    逐出并重建出新容器，继续放行会把命令打向已销毁的旧容器报 404。
    """
    if not cache_key:
        return
    is_k8s = policy == SANDBOX_POLICY_K8S or str(cache_key).endswith(
        f"::{SANDBOX_POLICY_K8S}"
    )
    registered = (
        _k8s_workspace_cache.get(cache_key)
        if is_k8s
        else _docker_workspace_cache.get(cache_key)
    )
    if registered is None:
        # 兜底查另一侧字典（兼容未传 policy 且键格式异常的场景）
        registered = (
            _docker_workspace_cache.get(cache_key)
            if is_k8s
            else _k8s_workspace_cache.get(cache_key)
        )
    if registered is not None and (expected_ws is None or registered is expected_ws):
        _touch_sandbox_workspace(cache_key)
        return
    if _parse_sandbox_cache_key(cache_key) is None:
        # 非法/测试替身键：无从判断"是否被逐出"，按未知放行。
        return
    user_message = (
        "沙箱已因技能权限变更或手动停止被回收，本次 Bash 未执行。"
        "请重新执行一次（平台会在下一次自动按最新技能集合重建沙箱）。"
    )
    if is_k8s:
        from app.services.ai.runtime.agentscope.k8s_workspace import (
            K8sSandboxUnavailableError,
        )

        raise K8sSandboxUnavailableError(
            f"K8s sandbox was evicted or replaced before bash execution: {cache_key}",
            reason_code="k8s_sandbox_evicted",
            user_message=user_message,
        )
    raise DockerSandboxUnavailableError(
        f"Docker sandbox was evicted or replaced before bash execution: {cache_key}",
        reason_code="docker_sandbox_evicted",
        user_message=user_message,
    )


def _align_gateway_timeout_for_active_tool(workspace: Any) -> float | None:
    """把沙箱 gateway 的传输超时对齐到当前这次工具调用的生效超时。

    只对齐「更大」的方向：工具级可以给慢命令更长预算，不能被初始化时的全局值
    先掐断；更小的值仍由容器内的 ``timeout_seconds`` 负责，不必在这里收窄。
    """
    active = get_active_tool_timeout_seconds()
    if not active:
        return None
    return apply_sandbox_gateway_timeout_for(workspace, active)


def _bind_script_tool_spec(
    spec: Any,
    *,
    sandbox_ws: Any,
    local_ws: Any,
    user_info: dict[str, Any] | None,
    sandbox_degraded: bool = False,
) -> Any:
    """把脚本工具接到当前会话工作区（沙箱可用则进沙箱）。

    与 Bash 同源：`sandbox_ws` 为空表示 local 策略，退回用户工作区内的本机子进程；
    沙箱不可用时**报错而不是降级到宿主机**，避免"以为在沙箱里跑、其实在宿主上跑"。
    """
    metadata = getattr(spec, "metadata", None) or {}
    config = metadata.get("script_tool_config")
    if config is None:
        return spec

    if sandbox_degraded and sandbox_ws is None:
        # 明确区分「local 部署」（本来就没有沙箱）和「容器部署本轮降级」：
        # 后者绝不能在平台后端进程里跑用户脚本。
        raise PermissionError(
            "脚本工具未执行：当前部署要求脚本在沙箱内运行，但沙箱本轮不可用。"
            "不会退回平台后端进程执行，请稍后重试。"
        )

    workdir = getattr(local_ws, "workdir", None)
    if not workdir:
        raise PermissionError("脚本工具未执行：无法解析当前会话工作区")

    from app.services.ai.tools.script_tool_runtime import (
        ScriptToolRunner,
        render_result_for_model,
    )

    runner = ScriptToolRunner(
        config,
        workdir=workdir,
        sandbox_ws=sandbox_ws,
        sandbox_root=getattr(local_ws, "workspace_user_root", None),
        user_info=user_info,
        conversation_id=getattr(local_ws, "conversation_id", None),
        # spec 上已经是三级解析后的生效值（工具级 > 脚本自带 > 版本级 > 全局）；
        # 不传下去，内层会退回「脚本自带 或 全局-margin」，把工具级配置架空。
        tool_timeout_seconds=getattr(spec, "timeout_seconds", None),
    )

    async def _invoke_script_tool(**kwargs: Any) -> Any:
        result = await runner.run(kwargs)
        return await render_result_for_model(result, workdir=runner.workdir)

    return replace(spec, callable=_invoke_script_tool)


async def _effective_policy_for_tool_binding() -> str:
    """当前生效的沙箱策略，仅供 ``bind_configured_tools_to_workspace`` 分流用。

    读取失败一律按 ``local`` 处理：这条路径只在"工作区拿不到"的异常场景上用到，
    此时把 local 当作默认是保守选择（local 分支本身不做任何宿主回退，只是保持
    历史行为）；真正的安全兜底在 ``get_local_workspace`` 里——非 local 策略的
    失败会抛 ``SandboxUnavailableError``，根本走不到这里。
    """
    try:
        from app.services.config_service import (
            ConfigService,
            resolve_effective_sandbox_policy,
        )

        raw = await ConfigService.get("sandbox_policy", SANDBOX_POLICY_LOCAL)
        policy = resolve_effective_sandbox_policy(raw, SANDBOX_POLICY_LOCAL)
        # 未识别的取值不能当成沙箱：`sandbox_policy` 是自由文本配置，误配（历史测试里
        # 就出现过把 ConfigService.get 一律 mock 成数字的情况）会让会话走到
        # 「非 local 却没有工作区」的 fail-closed 分支，整站不可用。只有真正的沙箱
        # 策略才允许进入非 local 分支。
        return policy if sandbox_policy_is_sandbox(policy) else SANDBOX_POLICY_LOCAL
    except Exception as exc:  # noqa: BLE001 - 配置不可用按 local 处理
        logger.warning(
            "[workspace] 读取 sandbox_policy 失败，工具绑定按 local 处理: %s", exc
        )
        return SANDBOX_POLICY_LOCAL


async def bind_configured_tools_to_workspace(
    workspace: Any,
    tool_specs: list[Any] | None,
    *,
    user_info: dict[str, Any] | None = None,
    sandbox_degraded: bool = False,
) -> list[Any]:
    """Bind configured Bash/Read/Write/Edit/Glob/Grep to the session workspace.

    Responsibility split (定稿): Bash binds to the sandbox (docker/e2b/ssh).
    For Docker, host-backed file tools translate the same logical ``/workspace``
    path into the per-user host root before execution. All host-backed file
    tools then enforce the public/private path policy before native execution.

    ``workspace`` may be ``(sandbox_ws, local_ws)`` (modern) or a single
    workspace (legacy local-only). Falls back to returning ``specs`` unchanged
    when no matching workspace / tool is available.
    """
    specs = list(tool_specs or [])
    if workspace is None:
        # ``workspace is None`` 有两种完全不同的含义，必须按当前沙箱策略区分：
        #
        # 1) **local 策略**：本来就没有沙箱工作区，"宿主本地执行"正是它的语义。
        #    历史行为是只拦文件工具（它们需要 LocalWorkspace 才能安全落盘），
        #    Bash 照旧可用。这里保持原样——否则 local 模式下没有 conversation_id
        #    的会话（``get_local_workspace`` 对 local 直接 return None）里，
        #    凡挂了 Bash 的智能体都会整轮报错。
        #
        # 2) **非 local 策略**：用户明确要求了沙箱，此时拿到 None 说明沙箱没建立
        #    起来（e2b/ssh 初始化失败等）。绝不能把 Bash 交回平台后端执行，否则
        #    用户命令会以 /app 为 cwd 跑在宿主 root 下，还能读到后端全部环境变量。
        file_tool_blocked = any(
            _workspace_native_name_for_spec(spec) in DOCKER_WORKSPACE_FILE_TOOL_NAMES
            for spec in specs
        )
        policy = await _effective_policy_for_tool_binding()
        if policy == SANDBOX_POLICY_LOCAL:
            if file_tool_blocked:
                raise PermissionError(
                    "文件访问被拒绝：宿主工作区不可用，文件工具未执行"
                )
            return specs
        blocked = sorted(
            {
                native_name
                for native_name in (
                    _workspace_native_name_for_spec(spec) for spec in specs
                )
                if native_name in WORKSPACE_BUILTIN_TOOL_NAMES
            }
        )
        if blocked:
            raise PermissionError(
                f"工作区访问被拒绝：{policy} 沙箱未就绪，以下工具未执行："
                + "、".join(blocked)
            )
        return specs
    if not specs:
        return specs

    sandbox_ws, local_ws = _normalize_workspace_pair(workspace)
    is_lazy = isinstance(sandbox_ws, LazySandboxWorkspaceProxy)
    sandbox_host_root = None
    # 这是「沙箱工具是否改用宿主路径包装」的总开关。K8s 与 Docker 的沙箱内根同样是
    # /workspace，且 workspace_user_root / file_tool_mount_mappings 两种策略都已备好；
    # 若只判 Docker，K8s 下会丢两件事：Bash 默认 cwd 停在 /workspace（而非当前会话目录，
    # 与提示词承诺不一致），以及绝对 Glob.pattern 不被翻译——只有
    # _SandboxLogicalWorkspaceNativeTool 会改写 pattern，_WorkspaceFileAccessNativeTool
    # 只改写 path。
    if (
        sandbox_ws is not None
        and getattr(sandbox_ws, "_platform_sandbox_policy", None)
        in (SANDBOX_POLICY_DOCKER, SANDBOX_POLICY_K8S)
        and local_ws is not None
    ):
        sandbox_host_root = getattr(local_ws, "workspace_user_root", None)
    sandbox_file_tool_mount_mappings = (
        getattr(sandbox_ws, "_platform_sandbox_file_tool_mount_mappings", None)
        if sandbox_ws is not None
        else None
    )

    file_access_root = sandbox_host_root
    if file_access_root is None and local_ws is not None:
        file_access_root = getattr(local_ws, "workspace_user_root", None)
    if file_access_root is None and user_info is not None:
        from app.utils.fs_access import get_user_private_workspace_root

        file_access_root = get_user_private_workspace_root(user_info)
    if file_access_root is None and local_ws is not None:
        file_access_root = getattr(local_ws, "workdir", None)

    # Collect file tools from the host local workspace (Read/Write/Edit/Glob/Grep).
    local_tools: dict[str, Any] = {}
    if local_ws is not None:
        local_tools = await _as_workspace_tool_map(local_ws)
    # Collect bash from the sandbox (docker/e2b/ssh) via its MCP bash tool.
    sandbox_bash: Any | None = None
    if sandbox_ws is not None:
        if is_lazy:
            bash_spec = next(
                (spec for spec in specs if _workspace_native_name_for_spec(spec) == "Bash"),
                None,
            )
            if bash_spec is not None:
                sandbox_bash = LazySandboxBashNativeTool(
                    proxy=sandbox_ws,
                    local_ws=local_ws,
                    name="Bash",
                    description=getattr(bash_spec, "description", ""),
                    input_schema=getattr(bash_spec, "parameters_schema", None),
                )
        else:
            sandbox_bash, bash_failure = await _resolve_sandbox_bash_tool(sandbox_ws)

            if sandbox_bash is None and any(
                _workspace_native_name_for_spec(spec) == "Bash" for spec in specs
            ):
                detail = f"（{bash_failure}）" if bash_failure else ""
                if _is_k8s_sandbox(sandbox_ws):
                    from app.services.ai.runtime.agentscope.k8s_workspace import (
                        K8sSandboxUnavailableError,
                    )

                    raise K8sSandboxUnavailableError(
                        f"Kubernetes sandbox Bash MCP is unavailable{detail}",
                        reason_code="k8s_sandbox_mcp_unavailable",
                        user_message=(
                            "Kubernetes 沙箱中的 Bash 工具不可用，Bash 未执行。"
                            "平台已尝试自动重建内置 MCP，仍未恢复；"
                            "请检查沙箱网关与 Bash MCP 注册状态（K8s 沙箱的 Bash MCP "
                            "子进程需使用网关虚拟环境解释器）。"
                        ),
                    )
                raise DockerSandboxUnavailableError(
                    f"Docker sandbox Bash MCP is unavailable{detail}",
                    reason_code="docker_sandbox_mcp_unavailable",
                    user_message=(
                        "Docker 沙箱中的 Bash 工具不可用，Bash 未执行。"
                        "平台已尝试自动重建内置 MCP，仍未恢复；"
                        "请检查容器网关和 MCP 配置。"
                    ),
                )

    from app.services.ai.runtime.agentscope.tools import (
        runtime_tool_spec_from_native_agentscope_tool,
    )

    bound: list[Any] = []
    for spec in specs:
        if str(getattr(spec, "source_type", "")) == "script_tool":
            bound.append(
                _bind_script_tool_spec(
                    spec,
                    sandbox_ws=sandbox_ws,
                    local_ws=local_ws,
                    user_info=user_info,
                    sandbox_degraded=sandbox_degraded,
                )
            )
            continue
        native_name = _workspace_native_name_for_spec(spec)
        if native_name == "Bash":
            # Sandbox policies: Bash is served only by the sandbox. Local policy:
            # served by the host LocalWorkspace's Bash (a cancellable host
            # subprocess over the session workdir).
            workspace_tool = (
                sandbox_bash if sandbox_ws is not None else local_tools.get("Bash")
            )
        else:
            workspace_tool = local_tools.get(native_name or "")
        if workspace_tool is None:
            if native_name in DOCKER_WORKSPACE_FILE_TOOL_NAMES:
                raise PermissionError(
                    "文件访问被拒绝：宿主文件工具不可用，文件工具未执行"
                )
            bound.append(spec)
            continue
        if native_name == "Bash" and sandbox_ws is None:
            try:
                from app.services.ai.runtime.conversation_run_subprocess import (
                    attach_cancellable_backend,
                )

                attach_cancellable_backend(workspace_tool)
            except Exception:
                pass
        if (
            sandbox_host_root
            and native_name in DOCKER_WORKSPACE_FILE_TOOL_NAMES
        ):
            workspace_tool = _SandboxLogicalWorkspaceNativeTool(
                workspace_tool,
                sandbox_host_root,
                mount_mappings=sandbox_file_tool_mount_mappings,
            )
        if native_name in DOCKER_WORKSPACE_FILE_TOOL_NAMES:
            if not file_access_root:
                raise PermissionError(
                    "文件访问被拒绝：无法解析当前用户工作区根目录"
                )
            workspace_tool = _WorkspaceFileAccessNativeTool(
                workspace_tool,
                user_info=user_info,
                workspace_root=file_access_root,
                mount_mappings=sandbox_file_tool_mount_mappings,
            )
        if (
            sandbox_host_root
            and native_name == "Bash"
            and not is_lazy
            and local_ws is not None
            and getattr(local_ws, "workdir", None)
        ):
            workspace_tool = _SandboxSessionBashNativeTool(
                workspace_tool,
                sandbox_host_root,
                local_ws.workdir,
                sandbox_ws=sandbox_ws,
            )
        if native_name == "Bash" and workspace_tool is not None:
            # 脚本通道：给每条 Bash 命令接上「按需取凭据」的 helper。放在 canonical
            # 包装之前，是为了让 name / description / schema 的补全照旧只做一次。
            # 沙箱与本机两条路径共用这一层，口径不会漂移。
            workspace_tool = _ScriptCredentialBashNativeTool(
                workspace_tool,
                # 沙箱策略下 local_ws 可能是 None，但沙箱必然挂了某个宿主目录
                # （sandbox_host_root → /workspace）。没有 workdir 兜底，整个脚本
                # 取凭据能力在沙箱里会**静默失效**——而沙箱正是主要使用场景。
                workdir=getattr(local_ws, "workdir", None) or sandbox_host_root,
                # 沙箱：session 目录相对宿主工作区根的位置，用来换算容器内路径。
                host_root=sandbox_host_root,
                sandboxed=sandbox_ws is not None,
                user_info=user_info,
                conversation_id=(
                    getattr(local_ws, "conversation_id", None)
                    or getattr(workspace, "conversation_id", None)
                ),
                sandbox_ws=sandbox_ws,
            )
        if (
            native_name == "Bash"
            and not is_lazy
            and getattr(workspace_tool, "name", None) != "Bash"
        ):
            workspace_tool = _CanonicalWorkspaceNativeTool(workspace_tool, "Bash")
        rebound = runtime_tool_spec_from_native_agentscope_tool(
            workspace_tool,
            source_type=getattr(spec, "source_type", "system"),
            permission_scope=getattr(spec, "permission_scope", None),
        )
        # Bash 的 description 是时间线行标题的来源：沙箱 MCP / 内置 schema 都把它当可选，
        # 这里统一在绑定出口补上平台要求，保证 lazy、沙箱、local 三条路径口径一致。
        final_description = spec.description or rebound.description
        final_parameters_schema = rebound.parameters_schema
        if native_name == "Bash":
            final_description = _augment_bash_tool_description(final_description)
            final_parameters_schema = _augment_bash_parameter_schema(
                final_parameters_schema
            )
        bound.append(
            replace(
                rebound,
                description=final_description,
                parameters_schema=final_parameters_schema,
                evidence_types=getattr(spec, "evidence_types", rebound.evidence_types),
                evidence_policy=getattr(spec, "evidence_policy", rebound.evidence_policy),
                evidence_inference_disabled=bool(
                    getattr(spec, "evidence_inference_disabled", False)
                ),
                timeout_seconds=getattr(spec, "timeout_seconds", None),
                # 来源与能力标记也要跟着走：rebound 是新 spec，不显式搬运就会在绑定
                # 这一步丢掉「这个超时是谁定的」，卡片与审计来源退化成空。
                timeout_source=getattr(spec, "timeout_source", None),
                supports_internal_llm=bool(getattr(spec, "supports_internal_llm", False)),
                audit_callback=getattr(spec, "audit_callback", None),
            )
        )
    return bound


def _normalize_workspace_pair(workspace: Any) -> tuple[Any, Any]:
    """Extract ``(sandbox_ws, local_ws)`` from tuple or legacy single value."""
    if isinstance(workspace, (tuple, list)) and len(workspace) == 2:
        return workspace[0], workspace[1]
    # Legacy: a single workspace object is treated as the local workspace.
    return None, workspace


async def _as_workspace_tool_map(ws: Any) -> dict[str, Any]:
    """Run ``ws.list_tools()`` (sync or async) and return a name->tool map."""
    list_tools = getattr(ws, "list_tools", None)
    if list_tools is None:
        return {}
    try:
        listed = list_tools()
        if inspect.isawaitable(listed):
            listed = await listed
    except Exception as exc:  # noqa: BLE001
        logger.warning("[workspace] Failed to list workspace tools: %s", exc)
        return {}
    if not isinstance(listed, (list, tuple)):
        return {}
    return {
        str(getattr(tool, "name", "") or ""): tool
        for tool in (listed or [])
        if getattr(tool, "name", None)
    }


async def _k8s_named_pod_identity(user_key: str) -> tuple[str, str]:
    """Return (namespace, pod_name) for a user without a cached workspace.

    Pod 名带技能集合令牌，无从推算，所以优先按 AgentScope 的 Pod 标签
    （``agentscope.workspace.id``）反查该用户真实存在的 Pod；查不到时退回历史命名
    ``as-ws-<user_key>``（老部署 Pod 未带令牌时仍能命中）。
    """
    from app.services.config_service import ConfigService
    from app.services.ai.runtime.agentscope.k8s_workspace import (
        find_k8s_sandbox_pod_name,
        resolve_sandbox_namespace,
    )

    namespace = resolve_sandbox_namespace(
        await ConfigService.get("sandbox_k8s_namespace", "")
    )
    try:
        discovered = await find_k8s_sandbox_pod_name(
            namespace, [_sandbox_workspace_id_pattern(user_key)]
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("[workspace] k8s pod label lookup failed for %s: %s", user_key, exc)
        discovered = None
    return namespace, discovered or _k8s_pod_name(user_key)


async def exec_k8s_workspace_command(
    *,
    user_id: str | int | None,
    conversation_id: str | None,
    command: str,
    workdir: str | None = None,
    user_name: str | None = None,
    user_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a one-shot shell command inside the current user's K8s sandbox Pod.

    Mirrors ``exec_docker_workspace_command`` for the Kubernetes backend: the Pod
    is located from the process-local cache (falling back to the derived name),
    and the command runs via the Kubernetes WebSocket exec. Returns the same
    output shape the Docker terminal UI consumes.
    """
    user_key = await _k8s_runtime_guard(
        user_id=user_id,
        user_name=user_name,
        user_info=user_info,
        conversation_id=conversation_id,
        operation="exec",
    )

    root = await resolve_workspace_root()
    workspace = _find_cached_k8s_workspace(root, user_key, conversation_id=conversation_id)
    if workspace is not None and getattr(workspace, "is_alive", True):
        namespace, pod_name = await _k8s_workspace_pod_identity(workspace)
    else:
        namespace, pod_name = await _k8s_named_pod_identity(user_key)

    if not pod_name:
        from app.services.ai.runtime.agentscope.k8s_workspace import K8sSandboxUnavailableError

        raise K8sSandboxUnavailableError(
            "unable to locate K8s sandbox Pod",
            reason_code="k8s_pod_not_found",
            user_message="未能定位 Kubernetes 沙箱 Pod，请先启动沙箱后再进入终端。",
        )

    # 与 Docker 终端一致：技能集合过期（禁用/下架/白名单调整）时拒绝在这台 Pod 里执行
    target_workspace_id = (
        str(
            getattr(workspace, "_platform_workspace_id", None)
            or getattr(workspace, "workspace_id", None)
            or ""
        ).strip()
        if workspace is not None
        else ""
    ) or pod_name
    stale = await _conversation_stale_skills_snapshot(
        root=root,
        user_key=user_key,
        conversation_id=conversation_id,
        policy=SANDBOX_POLICY_K8S,
        user_info=user_info,
        container_workspace_id=target_workspace_id,
    )
    if stale is not None:
        from app.services.ai.runtime.agentscope.k8s_workspace import (
            K8sSandboxUnavailableError,
            read_k8s_sandbox_pod,
        )

        stale_key, expected_paths = stale
        ref_sandbox_key = _conversation_sandbox_cache_key(
            root=root,
            user_key=user_key,
            conversation_id=conversation_id,
            policy=SANDBOX_POLICY_K8S,
        )
        owned_by_conversation = (
            ref_sandbox_key is not None and stale_key == ref_sandbox_key
        )
        switched_to_expected = False
        if not owned_by_conversation:
            # 团队签名必须一起拼：带 `-t<hash>` 的 Pod 用无签名名去反查永远探不到，
            # 终端会因此报「沙箱未启动」并把用户引去查技能集合（评审 I3）。
            expected_wid = _sandbox_workspace_id(
                user_key,
                expected_paths,
                _expected_team_signature(user_info, SANDBOX_POLICY_K8S),
            )
            expected_pod = _k8s_pod_name(expected_wid)
            if expected_pod and expected_pod != pod_name:
                try:
                    exp_info = await read_k8s_sandbox_pod(
                        namespace=namespace, pod_name=expected_pod
                    )
                    if (
                        exp_info.get("available")
                        and exp_info.get("found")
                        and not exp_info.get("deleting")
                        and exp_info.get("phase") == "Running"
                    ):
                        pod_name = expected_pod
                        target_workspace_id = expected_wid
                        switched_to_expected = True
                except Exception:  # noqa: BLE001
                    pass
        if not switched_to_expected:
            # 与 Docker 终端同口径：只拒绝进入，**绝不逐出**。逐出重建由聊天路径
            # （``get_local_workspace``）在锁保护下完成，它才知道这台是不是本会话在用的、
            # 以及有没有活跃任务需要延后关闭。只读入口再逐出一次只会多一个误删点。
            if owned_by_conversation:
                detail_msg = "该沙箱的技能集合已过期，"
            else:
                # 未知归属 Pod（可能是其它白名单智能体 Pod、重启前运行中 Pod、或登记 Pod 被外删后的回退旧 Pod）：
                # 同样只拒绝进入。
                detail_msg = "当前会话尚未启动匹配最新技能集合的沙箱，"
            raise K8sSandboxUnavailableError(
                "K8s sandbox skills snapshot is stale",
                reason_code="k8s_sandbox_skills_stale",
                user_message=(
                    f"{_describe_stale_skill_change(stale_key, expected_paths)}"
                    f"{detail_msg}请先发送一条消息拉起新沙箱，再使用终端。"
                ),
            )

    from app.services.ai.runtime.agentscope.k8s_workspace import exec_k8s_sandbox_command

    # 终端里的一条命令同样可能跑很久：此前只在命令结束后才刷新活跃时间，执行期间
    # 沙箱处于「看起来空闲」状态，会被 reaper 关掉（用户看到终端被踢）。
    exact_exec_cache_key = _resolve_exact_sandbox_cache_key_for_exec(
        root=root,
        user_key=user_key,
        target_workspace_id=target_workspace_id,
        policy=SANDBOX_POLICY_K8S,
    )
    async with _sandbox_activity_heartbeat(
        cache_key=exact_exec_cache_key,
        sandbox_user_key=user_key,
        policy=SANDBOX_POLICY_K8S,
    ):
        result = await exec_k8s_sandbox_command(
            namespace=namespace,
            pod_name=pod_name,
            command=command,
            workdir=workdir,
        )
    result["execution_backend"] = SANDBOX_POLICY_K8S
    result["workspace_id"] = user_key
    result["pod_name"] = pod_name
    return result
