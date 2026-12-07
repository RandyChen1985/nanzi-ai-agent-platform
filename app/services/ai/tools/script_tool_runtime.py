"""脚本工具执行器：把一段 Python 脚本放进**当前会话沙箱**里跑一次。

为什么不是直接 ``sys.executable``：平台的沙箱是分策略的（local / docker / k8s /
e2b / ssh），Bash 工具会绑定到会话沙箱执行。脚本工具如果自己起子进程，在
docker/k8s 部署下就会跑在宿主机上，与「沙箱内执行」的承诺不符，也绕过了已有的
命令策略与取消机制。所以这里复用沙箱 bash 通道：

    docker/k8s          → await bash(command=..., cwd=<会话目录相对沙箱根>)
    local               → run_shell_command_capture(command, cwd=<会话工作区绝对路径>)

两条分支执行的是**同一条 shell 命令**，因此结果解析、超时、截断只有一套逻辑。

e2b / ssh 策略没有「宿主工作区 → 沙箱路径」映射，脚本无法定位工作区文件，
因此这两种部署下明确报错（页面也会提前禁用入口），不做「看起来能跑」的降级。

运行契约（与前端「?」指南一致）：
- 参数：stdin 收一个 JSON 对象
- 结果：stdout 文本；若能解析成 JSON 则结构化返回
- 失败：退出码非 0，stderr 作为错误详情
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from app.services.ai.tools.parameter_schema import (
    apply_user_placeholders,
    parse_parameter_schema,
)
from app.services.ai.tools.user_placeholders import UserPlaceholderError

from app.services.secrets.injection import (
    apply_script_env_bindings,
    build_env_file_content,
)
from app.services.secrets.redact import redact_text, redact_value

logger = logging.getLogger(__name__)

MAX_RESULT_BYTES = 100 * 1024
# 沙箱 bash 只保留 stdout 的**尾部** 100KB（workspace_container_mcp.bash 的
# stdout[-100000:]）。信封的退出码标记在最前面，所以单段上限必须远小于 100KB，
# 否则输出一多就先把标记裁掉，解析出「退出码未知」——看起来像脚本失败。
#
# 80KB + 8KB + 标记仍小于 100KB；同时给内置 file_to_base64 留出空间：
# 它默认最多读 48KB 文件，base64 后约 64KB，40KB 捕获会把 JSON 砍成非法文本。
STDOUT_CAPTURE_BYTES = 80 * 1024
STDERR_CAPTURE_BYTES = 8 * 1024
DEPENDENCY_INSTALL_TIMEOUT_SECONDS = 120
# workspace_container_mcp.bash 内部 subprocess.run(timeout=600)；脚本配置允许到
# 3600 秒，但沙箱分支不可能跑更久，提前按 600 秒收口，错误文案才不会自相矛盾。
SANDBOX_COMMAND_TIMEOUT_SECONDS = 600.0
# 外层 RuntimeToolSpec.invoke 用同一个平台超时做 deadline；内层预留一点，
# 让「脚本执行超时（上限 N 秒）」这条更具体的错误先返回（与 exec_command 同口径）。
INNER_TIMEOUT_MARGIN_SECONDS = 0.5
DEFAULT_TIMEOUT_SECONDS = 60.0

SCRIPT_DIR_NAME = ".script_tools"
LIBS_DIR_NAME = ".pylibs"
STAMP_DIR_NAME = ".stamps"

EXIT_MARK = "__NANZI_EXIT__:"
STDOUT_MARK = "__NANZI_STDOUT_START__"
STDERR_MARK = "__NANZI_STDERR_START__"


class ScriptToolError(RuntimeError):
    """脚本工具无法执行（沙箱不可用、工作区缺失、脚本落盘失败等）。"""


@dataclass(frozen=True)
class ScriptToolConfig:
    """执行脚本所需的配置快照（DB 行或内置定义都可以映射成它）。"""

    name: str
    code: str
    # 凭据绑定的消费方 id。缺了它 `apply_script_env_bindings` 里的
    # `getattr(config, "id", "")` 永远是空串，函数在第一道判断就 return {}，
    # 于是 env: 绑定从来没注入过——界面上绑得好好的，脚本里读到的一直是空。
    id: str = ""
    parameter_schema: Any = None
    requirements: tuple[str, ...] = ()
    timeout_seconds: Optional[int] = None
    language: str = "python"
    display_name: Optional[str] = None
    description: Optional[str] = None


@dataclass
class ShellRunResult:
    exit_code: Optional[int]
    stdout: str
    stderr: str
    timed_out: bool = False
    truncated: bool = False


@dataclass
class ScriptRunResult:
    """一次脚本调用的完整结果，供工具返回与「试运行」共用。"""

    ok: bool
    exit_code: Optional[int]
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False
    artifacts: List[str] = field(default_factory=list)
    message: str = ""
    #: 凭据未能写入脚本环境变量时的可读原因列表（不含任何明文）
    credential_denials: str = ""


def code_fingerprint(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()[:8]


def _requirements_fingerprint(requirements: tuple[str, ...]) -> str:
    joined = "\n".join(requirements)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:8]


def _result_text(result: Any) -> str:
    """MCP 工具返回 ``content`` 列表，普通 callable 返回 str。"""
    content = getattr(result, "content", None)
    if isinstance(content, (list, tuple)):
        parts = [str(getattr(block, "text", "") or "") for block in content]
        return "\n".join(part for part in parts if part)
    return str(result or "")


def build_envelope_command(run_command: str, out_file: str, err_file: str) -> str:
    """把「跑脚本 + 回传退出码/stdout/stderr」包成一条可解析的 shell 命令。

    沙箱 bash 通道只返回一段文本，不同类型的沙箱实现又不保证带退出码，
    因此这里用固定标记自描述，平台侧只解析一段文本即可。

    标记只在 ``STDOUT_MARK`` 之前生效（见 :func:`parse_envelope`）：脚本即使往
    stdout 写 ``__NANZI_EXIT__:0`` 也改不了真实退出码。
    """
    return (
        "set +e\n"
        f"{run_command} > {out_file} 2> {err_file}\n"
        "code=$?\n"
        f'echo "{EXIT_MARK}$code"\n'
        f'echo "{STDOUT_MARK}"\n'
        f"head -c {STDOUT_CAPTURE_BYTES} {out_file}\n"
        # head 输出不一定带结尾换行；不补一个空行，标记会被拼进最后一行内容里
        "echo\n"
        f'echo "{STDERR_MARK}"\n'
        f"head -c {STDERR_CAPTURE_BYTES} {err_file}\n"
        "echo\n"
    )


def parse_envelope(text: str) -> ShellRunResult:
    """解析 :func:`build_envelope_command` 的输出。

    退出码只认 ``STDOUT_MARK`` 之前的那一行：脚本自己往 stdout 写标记不影响结果。
    """
    lines = str(text or "").splitlines()
    exit_code: Optional[int] = None
    stdout_lines: List[str] = []
    stderr_lines: List[str] = []
    section = "head"

    for line in lines:
        if section == "head" and line.startswith(EXIT_MARK):
            raw = line[len(EXIT_MARK):].strip()
            try:
                exit_code = int(raw)
            except ValueError:
                exit_code = None
            continue
        if line.strip() == STDOUT_MARK and section == "head":
            section = "stdout"
            continue
        if line.strip() == STDERR_MARK and section == "stdout":
            section = "stderr"
            continue
        if section == "stdout":
            stdout_lines.append(line)
        elif section == "stderr":
            stderr_lines.append(line)

    return ShellRunResult(
        exit_code=exit_code,
        stdout="\n".join(stdout_lines).strip(),
        stderr="\n".join(stderr_lines).strip(),
    )


class ScriptToolRunner:
    """脚本执行器：可被同一绑定复用，但每次 :meth:`run` 都生成独立 run_id。"""

    def __init__(
        self,
        config: ScriptToolConfig,
        *,
        workdir: Path | str,
        sandbox_ws: Any | None = None,
        sandbox_root: str | None = None,
        user_info: Optional[Mapping[str, Any]] = None,
        conversation_id: str | None = None,
        tool_timeout_seconds: float | None = None,
    ) -> None:
        self.config = config
        self.workdir = Path(workdir).expanduser().resolve()
        self.sandbox_ws = sandbox_ws
        self.sandbox_root = sandbox_root
        self.user_info = dict(user_info or {})
        self.conversation_id = conversation_id
        # 外层已经算好的三级超时（工具级 → 脚本自带 → 版本级 → 全局）。
        # 内层必须用它：否则脚本自带超时会反过来压过用户配的工具级，
        # 「版本级放大」对没自带超时的脚本也永远不生效。
        self.tool_timeout_seconds = (
            float(tool_timeout_seconds) if tool_timeout_seconds else None
        )
        # 上次解析凭据环境变量时被拒绝的原因（停用/过期/开关没开）；
        # 只在返回 None 之后有意义，供调用方在错误信息里带出去。
        self._credential_denials: str = ""

    # ------------------------------------------------------------------ 路径

    @property
    def in_sandbox(self) -> bool:
        return self.sandbox_ws is not None

    def _sandbox_relative_cwd(self) -> str:
        """会话目录相对沙箱根的路径；容器内 ``/workspace`` 即宿主 workspace_user_root。"""
        if not self.sandbox_root:
            policy = getattr(self.sandbox_ws, "_platform_sandbox_policy", None)
            if policy in {"e2b", "ssh"}:
                raise ScriptToolError(
                    f"当前沙箱策略（{policy}）暂不支持脚本工具："
                    "该策略没有「会话工作区 → 沙箱路径」的映射，脚本无法定位工作区文件"
                )
            raise ScriptToolError("无法解析沙箱工作区根目录，脚本工具未执行")
        root = Path(self.sandbox_root).expanduser().resolve()
        try:
            relative = self.workdir.relative_to(root)
        except ValueError as exc:
            raise ScriptToolError(
                "当前会话目录不在沙箱工作区内，脚本工具未执行（已拒绝在宿主机上兜底执行）"
            ) from exc
        return relative.as_posix() or "."

    def _cwd_for_engine(self) -> str:
        return self._sandbox_relative_cwd() if self.in_sandbox else str(self.workdir)

    # ------------------------------------------------------------------ 参数

    def _effective_user_variables(self) -> Dict[str, Any]:
        """构造脚本运行时的用户占位符变量：优先显式 ``user_info``（如试跑），隔离跨用户污染。"""
        ctx_vars = dict(_current_user_variables())
        if not self.user_info:
            return ctx_vars

        from app.services.ai.tools.user_placeholders import resolve_user_variables

        explicit_vars = resolve_user_variables(self.user_info)
        explicit_uid = explicit_vars.get("user_id")
        ctx_uid = ctx_vars.get("user_id")
        if (
            explicit_uid is not None
            and ctx_uid is not None
            and str(explicit_uid) != str(ctx_uid)
        ):
            return explicit_vars
        merged = ctx_vars
        merged.update(explicit_vars)
        return merged

    def prepare_params(self, params: Mapping[str, Any]) -> Dict[str, Any]:
        _schema, properties, required = parse_parameter_schema(
            self.config.parameter_schema,
            tool_name=self.config.name,
        )
        try:
            prepared = apply_user_placeholders(
                self.config.parameter_schema,
                dict(params),
                self._effective_user_variables(),
                tool_name=self.config.name,
            )
        except UserPlaceholderError as exc:
            # 用户变量取不到是**配置/资料问题**，不是运行时故障。统一收敛成
            # ScriptToolError：试跑端点（只捕获它）与工具调用层都按可读错误呈现，
            # 而不是抛 ValueError 一路冒到框架层变成 500。
            raise ScriptToolError(str(exc)) from exc
        missing = [
            name
            for name in sorted(required)
            if name not in prepared
            or prepared[name] is None
            or (isinstance(prepared[name], str) and not prepared[name].strip())
        ]
        if missing:
            raise ScriptToolError("缺少必填参数：" + "、".join(missing))
        unknown = [name for name in prepared if properties and name not in properties]
        if unknown:
            # 不阻断执行，但写进 stderr 之外的提示里，方便排查「模型传错字段名」
            logger.info(
                "[script_tool] %s 收到未声明的参数：%s", self.config.name, ", ".join(unknown)
            )
        return prepared

    # ------------------------------------------------------------------ 落盘

    def _script_dir(self) -> Path:
        return self.workdir / SCRIPT_DIR_NAME

    def materialize(
        self, params: Mapping[str, Any], *, run_id: str | None = None
    ) -> tuple[Path, Path, Path]:
        """写入脚本 / 参数 / 依赖文件，返回 (script, params, requirements)。"""
        run_id = run_id or uuid.uuid4().hex[:8]
        script_dir = self._script_dir()
        try:
            # `.script_tools` 在工作区里、对沙箱用户可写：先逐级确认不是软链再建目录，
            # 否则 `mkdir(parents=True)` 会静默沿用容器里造出来的软链目录（review C10）。
            from app.utils.safe_workdir_io import assert_dir_within

            script_dir = assert_dir_within(
                self.workdir, SCRIPT_DIR_NAME, create=True, mode=0o770
            )
        except OSError as exc:
            raise ScriptToolError(f"无法创建脚本目录：{exc}") from exc

        stem = f"{self.config.name}.{code_fingerprint(self.config.code)}"
        script_path = script_dir / f"{stem}.py"
        # 脚本文件可按代码指纹共享；参数/依赖/输出必须按调用隔离
        params_path = script_dir / f"{stem}.{run_id}.params.json"
        requirements_path = script_dir / f"{stem}.{run_id}.requirements.txt"

        # 容器内非宿主 uid（同 gid）需要读取脚本、参数与依赖清单：统一 0640 + 目录 0770
        #（无 world 权限 `mode & 0o007 == 0`，避免 rootless 沙箱 EACCES）。
        _write_private(
            script_path, self.config.code, base=self.workdir, mode=0o640, dir_mode=0o770
        )
        _write_private(
            params_path,
            json.dumps(params, ensure_ascii=False),
            base=self.workdir,
            mode=0o640,
            dir_mode=0o770,
        )
        if self.config.requirements:
            _write_private(
                requirements_path,
                "\n".join(self.config.requirements) + "\n",
                base=self.workdir,
                mode=0o640,
                dir_mode=0o770,
            )
        return script_path, params_path, requirements_path

    async def materialize_secret_env(
        self,
        stem: str,
        run_id: str,
        *,
        denials_out: Optional[List[str]] = None,
    ) -> Optional[Path]:
        """把绑定的凭据写成环境变量文件，返回路径；没有可注入的返回 None。

        三条设计约束：

        1. **值不进命令行**：``NAME=value cmd`` 形式在 ``ps aux`` 和容器进程列表里
           都看得见，等于把凭据打印到日志里。改成写 0640（无 world 权限，同组沙箱可读）文件，命令里只出现路径。
        2. **用单引号渲染**：shell ``. file`` 会执行命令替换，凭据值里只要出现
           ``$(...)`` 就是一条任意命令执行通道（见 ``build_env_file_content``）。
        3. **执行完立即删除**：留在工作区里等于给脚本（和任何能读工作区的工具）
           一个长期可读的凭据副本。

        解析失败只降级不中断：凭据取不到时脚本照常跑，只是少了那几个变量。
        """
        self._credential_denials = ""
        try:
            # 必须带上执行身份：解析要按用户过滤绑定、按用户查脚本开关，
            # 少了它 `_current_user` 拿到空 user_id 会直接返回 {} —— 注入静默失效，
            # 脚本里那些变量永远是空的，而且不报任何错。
            script_denials: dict[str, str] = {}
            env = await apply_script_env_bindings(
                self.config, user_info=self.user_info, denials=script_denials
            )
        except Exception:  # noqa: BLE001
            logger.warning("[ScriptTool] 解析凭据环境变量失败: %s", self.config.name, exc_info=True)
            return None
        if script_denials:
            # 脚本里读到空值和读不到变量是两种崩法，但用户看到的都是「脚本报错了」。
            # 把原因写进日志和结果，至少能查到是凭据过期还是开关没开。
            # 翻成人话再拼：这些 code 是内部枚举（structured_without_path 之类），
            # 直接透给用户等于让人去猜，日志里也不好搜。
            from app.services.secrets.injection import denial_text

            detail = "；".join(
                f"{slot}（{denial_text(why)}）" for slot, why in script_denials.items()
            )
            logger.warning(
                "[ScriptTool] %s 的凭据环境变量没有注入：%s", self.config.name, detail
            )
            self._credential_denials = detail
            if denials_out is not None:
                denials_out.append(detail)
        if not env:
            return None

        env_path = self.workdir / SCRIPT_DIR_NAME / f"{stem}.{run_id}.env"
        try:
            # 容器内同组非宿主 uid 需通过 `. <env_rel>` 读取凭据文件：0640 禁止 world 访问且防 EACCES。
            _write_private(
                env_path,
                build_env_file_content(env),
                base=self.workdir,
                mode=0o640,
                dir_mode=0o770,
            )
        except OSError:
            logger.warning("[ScriptTool] 写入凭据环境变量文件失败: %s", env_path, exc_info=True)
            return None
        return env_path

    # ------------------------------------------------------------------ 依赖

    def _stamp_path(self) -> Path:
        fingerprint = _requirements_fingerprint(tuple(self.config.requirements))
        return self.workdir / LIBS_DIR_NAME / STAMP_DIR_NAME / f"{self.config.name}.{fingerprint}"

    async def ensure_requirements(
        self, requirements_path: Path, *, run_id: str | None = None
    ) -> Optional[str]:
        """确保第三方依赖已装到会话工作区的 ``.pylibs``，返回失败原因或 None。"""
        if not self.config.requirements:
            return None
        run_id = run_id or uuid.uuid4().hex[:8]
        stamp = self._stamp_path()
        libs_dir = self.workdir / LIBS_DIR_NAME
        # 目录被用户清理但 stamp 还在时，不能认为依赖仍然可用，否则脚本会
        # 直接 ModuleNotFoundError。
        if stamp.is_file() and libs_dir.is_dir():
            return None

        # shell 的 `> .pylibs/.install.out` 会在命令启动前打开文件；目录不存在时
        # 重定向直接失败，uv/pip 根本没机会把 target 建出来。首次声明依赖必踩。
        try:
            from app.utils.safe_workdir_io import assert_dir_within

            libs_dir = assert_dir_within(
                self.workdir, LIBS_DIR_NAME, create=True, mode=0o770
            )
        except OSError as exc:
            return f"无法创建依赖目录 {LIBS_DIR_NAME}：{exc}"

        install = (
            'if command -v uv >/dev/null 2>&1; then '
            f"uv pip install --target {LIBS_DIR_NAME} -r {_relative_for_command(requirements_path, self.workdir)}; "
            "else "
            f"python -m pip install --target {LIBS_DIR_NAME} -r {_relative_for_command(requirements_path, self.workdir)}; "
            "fi"
        )
        # 安装输出也按调用隔离：两个脚本并发安装时不能互相截断日志。
        envelope = build_envelope_command(
            install,
            f"{LIBS_DIR_NAME}/.install.{run_id}.out",
            f"{LIBS_DIR_NAME}/.install.{run_id}.err",
        )
        result = await self._run_shell(envelope, timeout_seconds=DEPENDENCY_INSTALL_TIMEOUT_SECONDS)
        if result.timed_out:
            return "依赖安装超时（上限 120 秒），脚本未执行"
        if result.exit_code != 0:
            # 退出码未知（None）按失败处理：写进 stamp 会让后续调用永远不再重试
            detail = (result.stderr or result.stdout or "").strip()[-1500:]
            return (
                "依赖安装失败（" + "、".join(self.config.requirements) + "），脚本未执行。"
                "常见原因：包名拼错、版本不存在、沙箱无外网。原始输出：\n" + detail
            )

        try:
            from app.utils.safe_workdir_io import assert_dir_within

            assert_dir_within(
                self.workdir,
                Path(LIBS_DIR_NAME) / STAMP_DIR_NAME,
                create=True,
                mode=0o770,
            )
            _write_private(stamp, "ok\n", base=self.workdir, mode=0o640, dir_mode=0o770)
        except OSError:
            pass
        return None

    # ------------------------------------------------------------------ 执行

    async def run(self, params: Mapping[str, Any]) -> ScriptRunResult:
        prepared = self.prepare_params(params)
        # 同一个绑定后的 runner 会在会话里被多次调用（甚至并发）；run_id 必须
        # 每次执行都新生成，不能放在 __init__ 里，否则参数/输出文件会互相覆盖。
        run_id = uuid.uuid4().hex[:8]
        script_path, params_path, requirements_path = self.materialize(
            prepared, run_id=run_id
        )

        install_error = await self.ensure_requirements(
            requirements_path, run_id=run_id
        )
        if install_error:
            return ScriptRunResult(
                ok=False,
                exit_code=None,
                stdout="",
                stderr=install_error,
                duration_ms=0,
                message=install_error,
            )

        timeout = await self.resolve_timeout()
        if self.in_sandbox:
            # 容器内 bash 通道自己 600 秒就杀进程，平台侧等待再久也没意义
            timeout = min(timeout, SANDBOX_COMMAND_TIMEOUT_SECONDS)
        stem = script_path.stem
        out_file = f"{SCRIPT_DIR_NAME}/{stem}.{run_id}.out"
        err_file = f"{SCRIPT_DIR_NAME}/{stem}.{run_id}.err"
        script_rel = _relative_for_command(script_path, self.workdir)
        params_rel = _relative_for_command(params_path, self.workdir)

        run_denials: List[str] = []
        secret_env = await self.materialize_secret_env(
            stem, run_id, denials_out=run_denials
        )
        denial_note = run_denials[0] if run_denials else ""
        env_prelude = ""
        if secret_env is not None:
            env_rel = _relative_for_command(secret_env, self.workdir)
            # ``set -a`` 让 ``. file`` 设置的变量导出给子进程；没有它，变量只在
            # 当前 shell 里存在，脚本的 os.environ 里看不到。
            env_prelude = f'set -a && . "{env_rel}" && set +a && '

        run_command = (
            env_prelude
            + f"PY=$(command -v python || command -v python3) && "
            f'PYTHONPATH={LIBS_DIR_NAME} "$PY" -u {script_rel} < {params_rel}'
        )
        envelope = build_envelope_command(run_command, out_file, err_file)

        started = time.monotonic()
        try:
            shell_result = await self._run_shell(envelope, timeout_seconds=timeout)
        finally:
            # 无论成功、失败还是超时，凭据文件都不能留在工作区；
            # 经 dir_fd 链安全 unlink，防 `.script_tools` 被沙箱换成软链导致宿主机误删外部文件（review C10）。
            if secret_env is not None:
                _safe_unlink_workdir_file(
                    self.workdir, Path(SCRIPT_DIR_NAME) / secret_env.name
                )
        duration_ms = int((time.monotonic() - started) * 1000)

        if shell_result.timed_out:
            message = f"脚本执行超时（上限 {timeout:g} 秒），已终止"
            return ScriptRunResult(
                ok=False,
                exit_code=None,
                stdout="",
                stderr=message,
                duration_ms=duration_ms,
                timed_out=True,
                message=message,
                credential_denials=denial_note,
            )

        ok = shell_result.exit_code == 0
        fail_msg = ""
        if not ok and denial_note and not shell_result.stderr.strip():
            fail_msg = f"凭据环境变量未注入：{denial_note}"
        result = ScriptRunResult(
            ok=ok,
            exit_code=shell_result.exit_code,
            stdout=shell_result.stdout,
            stderr=shell_result.stderr,
            duration_ms=duration_ms,
            message=fail_msg,
            credential_denials=denial_note,
        )
        result.artifacts = _extract_artifacts(shell_result.stdout)
        return result

    async def resolve_timeout(self) -> float:
        # 优先用外层解析好的三级超时；留半秒余量让内层先超时，
        # 从而给出「脚本执行超时」这种可读错误，而不是让外层协程被直接取消。
        if self.tool_timeout_seconds:
            return max(1.0, self.tool_timeout_seconds - INNER_TIMEOUT_MARGIN_SECONDS)
        if self.config.timeout_seconds:
            return max(1.0, float(self.config.timeout_seconds))
        try:
            from app.services.ai.runtime.agentscope.tool_timeout import (
                load_agent_max_toolcall_timeout,
            )

            configured = await load_agent_max_toolcall_timeout()
        except Exception:
            configured = DEFAULT_TIMEOUT_SECONDS
        return max(1.0, float(configured) - INNER_TIMEOUT_MARGIN_SECONDS)

    async def _run_shell(self, command: str, *, timeout_seconds: float) -> ShellRunResult:
        if self.in_sandbox:
            return await self._run_sandbox(command, timeout_seconds=timeout_seconds)
        return await self._run_local(command, timeout_seconds=timeout_seconds)

    async def _run_sandbox(self, command: str, *, timeout_seconds: float) -> ShellRunResult:
        # 先算 cwd：会话目录不在沙箱工作区内时必须直接报错，不能先去拉起容器
        sandbox_cwd = self._sandbox_relative_cwd()
        from app.services.ai.runtime.agentscope.workspace import (
            _sandbox_activity_heartbeat,
            resolve_sandbox_bash_tool,
        )

        try:
            bash_tool = await resolve_sandbox_bash_tool(self.sandbox_ws)
        except Exception as exc:  # noqa: BLE001 - 沙箱拉起失败要变成用户可读文案
            raise ScriptToolError(f"当前会话沙箱不可用，脚本工具未执行：{exc}") from exc
        if bash_tool is None:
            raise ScriptToolError("当前会话沙箱的 bash 通道不可用，脚本工具未执行")

        import asyncio

        # 直接调用底层 bash 绕过了 LazySandboxBashNativeTool 的调用中心跳；长脚本
        # 超过 sandbox_idle_time 会被 reaper 当成空闲容器回收，这里补上同一套心跳。
        # 复用已存活的真实沙箱对象时键挂在 _platform_sandbox_cache_key 上，必须一并读取。
        cache_key = (
            getattr(self.sandbox_ws, "_sandbox_cache_key", None)
            or getattr(self.sandbox_ws, "_platform_sandbox_cache_key", None)
            or getattr(self.sandbox_ws, "cache_key", None)
        )
        try:
            async with _sandbox_activity_heartbeat(cache_key=cache_key):
                # 不能比外层多留余量：外层按 RuntimeToolSpec.timeout_seconds 到点就会
                # 取消协程，内层如果更宽松，就永远轮不到它自己报「脚本执行超时」，
                # 用户只能看到外层那句笼统的超时。这里与外层同口径（本地分支亦然）。
                raw = await asyncio.wait_for(
                    _await_maybe(bash_tool(command=command, cwd=sandbox_cwd)),
                    timeout=timeout_seconds,
                )
        except asyncio.TimeoutError:
            return ShellRunResult(exit_code=None, stdout="", stderr="", timed_out=True)

        text = _result_text(raw)
        payload = _parse_sandbox_payload(text)
        if payload is not None:
            return _shell_result_from_payload(payload)

        parsed = parse_envelope(text)
        if parsed.exit_code is None and not parsed.stdout and not parsed.stderr:
            # 通道返回了无法识别的文本（例如 MCP 侧报错）：原样交给上游判断
            return ShellRunResult(exit_code=None, stdout=text, stderr="", truncated=False)
        return parsed

    async def _run_local(self, command: str, *, timeout_seconds: float) -> ShellRunResult:
        from app.services.ai.code_execution_service import run_shell_command_capture

        capture = await run_shell_command_capture(
            command,
            cwd=self.workdir,
            timeout_seconds=timeout_seconds,
        )
        if capture.timed_out:
            return ShellRunResult(exit_code=None, stdout="", stderr="", timed_out=True)
        parsed = parse_envelope(capture.stdout + "\n" + capture.stderr)
        parsed.truncated = capture.truncated
        return parsed


def _parse_sandbox_payload(text: str) -> Optional[dict]:
    """沙箱 Bash 通道返回的是 JSON，不是裸文本。

    ``workspace_container_mcp.bash()`` 返回
    ``{"ok", "exit_code", "stdout", "stderr"[, "error", "hints"]}``；
    早期实现把它当纯文本按信封解析，标记永远找不到，于是 docker/k8s 下
    每次调用都报「退出码未知」——脚本其实跑成功了。
    """
    raw = str(text or "").strip()
    if not raw.startswith("{"):
        return None
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if "exit_code" in payload:
        return payload
    # 超时形态只有 {"ok": false, "error": "command timed out"}，没有 exit_code。
    # 不识别它就会落到 raw 文本分支，被报成「退出码未知」而不是「超时」。
    error = str(payload.get("error") or "").strip()
    if payload.get("ok") is False and ("timed out" in error.lower() or "timeout" in error.lower()):
        return {"ok": False, "timed_out": True, "error": error or "command timed out"}
    return None


def _shell_result_from_payload(payload: Mapping[str, Any]) -> ShellRunResult:
    """把通道 JSON 转成执行结果：超时优先，其次信封，最后通道自己的退出码。"""
    if payload.get("timed_out") is True:
        reason = str(payload.get("error") or "").strip() or "command timed out"
        return ShellRunResult(exit_code=None, stdout="", stderr=reason, timed_out=True)

    inner_stdout = str(payload.get("stdout") or "")
    inner_stderr = str(payload.get("stderr") or "")

    parsed = parse_envelope(inner_stdout + "\n" + inner_stderr)
    if parsed.exit_code is not None:
        return parsed

    # 信封没写出来（命令在 echo 之前就失败/被容器杀掉）：用通道的退出码兜底
    raw_code = payload.get("exit_code")
    exit_code = raw_code if isinstance(raw_code, int) and not isinstance(raw_code, bool) else None
    error = str(payload.get("error") or "").strip()
    return ShellRunResult(
        exit_code=exit_code,
        stdout=parsed.stdout or inner_stdout.strip(),
        stderr=parsed.stderr or inner_stderr.strip() or error,
        truncated=False,
    )


async def _await_maybe(value: Any) -> Any:
    import inspect

    if inspect.isawaitable(value):
        return await value
    return value


def _current_user_variables() -> Mapping[str, Any]:
    try:
        from app.services.ai.tools.user_placeholders import current_user_variables

        return current_user_variables()
    except Exception:
        return {}


def _relative_for_command(path: Path, workdir: Path) -> str:
    """命令里一律用相对路径：脚本与沙箱内外路径口径一致，也避免拼绝对路径出错。"""
    try:
        return Path(path).resolve().relative_to(workdir).as_posix()
    except ValueError:
        return str(path)


def _safe_unlink_workdir_file(base: Path, rel_path: Path) -> None:
    """通过逐级 `O_DIRECTORY | O_NOFOLLOW` 打开的 `dir_fd` 安全删除工作区内文件。"""
    import stat as _stat

    o_dir = getattr(os, "O_DIRECTORY", 0)
    o_nofollow = getattr(os, "O_NOFOLLOW", 0)
    parts = [p for p in rel_path.parts if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return
    parent_parts, filename = parts[:-1], parts[-1]
    base_real = Path(os.path.realpath(base))
    if not base_real.is_dir():
        return
    fd: int | None = None
    try:
        fd = os.open(str(base_real), os.O_RDONLY | o_dir)
        for part in parent_parts:
            info = os.stat(part, dir_fd=fd, follow_symlinks=False)
            if _stat.S_ISLNK(info.st_mode) or not _stat.S_ISDIR(info.st_mode):
                logger.warning("[ScriptTool] 拒绝经符号链接删除文件: %s", rel_path)
                return
            child = os.open(part, os.O_RDONLY | o_dir | o_nofollow, dir_fd=fd)
            os.close(fd)
            fd = child
        os.unlink(filename, dir_fd=fd)
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.debug("[ScriptTool] 安全删除临时文件失败 (%s): %s", rel_path, exc)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def _write_private(
    path: Path,
    content: str,
    *,
    base: Path | None = None,
    mode: int = 0o600,
    dir_mode: int = 0o770,
) -> None:
    """参数与凭据文件按最小必要权限落盘（默认 0600，容器可读文件显式传 0640 + dir_mode 0770）。

    给出 ``base`` 时走防软链落盘（review C10）：工作区对沙箱内用户可写，
    `.script_tools` 被换成软链后，宿主机写入会落进公共技能目录或别人的工作区。
    """
    if base is not None:
        from app.utils.safe_workdir_io import write_private_file

        write_private_file(base, path, content, mode=mode, dir_mode=dir_mode)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(
        str(path),
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
        mode,
    )
    owned_fd: int | None = fd
    try:
        os.fchmod(fd, mode)
        handle = os.fdopen(fd, "w", encoding="utf-8")
        owned_fd = None
        with handle:
            handle.write(content)
    except BaseException:
        if owned_fd is not None:
            try:
                os.close(owned_fd)
            except OSError:
                pass
        raise


def _extract_artifacts(stdout: str) -> List[str]:
    try:
        payload = json.loads(stdout)
    except (ValueError, TypeError):
        return []
    if not isinstance(payload, dict):
        return []
    raw = payload.get("artifacts")
    if not isinstance(raw, (list, tuple)):
        return []
    return [str(item) for item in raw if str(item or "").strip()]


async def publish_artifacts(artifacts: List[str], *, workdir: Path) -> List[Dict[str, Any]]:
    """把脚本声明的产物登记成可下载文件（尽力而为，失败不影响脚本结果）。"""
    published: List[Dict[str, Any]] = []
    for relative in artifacts:
        candidate = Path(relative)
        source = candidate if candidate.is_absolute() else (workdir / candidate)
        try:
            from app.services.ai.tools.generated_file_tool import publish_generated_file

            payload = await publish_generated_file(str(source))
            if isinstance(payload, dict) and payload.get("download_url"):
                published.append(
                    {
                        "path": relative,
                        "filename": payload.get("filename"),
                        "download_url": payload.get("download_url"),
                        "expires_at": payload.get("expires_at"),
                    }
                )
        except Exception as exc:  # noqa: BLE001
            logger.info("[script_tool] 产物登记失败（不影响脚本结果）：%s -> %s", relative, exc)
    return published


def _truncate(text: str, limit: int = MAX_RESULT_BYTES) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", errors="ignore") + "\n…[输出已截断，上限 100KB]"


async def render_result_for_model(result: ScriptRunResult, *, workdir: Path) -> str:
    """把执行结果转成模型可读文本：成功给 stdout，失败给退出码 + stderr。

    **先脱敏再截断**：脚本 env 一旦注入，``echo $API_KEY`` 就会把明文写进
    stdout/stderr；若先按字节截断再脱敏，横跨 100KB 上限的凭据值会被腰斩，
    剩余前半段无法命中精确匹配而以明文逃逸回模型上下文。
    """
    rendered = await _render_result(result, workdir=workdir)
    return redact_text(rendered, where="脚本工具输出")


async def _render_result(result: ScriptRunResult, *, workdir: Path) -> str:
    if result.timed_out:
        msg = result.message or "脚本执行超时，已终止"
        if result.credential_denials:
            msg += f"\n凭据环境变量未注入：{result.credential_denials}"
        return redact_text(msg, where="脚本工具输出")

    if not result.ok:
        code = "未知" if result.exit_code is None else str(result.exit_code)
        safe_stderr = redact_text(
            result.stderr.strip() or result.message or "（无错误输出）",
            where="脚本工具输出",
        )
        stderr = _truncate(safe_stderr)
        head = f"脚本执行失败（退出码 {code}）"
        if result.credential_denials:
            safe_denials = redact_text(result.credential_denials, where="脚本工具输出")
            head += f"\n凭据环境变量未注入：{safe_denials}"
        if result.stdout.strip():
            safe_stdout = redact_text(result.stdout.strip(), where="脚本工具输出")
            return (
                head
                + "\n--- stdout ---\n"
                + _truncate(safe_stdout)
                + "\n--- stderr ---\n"
                + stderr
            )
        return head + "\n--- stderr ---\n" + stderr

    published = await publish_artifacts(result.artifacts, workdir=workdir) if result.artifacts else []
    denial_suffix = (
        f"\n注意：部分凭据环境变量未注入（{redact_text(result.credential_denials, where='脚本工具输出')}）"
        if result.credential_denials
        else ""
    )
    stdout = result.stdout.strip()
    if not stdout:
        return (
            "脚本执行成功，没有输出。"
            + (
                "\n已登记可下载文件：" + "、".join(item["filename"] or item["path"] for item in published)
                if published
                else ""
            )
            + denial_suffix
        )

    try:
        payload = json.loads(stdout)
    except (ValueError, TypeError):
        payload = None

    if isinstance(payload, dict):
        if published:
            payload["published_artifacts"] = published
        safe_payload = redact_value(payload, where="脚本工具输出")
        return _truncate(json.dumps(safe_payload, ensure_ascii=False))
    return _truncate(redact_text(stdout, where="脚本工具输出"))
