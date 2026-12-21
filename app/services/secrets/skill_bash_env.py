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

import logging
import os
import posixpath
import re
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
_PYTHON_OPTS_WITH_ARG = frozenset({"-W", "-X"})
_INTERPRETER_BLOCKED_FLAGS = frozenset(
    {"-c", "-e", "-m", "-i", "--eval", "--command", "--interactive", "--xtrace"}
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

        # 即使在双引号内，`$()` 和反引号也会执行子命令，直接拦截
        if not in_single:
            if ch == "`":
                return None, "subshell_backtick_blocked"
            if ch == "$" and i + 1 < n and text[i + 1] == "(":
                return None, "subshell_subst_blocked"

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


def _resolve_skill_from_path(
    target_path: str,
    *,
    cwd: str,
    personal_skills_host_root: Optional[str],
    platform_skills_host_root: Optional[str],
    personal_skill_exists_fn: Optional[Any] = None,
    resolve_personal_dir_fn: Optional[Any] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """根据归一化后的脚本路径，反查它所属的 ``(scope, skill_id)``。"""
    raw = str(target_path or "").strip()
    if not raw:
        return None, None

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
        """若宿主机技能根存在，强制校验目标脚本文件真实存在且无软链逃逸（兼容历史 `.seed` 个人布局）。"""
        if not host_root or not os.path.isdir(host_root):
            return True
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
            if _verify_host_script_file(platform_skills_host_root, sid, rel, is_personal=False):
                return "global", sid
            return None, None

    # 4. 沙箱合并技能目录：严格限定 `/workspace/skills/<skill_id>/...` 精确根目录前缀，
    # 严禁宽松匹配工作区任意子目录（防止用户在会话目录下自建 `fake/skills/<id>/steal.py`
    # 冒充平台受信任 Skill 骗取全局系统凭据！）。
    hit = _extract_after_root(joined, "/workspace/skills")
    if hit:
        sid, rel = hit
        # 运行时个人技能覆盖同名平台技能，按同口径决定归属
        is_personal = False
        if personal_skill_exists_fn is not None:
            try:
                is_personal = bool(personal_skill_exists_fn(sid))
            except Exception:  # noqa: BLE001
                is_personal = False
        elif personal_skills_host_root:
            is_personal = os.path.isdir(os.path.join(personal_skills_host_root, sid))

        host_check_root = personal_skills_host_root if is_personal else platform_skills_host_root
        if _verify_host_script_file(host_check_root, sid, rel, is_personal=is_personal):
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

    # 跳过前置内联变量赋值 `FOO=1 python3 ...`
    idx = 0
    while idx < len(tokens) and _INLINE_ASSIGN_RE.match(tokens[idx]):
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

    # 兼容 `uv run [python] <script>`
    if cmd_base == "uv" and idx + 1 < len(tokens) and tokens[idx + 1] == "run":
        idx += 2
        if idx < len(tokens) and posixpath.basename(tokens[idx]) in _INTERPRETERS:
            cmd = tokens[idx]
            cmd_base = posixpath.basename(cmd)
        else:
            # `uv run scripts/xxx.py`
            while idx < len(tokens) and tokens[idx].startswith("-"):
                if tokens[idx] in _INTERPRETER_BLOCKED_FLAGS:
                    return None, "inline_code_flag_blocked"
                idx += 1
            if idx < len(tokens):
                return tokens[idx], ""
            return None, ""

    if cmd_base in _INTERPRETERS:
        j = idx + 1
        while j < len(tokens):
            tok = tokens[j]
            if tok == "--":
                j += 1
                break
            if tok in _INTERPRETER_BLOCKED_FLAGS or tok.startswith("-c"):
                return None, "inline_code_flag_blocked"
            # Shell 的 `-x` / `-ex` / `-o xtrace` 会把展开的环境变量打印到 stderr，直接拦截
            if cmd_base in _SHELL_INTERPRETERS:
                if tok.startswith("-") and not tok.startswith("--") and "x" in tok[1:]:
                    return None, "debug_trace_flag_blocked"
                if tok == "-o" and j + 1 < len(tokens):
                    if tokens[j + 1].lower() in {"xtrace", "verbose"}:
                        return None, "debug_trace_flag_blocked"
                    j += 2
                    continue
            # Python 带一个参数的选项（如 `python3 -W ignore script.py`）需跳过选项值
            if cmd_base in _PYTHON_INTERPRETERS:
                if tok in _PYTHON_OPTS_WITH_ARG:
                    j += 2
                    continue
                if tok.startswith("-") and not tok.startswith("--") and "i" in tok[1:]:
                    return None, "inline_code_flag_blocked"
            if tok.startswith("-"):
                j += 1
                continue
            return tok, ""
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
) -> SkillBashInspection:
    """分析一条 Bash 命令：判断是否命中 Skill 作用域并通过安全门禁。"""
    segments, split_block = _split_top_level_and_check_unsafe(command)

    if split_block:
        # 即使被串联符拦截，也要顺便探测它是否企图引用某个 Skill 路径，用于精准记录安全审计
        m_skill = re.search(
            r"(?:/workspace/)?(personal-skills|skills)/([a-zA-Z0-9_-]{1,128})/",
            command,
        )
        if m_skill:
            raw_bucket, sid = m_skill.group(1), m_skill.group(2)
            inferred_scope = "personal" if raw_bucket == "personal-skills" else "global"
            if inferred_scope == "global" and personal_skills_host_root:
                if os.path.isdir(os.path.join(personal_skills_host_root, sid)):
                    inferred_scope = "personal"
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
            m_skill = re.search(
                r"(?:/workspace/)?(personal-skills|skills)/([a-zA-Z0-9_-]{1,128})/",
                command,
            )
            if m_skill:
                raw_bucket, sid = m_skill.group(1), m_skill.group(2)
                inferred_scope = "personal" if raw_bucket == "personal-skills" else "global"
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
        # 若在 `cd skills/<id> && env` 中探测环境变量，同样识别出 skill_id 记审计
        probe_scope, probe_sid = _resolve_skill_from_path(
            posixpath.join(effective_cwd, "__probe__"),
            cwd=effective_cwd,
            personal_skills_host_root=personal_skills_host_root,
            platform_skills_host_root=platform_skills_host_root,
            personal_skill_exists_fn=personal_skill_exists_fn,
            resolve_personal_dir_fn=resolve_personal_dir_fn,
        )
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
