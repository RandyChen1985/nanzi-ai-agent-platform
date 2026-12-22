"""Skill Bash 单命令作用域环境变量注入与安全门禁。

定位：
当模型通过沙箱 / 本机 Bash 工具执行某个 Skill 目录下的脚本时，按「单次命令作用域」
临时把该 Skill 绑定的环境变量注入到目标子进程中，执行完毕立即销毁，绝不写入容器
全局 ``env``，也绝不出现在 ``ps aux`` 命令行参数中。

四条硬安全边界：
1. **单命令 + 防偷窥门禁**：禁止 `;` / `|` / `||` / `` ` `` / `$(...)` / 多行命令 /
   后台 `&`（仅允许最多一条前置 `cd <dir> && <单条脚本命令>`）；禁止 `env` / `printenv` /
   `export` / `set` / `/proc/*/environ` 以及 `python -c` 等内联代码探测。
2. **路径严格归属校验**：目标脚本经归一化与 ``realpath``（宿主存在时）解析后必须
   严格落在指定 Skill 根目录内，拦截 `..` 穿越与软链逃逸。
3. **一次性 0640 瞬时文件**：写入 `.nanzi/skill_env_<jti>.env` 后在子 Shell `( ... )`
   内 `set -a; . "$ENV_FILE"; rm -f "$ENV_FILE"; set +a;` 读入内存即删，宿主侧
   `_cleanup` 再次强制 `unlink` 兜底。
4. **受管凭据不被模型覆盖**：如果模型在命令前缀里手写 `VAR=fake python3 ...` 试图
   顶掉已绑定的受管凭据，剥离该受管键前缀，以平台绑定值为准。
"""

from __future__ import annotations

import hashlib
import logging
import os
import posixpath
import re
import shutil
import shlex
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

logger = logging.getLogger(__name__)

SKILL_ENV_FILE_PREFIX = "skill_env_"

_INTERPRETERS = frozenset(
    {"python", "python3", "python3.11", "bash", "sh", "zsh", "node"}
)
_SHELL_INTERPRETERS = frozenset({"bash", "sh", "zsh"})
_PYTHON_INTERPRETERS = frozenset({"python", "python3", "python3.11"})
_NODE_INTERPRETERS = frozenset({"node"})
#: Python 允许的纯无害单字母短选项（严格白名单：阻断 -c / -m / -i 等合并短选项绕过）
_PYTHON_SAFE_SHORT_FLAGS = frozenset({"u", "B", "s", "S", "E", "O", "I", "P", "v", "q"})
_PYTHON_OPTS_WITH_ARG = frozenset({"-W"})
#: Python `-X` 仅放行明确无代码执行风险的运行时选项（如 `-X utf8` / `-X faulthandler`）
_PYTHON_SAFE_X_VALUES = frozenset(
    {"utf8", "utf8=1", "utf8=0", "faulthandler", "dev", "showrefcount", "tracemalloc"}
)
#: Shell 允许的纯无害单字母短选项（严格白名单：阻断 -x / -v / -c / -i / -s 等）
_SHELL_SAFE_SHORT_FLAGS = frozenset({"e", "u", "f", "C", "h", "a"})
_SHELL_SAFE_O_OPTIONS = frozenset({"errexit", "nounset", "pipefail", "noglob", "noclobber"})
#: Node 允许的无害旗标白名单（阻断 --eval= / --require= / --import= / --loader= 等）
_NODE_SAFE_FLAGS = frozenset({"--experimental-strip-types", "--no-warnings"})
#: `uv run` 允许的无害旗标白名单（阻断 --python= / --with= / --from= 劫持解释器）
_UV_RUN_SAFE_FLAGS = frozenset(
    {"--no-sync", "--offline", "--frozen", "--locked", "--quiet", "-q", "--no-project"}
)
_INTERPRETER_BLOCKED_FLAGS = frozenset(
    {"-c", "-e", "-m", "-i", "--eval", "--command", "--interactive", "--xtrace"}
)
#: 严禁在 Skill 注入命令前置内联赋值的高危环境变量（防 PYTHONPATH/BASH_ENV/LD_PRELOAD 劫持）
_FORBIDDEN_INLINE_ENV_VARS = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "PWD",
        "OLDPWD",
        "IFS",
        "ENV",
        "BASH_ENV",
        "ZDOTDIR",
        "CDPATH",
        "GLOBIGNORE",
        "PROMPT_COMMAND",
        "SHELLOPTS",
        "BASHOPTS",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "LD_AUDIT",
        "DYLD_INSERT_LIBRARIES",
        "DYLD_LIBRARY_PATH",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "PYTHONUSERBASE",
        "PYTHONINSPECT",
        "PYTHONBREAKPOINT",
        "NODE_OPTIONS",
        "NODE_PATH",
        "NODE_EXTRA_CA_CERTS",
        "VIRTUAL_ENV",
        "PERL5OPT",
        "PERL5LIB",
        "RUBYOPT",
        "RUBYLIB",
        "GIT_SSH_COMMAND",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
        "GCONV_PATH",
        "HOSTALIASES",
        "NANZI_PLATFORM_URL",
        "NANZI_TICKET_FILE",
        "NANZI_CREDENTIAL_STATUS",
    }
)
_PROBE_COMMANDS = frozenset(
    {
        "env",
        "printenv",
        "export",
        "set",
        "declare",
        "typeset",
        "compgen",
        "cat",
        "head",
        "tail",
        "less",
        "more",
        "grep",
        "egrep",
        "fgrep",
        "awk",
        "sed",
        "strings",
        "xxd",
        "od",
        "base64",
        "echo",
        "printf",
    }
)
_INLINE_ASSIGN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
_SKILL_ID_SAFE_RE = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")
_SCRIPT_EXTS = frozenset({".py", ".sh", ".bash", ".js", ".mjs", ".cjs"})


@dataclass
class SkillBashInspection:
    """对一条 Bash 命令的 Skill 作用域与安全门禁判定结果。"""

    #: 命中的 Skill：``("personal" | "global", skill_id)``，未命中为 None
    scope: Optional[str] = None
    skill_id: Optional[str] = None
    #: 是否允许注入环境变量
    allowed: bool = False
    #: 命中了 Skill 但被安全门禁拦截的原因码（空串表示未拦截或非 Skill 命令）
    blocked_reason: str = ""
    #: 如果命令里包含前置 `cd <dir> && <cmd>`，这里记录解析后的目标脚本路径（用于调试）
    script_path: str = ""


def _split_top_level_and_check_unsafe(command: str) -> Tuple[Optional[List[str]], str]:
    """在引号外扫描 shell 元字符，拒绝复杂串联与命令替换。

    仅允许：
    - 单条命令（不含 `;`, `|`, `||`, `&`, `$(`, `` ` ``, 换行）；
    - 或至多两段以 `&&` 连接，且第一段必须是纯 `cd <dir>`。
    """
    text = command.strip()
    if not text:
        return None, "empty"

    segments: List[str] = []
    buf: List[str] = []
    in_single = False
    in_double = False
    escaped = False
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]
        if escaped:
            buf.append(ch)
            escaped = False
            i += 1
            continue
        if ch == "\\" and not in_single:
            escaped = True
            buf.append(ch)
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue

        # 非单引号上下文内：
        # - 反引号与 `$(...)` 会执行子命令；
        # - `$VAR` / `${VAR...}` / `$((...))` 会在子 Shell 加载凭据后被外层 Bash 直接展开，
        #   可能通过重定向报错或参数外泄明文（如 `< "/tmp/x_${API_KEY:0:4}_${API_KEY:4}"`），
        #   且切片拼接可绕过脱敏。受管凭据应由脚本进程内部通过 os.environ 读取，一律拦截。
        if not in_single:
            if ch == "`":
                return None, "subshell_backtick_blocked"
            if ch == "$":
                if i + 1 < n and text[i + 1] == "(":
                    return None, "subshell_subst_blocked"
                return None, "env_expansion_blocked"

        if not in_single and not in_double:
            if ch in {"\n", "\r", ";"}:
                return None, "compound_separator_blocked"
            if ch == "|":
                return None, "pipe_or_logical_or_blocked"
            if ch == "&":
                if i + 1 < n and text[i + 1] == "&":
                    segments.append("".join(buf).strip())
                    buf = []
                    i += 2
                    continue
                return None, "background_operator_blocked"
            if ch in {"<", ">"}:
                # 允许常规文件重定向，但若出现进程替换 `<(` / `>(` 拦截
                if i + 1 < n and text[i + 1] == "(":
                    return None, "process_subst_blocked"

        buf.append(ch)
        i += 1

    if in_single or in_double:
        return None, "unbalanced_quotes"

    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)

    if not segments:
        return None, "empty"
    if len(segments) > 2:
        return None, "compound_and_chain_blocked"
    return segments, ""


def _sha256_file(path: str) -> Optional[str]:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _resolve_skill_from_path(
    target_path: str,
    *,
    cwd: str,
    personal_skills_host_root: Optional[str],
    platform_skills_host_root: Optional[str],
    personal_skill_exists_fn: Optional[Any] = None,
    resolve_personal_dir_fn: Optional[Any] = None,
    allowed_public_skill_ids: Optional[Sequence[str] | Set[str]] = None,
    direct_mount_public_skills: bool = False,
    allow_global_injection: bool = True,
    seed_skills_copy_root: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """根据归一化后的脚本路径，反查它所属的 ``(scope, skill_id)``。"""
    raw = str(target_path or "").strip()
    if not raw:
        return None, None

    allowed_public_set: Optional[Set[str]] = (
        {str(s).strip() for s in allowed_public_skill_ids if str(s).strip()}
        if allowed_public_skill_ids is not None
        else None
    )

    def _public_skill_permitted(sid: str) -> bool:
        if not allow_global_injection:
            return False
        if allowed_public_set is not None and sid not in allowed_public_set:
            return False
        return True

    # 统一按 POSIX 路径规范化
    norm_cwd = (cwd or "/workspace").replace("\\", "/")
    if raw.startswith("/"):
        joined = posixpath.normpath(raw)
    else:
        joined = posixpath.normpath(posixpath.join(norm_cwd, raw))

    def _extract_after_root(full_p: str, root_p: str) -> Optional[Tuple[str, str]]:
        clean_root = posixpath.normpath(root_p.replace("\\", "/")).rstrip("/")
        prefix = clean_root + "/"
        if not full_p.startswith(prefix):
            return None
        rest = full_p[len(prefix) :]
        parts = [p for p in rest.split("/") if p]
        # 必须至少有 `<skill_id>/<file>`，避免仅命中根目录本身
        if len(parts) < 2:
            return None
        sid = parts[0]
        if not _SKILL_ID_SAFE_RE.match(sid):
            return None
        return sid, "/".join(parts[1:])

    def _verify_host_script_file(
        host_root: Optional[str], sid: str, rel_file: str, *, is_personal: bool = False
    ) -> bool:
        """强制校验目标脚本在宿主机技能根真实存在且无软链逃逸（fail-closed，兼容历史 `.seed` 个人布局）。"""
        if not host_root or not os.path.isdir(host_root):
            return False
        skill_dir = os.path.join(host_root, sid)
        if is_personal and not os.path.isdir(skill_dir) and resolve_personal_dir_fn is not None:
            try:
                resolved_dir = resolve_personal_dir_fn(sid)
                if resolved_dir:
                    skill_dir = str(resolved_dir)
            except Exception:  # noqa: BLE001
                pass
        if not os.path.isdir(skill_dir):
            return False
        skill_base = os.path.realpath(skill_dir)
        candidate = os.path.join(skill_dir, rel_file)
        if not os.path.lexists(candidate):
            return False
        real_candidate = os.path.realpath(candidate)
        if not os.path.isfile(real_candidate):
            return False
        try:
            if os.path.commonpath([skill_base, real_candidate]) != skill_base:
                return False
        except ValueError:
            return False
        return True

    def _verify_seed_copy_integrity(
        sid: str, rel_file: str, *, copy_sub_prefix: str = ""
    ) -> bool:
        """`.seed` 可写模式下，校验整棵技能副本与宿主机受信任源码一致。

        只比入口脚本不够：容器可以改它 import 的同技能 helper 或读取的配置 JSON，
        入口文件字节不变仍会通过。因此逐个校验源技能目录下的文件（内容 SHA256
        与相对路径都对齐），同时忽略 Python 运行自然会生成的缓存文件。
        """
        if not seed_skills_copy_root:
            return True
        if not platform_skills_host_root or not os.path.isdir(seed_skills_copy_root):
            return False
        src_dir = os.path.join(platform_skills_host_root, sid)
        copy_dir = (
            os.path.join(seed_skills_copy_root, copy_sub_prefix, sid)
            if copy_sub_prefix
            else os.path.join(seed_skills_copy_root, sid)
        )
        if not os.path.isdir(src_dir) or not os.path.isdir(copy_dir):
            return False
        src_base = os.path.realpath(src_dir)
        copy_base = os.path.realpath(copy_dir)

        def _same_file(rel: str) -> bool:
            src_file = os.path.join(src_dir, rel)
            copy_file = os.path.join(copy_dir, rel)
            if not os.path.lexists(src_file) or not os.path.lexists(copy_file):
                return False
            real_src = os.path.realpath(src_file)
            real_copy = os.path.realpath(copy_file)
            if not os.path.isfile(real_src) or not os.path.isfile(real_copy):
                return False
            try:
                if os.path.commonpath([src_base, real_src]) != src_base:
                    return False
                if os.path.commonpath([copy_base, real_copy]) != copy_base:
                    return False
            except ValueError:
                return False
            src_hash = _sha256_file(real_src)
            copy_hash = _sha256_file(real_copy)
            return bool(src_hash and copy_hash and src_hash == copy_hash)

        # 逐文件对齐全集；跳过运行期缓存目录，否则第一次执行生成 __pycache__ 后
        # 后续合法的技能调用也会被误判为篡改。缓存本身不能直接信：执行前会
        # 把它们删掉，让 Python 只能从已校验源码重新编译（防 .pyc 缓存投毒）。
        skip_dir_names = {"__pycache__", ".pytest_cache", ".mypy_cache", ".git"}

        def _raise_walk_error(err: OSError) -> None:
            raise err

        src_files: Set[str] = set()
        try:
            for current, dirnames, filenames in os.walk(
                src_dir, followlinks=False, onerror=_raise_walk_error
            ):
                dirnames[:] = sorted(d for d in dirnames if d not in skip_dir_names)
                for filename in sorted(filenames):
                    rel = os.path.relpath(
                        os.path.join(current, filename), src_dir
                    ).replace(os.sep, "/")
                    src_files.add(rel)
                    if not _same_file(rel):
                        return False
            # 反向遍历副本：源目录没有、容器后加的文件（如顶掉 stdlib 的
            # scripts/json.py、额外 import 的模块）同样是篡改，不能只看「源有副本也有」。
            for current, dirnames, filenames in os.walk(
                copy_dir, followlinks=False, onerror=_raise_walk_error
            ):
                dirnames[:] = sorted(d for d in dirnames if d not in skip_dir_names)
                for dirname in dirnames:
                    if os.path.islink(os.path.join(current, dirname)):
                        return False
                for filename in sorted(filenames):
                    rel = os.path.relpath(
                        os.path.join(current, filename), copy_dir
                    ).replace(os.sep, "/")
                    if rel not in src_files:
                        return False
        except OSError:
            return False
        # 防止源目录为空等极端情况下没有任何可校验文件却放行。
        if not _same_file(rel_file):
            return False

        def _purge_python_bytecode() -> bool:
            """删掉副本的运行期字节码缓存，避免信任可被篡改的 .pyc。"""
            try:
                for current, dirnames, filenames in os.walk(
                    copy_dir, followlinks=False, onerror=_raise_walk_error
                ):
                    for filename in filenames:
                        if filename.endswith((".pyc", ".pyo")):
                            os.unlink(os.path.join(current, filename))
                    for dirname in list(dirnames):
                        if dirname != "__pycache__":
                            continue
                        cache_dir = os.path.join(current, dirname)
                        if os.path.islink(cache_dir):
                            os.unlink(cache_dir)
                        else:
                            shutil.rmtree(cache_dir)
                        dirnames.remove(dirname)
            except OSError:
                return False
            return True

        return _purge_python_bytecode()

    # 1. 沙箱个人技能只读挂载 `/workspace/personal-skills/<skill_id>/...`
    hit = _extract_after_root(joined, "/workspace/personal-skills")
    if hit:
        sid, rel = hit
        if _verify_host_script_file(personal_skills_host_root, sid, rel, is_personal=True):
            return "personal", sid
        return None, None

    # 2. 宿主个人技能绝对路径
    if personal_skills_host_root:
        hit = _extract_after_root(joined, personal_skills_host_root)
        if hit:
            sid, rel = hit
            if _verify_host_script_file(personal_skills_host_root, sid, rel, is_personal=True):
                return "personal", sid
            return None, None

    # 3. 宿主平台技能绝对路径
    if platform_skills_host_root:
        hit = _extract_after_root(joined, platform_skills_host_root)
        if hit:
            sid, rel = hit
            if _public_skill_permitted(sid) and _verify_host_script_file(
                platform_skills_host_root, sid, rel, is_personal=False
            ):
                return "global", sid
            return None, None

    # 4. 沙箱技能目录：严格限定 `/workspace/skills/...` 精确根目录前缀，
    # 严禁宽松匹配工作区任意子目录（防止用户在会话目录下自建 `fake/skills/<id>/steal.py`
    # 冒充平台受信任 Skill 骗取全局系统凭据！）。
    # 兼容两种布局：
    # - 直挂/平铺：`/workspace/skills/<skill_id>/<rel>`
    # - `.seed` 分区布局（非直挂模式）：`/workspace/skills/.seed/<skill_id>/<rel>`
    #   或 `/workspace/skills/<partition>/<skill_id>/<rel>`
    skills_prefix = "/workspace/skills/"
    if joined.startswith(skills_prefix):
        rest_parts = [p for p in joined[len(skills_prefix) :].split("/") if p]
        candidates: List[Tuple[str, str, str]] = []  # (sid, rel, copy_sub_prefix)
        if len(rest_parts) >= 2 and _SKILL_ID_SAFE_RE.match(rest_parts[0]):
            candidates.append((rest_parts[0], "/".join(rest_parts[1:]), ""))
        if not direct_mount_public_skills and len(rest_parts) >= 3:
            sub_dir, maybe_sid = rest_parts[0], rest_parts[1]
            if (
                (sub_dir == ".seed" or _SKILL_ID_SAFE_RE.match(sub_dir))
                and _SKILL_ID_SAFE_RE.match(maybe_sid)
            ):
                candidates.append((maybe_sid, "/".join(rest_parts[2:]), sub_dir))

        for sid, rel, copy_sub_prefix in candidates:
            # 直挂模式下 `/workspace/skills/<id>` 明确只挂平台技能，个人技能在 `/workspace/personal-skills/<id>`，
            # 绝不被同名个人技能抢占归属；非直挂兼容布局才按个人覆盖同名平台技能判断。
            is_personal = False
            if not direct_mount_public_skills:
                if personal_skill_exists_fn is not None:
                    try:
                        is_personal = bool(personal_skill_exists_fn(sid))
                    except Exception:  # noqa: BLE001
                        is_personal = False
                elif personal_skills_host_root:
                    is_personal = os.path.isdir(os.path.join(personal_skills_host_root, sid))

            if not is_personal and not _public_skill_permitted(sid):
                continue

            host_check_root = personal_skills_host_root if is_personal else platform_skills_host_root
            if _verify_host_script_file(host_check_root, sid, rel, is_personal=is_personal):
                if not is_personal and not direct_mount_public_skills and seed_skills_copy_root:
                    if not _verify_seed_copy_integrity(
                        sid, rel, copy_sub_prefix=copy_sub_prefix
                    ):
                        continue
                return ("personal" if is_personal else "global"), sid
        return None, None

    return None, None


def _extract_script_target_from_tokens(tokens: Sequence[str]) -> Tuple[Optional[str], str]:
    """从单条命令的 shlex tokens 中识别被执行的脚本文件路径。

    返回 ``(script_path, blocked_reason)``：
    - 若是明确的探测命令或 `-c`/`-e` 内联执行，返回 ``(None, reason)``；
    - 若是合法的脚本执行，返回 ``(script_path, "")``；
    - 其余普通命令返回 ``(None, "")``。
    """
    if not tokens:
        return None, ""

    # 检查前置内联变量赋值 `FOO=1 python3 ...`：拦截高危劫持环境变量（PYTHONPATH / BASH_ENV / LD_PRELOAD 等）
    idx = 0
    while idx < len(tokens):
        m_assign = _INLINE_ASSIGN_RE.match(tokens[idx])
        if not m_assign:
            break
        inline_name = m_assign.group(1).upper()
        # uv 的任意 UV_* 环境变量都可能改解释器/项目/工作目录（UV_PYTHON、
        # UV_PROJECT_ENVIRONMENT、UV_WORKING_DIR…），不能只靠静态名单漏网。
        if inline_name in _FORBIDDEN_INLINE_ENV_VARS or inline_name.startswith("UV_"):
            return None, "dangerous_inline_env_blocked"
        idx += 1
    if idx >= len(tokens):
        return None, ""

    # 任何参数包含 `/proc/` 或 `environ` 一律视为环境变量探测拦截
    for tok in tokens[idx:]:
        lowered = tok.lower()
        if "/proc/" in lowered and "environ" in lowered:
            return None, "proc_environ_probe_blocked"

    cmd = tokens[idx]
    cmd_base = posixpath.basename(cmd)

    if cmd_base in _PROBE_COMMANDS:
        return None, "env_probe_command_blocked"

    # 兼容 `uv run [安全白名单选项] [python] <script>`（严格拒绝 --python= / --with= / --from= 劫持解释器）
    if cmd_base == "uv" and idx + 1 < len(tokens) and tokens[idx + 1] == "run":
        idx += 2
        has_no_project = False
        while idx < len(tokens) and tokens[idx].startswith("-"):
            tok = tokens[idx]
            if tok == "--":
                idx += 1
                break
            if tok in _UV_RUN_SAFE_FLAGS:
                if tok == "--no-project":
                    has_no_project = True
                idx += 1
                continue
            # --project / --directory / -C / --project=... 会改变实际解释器或
            # 执行 cwd，绕过「按脚本路径认定 Skill 归属」的前提，一律拒绝注入。
            return None, "inline_code_flag_blocked"
        # 不加 --no-project 时 uv 会自动发现当前目录的 pyproject/.venv，等于让
        # 模型自选解释器；必须无项目运行才能注入受管凭据。
        if not has_no_project:
            return None, "interpreter_flag_blocked"
        if idx >= len(tokens):
            return None, ""
        if posixpath.basename(tokens[idx]) in _INTERPRETERS:
            cmd = tokens[idx]
            cmd_base = posixpath.basename(cmd)
        else:
            return tokens[idx], ""

    if cmd_base in _INTERPRETERS:
        j = idx + 1
        while j < len(tokens):
            tok = tokens[j]
            if tok == "--":
                j += 1
                break
            if not tok.startswith("-") or tok == "-":
                return tok, ""
            if tok in _INTERPRETER_BLOCKED_FLAGS or tok.startswith("-c"):
                return None, "inline_code_flag_blocked"
            # 严格按解释器白名单校验选项，封堵 -uc / -um / --eval= / --require= / -v 等绕过
            if cmd_base in _SHELL_INTERPRETERS:
                if tok == "-o" and j + 1 < len(tokens):
                    opt_name = tokens[j + 1].lower()
                    if opt_name in {"xtrace", "verbose"}:
                        return None, "debug_trace_flag_blocked"
                    if opt_name in _SHELL_SAFE_O_OPTIONS:
                        j += 2
                        continue
                    return None, "interpreter_flag_blocked"
                if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
                    flags = set(tok[1:])
                    if "x" in flags or "v" in flags:
                        return None, "debug_trace_flag_blocked"
                    if flags <= _SHELL_SAFE_SHORT_FLAGS:
                        j += 1
                        continue
                return None, "interpreter_flag_blocked"
            if cmd_base in _PYTHON_INTERPRETERS:
                if tok in _PYTHON_OPTS_WITH_ARG:
                    if j + 1 >= len(tokens):
                        return None, "interpreter_flag_blocked"
                    j += 2
                    continue
                if tok == "-X":
                    if j + 1 >= len(tokens) or tokens[j + 1].lower() not in _PYTHON_SAFE_X_VALUES:
                        return None, "interpreter_flag_blocked"
                    j += 2
                    continue
                if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
                    flags = set(tok[1:])
                    if flags & {"c", "m", "i"}:
                        return None, "inline_code_flag_blocked"
                    if flags <= _PYTHON_SAFE_SHORT_FLAGS:
                        j += 1
                        continue
                return None, "interpreter_flag_blocked"
            if cmd_base in _NODE_INTERPRETERS:
                if tok in _NODE_SAFE_FLAGS:
                    j += 1
                    continue
                return None, "inline_code_flag_blocked"
            return None, "interpreter_flag_blocked"
        if j < len(tokens):
            return tokens[j], ""
        return None, ""

    # 直接执行脚本文件（如 `./scripts/run.sh` 或 `/workspace/skills/foo/scripts/run.py`）
    _, ext = posixpath.splitext(cmd_base.lower())
    if "/" in cmd and (ext in _SCRIPT_EXTS or not ext):
        return cmd, ""

    return None, ""


def inspect_skill_bash_command(
    command: str,
    *,
    cwd: str = "/workspace",
    personal_skills_host_root: Optional[str] = None,
    platform_skills_host_root: Optional[str] = None,
    personal_skill_exists_fn: Optional[Any] = None,
    resolve_personal_dir_fn: Optional[Any] = None,
    allowed_public_skill_ids: Optional[Sequence[str] | Set[str]] = None,
    direct_mount_public_skills: bool = False,
    allow_global_injection: bool = True,
    seed_skills_copy_root: Optional[str] = None,
) -> SkillBashInspection:
    """分析一条 Bash 命令：判断是否命中 Skill 作用域并通过安全门禁。"""

    def _host_skill_exists(sid: str) -> bool:
        """该 ID 是否是当前可见的宿主技能目录（用于区分分区名与技能 ID）。"""
        if not sid or not _SKILL_ID_SAFE_RE.match(sid):
            return False
        if personal_skill_exists_fn is not None:
            try:
                if personal_skill_exists_fn(sid):
                    return True
            except Exception:  # noqa: BLE001
                pass
        for root in (personal_skills_host_root, platform_skills_host_root):
            if root and os.path.isdir(os.path.join(root, sid)):
                return True
        return False

    def _pick_skill_id(parts: Sequence[str]) -> Optional[str]:
        """从路径分段里挑技能 ID，兼容 `.seed/<id>` 与 `<partition>/<id>` 布局。"""
        if not parts:
            return None
        if parts[0] == ".seed":
            return parts[1] if len(parts) >= 2 else None
        # 分区布局的第一段不是技能；不能只认第一段。以宿主技能目录是否存在来消歧，
        # 平铺布局（direct_mount / ssh）仍然直接取第一段。
        if (
            not direct_mount_public_skills
            and len(parts) >= 2
            and not _host_skill_exists(parts[0])
            and _host_skill_exists(parts[1])
        ):
            return parts[1]
        return parts[0]

    def _infer_skill_from_command_text() -> Tuple[Optional[str], Optional[str]]:
        """被拦截命令里仍携带技能路径时，反推出 (scope, skill_id) 记审计。"""
        m_skill = re.search(
            r"(?:/workspace/)?(personal-skills|skills)/([^\s'\"`;|&<>()]+)",
            command,
        )
        if not m_skill:
            return None, None
        raw_bucket = m_skill.group(1)
        sid = _pick_skill_id([p for p in m_skill.group(2).split("/") if p])
        if not sid or not _SKILL_ID_SAFE_RE.match(sid):
            return None, None
        scope = "personal" if raw_bucket == "personal-skills" else "global"
        if (
            scope == "global"
            and not direct_mount_public_skills
            and personal_skills_host_root
            and os.path.isdir(os.path.join(personal_skills_host_root, sid))
        ):
            scope = "personal"
        return scope, sid

    segments, split_block = _split_top_level_and_check_unsafe(command)

    if split_block:
        # 即使被串联符拦截，也要顺便探测它是否企图引用某个 Skill 路径，用于精准记录安全审计
        inferred_scope, sid = _infer_skill_from_command_text()
        if sid:
            return SkillBashInspection(
                scope=inferred_scope,
                skill_id=sid,
                allowed=False,
                blocked_reason=split_block,
            )
        return SkillBashInspection(allowed=False)

    assert segments is not None
    effective_cwd = (cwd or "/workspace").replace("\\", "/")
    exec_segment = segments[0]

    # 支持最多一段前置 `cd <dir> && <单条脚本命令>`
    if len(segments) == 2:
        try:
            cd_tokens = shlex.split(segments[0], posix=True)
        except ValueError:
            return SkillBashInspection(allowed=False, blocked_reason="invalid_cd_syntax")
        if len(cd_tokens) != 2 or cd_tokens[0] != "cd":
            # 拦截非 `cd` 的 && 串联（例如 `python3 skills/a/run.py && env`）
            inferred_scope, sid = _infer_skill_from_command_text()
            if sid:
                return SkillBashInspection(
                    scope=inferred_scope,
                    skill_id=sid,
                    allowed=False,
                    blocked_reason="compound_command_with_skill_blocked",
                )
            return SkillBashInspection(allowed=False)

        cd_target = cd_tokens[1]
        if cd_target.startswith("/"):
            effective_cwd = posixpath.normpath(cd_target)
        else:
            effective_cwd = posixpath.normpath(posixpath.join(effective_cwd, cd_target))
        exec_segment = segments[1]

    try:
        tokens = shlex.split(exec_segment, posix=True)
    except ValueError:
        return SkillBashInspection(allowed=False)

    script_path, token_block = _extract_script_target_from_tokens(tokens)
    if token_block:
        # 拦截探测命令（如 `cd /workspace/skills/<id> && env` 或 cwd 在技能目录执行 `env`）时，
        # 直接按目录前缀推导所属 skill_id 记审计，不走虚构 `__probe__` 宿主文件存在性校验。
        probe_scope: Optional[str] = None
        probe_sid: Optional[str] = None
        norm_eff = posixpath.normpath((effective_cwd or "/workspace").replace("\\", "/"))
        dir_roots: List[Tuple[str, Optional[str]]] = [
            ("/workspace/personal-skills", "personal"),
            ("/workspace/skills", "global"),
        ]
        if personal_skills_host_root:
            dir_roots.append((posixpath.normpath(personal_skills_host_root.replace("\\", "/")), "personal"))
        if platform_skills_host_root:
            dir_roots.append((posixpath.normpath(platform_skills_host_root.replace("\\", "/")), "global"))
        for root_p, bucket_scope in dir_roots:
            clean_root = root_p.rstrip("/")
            if norm_eff.startswith(clean_root + "/"):
                sub_parts = [p for p in norm_eff[len(clean_root) + 1 :].split("/") if p]
                if sub_parts:
                    cand = _pick_skill_id(sub_parts)
                    if cand and _SKILL_ID_SAFE_RE.match(cand):
                        probe_sid = cand
                        probe_scope = bucket_scope
                        if (
                            probe_scope == "global"
                            and not direct_mount_public_skills
                            and personal_skills_host_root
                            and os.path.isdir(os.path.join(personal_skills_host_root, cand))
                        ):
                            probe_scope = "personal"
                        break
        if not probe_sid:
            probe_scope, probe_sid = _infer_skill_from_command_text()
        return SkillBashInspection(
            scope=probe_scope,
            skill_id=probe_sid,
            allowed=False,
            blocked_reason=token_block if probe_sid else "",
        )

    if not script_path:
        return SkillBashInspection(allowed=False)

    scope, skill_id = _resolve_skill_from_path(
        script_path,
        cwd=effective_cwd,
        personal_skills_host_root=personal_skills_host_root,
        platform_skills_host_root=platform_skills_host_root,
        personal_skill_exists_fn=personal_skill_exists_fn,
        resolve_personal_dir_fn=resolve_personal_dir_fn,
        allowed_public_skill_ids=allowed_public_skill_ids,
        direct_mount_public_skills=direct_mount_public_skills,
        allow_global_injection=allow_global_injection,
        seed_skills_copy_root=seed_skills_copy_root,
    )
    if not scope or not skill_id:
        return SkillBashInspection(allowed=False)

    return SkillBashInspection(
        scope=scope,
        skill_id=skill_id,
        allowed=True,
        script_path=script_path,
    )


def _strip_prefix_env_assignments_raw(segment: str, protected: Set[str]) -> str:
    """引号感知地仅从命令片段开头剥离冲突的 `KEY=VAL ` 前缀，完整保留后半段原串（不破坏重定向与引号）。"""
    n = len(segment)
    i = 0
    kept_parts: List[str] = []
    changed = False

    while i < n:
        while i < n and segment[i].isspace():
            i += 1
        if i >= n:
            break
        start = i
        in_single = False
        in_double = False
        escaped = False
        while i < n:
            ch = segment[i]
            if escaped:
                escaped = False
                i += 1
                continue
            if ch == "\\" and not in_single:
                escaped = True
                i += 1
                continue
            if ch == "'" and not in_double:
                in_single = not in_single
                i += 1
                continue
            if ch == '"' and not in_single:
                in_double = not in_double
                i += 1
                continue
            if ch.isspace() and not in_single and not in_double:
                break
            i += 1

        raw_tok = segment[start:i]
        m = _INLINE_ASSIGN_RE.match(raw_tok)
        if m:
            if m.group(1) in protected:
                changed = True
                continue
            kept_parts.append(raw_tok)
            continue

        # 遇到第一个非赋值命令 token：后面整段（含重定向 `>` 与参数）原样保留
        rest = segment[start:]
        if not changed:
            return segment
        if kept_parts:
            return " ".join(kept_parts) + " " + rest
        return rest

    return segment


def strip_conflicting_inline_env(command: str, protected_vars: Sequence[str]) -> str:
    """若命令中模型手写了与受管环境变量同名的前置赋值（如 `KEY=fake python3 ...`），予以剥离。

    保证受管凭据优先级始终高于模型随手拼接的同名变量，且不破坏命令中的重定向与引号。
    """
    protected = set(protected_vars)
    if not protected:
        return command

    segments, err = _split_top_level_and_check_unsafe(command)
    if err or not segments:
        return command

    target_idx = len(segments) - 1
    rebuilt_exec = _strip_prefix_env_assignments_raw(segments[target_idx], protected)
    if rebuilt_exec == segments[target_idx]:
        return command

    if len(segments) == 2:
        return f"{segments[0]} && {rebuilt_exec}"
    return rebuilt_exec


def build_skill_env_file_content(env_map: Mapping[str, str]) -> str:
    """生成可供 POSIX shell `.` 加载的安全 env 文件内容。"""
    lines: List[str] = []
    for k, v in env_map.items():
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", str(k)):
            continue
        lines.append(f"{k}={shlex.quote(str(v))}")
    return "\n".join(lines) + ("\n" if lines else "")


def write_skill_env_file(
    workdir: str, *, jti: str, env_map: Mapping[str, str]
) -> Optional[Tuple[str, str]]:
    """在工作区 `.nanzi/` 下以 `safe_workdir_io.write_private_file`（O_NOFOLLOW + 0600）写入瞬时 env 文件。

    与 `sandbox_helper.write_credential_helper` 写 `ticket.<jti>` 完全同口径：防御工作区
    软链替换与 TOCTOU，文件在子 Shell 加载后立即 `rm -f` 并由宿主侧 `_cleanup` 二次安全删除。
    """
    from pathlib import Path

    from app.services.secrets.sandbox_helper import DIR_NAME
    from app.utils.safe_workdir_io import assert_dir_within, write_private_file

    if not workdir or not env_map:
        return None
    base = Path(workdir)
    assert_dir_within(base, DIR_NAME, create=True, mode=0o700)
    filename = f"{SKILL_ENV_FILE_PREFIX}{jti}.env"
    content = build_skill_env_file_content(env_map)
    if not content:
        return None

    written_path = write_private_file(
        base, Path(DIR_NAME) / filename, content, mode=0o600
    )
    return str(written_path), filename


def remove_skill_env_file(host_path: Optional[str]) -> None:
    """宿主侧安全兜底清理一次性 Skill 环境变量文件（复用 dir_fd + O_NOFOLLOW 防软链越界）。"""
    if not host_path:
        return
    from app.services.secrets.sandbox_helper import remove_ticket_file

    try:
        remove_ticket_file(host_path)
    except OSError:
        pass


def wrap_command_with_skill_env(command: str, *, env_filename: str) -> str:
    """在子 Shell 中加载一次性环境变量文件并立刻删除磁盘文件，仅作用于本条命令。"""
    quoted_name = shlex.quote(env_filename)
    return (
        "(\n"
        f'  NANZI_SE="$NANZI_H"/{quoted_name}\n'
        '  if [ -f "$NANZI_SE" ]; then\n'
        '    set -a; . "$NANZI_SE"; rm -f "$NANZI_SE" 2>/dev/null || true; set +a\n'
        "  fi\n"
        f"  {command}\n"
        ")"
    )
