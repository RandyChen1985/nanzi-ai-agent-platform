"""NanZi-specific DockerWorkspace mount adapter.

AgentScope 2.0.6 exposes one ``host_workdir`` bind mount. NanZi keeps that
mount for the user's workspace and adds isolated child mounts for the runtime
skills snapshot and the read-only public documentation tree.
"""
from __future__ import annotations

import platform

from typing import Any

from app.services.ai.runtime.agentscope.docker_template_patch import (
    apply_agentscope_docker_patches,
)

# 确保运行时环境下的 Dockerfile 模板补丁已应用
apply_agentscope_docker_patches()


def build_docker_workspace_with_extra_binds(
    base_workspace_class: type[Any],
    *,
    extra_bind_mounts: list[tuple[str, str, str]],
    resource_limits: dict[str, int] | None = None,
    tmpfs_mounts: dict[str, str] | None = None,
    extra_labels: dict[str, str] | None = None,
    **kwargs: Any,
) -> Any:
    """Instantiate an AgentScope Docker workspace with child bind mounts.

    ``resource_limits`` 是平台下发的 cgroups 上限，键名与 ``HostConfig`` 对齐前
    的中间表示（``memory_bytes`` / ``nano_cpus`` / ``pids_limit``）；缺省或为 0
    的维度不下发，交给 Docker 默认（不限制）。

    ``tmpfs_mounts`` 是容器私有的内存文件系统挂载（``{container_path: options}``），
    用于只读直挂公共技能时给 ``/workspace/skills`` 提供可由 runc 自动建子挂载点、
    且彼此隔离不污染宿主机的空根目录。

    ``extra_labels`` 是写进容器 ``Labels`` 的附加标签。当前用于
    ``nanzi.ai/skills-mount-identity``（技能挂载的「目录版本身份」），属于
    **前向兼容 / 可观测元数据**，不是当前的复用判据：aiodocker 的
    ``create_or_replace`` 用 ``identical(config, inspect)`` 比较，两者键集合天然不同
    （inspect 顶层没有 ``Labels`` / ``Cmd``），对已存在容器恒判不一致，实际每次新建
    workspace 都会删旧重建，因此 Docker 侧重启后本就不会复用挂着失效旧目录的容器。
    若将来框架改为按标签复用，此标签即可直接作为失配判据。
    """

    class _NanZiDockerWorkspace(base_workspace_class):
        def __init__(
            self,
            *,
            extra_bind_mounts: list[tuple[str, str, str]],
            resource_limits: dict[str, int] | None = None,
            tmpfs_mounts: dict[str, str] | None = None,
            extra_labels: dict[str, str] | None = None,
            **init_kwargs: Any,
        ):
            super().__init__(**init_kwargs)
            self._nanzi_extra_bind_mounts = list(extra_bind_mounts)
            self._nanzi_resource_limits = {
                key: int(value)
                for key, value in (resource_limits or {}).items()
                if value
            }
            self._nanzi_tmpfs_mounts = {
                str(path): str(opts)
                for path, opts in (tmpfs_mounts or {}).items()
                if str(path).strip()
            }
            self._nanzi_extra_labels = {
                str(key): str(value)
                for key, value in (extra_labels or {}).items()
                if str(key).strip() and str(value).strip()
            }

        async def _create_and_start_container(self) -> None:
            """Create the container with the parent and child bind mounts."""
            import os

            from agentscope.workspace._docker._docker_backend import DockerBackend
            from agentscope.workspace._docker._make_dockerfile import (
                CONTAINER_WORKDIR,
            )

            config: dict[str, Any] = {
                "Image": self._image_tag,
                "Cmd": ["sleep", "infinity"],
                "WorkingDir": CONTAINER_WORKDIR,
                "Labels": {
                    "agentscope.workspace": "true",
                    "agentscope.workspace.id": self.workspace_id,
                    # 末尾合并平台附加标签；框架识别用的两个基础标签不可被覆盖。
                    # 注意：当前 aiodocker 的 create_or_replace 用 identical(config,
                    # inspect) 比较、键集合天然不同，实际是「每次都删旧重建」——这个
                    # 标签是前向兼容/可观测元数据，不是当前的复用判据。
                    **{
                        key: value
                        for key, value in self._nanzi_extra_labels.items()
                        if key not in ("agentscope.workspace", "agentscope.workspace.id")
                    },
                },
            }
            merged_env = dict(self.env or {})
            # 只读直挂技能目录下运行 Python 脚本时禁止尝试写 __pycache__，减少无谓
            # 的只读文件系统 IO 报错。
            merged_env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
            config["Env"] = [f"{key}={value}" for key, value in merged_env.items()]

            host_config: dict[str, Any] = {
                # 启用 Docker 内置 tini 作为 PID 1：容器主命令是 ``sleep infinity``，
                # 它不会对脱离父进程的孤儿进程调用 wait()，长跑容器会不断累积
                # ``<defunct>`` 僵尸进程并耗尽下方 ``PidsLimit`` 配额。
                "Init": True,
            }
            binds: list[str] = []
            if self.host_workdir is not None:
                os.makedirs(self.host_workdir, exist_ok=True)
                binds.append(
                    f"{os.path.abspath(self.host_workdir)}:{CONTAINER_WORKDIR}:rw",
                )
            for source, target, mode in self._nanzi_extra_bind_mounts:
                if mode != "ro":
                    os.makedirs(source, exist_ok=True)
                binds.append(f"{os.path.abspath(source)}:{target}:{mode}")
            if binds:
                host_config["Binds"] = binds
            if self._nanzi_tmpfs_mounts:
                host_config["Tmpfs"] = dict(self._nanzi_tmpfs_mounts)

            # 资源上限：Docker 沙箱是宿主机（DooD 下与平台共用内核与内存）上的兄弟
            # 容器，不设 cgroups 限制时，一行死循环 / 内存爆破 / fork bomb 就能把宿主
            # 机打进 OOM，由内核随机挑选牺牲品（可能是平台进程、MySQL 或 Redis）。
            # 因此默认必须有上限，但允许通过配置项按部署规格调整（见
            # ``_resolve_docker_sandbox_resource_limits``）。
            limits = self._nanzi_resource_limits
            memory_bytes = limits.get("memory_bytes")
            if memory_bytes:
                host_config["Memory"] = memory_bytes
                # 与 Memory 相等 = 不给 swap 留余量：否则内存打满后容器会继续吃
                # 宿主机 swap，整机卡死而不是单容器被杀。
                host_config["MemorySwap"] = memory_bytes
            if limits.get("nano_cpus"):
                host_config["NanoCPUs"] = limits["nano_cpus"]
            if limits.get("pids_limit"):
                # 阻断 fork bomb：默认值要能容纳 pip/uv 的并发编译，又要挡得住无限 fork。
                host_config["PidsLimit"] = limits["pids_limit"]

            # Linux 宿主机上 `host.docker.internal` 不会自动解析（那是 Docker
            # Desktop 的特性）。沙箱里的 `nanzi-credential` 要回连平台取凭据，
            # 解析不了就报「连不上平台」——错出现在用户脚本里，很容易被当成
            # 凭据权限问题去查。macOS / Windows 由 Docker Desktop 提供，重复添加
            # 在旧版 Docker 上会报 invalid host-gateway，所以按平台判断。
            if platform.system() == "Linux":
                host_config.setdefault("ExtraHosts", []).append(
                    "host.docker.internal:host-gateway"
                )

            config["HostConfig"] = host_config

            self._container = await self._client.containers.create_or_replace(
                name=f"as_ws_{self.workspace_id}",
                config=config,
            )
            await self._container.start()
            self._backend = DockerBackend(self._container, CONTAINER_WORKDIR)

    return _NanZiDockerWorkspace(
        extra_bind_mounts=extra_bind_mounts,
        resource_limits=resource_limits,
        tmpfs_mounts=tmpfs_mounts,
        extra_labels=extra_labels,
        **kwargs,
    )
