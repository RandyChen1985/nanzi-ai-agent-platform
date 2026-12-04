# -*- coding: utf-8 -*-
"""Sandbox container thin MCP server (Inline).

This module builds the MCP client configuration handed to the
AgentScope :class:`DockerWorkspace` / :class:`E2BWorkspace` via their
``default_mcps`` argument.

Constraint recap (see the platform design notes):

* The platform cannot copy arbitrary modules into the runtime image —
  ``extra_pip`` only pulls real PyPI packages and the gateway app is
  owned by AgentScope. The gateway always ships ``mcp``, ``fastapi``
  and ``uvicorn`` inside the container venv.
* STDIO MCP servers are spawned by the in-container gateway as plain
  subprocesses (``command`` + ``args`` as a list — no shell involved),
  so we expose the container-side bash/file tools through an inline
  ``python -c <script>`` FastMCP stdio server. ``BaseWorkspace`` uses
  ``model_dump(mode="json")`` to push the configuration into the
  gateway, which keeps this fully deterministic with zero image
  changes.

The script is kept as a single Python ``str`` so it can be compiled
and unit-tested on the host while also being executable inside the
container by ``python``.

Interpreter resolution matters: the gateway always ships ``mcp`` inside
its own virtualenv (``/root/.agentscope/.venv``), but a stock
``python:3.11-slim`` sandbox image does NOT install ``mcp`` into the
system Python. If the MCP subprocess is spawned as plain ``python`` and
``PATH`` does not point at the gateway venv first, the ``sandbox`` MCP
registration fails with ``ModuleNotFoundError: No module named 'mcp'``
inside the gateway. Kubernetes sandboxes therefore pin the absolute
gateway-venv interpreter; Docker/E2B sandboxes keep the default
``python`` resolution.
"""

from __future__ import annotations

import hashlib
from typing import Any

from agentscope.mcp import MCPClient  # type: ignore[attr-defined]
from agentscope.mcp import StdioMCPConfig  # type: ignore[attr-defined]

# Name used for the injected container tool server. Stored under
# ``<workdir>/.mcp`` and exposed to the model as ``<name>::<tool>``.
CONTAINER_MCP_NAME = "sandbox"

# Working directory inside the container/sandbox. Matches
# AgentScope's ``CONTAINER_WORKDIR``.
CONTAINER_WORKDIR = "/workspace"

# Absolute interpreter of the AgentScope gateway virtualenv inside the
# sandbox container. The gateway always installs ``mcp`` (plus fastapi /
# uvicorn / httpx2) there, while the stock ``python:3.11-slim`` system
# Python does not. Kubernetes sandbox pods must spawn the inline ``sandbox``
# MCP server with this interpreter so the ``mcp`` import in ``_INLINE_SERVER``
# resolves (``mcp.server.mcpserver.MCPServer`` on mcp 2.x, with a
# ``mcp.server.fastmcp.FastMCP`` fallback for mcp 1.x); a bare ``python``
# command can silently resolve to the system interpreter and make the whole
# MCP registration fail (HTTP 500 in the gateway, and no usable Bash tool
# downstream).
K8S_GATEWAY_VENV_PYTHON = "/root/.agentscope/.venv/bin/python"

# AgentScope 网关运行时还需这些工具链核心依赖（官方 _GATEWAY_BASE_REQUIREMENTS
# 只含 certifi/mcp/uvicorn/fastapi/httpx/httpx2，而 gateway 加载/调用 MCP 与
# Bash 工具时会全量 import agentscope.tool：tool/_types→_utils 需 docstring_parser；
# _toolkit 需 jinja2；_builtin 需 aiofiles/tree_sitter/tree_sitter_bash/python-frontmatter）。
# 缺失表现为沙箱 Bash 报 "HTTP 500: No module named 'xxx'"。
# 注意：mcp/httpx2/certifi 属于**上游 base requirements**（2.0.11 起 mcp 放开到
# >=2.0.0 并新增 httpx2），不在本清单里；K8s 预置镜像脚本自己那份 BASE_REQS 必须
# 同时覆盖两者，见 k8s_deploy/build-k8s-sandbox-image.sh 的 BASE_REQS 注释，一致性由
# tests/test_k8s_sandbox_image_gateway_deps.py 与上游常量比对。
# 清单用于三处，且三处的 extra_pip 必须完全一致——它会写进 requirements.txt 并
# 参与镜像 tag 的 SHA256 计算，任何一处不一致都会让预构建镜像无法命中：
# ① K8sWorkspace 的 ``extra_pip``：K8s 冷启动 bootstrap 的
#    ``uv pip install <_GATEWAY_BASE_REQUIREMENTS + extra_pip>`` 一并安装
#    （未配预置镜像的 Pod 也覆盖）；② k8s_deploy/build-k8s-sandbox-image.sh 的
#    BASE_REQS（预置镜像）；③ DockerWorkspace 的 ``extra_pip``：运行时构造与
#    docker_prebuild 预构建两处。
# 已按干净 venv 实测：装齐后 import agentscope.mcp + agentscope.tool
# （含 Bash/Read/Write/Edit/Glob/Grep 等内置工具）全部通过。
#
# ③ 是 AgentScope 2.0.9 带来的回归修复。2.0.9 的 feee4634（#2803）把沙箱镜像里
# agentscope 的安装从 ``uv pip install "agentscope"`` 改成 ``--no-deps``，前提是
# "requirements.txt 已覆盖 gateway 的 import"。但平台在容器内跑的是内置 Bash /
# Read / Write 等工具，会 import ``agentscope.tool``，远超 gateway 自身的 import
# 面，于是 2.0.7 及以前"Docker 镜像天然完整、不受影响"的假设失效，Bash 直接报
# "HTTP 500: No module named 'docstring_parser'"。上游 2.0.10dev 尚未修复，
# 故由平台侧统一以 extra_pip 补齐。
GATEWAY_EXTRA_PIP: tuple[str, ...] = (
    "docstring_parser",
    "jinja2",
    "aiofiles",
    "tree_sitter",
    "tree_sitter_bash",
    "python-frontmatter",
)

# The inline stdio MCP server. It must be syntactically valid
# Python and use only the stdlib + ``mcp`` (already present in the
# gateway venv). ``run(transport="stdio")`` blocks serving requests.
_INLINE_SERVER = '''\
import json
import os
import re
import signal
import subprocess

# mcp 2.x 把 FastMCP 改名为 MCPServer，且 mcp.server.fastmcp 在 2.x 里是一 import
# 就抛 ModuleNotFoundError 的提示桩。沙箱网关装的是哪个大版本由镜像决定（新镜像随
# agentscope 2.0.11+ 装 2.x，旧镜像仍是 1.x），这里两者都要能跑。
try:
    from mcp.server.mcpserver import MCPServer as _SandboxMCPServer
except ImportError:  # mcp < 2.0
    from mcp.server.fastmcp import FastMCP as _SandboxMCPServer

_ROOT = os.environ.get("SANDBOX_WORKDIR", "/workspace")
mcp = _SandboxMCPServer("sandbox")

#: 沙箱内 Python 环境的四个事实，模型踩坑后必须立刻被告知（否则它只会换包名重试）：
#:   1. ``pip`` 是系统 Python 的（/usr/local），默认 ``python`` 是网关 venv，看不见；
#:   2. 正确姿势是 ``uv pip install --target /workspace/.pylibs`` + ``PYTHONPATH``；
#:   3. 容器可写层是临时的，只有 /workspace 会保留；
#:   4. 装进 venv 本次可用、回收即丢——值得提醒一句，但不阻断。
_PIP_HINT = (
    "检测到直接使用 `pip install`：容器里的 pip 指向系统 Python，默认 python"
    "（网关 venv /root/.agentscope/.venv）看不到装上的包，import 会失败。"
    "请改用 `uv pip install --target /workspace/.pylibs <包名>`，执行时加 "
    "`PYTHONPATH=/workspace/.pylibs`。"
)
_VENV_INSTALL_HINT = (
    "本次安装落在容器 venv：当前会话可用，但沙箱回收/重启后会消失。"
    "需要跨会话保留请加 `--target /workspace/.pylibs`，运行时设 `PYTHONPATH=/workspace/.pylibs`。"
)
_MISSING_MODULE_HINT = (
    "缺少 Python 模块：请用 `uv pip install --target /workspace/.pylibs <包名>` 安装（不要用 pip），"
    "执行时设 `PYTHONPATH=/workspace/.pylibs`。注意容器可写层是临时的，装的包在沙箱回收/重启后失效；"
    "只有 /workspace 下的内容会保留。"
)
_COMMAND_MISSING_HINT = (
    "命令不存在：先用 `command -v <cmd>` 确认再使用。沙箱只预装基础命令；"
    "系统级安装（apt-get / npm -g）会写进容器可写层，沙箱回收后失效，且可能影响同容器其他任务。"
)


def _dependency_hints(command, stdout, stderr, exit_code):
    """Return actionable hints for the common sandbox environment traps."""
    hints = []
    command = command or ""
    combined = (stdout or "") + (stderr or "")
    if re.search(r"(?:^|[^A-Za-z0-9_-])pip3?\\s+install\\b", command) and "uv pip" not in command:
        hints.append(_PIP_HINT)
    if re.search(r"uv\\s+pip\\s+install\\b", command) and not re.search(
        r"--(?:target|prefix)\\b", command
    ):
        hints.append(_VENV_INSTALL_HINT)
    if "No module named" in combined:
        hints.append(_MISSING_MODULE_HINT)
    if exit_code == 127 or "command not found" in (stderr or ""):
        hints.append(_COMMAND_MISSING_HINT)
    return hints


def _abspath(path: str) -> str:
    root = os.path.abspath(_ROOT)
    p = os.path.abspath(os.path.join(root, os.path.expanduser(path)))
    if os.path.commonpath([root, p]) != root:
        raise ValueError("path escapes workspace: " + path)
    return p


#: bash 超时的兜底值（秒）。平台会通过 ``timeout_seconds`` 显式下发本轮实际预算
#: （比平台 deadline 提前 0.5s），这里只在没有平台配置时兜底。历史实现把 600s
#: 硬编码在 ``subprocess.run`` 里，导致平台配 180s 时容器仍会跑满 600s。
_DEFAULT_BASH_TIMEOUT_SECONDS = 600

#: 单个命令允许的最大预算，与工具级超时上限同口径（1 天）。
_MAX_BASH_TIMEOUT_SECONDS = 86400


def _terminate_process_group(process):
    """终止命令所在的整个进程组。

    只 ``kill`` 直接子进程 ``bash`` 会留下 ``python train.py``、后台任务这类
    孤儿孙进程；命令本来就跑在独立 session（``start_new_session=True``）里，
    所以按进程组发 SIGTERM → SIGKILL 可以一次收干净。

    SIGTERM 的等待窗口刻意压到 1s：平台外侧预算只比这里晚 0.5s，留给"命令无视
    SIGTERM"的余地越小，平台越有机会拿到这份 ``timed_out`` 结果而不是自己先判超时。
    """
    try:
        pgid = os.getpgid(process.pid)
    except OSError:
        pgid = None
    for sig, wait_seconds in ((signal.SIGTERM, 1.0), (signal.SIGKILL, 0.5)):
        try:
            if pgid is None:
                process.kill()
            else:
                os.killpg(pgid, sig)
        except OSError:
            return
        try:
            process.wait(timeout=wait_seconds)
            return
        except subprocess.TimeoutExpired:
            continue


@mcp.tool()
def bash(
    command: str,
    cwd: str = ".",
    description: str = "",
    timeout_seconds: float = 0,
) -> str:
    """Run a shell command inside the sandbox and return its output.

    Args:
        command: The shell command line to execute.
        cwd: Relative directory under the configured sandbox workdir to run in.
        description: What this command is for, 10-25 中文字 / 8-20 English words
            (e.g. "检查 5432 端口是否被占用"). Shown in the user's execution
            timeline next to the command; do not restate the command itself.
        timeout_seconds: 平台下发的执行预算（秒）。到点会终止**整个进程组**并返回
            ``timed_out: true``。0 表示使用兜底值。
    """
    workdir = _ROOT if cwd in ("", ".") else _abspath(cwd)
    try:
        budget = float(timeout_seconds or 0)
    except (TypeError, ValueError):
        budget = 0.0
    if not (budget > 0):
        budget = float(_DEFAULT_BASH_TIMEOUT_SECONDS)
    budget = min(budget, float(_MAX_BASH_TIMEOUT_SECONDS))

    try:
        process = subprocess.Popen(
            ["bash", "-lc", command],
            cwd=workdir,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
    except OSError as exc:
        return json.dumps(
            {"ok": False, "error": "command failed to start: " + str(exc)}
        )

    try:
        # 用 Popen + communicate 而不是 subprocess.run：run 的 timeout 只 kill
        # 直接子进程，且无法按进程组收尾。
        stdout, stderr = process.communicate(timeout=budget)
        timed_out = False
    except subprocess.TimeoutExpired:
        _terminate_process_group(process)
        try:
            stdout, stderr = process.communicate(timeout=1.0)
        except subprocess.TimeoutExpired:
            stdout, stderr = "", ""
        timed_out = True

    if timed_out:
        return json.dumps(
            {
                "ok": False,
                "timed_out": True,
                "killed": True,
                # 平台专用标记：结果片的状态纠正只认它，避免把用户命令自己打印的
                # {"timed_out": true} 误判成"这条命令超时了"。
                "_nanzi_timed_out": True,
                "error": "command timed out after %gs and was terminated"
                % budget,
                "stdout": (stdout or "")[-100000:],
                "stderr": (stderr or "")[-100000:],
            }
        )

    payload = {
        "ok": process.returncode == 0,
        "exit_code": process.returncode,
        "stdout": (stdout or "")[-100000:],
        "stderr": (stderr or "")[-100000:],
    }
    hints = _dependency_hints(
        command, stdout or "", stderr or "", process.returncode
    )
    if hints:
        payload["hints"] = hints
    return json.dumps(payload)


@mcp.tool()
def read(path: str, offset: int = 0, limit: int = 2000) -> str:
    """Read a text file inside the sandbox.

    Args:
        path: File path relative to the configured sandbox workdir.
        offset: Zero-based starting line.
        limit: Max number of lines to return.
    """
    p = _abspath(path)
    if not os.path.isfile(p):
        return json.dumps({"ok": False, "error": "no such file: " + path})
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"ok": False, "error": str(exc)})
    chunk = lines[offset: offset + limit]
    return json.dumps({
        "ok": True,
        "content": "".join(chunk),
        "total_lines": len(lines),
        "start_line": offset,
    })


@mcp.tool()
def write(path: str, content: str) -> str:
    """Create or overwrite a text file inside the sandbox.

    Args:
        path: File path relative to the configured sandbox workdir. Parent dirs created.
        content: Full file content to write.
    """
    p = _abspath(path)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(content)
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"ok": False, "error": str(exc)})
    return json.dumps({"ok": True, "path": path})


@mcp.tool()
def glob(pattern: str, cwd: str = ".") -> str:
    """List files under the configured sandbox workdir matching a glob pattern.

    Args:
        pattern: Glob pattern relative to the configured sandbox workdir, e.g. **/*.py.
        cwd: Subdirectory to search in.
    """
    import glob as _glob

    base = _ROOT if cwd in ("", ".") else _abspath(cwd)
    if ".." in str(pattern or "").replace("\\\\", "/").split("/"):
        raise ValueError("path escapes workspace: " + str(pattern))
    _abspath(os.path.join(base, str(pattern or "")))
    matches = _glob.glob(pattern, root_dir=base, recursive=True)
    return json.dumps({"ok": True, "files": sorted(matches)[:500]})


mcp.run(transport="stdio")
'''


def build_container_tool_mcp(
    workdir: str = CONTAINER_WORKDIR,
    *,
    interpreter: str = "python",
) -> MCPClient:
    """Return the stateful STDIO MCP handshake for the sandbox tools.

    The gateway (inside the container) spawns ``<interpreter> -c <script>``
    with its default inherited environment; we pin a container-side
    working directory via ``cwd`` and expose it under
    :data:`CONTAINER_MCP_NAME`. Docker sandboxes bind the user's host
    workspace to this logical path; the platform's host-side file tools
    translate it back to the real user workspace for previews and artifacts.

    ``interpreter`` defaults to ``python`` (resolved through ``PATH``),
    which is correct for Docker/E2B sandboxes whose gateway venv is already
    first on ``PATH``. Kubernetes sandbox pods must pass
    :data:`K8S_GATEWAY_VENV_PYTHON` so the MCP child process uses the venv
    that actually ships the ``mcp`` package (see module docstring).
    """
    resolved_workdir = str(workdir or CONTAINER_WORKDIR).strip()
    if not resolved_workdir.startswith("/"):
        raise ValueError("sandbox workdir must be an absolute path")
    interpreter_cmd = (interpreter or "python").strip()
    if not interpreter_cmd:
        raise ValueError("sandbox MCP interpreter must not be empty")
    return MCPClient(
        name=CONTAINER_MCP_NAME,
        is_stateful=True,
        mcp_config=StdioMCPConfig(
            command=interpreter_cmd,
            args=["-c", _INLINE_SERVER],
            cwd=resolved_workdir,
            env={"SANDBOX_WORKDIR": resolved_workdir},
        ),
    )


def container_tool_mcp_spec(workdir: str = CONTAINER_WORKDIR) -> dict[str, Any]:
    """Return the gateway-consumed JSON for the sandbox tool server."""
    return build_container_tool_mcp(workdir=workdir).model_dump(mode="json")


def sandbox_mcp_fingerprint() -> str:
    """内置 sandbox MCP 的「世代指纹」：内联脚本 + 两侧 agentscope/mcp 版本。

    用途只有一个：把「这条 MCP 属于哪一代」写成可比较的短串，供重建日志与后续
    排查对齐。**不参与**是否重建的判定——判定看的是「能不能拿到 bash」这个结果，
    因为 ``.mcp`` 的格式由上游控制（v1 裸列表 / v2 嵌套字典），解析它只会把平台
    绑死在上游私有格式上。

    为什么把版本一起算进去：脚本本身兼容 mcp 1.x/2.x，但真正决定子进程能否起来的是
    沙箱 venv 里的 ``mcp`` 与网关 ``agentscope`` 的版本组合。只哈希脚本文本的话，
    「脚本没变、镜像换了」这种失配在日志里看不出区别。
    """
    from importlib.metadata import version

    parts = [_INLINE_SERVER]
    for package in ("agentscope", "mcp"):
        try:
            parts.append(f"{package}=={version(package)}")
        except Exception:  # pragma: no cover - 仅在包元数据异常时触发
            parts.append(f"{package}==?")
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]
