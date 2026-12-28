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


_CONTROL_TOKENS = set(";&|()<>\n")
_DELETE_COMMANDS = {"rm", "rmdir", "unlink", "shred"}
_SHELL_WRAPPERS = {
    "command",
    "exec",
    "busybox",
    "env",
    "nohup",
    "time",
    "nice",
    "timeout",
    "setsid",
    "watch",
    "stdbuf",
    "ionice",
    "builtin",
    "chrt",
    "taskset",
}
_SHELL_CONTROL_FLOW_KEYWORDS = {"for", "while", "until", "if", "case", "function"}
_SHELL_SEGMENT_PREFIX_KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "{"}
_SHELL_INTENT_PREFIX_KEYWORDS = {"then", "do", "else", "elif", "if", "while", "until", "!", "{"}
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
    "-D",
    "--chdir",
    "-C",
    "-R",
    "--role",
    "-t",
    "--type",
}
_WRAPPER_OPTIONS_WITH_VALUE = {
    "sudo": _SUDO_OPTIONS_WITH_VALUE,
    "doas": frozenset({"-u", "-C"}),
    "env": frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}),
    "time": frozenset({"-f", "--format", "-o", "--output", "-a", "--append"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({
        "-c",
        "--class",
        "-n",
        "--classdata",
        "-p",
        "--pid",
        "-P",
        "--pgid",
        "-u",
        "--uid",
    }),
    "stdbuf": frozenset({"-i", "--input", "-o", "--output", "-e", "--error"}),
    "exec": frozenset({"-a"}),
    "watch": frozenset({"-n", "--interval", "-d", "--differences"}),
    "chrt": frozenset({
        "-T",
        "--sched-runtime",
        "-P",
        "--sched-period",
        "-D",
        "--sched-deadline",
    }),
    "taskset": frozenset({"-c", "--cpu-list"}),
    "runuser": frozenset({
        "-u",
        "--user",
        "-g",
        "--group",
        "-G",
        "--supp-group",
        "-s",
        "--shell",
        "-c",
        "--command",
    }),
}
_WRAPPER_POSITIONAL_COUNT = {"timeout": 1, "chrt": 1}
_SHELL_INTERPRETERS = {"bash", "sh", "zsh", "dash", "ksh", "fish"}
_PROGRAM_INTERPRETERS = {"python", "python3", "perl", "node", "ruby", "php", "lua"}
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
    r"\b(?:os\.(?:remove|unlink)|shutil\.rmtree|(?:fs\.)?(?:rm|rmSync|rmdir|rmdirSync|unlink|unlinkSync)|rmtree|rm_rf|rm_r|remove_entry|remove_file|remove_tree|unlink|remove)\b",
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
    has_group_controls = _has_grouping_control_tokens(tokens)
    cwd_known = not has_group_controls
    resolved_cwd = current_dir
    dir_stack: list[str] = []
    symlink_paths: list[str] = []
    symlink_unknown = False
    has_directory_change = False
    segments = list(_iter_shell_segments(tokens))

    for index, (segment, separator) in enumerate(segments):
        next_separator = segments[index + 1][1] if index + 1 < len(segments) else ""

        directory_change = _apply_directory_change(
            segment,
            current_dir=resolved_cwd,
            cwd_known=cwd_known,
            dir_stack=dir_stack,
        )
        if directory_change is not None:
            has_directory_change = True
            # 管道各段在子 Shell 中执行，`cd` 不会影响后续顶层命令。
            if "|" not in separator and "|" not in next_separator:
                resolved_cwd, cwd_known, dir_stack = directory_change
            continue

        segment_cwd = resolved_cwd
        segment_cwd_known = cwd_known
        wrapper_chdir = _segment_wrapper_chdir(
            segment,
            current_dir=resolved_cwd,
            cwd_known=cwd_known,
        )
        if wrapper_chdir is not None:
            segment_cwd, segment_cwd_known = wrapper_chdir
            has_directory_change = True

        has_heredoc = "<<<" not in next_separator and "<<" in next_separator
        # heredoc 会接管该解释器的标准输入（正文已单独解析），此时管道不再决定代码来源。
        feed_stdin = (
            ("|" in separator) or ("<<<" in next_separator)
        ) and not has_heredoc
        decision = _assess_segment(
            segment,
            command=shell_source,
            current_dir=segment_cwd,
            roots=roots,
            depth=depth,
            feed_stdin=feed_stdin,
        )
        if decision.action == "deny":
            return decision
        if decision.action == "ask":
            if not segment_cwd_known and _decision_depends_on_cwd(decision):
                decision = _mark_unanalyzable(decision)
            if (symlink_unknown or symlink_paths) and _decision_uses_symlink(
                decision,
                symlink_paths=symlink_paths,
                symlink_unknown=symlink_unknown,
                current_dir=segment_cwd,
            ):
                decision = _mark_unanalyzable(decision)
            decisions.append(decision)

        created_links, created_links_unknown = _extract_symlink_creation(
            segment,
            current_dir=segment_cwd,
        )
        if created_links or created_links_unknown:
            symlink_paths.extend(created_links)
            if created_links_unknown:
                symlink_unknown = True

    for sub_cmd in _iter_unquoted_command_substitutions(shell_source):
        sub_decision = _assess_command(
            sub_cmd,
            # 命令替换在源字符串中的执行时机无法与 cd 精确配对；其中的删除会
            # 保守标记为不可解析，这里保持初始目录以免“先替换后 cd”误判受保护根。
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

    plain_lines = [line.rstrip("\r\n") for line in command.splitlines(keepends=True)]
    for body_start, body_end, _delimiter, _strip_tabs, quoted in _iter_heredoc_blocks(command):
        if quoted:
            continue
        body = "\n".join(plain_lines[body_start:body_end])
        for sub_cmd in _iter_unquoted_heredoc_expansions(body):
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
                        sub_decision.reason or "heredoc 展开中的命令替换包含删除操作，需要确认",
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
        elif interpreter in _SHELL_INTERPRETERS:
            decision = _assess_command(
                program,
                current_dir=current_dir,
                roots=roots,
                depth=depth + 1,
            )
        else:
            continue
        if decision.action == "deny":
            return decision
        if decision.action == "ask":
            if (
                (not cwd_known or has_directory_change)
                and _decision_depends_on_cwd(decision)
            ):
                decision = _mark_unanalyzable(decision)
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
    feed_stdin: bool = False,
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
        executable_tokens = [
            token
            for token in candidate
            if not _is_assignment(token)
            and not (token and all(char in _CONTROL_TOKENS for char in token))
        ]
        if executable_tokens and _PROGRAMMATIC_DELETE_MARKERS.search(
            " ".join(executable_tokens)
        ):
            return ShellDeletionDecision(
                "ask",
                "命令可能执行程序化删除，需要确认",
                analyzable=False,
            )
        return ShellDeletionDecision("pass")

    base = _command_basename(candidate[base_index])
    rest = candidate[base_index + 1 :]

    if _contains_dynamic_eval_tokens([candidate[base_index]]):
        return ShellDeletionDecision(
            "ask",
            "命令名包含无法静态解析的动态展开，需要确认",
            analyzable=False,
        )

    if (
        base in _SHELL_INTERPRETERS
        or base in _PROGRAM_INTERPRETERS
        or base in {"source", "."}
    ) and any(token.startswith(("<(", ">(")) for token in rest):
        # 进程替换把动态生成的脚本/文件路径交给解释器或 source；
        # 仅分析进程替换内部的命令不足以判断最终执行内容。
        return ShellDeletionDecision(
            "ask",
            "解释器或 source 从动态生成的进程替换内容读取脚本，无法静态确认是否包含删除操作，需要确认",
            analyzable=False,
        )

    if base in {"source", "."}:
        if any(_contains_dynamic_eval_tokens([token]) for token in rest):
            return ShellDeletionDecision(
                "ask",
                "source 从动态内容读取脚本，无法静态确认是否包含删除操作，需要确认",
                analyzable=False,
            )
        return ShellDeletionDecision("pass")

    if base in {"su", "runuser"}:
        nested = _shell_payload_after_c(rest)
        if nested is not None:
            decision = _assess_command(
                nested,
                current_dir=current_dir,
                roots=roots,
                depth=depth + 1,
            )
            if decision.action != "pass":
                return decision
            if _has_unquoted_shell_substitution(nested):
                return ShellDeletionDecision(
                    "ask",
                    "su/runuser 执行动态 Shell 命令，无法静态排除删除操作，需要确认",
                    analyzable=False,
                )
            return decision
        if base == "su":
            return ShellDeletionDecision("pass")
        skipped = _skip_wrapper_options(candidate, base_index + 1, "runuser")
        if skipped < len(candidate):
            return _assess_segment(
                candidate[skipped:],
                command=command,
                current_dir=current_dir,
                roots=roots,
                depth=depth + 1,
            )
        return ShellDeletionDecision("pass")

    if base in _SHELL_INTERPRETERS:
        nested = _shell_payload_after_c(rest)
        if nested is not None:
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
        if feed_stdin and _interpreter_reads_program_from_stdin(base, rest):
            return ShellDeletionDecision(
                "ask",
                "Shell 从标准输入读取脚本，无法静态确认是否包含删除操作，需要确认",
                analyzable=False,
            )
        return ShellDeletionDecision("pass")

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
            if source is not None:
                return _assess_python_programmatic_delete(
                    source,
                    current_dir=current_dir,
                    roots=roots,
                )
            if feed_stdin and _interpreter_reads_program_from_stdin(base, rest):
                return ShellDeletionDecision(
                    "ask",
                    "Python 从标准输入读取代码，无法静态确认是否包含删除操作，需要确认",
                    analyzable=False,
                )
            return ShellDeletionDecision("pass")
        if feed_stdin and _interpreter_reads_program_from_stdin(base, rest):
            return ShellDeletionDecision(
                "ask",
                "解释器从标准输入读取代码，无法静态确认是否包含删除操作，需要确认",
                analyzable=False,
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
        if base in _SHELL_WRAPPERS or base in {"sudo", "doas"}:
            index = _skip_wrapper_options(tokens, index + 1, base)
            continue
        return index
    return None


def _skip_wrapper_options(tokens: list[str], index: int, wrapper: str) -> int:
    with_value = _WRAPPER_OPTIONS_WITH_VALUE.get(wrapper, frozenset())
    positional = _WRAPPER_POSITIONAL_COUNT.get(wrapper, 0)
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            index += 1
            break
        if _is_assignment(token):
            index += 1
            continue
        if token.startswith("-") and token != "-":
            index += 2 if token in with_value else 1
            continue
        if positional > 0:
            positional -= 1
            index += 1
            continue
        break
    return index


def _skip_sudo_options(tokens: list[str], index: int) -> int:
    return _skip_wrapper_options(tokens, index, "sudo")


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


def _strip_shell_comments(command: str) -> str:
    """去掉非引用区域的 Shell 注释，但保留换行符作为命令分隔符。"""
    output: list[str] = []
    single = False
    double = False
    escaped = False
    comment = False
    previous = ""
    for char in command:
        if comment:
            if char == "\n":
                comment = False
                output.append(char)
            previous = char
            continue
        if escaped:
            output.append(char)
            escaped = False
            previous = char
            continue
        if single:
            output.append(char)
            if char == "'":
                single = False
            previous = char
            continue
        if double:
            output.append(char)
            if char == "\\":
                escaped = True
            elif char == '"':
                double = False
            previous = char
            continue
        if char == "\\":
            output.append(char)
            escaped = True
        elif char == "'":
            output.append(char)
            single = True
        elif char == '"':
            output.append(char)
            double = True
        elif char == "#" and (
            not previous or previous.isspace() or previous in ";|&()"
        ):
            comment = True
        else:
            output.append(char)
        previous = char
    return "".join(output)


def _shell_tokens(command: str) -> list[str]:
    # 换行在 Shell 中是命令分隔符，不能像普通空白一样被吞掉；同时仍要在
    # 单/双引号内部保留原始换行（例如跨行字符串参数）。
    lexer = shlex.shlex(
        _strip_shell_comments(command),
        posix=True,
        punctuation_chars=";&|()<>\n",
    )
    lexer.whitespace_split = True
    lexer.whitespace = " \t\r"
    lexer.commenters = ""
    return list(lexer)


_HEREDOC_PROGRAM_RE = re.compile(
    r"(?:^|[;&|]\s*|(?:then|do|else|elif)\s+)"
    r"(?:(?:sudo|doas|env|command|exec|busybox|nohup|time|nice|timeout|setsid|watch|stdbuf|ionice|builtin)"
    r"\b[^\n;|&]*?\s+)*"
    r"(?P<interpreter>python3?|perl|node|ruby|php|lua|bash|sh|zsh|dash|ksh|fish)\b[^\n]*?"
    r"(?:\s-\s*)?(?P<operator><<)(?P<strip_tabs>-?)\s*"
    r"(?P<quote>['\"]?)(?P<delimiter>[A-Za-z_][A-Za-z0-9_-]*)(?P=quote)\s*"
    r"(?:#.*)?$",
    re.IGNORECASE,
)


def _advance_shell_quote_state(
    text: str,
    state: tuple[bool, bool, bool, bool],
) -> tuple[bool, bool, bool, bool]:
    single, double, escaped, comment = state
    previous = ""
    for char in text:
        if comment:
            if char == "\n":
                comment = False
            previous = char
            continue
        if escaped:
            escaped = False
            previous = char
            continue
        if single:
            if char == "'":
                single = False
            previous = char
            continue
        if double:
            if char == "\\":
                escaped = True
            elif char == '"':
                double = False
            previous = char
            continue
        if char == "\\":
            escaped = True
        elif char == "'":
            single = True
        elif char == '"':
            double = True
        elif char == "#" and (
            not previous or previous.isspace() or previous in ";|&()"
        ):
            comment = True
        previous = char
    return single, double, escaped, comment


def _advance_shell_quote_line(
    line: str,
    state: tuple[bool, bool, bool, bool],
) -> tuple[bool, bool, bool, bool]:
    """推进整行引号/注释状态；行尾换行必须参与，否则注释与续行状态会粘到下一行。"""
    return _advance_shell_quote_state(line + "\n", state)


def _iter_heredoc_declarations(
    line: str,
) -> list[tuple[str, bool, bool]]:
    """扫描本行真正处于引号外的 heredoc 声明，返回 (分隔符, 去 tab, 是否引用)。"""
    declarations: list[tuple[str, bool, bool]] = []
    length = len(line)
    index = 0
    single = False
    double = False
    escaped = False
    while index < length:
        char = line[index]
        if escaped:
            escaped = False
            index += 1
            continue
        if single:
            if char == "'":
                single = False
            index += 1
            continue
        if double:
            if char == "\\":
                escaped = True
            elif char == '"':
                double = False
            index += 1
            continue
        if char == "\\":
            escaped = True
            index += 1
            continue
        if char == "'":
            single = True
            index += 1
            continue
        if char == '"':
            double = True
            index += 1
            continue
        if char == "#" and (
            index == 0 or line[index - 1].isspace() or line[index - 1] in ";|&()"
        ):
            break
        if line.startswith("<<<", index):
            index += 3
            continue
        if line.startswith("<<", index):
            cursor = index + 2
            strip_tabs = False
            if cursor < length and line[cursor] == "-":
                strip_tabs = True
                cursor += 1
            while cursor < length and line[cursor] in " \t":
                cursor += 1
            word: list[str] = []
            quoted = False
            while cursor < length:
                char = line[cursor]
                if char in " \t\r\n;&|()<>":
                    break
                if char in "'\"":
                    quoted = True
                    quote = char
                    cursor += 1
                    while cursor < length and line[cursor] != quote:
                        if (
                            quote == '"'
                            and line[cursor] == "\\"
                            and cursor + 1 < length
                        ):
                            word.append(line[cursor + 1])
                            cursor += 2
                            continue
                        word.append(line[cursor])
                        cursor += 1
                    if cursor < length:
                        cursor += 1
                    continue
                if char == "\\":
                    quoted = True
                    cursor += 1
                    if cursor < length:
                        word.append(line[cursor])
                        cursor += 1
                    continue
                if (
                    char == "$"
                    and cursor + 1 < length
                    and line[cursor + 1] in "'\""
                ):
                    # $'...' / $"..." 的引号同样关闭 heredoc 展开。
                    quoted = True
                    cursor += 1
                    continue
                word.append(char)
                cursor += 1
            delimiter = "".join(word)
            if delimiter:
                declarations.append((delimiter, strip_tabs, quoted))
            index = max(cursor, index + 2)
            continue
        index += 1
    return declarations


def _match_heredoc_quoted_flags(
    line: str,
    delimiters: list[tuple[str, bool]],
) -> list[bool]:
    declarations = _iter_heredoc_declarations(line)
    flags: list[bool] = []
    cursor = 0
    for delimiter, _strip_tabs in delimiters:
        while cursor < len(declarations) and declarations[cursor][0] != delimiter:
            cursor += 1
        if cursor < len(declarations):
            flags.append(declarations[cursor][2])
            cursor += 1
        else:
            # 未能与原始字面量对齐时按未加引号处理，宁可多分析一层也不漏掉展开。
            flags.append(False)
    return flags


def _iter_heredoc_blocks(
    command: str,
) -> list[tuple[int, int, str, bool, bool]]:
    """识别所有 heredoc 正文（不限于解释器），返回 (起始行, 结束行, 分隔符, 去 tab, 是否引用)。"""
    lines = command.splitlines(keepends=True)
    plain_lines = [line.rstrip("\r\n") for line in lines]
    blocks: list[tuple[int, int, str, bool]] = []
    quote_state = (False, False, False, False)
    index = 0
    while index < len(plain_lines):
        line = plain_lines[index]
        if quote_state[0] or quote_state[1] or quote_state[3]:
            quote_state = _advance_shell_quote_line(line, quote_state)
            index += 1
            continue
        try:
            tokens = _shell_tokens(line)
        except ValueError:
            quote_state = _advance_shell_quote_line(line, quote_state)
            index += 1
            continue

        delimiters: list[tuple[str, bool]] = []
        position = 0
        arithmetic_depth = 0
        while position < len(tokens):
            token = tokens[position]
            if arithmetic_depth > 0:
                arithmetic_depth += token.count("(") - token.count(")")
                if arithmetic_depth < 0:
                    arithmetic_depth = 0
                position += 1
                continue
            if token == "((":
                arithmetic_depth = 2
                position += 1
                continue
            if token in {"<<", "<<-"}:
                adjacency_strip = token == "<<-" or "<<-" in line
                if position + 1 >= len(tokens):
                    position += 1
                    continue
                next_token = tokens[position + 1]
                if adjacency_strip and next_token == "-" and position + 2 < len(tokens):
                    delimiters.append((tokens[position + 2], True))
                    position += 3
                    continue
                if adjacency_strip and next_token.startswith("-") and len(next_token) > 1:
                    delimiters.append((next_token[1:], True))
                    position += 2
                    continue
                if not _is_control_token(next_token):
                    delimiters.append((next_token, token == "<<-"))
                position += 2
                continue
            position += 1

        if not delimiters:
            quote_state = _advance_shell_quote_line(line, quote_state)
            index += 1
            continue

        quoted_flags = _match_heredoc_quoted_flags(line, delimiters)
        body_cursor = index + 1
        for (delimiter, strip_tabs), quoted in zip(delimiters, quoted_flags):
            body_start = body_cursor
            body_end = len(plain_lines)
            for candidate_index in range(body_cursor, len(plain_lines)):
                candidate = plain_lines[candidate_index]
                if strip_tabs:
                    candidate = candidate.lstrip("\t")
                if candidate == delimiter:
                    body_end = candidate_index
                    break
            blocks.append((body_start, body_end, delimiter, strip_tabs, quoted))
            body_cursor = body_end + 1 if body_end < len(plain_lines) else len(plain_lines)
        quote_state = _advance_shell_quote_line(line, quote_state)
        index = body_cursor
    return blocks


def _iter_heredoc_programs(command: str) -> list[tuple[str, str, int, int]]:
    """Extract interpreter heredocs without treating their body as Shell syntax."""
    lines = command.splitlines(keepends=True)
    plain_lines = [line.rstrip("\r\n") for line in lines]
    programs: list[tuple[str, str, int, int]] = []
    body_lines: set[int] = set()
    for body_start, body_end, _delimiter, _strip_tabs, _quoted in _iter_heredoc_blocks(command):
        body_lines.update(range(body_start, body_end))
    quote_state = (False, False, False, False)
    index = 0
    while index < len(plain_lines):
        if index in body_lines:
            index += 1
            continue
        line = plain_lines[index]
        match = _HEREDOC_PROGRAM_RE.search(line)
        if not match:
            quote_state = _advance_shell_quote_line(line, quote_state)
            index += 1
            continue

        state_at_match = _advance_shell_quote_state(line[: match.start()], quote_state)
        if state_at_match[0] or state_at_match[1] or state_at_match[2] or state_at_match[3]:
            # 匹配位置在单/双引号或注释内，说明这只是普通文本，不是真正的解释器 heredoc。
            # 不能被它误导去删除后续命令行（例如 `echo "x; python3 <<'PY'` 跨行引号）。
            quote_state = _advance_shell_quote_line(line, quote_state)
            index += 1
            continue

        delimiter = match.group("delimiter")
        strip_tabs = bool(match.group("strip_tabs"))
        interpreter = match.group("interpreter").lower()
        argument_text = line[
            match.end("interpreter") : match.start("operator")
        ]
        try:
            argument_tokens = _shell_tokens(argument_text)
        except ValueError:
            argument_tokens = []
        reads_program_from_stdin = _interpreter_reads_program_from_stdin(
            interpreter,
            argument_tokens,
        )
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
        if reads_program_from_stdin:
            programs.append((interpreter, "\n".join(body), index, end))
        quote_state = _advance_shell_quote_line(line, quote_state)
        index = end + 1 if end < len(plain_lines) else len(plain_lines)
    return programs


def _shell_source_without_heredocs(command: str) -> str:
    """Return only the outer Shell source, excluding embedded program bodies."""
    lines = command.splitlines(keepends=True)
    skipped: set[int] = set()
    for body_start, body_end, _delimiter, _strip_tabs, _quoted in _iter_heredoc_blocks(command):
        skipped.update(range(body_start, min(body_end + 1, len(lines))))
    return "".join(line for index, line in enumerate(lines) if index not in skipped)


def _iter_shell_segments(tokens: list[str]) -> list[tuple[list[str], str]]:
    """返回 (命令段, 段前控制符)。

    控制符用于判断标准输入来源：`echo ... | python3` 的 python3 段
    `separator` 为 "|"；这里保留它，避免把整条命令里任意管道的存在
    误当成某个解释器在读 stdin。
    """
    segments: list[tuple[list[str], str]] = []
    current: list[str] = []
    separator = ""
    for token in tokens:
        if (
            token
            and all(char in _CONTROL_TOKENS for char in token)
            and not _is_process_substitution_token(token)
        ):
            if current:
                segments.append((current, separator))
                current = []
                separator = token
            else:
                # 管道换行（`|` 后接换行）仍是同一管道；连续控制符累积，
                # 避免后一个换行覆盖掉前面的 `|` / `<<<`。
                separator += token
            continue
        current.append(token)
    if current:
        segments.append((current, separator))
    return segments


def _split_shell_segments(tokens: list[str]) -> list[list[str]]:
    return [segment for segment, _separator in _iter_shell_segments(tokens)]


def _has_grouping_control_tokens(tokens: list[str]) -> bool:
    """存在真正的分组/子 Shell 括号时，目录与符号链接状态不再可粗略线性跟踪。"""
    return any(
        token
        and all(char in _CONTROL_TOKENS for char in token)
        and not _is_process_substitution_token(token)
        and ("(" in token or ")" in token)
        for token in tokens
    )


def _is_control_token(token: str) -> bool:
    return bool(token) and all(char in _CONTROL_TOKENS for char in token)


def _is_process_substitution_token(token: str) -> bool:
    return token in {"<(", ">("}


def _strip_shell_prefix_keywords(tokens: list[str]) -> list[str]:
    candidate = list(tokens)
    while candidate and candidate[0].lower() in _SHELL_SEGMENT_PREFIX_KEYWORDS:
        candidate.pop(0)
    return candidate


def _mark_unanalyzable(decision: ShellDeletionDecision) -> ShellDeletionDecision:
    if decision.action != "ask" or not decision.analyzable:
        return decision
    return ShellDeletionDecision(
        "ask",
        decision.reason or "删除目标无法静态解析，需要确认",
        decision.targets,
        analyzable=False,
    )


def _decision_depends_on_cwd(decision: ShellDeletionDecision) -> bool:
    if not decision.targets:
        return True
    for target in decision.targets:
        raw = target.strip().strip("'\"")
        if (
            raw.startswith("/")
            or raw == "~"
            or raw.startswith("~/")
            or raw in {"$HOME", "${HOME}"}
        ):
            continue
        return True
    return False


def _resolve_static_directory(
    target: str,
    *,
    current_dir: str,
) -> str | None:
    """解析可静态确定的目录；`~+`/`~-`/未知用户的主目录不可按字面路径处理。"""
    expanded = target
    if target.startswith("~"):
        expanded = os.path.expanduser(target)
        if expanded.startswith("~"):
            return None
    if not os.path.isabs(expanded):
        expanded = os.path.join(current_dir, expanded)
    return _canonical_path(expanded)


def _apply_directory_change(
    tokens: list[str],
    *,
    current_dir: str,
    cwd_known: bool,
    dir_stack: list[str],
) -> tuple[str, bool, list[str]] | None:
    candidate = _strip_shell_prefix_keywords(tokens)
    base_index = _find_base_command(candidate)
    if base_index is None:
        return None
    base = _command_basename(candidate[base_index])
    if base not in {"cd", "pushd", "popd"}:
        return None
    if not cwd_known:
        return current_dir, False, dir_stack

    rest = candidate[base_index + 1 :]
    if base == "popd":
        if not dir_stack:
            return current_dir, False, dir_stack
        return dir_stack.pop(), True, dir_stack

    operands: list[str] = []
    index = 0
    end_options = False
    while index < len(rest):
        token = rest[index]
        if not end_options and token == "--":
            end_options = True
            index += 1
            continue
        if (
            not end_options
            and base == "pushd"
            and re.fullmatch(r"[+-]\d+", token)
        ):
            return current_dir, False, dir_stack
        if not end_options and token.startswith("-") and token != "-":
            index += 1
            continue
        operands.append(token)
        index += 1

    if not operands:
        if base == "pushd":
            if not dir_stack:
                return current_dir, False, dir_stack
            target_dir = dir_stack[-1]
            dir_stack[-1] = current_dir
            return target_dir, True, dir_stack
        return _canonical_path(os.path.expanduser("~")), True, dir_stack

    if len(operands) != 1:
        return current_dir, False, dir_stack

    target = operands[0]
    if (
        target in {"-", "+"}
        or target.startswith("-")
        or target.startswith("+")
        or _contains_dynamic_eval_tokens([target])
        or _has_glob_wildcard(target)
    ):
        return current_dir, False, dir_stack

    next_dir = _resolve_static_directory(target, current_dir=current_dir)
    if next_dir is None:
        return current_dir, False, dir_stack
    if base == "pushd":
        dir_stack.append(current_dir)
    return next_dir, True, dir_stack


def _logical_absolute_path(path: str, *, current_dir: str) -> str:
    expanded = os.path.expanduser(path) if path.startswith("~") else path
    if not os.path.isabs(expanded):
        expanded = os.path.join(current_dir, expanded)
    return os.path.normpath(os.path.abspath(expanded))


def _segment_wrapper_chdir(
    tokens: list[str],
    *,
    current_dir: str,
    cwd_known: bool,
) -> tuple[str, bool] | None:
    """`env -C DIR` / `sudo -D DIR` 只影响本段子进程的工作目录。"""
    candidate = _strip_shell_prefix_keywords(tokens)
    index = 0
    while index < len(candidate) and _is_assignment(candidate[index]):
        index += 1
    if index >= len(candidate):
        return None
    base = _command_basename(candidate[index])
    if base not in {"env", "sudo"}:
        return None

    rest = candidate[index + 1 :]
    flags = {"-C", "--chdir"} if base == "env" else {"-D", "--chdir"}
    short_flag = "-C" if base == "env" else "-D"
    with_value = _WRAPPER_OPTIONS_WITH_VALUE.get(base, frozenset())
    position = 0
    while position < len(rest):
        token = rest[position]
        if token == "--":
            return None
        if _is_assignment(token):
            position += 1
            continue
        if token.startswith("-") and token != "-":
            target: str | None = None
            if token in flags:
                target = rest[position + 1] if position + 1 < len(rest) else ""
                position += 2
            elif token.startswith("--chdir="):
                target = token.split("=", 1)[1]
                position += 1
            elif token.startswith(short_flag) and len(token) > len(short_flag):
                target = token[len(short_flag) :]
                if target.startswith("="):
                    target = target[1:]
                position += 1
            else:
                position += 2 if token in with_value else 1
                continue
            if not target:
                return current_dir, False
            if _contains_dynamic_eval_tokens([target]) or _has_glob_wildcard(target):
                return current_dir, False
            if not cwd_known:
                return current_dir, False
            resolved_dir = _resolve_static_directory(target, current_dir=current_dir)
            if resolved_dir is None:
                return current_dir, False
            return resolved_dir, True
        return None
    return None


def _extract_symlink_creation(
    tokens: list[str],
    *,
    current_dir: str,
) -> tuple[list[str], bool]:
    """提取同一命令里 `ln -s` 创建的链接路径；不确定时返回 unknown。"""
    candidate = _strip_shell_prefix_keywords(tokens)
    base_index = _find_base_command(candidate)
    if base_index is None:
        return [], False
    base = _command_basename(candidate[base_index])
    if base != "ln":
        return [], False

    rest = candidate[base_index + 1 :]
    symbolic = False
    target_dir: str | None = None
    operands: list[str] = []
    index = 0
    end_options = False
    while index < len(rest):
        token = rest[index]
        if not end_options and token == "--":
            end_options = True
            index += 1
            continue
        if not end_options and token.startswith("-") and token != "-":
            if token in {"-s", "--symbolic"} or (
                token.startswith("-") and not token.startswith("--") and "s" in token[1:]
            ):
                symbolic = True
            if token in {"-t", "--target-directory"}:
                target_dir = rest[index + 1] if index + 1 < len(rest) else ""
                index += 2
                continue
            if token.startswith("--target-directory="):
                target_dir = token.split("=", 1)[1]
            if token in {"-S", "--suffix"}:
                index += 2
                continue
            index += 1
            continue
        operands.append(token)
        index += 1

    if not symbolic:
        return [], False
    if not operands:
        return [], True

    link_names: list[str] = []
    if target_dir is not None:
        if not target_dir or _contains_dynamic_eval_tokens([target_dir]) or _has_glob_wildcard(target_dir):
            return [], True
        for operand in operands:
            if _contains_dynamic_eval_tokens([operand]) or _has_glob_wildcard(operand):
                return [], True
            link_names.append(os.path.join(target_dir, os.path.basename(operand)))
    elif len(operands) == 1:
        source = operands[0]
        if _contains_dynamic_eval_tokens([source]) or _has_glob_wildcard(source):
            return [], True
        link_names.append(os.path.basename(source.rstrip("/")) or ".")
    elif len(operands) == 2:
        link = operands[1]
        if _contains_dynamic_eval_tokens([link]) or _has_glob_wildcard(link):
            return [], True
        link_names.append(link)
    else:
        destination = operands[-1]
        if (
            _contains_dynamic_eval_tokens([destination])
            or _has_glob_wildcard(destination)
            or not os.path.isdir(_logical_absolute_path(destination, current_dir=current_dir))
        ):
            return [], True
        for operand in operands[:-1]:
            if _contains_dynamic_eval_tokens([operand]) or _has_glob_wildcard(operand):
                return [], True
            link_names.append(os.path.join(destination, os.path.basename(operand)))

    paths: list[str] = []
    for link_name in link_names:
        if _contains_dynamic_eval_tokens([link_name]) or _has_glob_wildcard(link_name):
            return [], True
        paths.append(_logical_absolute_path(link_name, current_dir=current_dir))
    return paths, False


def _decision_uses_symlink(
    decision: ShellDeletionDecision,
    *,
    symlink_paths: list[str],
    symlink_unknown: bool,
    current_dir: str,
) -> bool:
    if symlink_unknown:
        return True
    if not symlink_paths:
        return False
    for target in decision.targets:
        raw = target.strip().strip("'\"")
        if not raw:
            continue
        normalized = _logical_absolute_path(raw, current_dir=current_dir)
        for link_path in symlink_paths:
            if normalized == link_path or normalized.startswith(link_path + os.sep):
                return True
    return False


def _interpreter_reads_program_from_stdin(
    base: str,
    rest: list[str],
) -> bool:
    args = [token for token in rest if not _is_control_token(token)]

    if base in _SHELL_INTERPRETERS:
        if any(
            token in {"-s", "--stdin"}
            or (
                token.startswith("-")
                and not token.startswith("--")
                and "s" in token[1:]
            )
            for token in args
        ):
            return True
        shell_options_with_value = {
            "-o",
            "+o",
            "-O",
            "+O",
            "--rcfile",
            "--init-file",
        }
        index = 0
        while index < len(args):
            token = args[index]
            if token == "--":
                index += 1
                continue
            if token.startswith("-") or token.startswith("+"):
                index += 2 if token in shell_options_with_value else 1
                continue
            return False
        return True

    if base in {"python", "python3"}:
        if "-m" in args:
            return False
        if "-" in args:
            return True
        index = 0
        while index < len(args):
            token = args[index]
            if token == "-m":
                return False
            if token in _PYTHON_OPTIONS_WITH_VALUE:
                index += 2
                continue
            if token.startswith("-"):
                index += 1
                continue
            return False
        return True

    if base in _PROGRAM_INTERPRETERS:
        if any(
            token in {"-e", "--eval", "-p", "--print"}
            or (
                token.startswith("-")
                and not token.startswith("--")
                and ("e" in token[1:] or "p" in token[1:])
            )
            for token in args
        ):
            return False
        return not any(
            not token.startswith("-") and token != "--" for token in args
        )
    return False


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
        if (
            not in_double
            and ch in "<>"
            and i + 1 < length
            and command[i + 1] == "("
        ):
            # 进程替换 `<(...)` / `>(...)` 内层命令会实际执行，不能被当成普通参数。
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


def _iter_unquoted_heredoc_expansions(body: str) -> list[str]:
    """提取未加引号 heredoc 正文中会由 Shell 展开执行的命令替换。

    heredoc 正文不做语法解析：正文里的单/双引号只是普通字符，不能抑制
    `$(...)` / 反引号；只有反斜杠能阻止展开。正文本身不是待执行脚本，
    因此这里只提取展开，不把整段正文当成 Shell 命令。
    """
    extracted: list[str] = []
    length = len(body)
    index = 0
    while index < length:
        char = body[index]
        if char == "\\":
            index += 2
            continue
        if char == "$" and index + 1 < length and body[index + 1] == "(":
            if index + 2 < length and body[index + 2] == "(":
                index += 3
                continue
            start = index + 2
            cursor = start
            paren_depth = 1
            sub_single = False
            sub_double = False
            sub_escaped = False
            while cursor < length and paren_depth > 0:
                value = body[cursor]
                if sub_single:
                    if value == "'":
                        sub_single = False
                elif sub_escaped:
                    sub_escaped = False
                elif value == "\\":
                    sub_escaped = True
                elif sub_double:
                    if value == '"':
                        sub_double = False
                else:
                    if value == "'":
                        sub_single = True
                    elif value == '"':
                        sub_double = True
                    elif value == "(":
                        paren_depth += 1
                    elif value == ")":
                        paren_depth -= 1
                cursor += 1
            if paren_depth == 0:
                inner = body[start : cursor - 1].strip()
                if inner:
                    extracted.append(inner)
                index = cursor
                continue
        if char == "`":
            start = index + 1
            cursor = start
            sub_escaped = False
            while cursor < length:
                value = body[cursor]
                if sub_escaped:
                    sub_escaped = False
                elif value == "\\":
                    sub_escaped = True
                elif value == "`":
                    break
                cursor += 1
            if cursor < length and body[cursor] == "`":
                inner = body[start:cursor].strip()
                if inner:
                    extracted.append(inner)
                index = cursor + 1
                continue
        index += 1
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
