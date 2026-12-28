from __future__ import annotations

import ast
import fnmatch
import io
import os
import re
import shlex
import tokenize
from dataclasses import dataclass
from typing import Iterable, Literal


DeletionAction = Literal["pass", "ask", "deny"]


@dataclass(frozen=True)
class ShellDeletionDecision:
    action: DeletionAction
    reason: str = ""
    targets: tuple[str, ...] = ()
    analyzable: bool = True


_CONTROL_TOKENS = set(";&|()<>")
_DELETE_COMMANDS = {"rm", "rmdir", "unlink", "shred"}
_SHELL_WRAPPERS = {"command", "exec", "busybox"}
_SHELL_CONTROL_FLOW_KEYWORDS = {"for", "while", "until", "if", "case", "function"}
_SHELL_SEGMENT_PREFIX_KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!"}
_SHELL_INTENT_PREFIX_KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!"}
_FIND_EXEC_ACTIONS = {"-exec", "-execdir", "-ok", "-okdir"}
_FIND_OPTIONS_WITH_VALUE = {"-D"}
_XARGS_OPTIONS_WITH_VALUE = {
    "-I",
    "-L",
    "-l",
    "-n",
    "-P",
    "-s",
    "-d",
    "-E",
    "-e",
    "-a",
    "-J",
    "-R",
    "-S",
    "--replace",
    "--max-lines",
    "--max-args",
    "--max-procs",
    "--max-chars",
    "--delimiter",
    "--eof",
    "--arg-file",
    "--process-slot-var",
}
_PYTHON_OPTIONS_WITH_VALUE = {
    "-W",
    "-X",
    "--check-hash-based-pycs",
}
_SUDO_OPTIONS_WITH_VALUE = {
    "-u",
    "--user",
    "-g",
    "--group",
    "-C",
    "--chdir",
    "-R",
    "--role",
    "-t",
    "--type",
}
_SHELL_INTERPRETERS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
_PROGRAM_INTERPRETERS = {"python", "python3", "perl", "node", "ruby"}
_PYTHON_DELETE_CALLS = {
    "remove",
    "unlink",
    "rmtree",
    "rmdir",
    "rm",
    "rmsync",
    "unlinksync",
    "rmdirsync",
}
_PYTHON_SUBPROCESS_CALLS = {
    "call",
    "check_call",
    "check_output",
    "popen",
    "run",
}
_PYTHON_PATH_CONSTRUCTORS = {
    "path",
    "posixpath",
    "windowspath",
    "purepath",
    "pureposixpath",
    "purewindowspath",
    "pathlib.path",
    "pathlib.posixpath",
    "pathlib.windowspath",
    "pathlib.purepath",
    "pathlib.pureposixpath",
    "pathlib.purewindowspath",
}
_PROGRAMMATIC_DELETE_MARKERS = re.compile(
    r"\b(?:os\.(?:remove|unlink)|shutil\.rmtree|(?:fs\.)?(?:rm|rmSync|rmdir|rmdirSync|unlink|unlinkSync)|rmtree|unlink|remove)\b",
    re.IGNORECASE,
)
_PYTHON_FALLBACK_DELETE_MARKERS = re.compile(
    r"\b(?:os\.(?:remove|unlink|rmdir|system|popen)|shutil\.rmtree|rmtree|unlink|remove|rmdir|subprocess|system|popen)\b",
    re.IGNORECASE,
)
_DELETE_INTENT_MARKERS = re.compile(
    r"\b(?:rm|rmdir|unlink|shred|find|xargs|eval|delete|git\s+clean)\b",
    re.IGNORECASE,
)
_BRACE_EXPANSION_RE = re.compile(r"(?<!\$)\{[^{}]*(?:,|\.\.)[^{}]*\}")
_SIMPLE_COMMA_BRACE_RE = re.compile(r"(?<!\$)\{([^{}]+)\}")

_PROTECTED_SYSTEM_ROOTS = (
    "/",
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/home",
    "/lib",
    "/lib64",
    "/media",
    "/mnt",
    "/opt",
    "/proc",
    "/root",
    "/run",
    "/sbin",
    "/srv",
    "/sys",
    "/tmp",
    "/usr",
    "/var",
    "/app",
    "/app/data",
    "/app/data/skills",
    # macOS global roots, in addition to the Unix roots above.
    "/Applications",
    "/Library",
    "/Network",
    "/System",
    "/Users",
    "/Volumes",
    "/private",
    "/cores",
)


def assess_shell_deletion(
    command: str,
    *,
    cwd: str | os.PathLike[str] | None = None,
    protected_roots: Iterable[str] = (),
) -> ShellDeletionDecision:
    """Classify shell deletion operations without executing the command.

    Protected roots and full-content wildcard operations are hard denied.
    Other deletion operations require an explicit permission confirmation.
    Commands that cannot be statically analyzed are never auto-allowed.
    """
    current_dir = _canonical_path(os.fspath(cwd) if cwd is not None else os.getcwd())
    roots = _build_protected_roots(current_dir, protected_roots)
    return _assess_command(command or "", current_dir=current_dir, roots=roots, depth=0)


def _assess_command(
    command: str,
    *,
    current_dir: str,
    roots: set[str],
    depth: int,
) -> ShellDeletionDecision:
    if not command.strip():
        return ShellDeletionDecision("pass")

    if depth > 2:
        return ShellDeletionDecision(
            "ask",
            "删除命令嵌套层级无法安全解析，需要确认",
            analyzable=False,
        )

    shell_source = _shell_source_without_heredocs(command)
    try:
        tokens = _shell_tokens(shell_source)
    except ValueError:
        if _DELETE_INTENT_MARKERS.search(shell_source):
            return ShellDeletionDecision(
                "ask",
                "删除命令解析失败，需要确认",
                analyzable=False,
            )
        return ShellDeletionDecision("pass")

    decisions: list[ShellDeletionDecision] = []
    for segment in _split_shell_segments(tokens):
        decision = _assess_segment(
            segment,
            command=shell_source,
            current_dir=current_dir,
            roots=roots,
            depth=depth,
        )
        if decision.action == "deny":
            return decision
        if decision.action == "ask":
            decisions.append(decision)

    for sub_cmd in _iter_unquoted_command_substitutions(shell_source):
        sub_decision = _assess_command(
            sub_cmd,
            current_dir=current_dir,
            roots=roots,
            depth=depth + 1,
        )
        if sub_decision.action == "deny":
            return sub_decision
        if sub_decision.action == "ask":
            decisions.append(
                ShellDeletionDecision(
                    "ask",
                    sub_decision.reason or "命令替换中包含删除操作，需要确认",
                    sub_decision.targets,
                    analyzable=False,
                )
            )

    for interpreter, program, _start, _end in _iter_heredoc_programs(command):
        if interpreter in _PROGRAM_INTERPRETERS:
            decision = _assess_programmatic_delete(
                program,
                current_dir=current_dir,
                roots=roots,
                language=interpreter,
            )
            if decision.action == "deny":
                return decision
            if decision.action == "ask":
                decisions.append(decision)

    # 先完成所有分段的受保护根目录 DENY 校验，再在无 DENY 且存在删除意图时
    # 把含动态控制流/命令替换的命令标为不可静态解析，避免 `if true; then rm -rf /; fi`
    # 被提前降级为 ASK。
    if _has_dynamic_shell(shell_source) and (
        decisions or _shell_delete_intent_present(tokens)
    ):
        targets = tuple(target for decision in decisions for target in decision.targets)
        return ShellDeletionDecision(
            "ask",
            "删除命令包含无法静态解析的 Shell 结构，需要确认",
            targets,
            analyzable=False,
        )

    if decisions:
        targets = tuple(target for decision in decisions for target in decision.targets)
        reasons = tuple(dict.fromkeys(decision.reason for decision in decisions if decision.reason))
        return ShellDeletionDecision(
            "ask",
            "; ".join(reasons) or "删除操作需要确认",
            targets,
            analyzable=all(decision.analyzable for decision in decisions),
        )
    return ShellDeletionDecision("pass")


def _assess_segment(
    tokens: list[str],
    *,
    command: str,
    current_dir: str,
    roots: set[str],
    depth: int,
) -> ShellDeletionDecision:
    if not tokens:
        return ShellDeletionDecision("pass")

    candidate = list(tokens)
    while candidate and candidate[0].lower() in _SHELL_SEGMENT_PREFIX_KEYWORDS:
        candidate.pop(0)
    if not candidate:
        return ShellDeletionDecision("pass")

    base_index = _find_base_command(candidate)
    if base_index is None:
        if _PROGRAMMATIC_DELETE_MARKERS.search(command):
            return ShellDeletionDecision(
                "ask",
                "命令可能执行程序化删除，需要确认",
                analyzable=False,
            )
        return ShellDeletionDecision("pass")

    base = _command_basename(candidate[base_index])
    rest = candidate[base_index + 1 :]

    if base in _SHELL_INTERPRETERS:
        nested = _shell_payload_after_c(rest)
        if nested is None:
            return ShellDeletionDecision("pass")
        decision = _assess_command(
            nested,
            current_dir=current_dir,
            roots=roots,
            depth=depth + 1,
        )
        if decision.action != "pass":
            return decision
        if _has_dynamic_command_head(nested):
            return ShellDeletionDecision(
                "ask",
                "Shell -c 执行动态命令，无法静态排除删除操作，需要确认",
                analyzable=False,
            )
        return decision

    if base == "eval":
        nested_eval = " ".join(rest).strip()
        decision = _assess_command(
            nested_eval,
            current_dir=current_dir,
            roots=roots,
            depth=depth + 1,
        )
        if decision.action == "deny":
            return decision
        if decision.action == "ask":
            if _contains_dynamic_eval_tokens(rest):
                return ShellDeletionDecision(
                    "ask",
                    decision.reason or "eval 删除命令无法静态解析，需要确认",
                    decision.targets,
                    analyzable=False,
                )
            return decision
        if not nested_eval or _contains_dynamic_eval_tokens(rest) or _has_unquoted_shell_substitution(nested_eval):
            return ShellDeletionDecision(
                "ask",
                "eval 执行动态命令，无法静态排除删除操作，需要确认",
                analyzable=False,
            )
        return decision

    if base in _DELETE_COMMANDS:
        targets = _delete_targets(rest)
        if not targets:
            return ShellDeletionDecision(
                "ask",
                "删除命令未能解析目标，需要确认",
                analyzable=False,
            )
        return _classify_targets(targets, current_dir=current_dir, roots=roots)

    if base == "find":
        return _assess_find_segment(
            rest,
            command=command,
            current_dir=current_dir,
            roots=roots,
            depth=depth,
        )

    if base == "xargs":
        return _assess_xargs_segment(
            rest,
            command=command,
            current_dir=current_dir,
            roots=roots,
            depth=depth,
        )

    if base == "git" and len(rest) > 0 and rest[0] == "clean":
        clean_paths = tuple(
            token for token in rest[1:] if not token.startswith("-")
        )
        analyzable = not any(
            _is_unanalyzable_target(token, current_dir=current_dir, roots=roots)
            for token in clean_paths
        )
        return ShellDeletionDecision(
            "ask",
            "git clean 会删除工作区内容，需要确认",
            clean_paths,
            analyzable=analyzable,
        )

    if base in _PROGRAM_INTERPRETERS:
        if base in {"python", "python3"}:
            source = _python_source_from_tokens(rest)
            if source is None:
                return ShellDeletionDecision("pass")
            return _assess_python_programmatic_delete(
                source,
                current_dir=current_dir,
                roots=roots,
            )
        return _assess_programmatic_delete(
            " ".join(rest),
            current_dir=current_dir,
            roots=roots,
            language=base,
        )

    return ShellDeletionDecision("pass")


def _extract_find_search_paths(rest: list[str]) -> tuple[str, ...]:
    paths: list[str] = []
    index = 0
    # 跳过开头全局选项（-H, -L, -P, -O<n>, -D <opt>）
    while index < len(rest):
        token = rest[index]
        if token in _FIND_OPTIONS_WITH_VALUE:
            index += 2
            continue
        if token in {"-H", "-L", "-P"} or (token.startswith("-O") and len(token) > 2):
            index += 1
            continue
        break
    while index < len(rest):
        token = rest[index]
        if token.startswith("-") or token in {"(", ")", "!", ","}:
            break
        paths.append(token)
        index += 1
    return tuple(paths)


def _iter_find_exec_commands(rest: list[str]) -> list[list[str]]:
    commands: list[list[str]] = []
    index = 0
    while index < len(rest):
        if rest[index] in _FIND_EXEC_ACTIONS:
            index += 1
            cmd: list[str] = []
            while index < len(rest):
                token = rest[index]
                if token in {";", "+"}:
                    index += 1
                    break
                if token in _FIND_EXEC_ACTIONS:
                    break
                cmd.append(token)
                index += 1
            if cmd:
                commands.append(cmd)
            continue
        index += 1
    return commands


def _assess_find_segment(
    rest: list[str],
    *,
    command: str,
    current_dir: str,
    roots: set[str],
    depth: int,
) -> ShellDeletionDecision:
    search_paths = _extract_find_search_paths(rest)
    effective_paths = search_paths or (".",)
    asks: list[ShellDeletionDecision] = []

    if "-delete" in rest:
        if not search_paths:
            # 省略路径时 find 默认扫描当前目录 `.`；若 `.` 在受保护根中直接 DENY
            dot_decision = _classify_targets((".",), current_dir=current_dir, roots=roots)
            if dot_decision.action == "deny":
                return dot_decision
            asks.append(
                ShellDeletionDecision(
                    "ask",
                    "find 删除范围未能解析，需要确认",
                    analyzable=False,
                )
            )
        else:
            delete_decision = _classify_targets(
                search_paths, current_dir=current_dir, roots=roots
            )
            if delete_decision.action == "deny":
                return delete_decision
            if delete_decision.action == "ask":
                asks.append(delete_decision)

    for exec_tokens in _iter_find_exec_commands(rest):
        exec_decision = _assess_segment(
            exec_tokens,
            command=" ".join(exec_tokens),
            current_dir=current_dir,
            roots=roots,
            depth=depth + 1,
        )
        if exec_decision.action == "deny":
            return exec_decision
        exec_base_idx = _find_base_command(exec_tokens)
        exec_base = (
            _command_basename(exec_tokens[exec_base_idx])
            if exec_base_idx is not None
            else ""
        )
        has_delete_exec = (
            exec_decision.action == "ask"
            or exec_base in _DELETE_COMMANDS
            or (exec_base == "" and bool(_DELETE_INTENT_MARKERS.search(" ".join(exec_tokens))))
        )
        if has_delete_exec:
            path_decision = _classify_targets(
                effective_paths, current_dir=current_dir, roots=roots
            )
            if path_decision.action == "deny":
                return path_decision
            asks.append(
                ShellDeletionDecision(
                    "ask",
                    f"find 动作执行删除命令，目标集合无法静态确认，需要确认: {', '.join(effective_paths)}",
                    effective_paths,
                    analyzable=False,
                )
            )

    if asks:
        targets = tuple(target for item in asks for target in item.targets)
        reasons = tuple(dict.fromkeys(item.reason for item in asks if item.reason))
        return ShellDeletionDecision(
            "ask",
            "; ".join(reasons) or "find 删除操作需要确认",
            targets,
            analyzable=all(item.analyzable for item in asks),
        )
    return ShellDeletionDecision("pass")


def _assess_xargs_segment(
    rest: list[str],
    *,
    command: str,
    current_dir: str,
    roots: set[str],
    depth: int,
) -> ShellDeletionDecision:
    index = 0
    while index < len(rest):
        token = rest[index]
        if token == "--":
            index += 1
            break
        if token in _XARGS_OPTIONS_WITH_VALUE:
            index += 2
            continue
        if token.startswith("-") and token != "-":
            index += 1
            continue
        break

    sub_tokens = rest[index:]
    if not sub_tokens:
        return ShellDeletionDecision("pass")

    sub_base_idx = _find_base_command(sub_tokens)
    if sub_base_idx is None:
        return ShellDeletionDecision("pass")
    sub_base = _command_basename(sub_tokens[sub_base_idx])
    sub_rest = sub_tokens[sub_base_idx + 1 :]

    if sub_base in _DELETE_COMMANDS:
        explicit_targets = _delete_targets(sub_rest)
        for target in explicit_targets:
            if _is_protected_target(target, current_dir=current_dir, roots=roots):
                return ShellDeletionDecision(
                    "deny",
                    f"禁止通过 xargs 删除受保护的系统或工作区目录: {target}",
                    explicit_targets,
                )
        return ShellDeletionDecision(
            "ask",
            "xargs 执行删除命令，目标来自标准输入无法静态确认，需要确认",
            explicit_targets,
            analyzable=False,
        )

    if sub_base in (
        _SHELL_INTERPRETERS
        | _PROGRAM_INTERPRETERS
        | {"eval", "find", "git", "xargs"}
    ):
        sub_decision = _assess_segment(
            sub_tokens,
            command=" ".join(sub_tokens),
            current_dir=current_dir,
            roots=roots,
            depth=depth + 1,
        )
        if sub_decision.action == "deny":
            return sub_decision
        if sub_decision.action == "ask":
            return ShellDeletionDecision(
                "ask",
                sub_decision.reason or "xargs 调用可能执行删除，需要确认",
                sub_decision.targets,
                analyzable=False,
            )

    return ShellDeletionDecision("pass")


def _build_protected_roots(
    current_dir: str,
    extra_roots: Iterable[str],
) -> set[str]:
    roots = {_canonical_path(path) for path in _PROTECTED_SYSTEM_ROOTS}
    roots.add(current_dir)
    roots.add(_canonical_path(os.path.expanduser("~")))
    roots.add(_canonical_path(os.path.join(current_dir, "data", "agent_workspaces")))
    roots.add(_canonical_path(os.path.expanduser("~/.agents/skills")))

    for path in extra_roots:
        if path:
            roots.add(_canonical_path(os.fspath(path), base=current_dir))

    try:
        from app.core.config import settings

        skills_dir = getattr(settings, "SKILLS_DIR", None)
        if skills_dir:
            roots.add(_canonical_path(os.fspath(skills_dir), base=current_dir))
    except Exception:
        pass

    return roots


def _classify_targets(
    targets: tuple[str, ...],
    *,
    current_dir: str,
    roots: set[str],
) -> ShellDeletionDecision:
    for target in targets:
        if _is_protected_target(target, current_dir=current_dir, roots=roots):
            return ShellDeletionDecision(
                "deny",
                f"禁止删除受保护的系统或工作区目录: {target}",
                targets,
            )
    analyzable = not any(
        _is_unanalyzable_target(target, current_dir=current_dir, roots=roots)
        for target in targets
    )
    reason = (
        f"删除操作需要用户确认: {', '.join(targets)}"
        if analyzable
        else f"删除目标包含无法静态解析的路径，需要确认: {', '.join(targets)}"
    )
    return ShellDeletionDecision(
        "ask",
        reason,
        targets,
        analyzable=analyzable,
    )


def _has_brace_expansion(raw_target: str) -> bool:
    return bool(_BRACE_EXPANSION_RE.search(raw_target))


def _expand_brace_candidates(raw_target: str, *, limit: int = 64) -> list[str]:
    """有限展开简单逗号花括号（如 `/{etc,var}`），便于提前识别受保护根目录。"""
    results = [raw_target]
    while len(results) <= limit:
        expanded_any = False
        next_results: list[str] = []
        for item in results:
            match = _SIMPLE_COMMA_BRACE_RE.search(item)
            if not match or "," not in match.group(1):
                next_results.append(item)
                continue
            expanded_any = True
            prefix = item[: match.start()]
            suffix = item[match.end() :]
            for choice in match.group(1).split(","):
                next_results.append(f"{prefix}{choice}{suffix}")
                if len(next_results) > limit:
                    return next_results[:limit]
        results = next_results
        if not expanded_any:
            break
    return results


def _has_glob_wildcard(raw_target: str) -> bool:
    return any(marker in raw_target for marker in ("*", "?", "["))


def _normalize_glob_pattern(raw_target: str, *, current_dir: str) -> tuple[str, str]:
    """返回通配符目标的 (逻辑绝对模式, 父目录 realpath 后的模式)。"""
    expanded = os.path.expanduser(raw_target) if raw_target.startswith("~") else raw_target
    if not os.path.isabs(expanded):
        expanded = os.path.join(current_dir, expanded)
    logical = os.path.normpath(expanded).rstrip("/") or "/"

    parts = logical.split("/")
    static_parts: list[str] = []
    wildcard_parts: list[str] = []
    seen_wildcard = False
    for part in parts:
        if not seen_wildcard and not _has_glob_wildcard(part):
            static_parts.append(part)
        else:
            seen_wildcard = True
            wildcard_parts.append(part)
    static_prefix = "/".join(static_parts) or "/"
    resolved_prefix = _canonical_path(static_prefix)
    if wildcard_parts:
        canonical = os.path.join(resolved_prefix, *wildcard_parts).rstrip("/") or "/"
    else:
        canonical = resolved_prefix
    return logical, canonical


def _glob_matches_protected_root(
    raw_target: str,
    *,
    current_dir: str,
    roots: set[str],
) -> bool:
    if not _has_glob_wildcard(raw_target):
        return False
    if any(marker in raw_target for marker in ("$", "`", "<(", ">(")):
        return False
    logical_pattern, canonical_pattern = _normalize_glob_pattern(
        raw_target, current_dir=current_dir
    )
    # 先对归一化后的模式再跑一次 _wildcard_base，拦住 `/etc/../*` 这类路径折叠后的根级清空
    for pattern in (logical_pattern, canonical_pattern):
        wb = _wildcard_base(pattern)
        if wb is not None:
            if wb in {"*", "**", ".", "./"} and current_dir in roots:
                return True
            if _resolve_path(wb, current_dir=current_dir) in roots:
                return True

    logical_roots = set(roots)
    for sys_root in _PROTECTED_SYSTEM_ROOTS:
        logical_roots.add(os.path.normpath(os.path.abspath(sys_root)))
    logical_roots.add(os.path.normpath(os.path.abspath(os.path.expanduser("~"))))

    for root in logical_roots:
        if fnmatch.fnmatchcase(root, logical_pattern) or fnmatch.fnmatchcase(
            root, canonical_pattern
        ):
            return True
    return False


def _is_protected_root_glob(
    raw_target: str,
    *,
    current_dir: str,
    roots: set[str],
) -> bool:
    """父目录直接落入受保护根目录的通配符（如 `/tmp/job_*.tmp`、`./a*`）。"""
    if not _has_glob_wildcard(raw_target):
        return False
    if any(marker in raw_target for marker in ("$", "`", "<(", ">(")):
        return False
    trimmed = raw_target.rstrip("/")
    parent = os.path.dirname(trimmed) or ("/" if trimmed.startswith("/") else ".")
    if _has_glob_wildcard(parent):
        # 多级通配符（如 `/*/*`），找最浅静态祖先
        logical, _ = _normalize_glob_pattern(trimmed, current_dir=current_dir)
        parts = logical.split("/")
        static: list[str] = []
        for part in parts:
            if _has_glob_wildcard(part):
                break
            static.append(part)
        parent = "/".join(static) or "/"
    resolved_parent = _resolve_path(parent, current_dir=current_dir)
    return resolved_parent in roots


def _is_unanalyzable_target(
    target: str,
    *,
    current_dir: str | None = None,
    roots: set[str] | None = None,
) -> bool:
    raw_target = target.strip().strip("'\"")
    if not raw_target:
        return True
    if any(marker in raw_target for marker in ("$", "`", "$(", "<(", ">(")):
        return True
    if _has_brace_expansion(raw_target):
        return True
    if current_dir is not None and roots is not None:
        if _is_protected_root_glob(raw_target, current_dir=current_dir, roots=roots):
            return True
    return False


def _is_protected_target(
    target: str,
    *,
    current_dir: str,
    roots: set[str],
) -> bool:
    raw_target = target.strip().strip("'\"")
    if not raw_target:
        return True

    if raw_target in {"~", "$HOME", "${HOME}"}:
        return True

    if _has_brace_expansion(raw_target) and not any(
        marker in raw_target for marker in ("$", "`", "<(", ">(")
    ):
        for candidate in _expand_brace_candidates(raw_target):
            if candidate != raw_target and _is_protected_target(
                candidate, current_dir=current_dir, roots=roots
            ):
                return True

    wildcard_root = _wildcard_base(raw_target)
    if wildcard_root is not None:
        if wildcard_root in {"*", "**", ".", "./"}:
            return current_dir in roots
        normalized = _resolve_path(wildcard_root, current_dir=current_dir)
        return normalized in roots

    if _glob_matches_protected_root(raw_target, current_dir=current_dir, roots=roots):
        return True

    if any(marker in raw_target for marker in ("$", "`", "<(", ">(")):
        return False

    normalized = _resolve_path(raw_target, current_dir=current_dir)
    return normalized in roots


def _wildcard_base(target: str) -> str | None:
    trimmed = target.rstrip("/")
    if not trimmed and target.startswith("/"):
        return None
    if trimmed in {"*", "**", "./*", "./**"}:
        return "."
    for suffix in ("/**", "/*"):
        if trimmed.endswith(suffix):
            return trimmed[: -len(suffix)] or "/"
    return None


def _delete_targets(tokens: list[str]) -> tuple[str, ...]:
    targets: list[str] = []
    after_separator = False
    for token in tokens:
        if token == "--":
            after_separator = True
            continue
        if not after_separator and token.startswith("-") and token != "-":
            continue
        if token in _CONTROL_TOKENS:
            continue
        targets.append(token)
    return tuple(targets)


def _find_base_command(tokens: list[str]) -> int | None:
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if _is_assignment(token):
            index += 1
            continue

        base = _command_basename(token)
        if base in {"sudo", "doas"}:
            index = _skip_sudo_options(tokens, index + 1)
            continue
        if base == "env":
            index += 1
            while index < len(tokens):
                candidate = tokens[index]
                if candidate.startswith("-") or _is_assignment(candidate):
                    index += 1
                    continue
                break
            continue
        if base in _SHELL_WRAPPERS:
            if index + 1 < len(tokens) and tokens[index + 1] == "--":
                index += 2
                continue
            index += 1
            continue
        return index
    return None


def _skip_sudo_options(tokens: list[str], index: int) -> int:
    while index < len(tokens):
        token = tokens[index]
        if token in _SUDO_OPTIONS_WITH_VALUE:
            index += 2
        elif token.startswith("-"):
            index += 1
        else:
            break
    return index


def _shell_payload_after_c(tokens: list[str]) -> str | None:
    """取出解释器 ``-c`` 后面的内层脚本，兼容组合短参。

    此前只认精确的 ``-c``，于是 ``bash -lc 'rm -rf /'`` / ``sh -ic ...`` /
    ``bash --command '...'`` 全部返回 ``None`` → 直接 ``pass``，把硬拒绝整个绕过
    （实测：``bash -c 'rm -rf /'`` 判 deny，``bash -lc 'rm -rf /'`` 判 pass）。
    判定口径与 ``command_policy._script_after_dash_c`` 对齐。
    """
    for index, token in enumerate(tokens):
        if index + 1 >= len(tokens):
            return None
        if token == "--command":
            return " ".join(tokens[index + 1 :])
        if token == "-c":
            return " ".join(tokens[index + 1 :])
        # 组合短参（`-lc` / `-ic` / `-euc` …）：与 command_policy 同口径。
        if token.startswith("-") and not token.startswith("--") and "c" in token[1:]:
            return " ".join(tokens[index + 1 :])
    return None


def _shell_tokens(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()<>")
    lexer.whitespace_split = True
    return list(lexer)


_HEREDOC_PROGRAM_RE = re.compile(
    r"(?:^|[;&|]\s*|(?:then|do|else|elif)\s+)"
    r"(?:(?:sudo|doas|env)\s+)*"
    r"(?P<interpreter>python3?|perl|node|ruby)\b[^\n]*?"
    r"(?:\s-\s*)?<<(?P<strip_tabs>-?)\s*"
    r"(?P<quote>['\"]?)(?P<delimiter>[A-Za-z_][A-Za-z0-9_-]*)(?P=quote)\s*$",
    re.IGNORECASE,
)


def _iter_heredoc_programs(command: str) -> list[tuple[str, str, int, int]]:
    """Extract interpreter heredocs without treating their body as Shell syntax."""
    lines = command.splitlines(keepends=True)
    plain_lines = [line.rstrip("\r\n") for line in lines]
    programs: list[tuple[str, str, int, int]] = []
    index = 0
    while index < len(plain_lines):
        match = _HEREDOC_PROGRAM_RE.search(plain_lines[index])
        if not match:
            index += 1
            continue

        delimiter = match.group("delimiter")
        strip_tabs = bool(match.group("strip_tabs"))
        body: list[str] = []
        end = len(plain_lines)
        for candidate_index in range(index + 1, len(plain_lines)):
            candidate = plain_lines[candidate_index]
            if strip_tabs:
                candidate = candidate.lstrip("\t")
            if candidate == delimiter:
                end = candidate_index
                break
            body.append(plain_lines[candidate_index])
        programs.append((match.group("interpreter").lower(), "\n".join(body), index, end))
        index = end + 1 if end < len(plain_lines) else len(plain_lines)
    return programs


def _shell_source_without_heredocs(command: str) -> str:
    """Return only the outer Shell source, excluding embedded program bodies."""
    lines = command.splitlines(keepends=True)
    skipped: set[int] = set()
    for _interpreter, _program, start, end in _iter_heredoc_programs(command):
        skipped.update(range(start + 1, end))
    return "".join(line for index, line in enumerate(lines) if index not in skipped)


def _split_shell_segments(tokens: list[str]) -> list[list[str]]:
    segments: list[list[str]] = []
    current: list[str] = []
    for token in tokens:
        if token and all(char in _CONTROL_TOKENS for char in token):
            if current:
                segments.append(current)
                current = []
            continue
        current.append(token)
    if current:
        segments.append(current)
    return segments


def _resolve_path(path: str, *, current_dir: str) -> str:
    expanded = path
    if path in {"~", "$HOME", "${HOME}"}:
        expanded = os.path.expanduser("~")
    elif path.startswith("~"):
        expanded = os.path.expanduser(path)
    elif path.startswith("$"):
        return ""
    if not os.path.isabs(expanded):
        expanded = os.path.join(current_dir, expanded)
    return _canonical_path(expanded)


def _canonical_path(path: str, *, base: str | None = None) -> str:
    value = os.fspath(path)
    if not os.path.isabs(value):
        value = os.path.join(base or os.getcwd(), value)
    return os.path.realpath(os.path.abspath(value))


def _command_basename(token: str) -> str:
    return os.path.basename(token).lower()


def _is_assignment(token: str) -> bool:
    return bool(re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", token))


def _iter_unquoted_command_substitutions(command: str) -> list[str]:
    """提取非单引号区域内的命令替换（`$(...)` 与 `` `...` ``）内层命令。"""
    extracted: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    length = len(command)
    i = 0

    while i < length:
        ch = command[i]
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if escaped:
            escaped = False
            i += 1
            continue
        if ch == "\\":
            escaped = True
            i += 1
            continue
        if not in_double and ch == "#" and (
            i == 0 or command[i - 1].isspace() or command[i - 1] in ";|&()"
        ):
            newline = command.find("\n", i)
            if newline == -1:
                break
            i = newline + 1
            continue
        if not in_double and ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = not in_double
            i += 1
            continue
        if ch == "$" and i + 1 < length and command[i + 1] == "(":
            # 跳过算术展开 $((...))
            if i + 2 < length and command[i + 2] == "(":
                i += 3
                continue
            start = i + 2
            j = start
            paren_depth = 1
            sub_single = False
            sub_double = False
            sub_escaped = False
            while j < length and paren_depth > 0:
                c = command[j]
                if sub_single:
                    if c == "'":
                        sub_single = False
                elif sub_escaped:
                    sub_escaped = False
                elif c == "\\":
                    sub_escaped = True
                elif sub_double:
                    if c == '"':
                        sub_double = False
                else:
                    if c == "'":
                        sub_single = True
                    elif c == '"':
                        sub_double = True
                    elif c == "(":
                        paren_depth += 1
                    elif c == ")":
                        paren_depth -= 1
                j += 1
            if paren_depth == 0:
                inner = command[start : j - 1].strip()
                if inner:
                    extracted.append(inner)
                i = j
                continue
        if ch == "`":
            start = i + 1
            j = start
            sub_escaped = False
            while j < length:
                c = command[j]
                if sub_escaped:
                    sub_escaped = False
                elif c == "\\":
                    sub_escaped = True
                elif c == "`":
                    break
                j += 1
            if j < length and command[j] == "`":
                inner = command[start:j].strip()
                if inner:
                    extracted.append(inner)
                i = j + 1
                continue
        i += 1

    return extracted


def _has_unquoted_shell_substitution(command: str) -> bool:
    """仅在非单引号区域检测命令替换/进程替换（`$(`、`` ` ``、`<(`、`>(`）。"""
    in_single = False
    in_double = False
    escaped = False
    length = len(command)
    i = 0
    while i < length:
        ch = command[i]
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if escaped:
            escaped = False
            i += 1
            continue
        if ch == "\\":
            escaped = True
            i += 1
            continue
        if in_double:
            if ch == '"':
                in_double = False
            elif ch == "`":
                return True
            elif ch == "$" and i + 1 < length and command[i + 1] == "(":
                return True
            i += 1
            continue
        # 引号外
        if ch == "'":
            in_single = True
            i += 1
            continue
        if ch == '"':
            in_double = True
            i += 1
            continue
        if ch == "#" and (i == 0 or command[i - 1].isspace() or command[i - 1] in ";|&()"):
            # Shell 注释延续至行尾
            newline = command.find("\n", i)
            if newline == -1:
                break
            i = newline + 1
            continue
        if ch == "`":
            return True
        if ch == "$" and i + 1 < length and command[i + 1] == "(":
            return True
        if ch in {"<", ">"} and i + 1 < length and command[i + 1] == "(":
            return True
        i += 1
    return False


def _iter_unquoted_command_head_words(command: str) -> list[str]:
    """提取各 Shell 语句段命令起始位的裸词（忽略引号内字面量与参数位）。"""
    heads: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    at_segment_start = True
    length = len(command)
    i = 0

    while i < length:
        ch = command[i]
        if in_single:
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            i += 1
            continue
        if escaped:
            escaped = False
            i += 1
            continue
        if ch == "\\":
            escaped = True
            at_segment_start = False
            i += 1
            continue
        if ch == "#" and (i == 0 or command[i - 1].isspace() or command[i - 1] in ";|&()"):
            newline = command.find("\n", i)
            if newline == -1:
                break
            i = newline + 1
            at_segment_start = True
            continue
        if ch in ";|&()\n":
            at_segment_start = True
            i += 1
            continue
        if ch in "<>":
            at_segment_start = False
            i += 1
            continue
        if ch.isspace():
            i += 1
            continue
        if ch == "'":
            in_single = True
            at_segment_start = False
            i += 1
            continue
        if ch == '"':
            in_double = True
            at_segment_start = False
            i += 1
            continue

        # 读一个裸词 token
        start = i
        has_quote = False
        while i < length:
            c = command[i]
            if c in "'\"":
                has_quote = True
                break
            if c == "\\" or c.isspace() or c in ";|&()<>\n":
                break
            i += 1
        word = command[start:i]
        if at_segment_start and word and not has_quote:
            lowered = word.lower()
            if _is_assignment(word) or lowered in {"then", "do", "else", "elif", "!"}:
                at_segment_start = True
            else:
                heads.append(lowered)
                at_segment_start = False
        else:
            at_segment_start = False

    return heads


def _has_control_flow_keyword(command: str) -> bool:
    return any(
        word in _SHELL_CONTROL_FLOW_KEYWORDS
        for word in _iter_unquoted_command_head_words(command)
    )


def _has_dynamic_shell(command: str) -> bool:
    return _has_unquoted_shell_substitution(command) or _has_control_flow_keyword(
        command
    )


def _contains_dynamic_eval_tokens(tokens: list[str]) -> bool:
    return any(
        any(marker in token for marker in ("$", "`", "$(", "<(", ">("))
        for token in tokens
    )


def _has_dynamic_command_head(command: str) -> bool:
    """判断命令字符串中是否存在以动态变量/替换作为命令名的段（如 `$CMD`）。"""
    try:
        tokens = _shell_tokens(command)
    except ValueError:
        return True
    for segment in _split_shell_segments(tokens):
        candidate = list(segment)
        while candidate and candidate[0].lower() in _SHELL_SEGMENT_PREFIX_KEYWORDS:
            candidate.pop(0)
        base_index = _find_base_command(candidate)
        if base_index is None:
            continue
        head = candidate[base_index]
        if any(marker in head for marker in ("$", "`", "$(", "<(", ">(")):
            return True
    return False


def _shell_delete_intent_present(tokens: list[str]) -> bool:
    """Detect delete commands at Shell command positions, not in arguments/comments."""
    for segment in _split_shell_segments(tokens):
        candidate = list(segment)
        while candidate and candidate[0].lower() in _SHELL_INTENT_PREFIX_KEYWORDS:
            candidate.pop(0)
        base_index = _find_base_command(candidate)
        if base_index is None:
            continue
        base = _command_basename(candidate[base_index])
        rest = candidate[base_index + 1 :]
        if base in _DELETE_COMMANDS:
            return True
        if base == "find" and (
            "-delete" in rest or any(action in rest for action in _FIND_EXEC_ACTIONS)
        ):
            return True
        if base == "xargs" and any(
            _command_basename(tok) in (_DELETE_COMMANDS | _SHELL_INTERPRETERS | _PROGRAM_INTERPRETERS | {"eval"})
            for tok in rest
        ):
            return True
        if base == "eval":
            return True
        if base == "git" and rest and rest[0] == "clean":
            return True
    return False


def _assess_programmatic_delete(
    text: str,
    *,
    current_dir: str,
    roots: set[str],
    language: str | None = None,
) -> ShellDeletionDecision:
    if language in {"python", "python3"}:
        return _assess_python_programmatic_delete(
            text,
            current_dir=current_dir,
            roots=roots,
        )

    if not (
        _PROGRAMMATIC_DELETE_MARKERS.search(text)
        or _DELETE_INTENT_MARKERS.search(text)
    ):
        return ShellDeletionDecision("pass")

    asks: list[ShellDeletionDecision] = []
    for literal in _quoted_literals(text):
        if not _looks_like_path_literal(literal):
            continue
        decision = _classify_targets((literal,), current_dir=current_dir, roots=roots)
        if decision.action == "deny":
            return decision
        asks.append(decision)

    for literal in _quoted_literals(text):
        if _DELETE_INTENT_MARKERS.search(literal):
            decision = _assess_command(
                literal,
                current_dir=current_dir,
                roots=roots,
                depth=1,
            )
            if decision.action == "deny":
                return decision
            if decision.action == "ask":
                asks.append(decision)

    if asks:
        return ShellDeletionDecision(
            "ask",
            "命令可能执行程序化删除，需要确认",
            tuple(target for decision in asks for target in decision.targets),
            analyzable=False,
        )
    return ShellDeletionDecision(
        "ask",
        "命令可能执行程序化删除，需要确认",
        analyzable=False,
    )


def _python_source_from_tokens(tokens: list[str]) -> str | None:
    """从 python/python3 的参数 tokens 中跳过前置短选项提取 `-c` 源码。"""
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            return None
        if token == "-c":
            return tokens[index + 1] if index + 1 < len(tokens) else ""
        if token.startswith("-c") and len(token) > 2:
            return token[2:]
        if token == "-m":
            return None
        if token in _PYTHON_OPTIONS_WITH_VALUE:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        return None
    return None


def _collect_python_import_aliases(tree: ast.AST) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name
                aliases[bound] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                if alias.name == "*":
                    continue
                bound = alias.asname or alias.name
                aliases[bound] = f"{node.module}.{alias.name}"
    return aliases


def _resolve_python_callable_name(
    node: ast.AST,
    aliases: dict[str, str],
) -> str | None:
    raw = _python_callable_name(node)
    if not raw:
        return None
    parts = raw.split(".")
    head = parts[0]
    if head in aliases:
        mapped = aliases[head]
        return ".".join([mapped, *parts[1:]]) if len(parts) > 1 else mapped
    return raw


def _extract_path_constructor_literal(
    call_node: ast.Call,
    aliases: dict[str, str],
) -> tuple[bool, str | None]:
    """识别 `Path('/tmp/a.tmp')` / `pathlib.Path('/tmp', 'a.tmp')`。

    返回 `(is_path_constructor, literal_path_or_none)`。
    """
    owner_name = _resolve_python_callable_name(call_node.func, aliases)
    if not owner_name or owner_name.lower() not in _PYTHON_PATH_CONSTRUCTORS:
        return False, None
    if not call_node.args or call_node.keywords:
        return True, None
    parts: list[str] = []
    for arg in call_node.args:
        if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
            return True, None
        parts.append(arg.value)
    return True, os.path.join(*parts)


def _extract_python_delete_target(node: ast.Call) -> str | None:
    target_node: ast.AST | None = node.args[0] if node.args else None
    if target_node is None:
        for keyword in node.keywords:
            if keyword.arg == "path":
                target_node = keyword.value
                break
    if isinstance(target_node, ast.Constant) and isinstance(target_node.value, str):
        return target_node.value
    return None


def _assess_python_programmatic_delete(
    text: str,
    *,
    current_dir: str,
    roots: set[str],
) -> ShellDeletionDecision:
    source = _python_source_from_interpreter_args(text)
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, TypeError):
        code = _python_code_without_comments_and_strings(source)
        if _PYTHON_FALLBACK_DELETE_MARKERS.search(code):
            return ShellDeletionDecision(
                "ask",
                "命令可能执行程序化删除，需要确认",
                analyzable=False,
            )
        return ShellDeletionDecision("pass")

    aliases = _collect_python_import_aliases(tree)
    decisions: list[ShellDeletionDecision] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        # 优先支持 `Path('/tmp/a.tmp').unlink()` / `pathlib.Path('/tmp/a.tmp').rmdir()`
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr.lower() in {"unlink", "rmdir"}
            and isinstance(node.func.value, ast.Call)
        ):
            is_path_ctor, literal_path = _extract_path_constructor_literal(
                node.func.value, aliases
            )
            if is_path_ctor:
                if literal_path is None:
                    decisions.append(
                        ShellDeletionDecision(
                            "ask",
                            "程序化删除目标无法静态解析，需要确认",
                            analyzable=False,
                        )
                    )
                    continue
                decision = _classify_targets(
                    (literal_path,),
                    current_dir=current_dir,
                    roots=roots,
                )
                if decision.action == "deny":
                    return decision
                decisions.append(decision)
                continue

        callable_name = _resolve_python_callable_name(node.func, aliases)
        if not callable_name:
            continue
        terminal_name = callable_name.rsplit(".", 1)[-1].lower()
        if terminal_name in _PYTHON_DELETE_CALLS:
            literal_target = _extract_python_delete_target(node)
            if literal_target is None:
                decisions.append(
                    ShellDeletionDecision(
                        "ask",
                        "程序化删除目标无法静态解析，需要确认",
                        analyzable=False,
                    )
                )
                continue
            decision = _classify_targets(
                (literal_target,),
                current_dir=current_dir,
                roots=roots,
            )
            if decision.action == "deny":
                return decision
            decisions.append(decision)
            continue

        if not _is_python_shell_call(callable_name, terminal_name):
            continue
        shell_command = _python_shell_command_from_call(node)
        if shell_command is None:
            decisions.append(
                ShellDeletionDecision(
                    "ask",
                    "程序化 Shell 命令无法静态解析，需要确认",
                    analyzable=False,
                )
            )
            continue
        decision = _assess_command(
            shell_command,
            current_dir=current_dir,
            roots=roots,
            depth=1,
        )
        if decision.action == "deny":
            return decision
        if decision.action == "ask":
            decisions.append(decision)

    if decisions:
        analyzable = all(decision.analyzable for decision in decisions)
        reasons = tuple(dict.fromkeys(decision.reason for decision in decisions if decision.reason))
        return ShellDeletionDecision(
            "ask",
            "; ".join(reasons) if (not analyzable and reasons) else "命令可能执行程序化删除，需要确认",
            tuple(target for decision in decisions for target in decision.targets),
            analyzable=analyzable,
        )
    return ShellDeletionDecision("pass")


def _python_source_from_interpreter_args(text: str) -> str:
    match = re.match(r"^\s*-c\s+(.*)$", text, flags=re.DOTALL)
    return match.group(1) if match else text


def _python_callable_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _python_callable_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return None


def _is_python_shell_call(callable_name: str, terminal_name: str) -> bool:
    normalized_name = callable_name.lower()
    return normalized_name in {"os.system", "os.popen"} or (
        normalized_name.startswith("subprocess.")
        and terminal_name in _PYTHON_SUBPROCESS_CALLS
    )


def _python_shell_command_from_call(node: ast.Call) -> str | None:
    command_node = node.args[0] if node.args else None
    if command_node is None:
        for keyword in node.keywords:
            if keyword.arg in {"args", "command"}:
                command_node = keyword.value
                break
    if isinstance(command_node, ast.Constant) and isinstance(command_node.value, str):
        return command_node.value
    if isinstance(command_node, (ast.List, ast.Tuple)):
        values: list[str] = []
        for element in command_node.elts:
            if not isinstance(element, ast.Constant) or not isinstance(element.value, str):
                return None
            values.append(element.value)
        return " ".join(values)
    return None


def _python_code_without_comments_and_strings(source: str) -> str:
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        return " ".join(
            token.string
            for token in tokens
            if token.type not in {tokenize.COMMENT, tokenize.STRING}
        )
    except (IndentationError, tokenize.TokenError):
        return source


def _quoted_literals(text: str) -> tuple[str, ...]:
    return tuple(match.group(2) for match in re.finditer(r"(['\"])(.*?)\1", text))


def _looks_like_path_literal(value: str) -> bool:
    return value in {"~", "$HOME", "${HOME}"} or value.startswith(("/", "./", "../", "~"))
