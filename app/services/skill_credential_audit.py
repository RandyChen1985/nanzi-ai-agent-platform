"""技能（Skill）脚本凭据规范扫描体检服务。

定位：
对技能目录（平台技能 / 个人技能 / 发布审核快照）中的 ``.py`` / ``.sh`` / ``.bash``
脚本做纯只读静态分析，提取疑似凭据变量与 ``nanzi-credential get`` 调用，并联动
凭据中心**元数据**（绝不解密或返回任何明文值）给出体检评分、逐项诊断与规范改写建议。

安全底线：
1. 路径安全：遍历目录时 ``followlinks=False``，每个文件均校验 ``realpath`` 严格位于技能根内；
2. 不泄露明文：检测到的硬编码明文在返回源码预览行前必须自动脱敏打码；
3. 不越权探测：凭据中心核验严格按当前调用者可见凭据（个人 + 已授权系统级；管理员审系统
   级时可校验全部系统级元数据），绝不触碰他人个人凭据。
"""

from __future__ import annotations

import ast
import asyncio
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.secrets.policy import SCRIPT_SCENES

logger = logging.getLogger(__name__)

# 仅扫描可执行脚本文件
AUDITABLE_EXTENSIONS = frozenset({".py", ".sh", ".bash"})
SKIP_DIR_NAMES = frozenset({".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache"})
MAX_SCAN_FILES = 50
MAX_FILE_BYTES = 512 * 1024  # 单文件上限 512KB

# 疑似凭据/敏感变量名关键词（大小写不敏感）
_SENSITIVE_NAME_RE = re.compile(
    r"(?:^|_)(?:api[_-]?key|apikey|secret|token|password|passwd|pwd|private[_-]?key|"
    r"access[_-]?key|app[_-]?secret|client[_-]?secret|auth[_-]?key|webhook[_-]?token|"
    r"bearer|credential|pat)(?:$|_)",
    re.IGNORECASE,
)

# 高危真实密钥前缀特征（即便变量名起成 `x` / `val` 也能抓出来）
_HIGH_RISK_LITERAL_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{16,}|sk_live_[A-Za-z0-9]{12,}|ghp_[A-Za-z0-9]{20,}|"
    r"gho_[A-Za-z0-9]{20,}|xox[abps]-[A-Za-z0-9-]{16,}|AKIA[0-9A-Z]{16}|"
    r"LTAI[0-9A-Za-z]{12,}|ATATT[A-Za-z0-9_-]{16,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"Bearer\s+eyJ[A-Za-z0-9_-]{12,})"
)

# 常见占位符/样例值，避免把示例字符串误判为明文泄漏
_PLACEHOLDER_LITERAL_RE = re.compile(
    r"^(?:|<[^>]+>|\$\{[^}]+\}|\{\{[^}]+\}\}|your[_-].*|xxx+|placeholder|changeme|"
    r"replace[_-]?me|example[_-]?.*|dummy|test[_-]?token|none|null|\*+|•+)$",
    re.IGNORECASE,
)

# 系统内置 / 运行环境标准变量白名单（非业务自定义环境变量，不参与自定义变量提示）
_SYSTEM_ENV_VARS = frozenset(
    {
        "PATH", "HOME", "USER", "LOGNAME", "USERNAME", "PWD", "OLDPWD", "SHELL",
        "TERM", "COLORTERM", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "TZ",
        "TMPDIR", "TMP", "TEMP", "HOSTNAME", "HOSTTYPE", "OSTYPE", "MACHTYPE",
        "PYTHONPATH", "PYTHONHOME", "PYTHONUNBUFFERED", "PYTHONIOENCODING",
        "VIRTUAL_ENV", "CONDA_DEFAULT_ENV", "PIP_INDEX_URL",
        "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
        "NANZI_PLATFORM_URL", "NANZI_TICKET_FILE",
        "IFS", "LINENO", "RANDOM", "SECONDS", "BASH_SOURCE", "FUNCNAME", "SHLVL",
        "PPID", "UID", "EUID", "OPTIND", "OPTARG", "REPLY", "PIPESTATUS",
        "COLUMNS", "LINES", "PS1", "PS2", "HISTFILE", "HISTSIZE",
    }
)
# 兼容旧变量名引用
_BASH_BUILTIN_VARS = _SYSTEM_ENV_VARS


def _is_system_env_var(name: str) -> bool:
    return bool(name) and name.upper() in _SYSTEM_ENV_VARS

_NANZI_CMD_SH_RE = re.compile(
    r"""nanzi-credential\s+get\s+(?:--key\s+)?(?:'([^']+)'|"([^"]+)"|([A-Za-z0-9._-]+))"""
)
_SH_ASSIGN_RE = re.compile(
    r"""^\s*(?:(?:export|local|readonly|declare(?:\s+-[A-Za-z]+)*|typeset(?:\s+-[A-Za-z]+)*)\s+)*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+?)\s*$"""
)
_SH_HEREDOC_RE = re.compile(r"""<<-?\s*(?:'([^']+)'|"([^"]+)"|\\?([A-Za-z_][A-Za-z0-9_]*))""")
_SH_VAR_REF_RE = re.compile(r"""\$(?:\{([A-Za-z_][A-Za-z0-9_]*)(?:[^}]*)\}|([A-Za-z_][A-Za-z0-9_]*))""")
_SH_PRINT_RE = re.compile(r"""\b(?:echo|printf)\b""")
_SH_STRICT_RE = re.compile(r"""^\s*set\s+-[A-Za-z]*e[A-Za-z]*\b""", re.MULTILINE)
_SH_JQ_RE = re.compile(r"""\bjq\b""")


@dataclass
class SecretCatalogEntry:
    """凭据中心元数据快照（绝不含明文）。"""

    id: str
    secret_key: str
    name: str
    owner_scope: str
    status: str
    expires_at: Optional[datetime]
    allowed_scenarios: Set[str]
    value_format: str
    value_template: Optional[str] = None
    fields: Optional[List[str]] = None

    @property
    def is_inactive(self) -> bool:
        if self.status != "active":
            return True
        if self.expires_at is not None and self.expires_at < datetime.utcnow():
            return True
        return False

    @property
    def script_allowed(self) -> bool:
        return bool(self.allowed_scenarios & set(SCRIPT_SCENES))


@dataclass
class AuditFinding:
    id: str
    severity: str  # critical | error | warn | pass
    rule_code: str
    var_name: str
    file: str
    line: int
    lang: str  # python | bash
    source_kind: str
    secret_key: str = ""
    field_path: str = ""
    env_var: str = ""
    center_check: str = ""
    title: str = ""
    reason: str = ""
    advice: str = ""
    snippet_lines: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "severity": self.severity,
            "rule_code": self.rule_code,
            "var_name": self.var_name,
            "file": self.file,
            "line": self.line,
            "lang": self.lang,
            "source_kind": self.source_kind,
            "secret_key": self.secret_key,
            "field_path": self.field_path,
            "env_var": self.env_var,
            "center_check": self.center_check,
            "title": self.title,
            "reason": self.reason,
            "advice": self.advice,
            "snippet_lines": self.snippet_lines,
        }


def _mask_secret_literal(raw: str) -> str:
    """对源码预览里的疑似明文打码，避免体检报告二次暴露密钥。"""
    text = str(raw or "")
    if len(text) <= 6:
        return "******"
    return f"{text[:3]}***{text[-2:]}"


def _build_snippet(
    lines: Sequence[str],
    target_line: int,
    *,
    hit_kind: str,
    redact_literals: Sequence[str] = (),
) -> List[Dict[str, Any]]:
    start = max(1, target_line - 2)
    end = min(len(lines), target_line + 1)
    out: List[Dict[str, Any]] = []
    for ln in range(start, end + 1):
        text = lines[ln - 1].rstrip("\r\n")
        for lit in redact_literals:
            if lit and len(lit) >= 4 and lit in text:
                text = text.replace(lit, _mask_secret_literal(lit))
        if _HIGH_RISK_LITERAL_RE.search(text):
            text = _HIGH_RISK_LITERAL_RE.sub(
                lambda m: _mask_secret_literal(m.group(0)),
                text,
            )
        entry: Dict[str, Any] = {"line": ln, "text": text}
        if ln == target_line:
            entry["hit"] = hit_kind
        out.append(entry)
    return out


def _is_sensitive_var_name(name: str) -> bool:
    if not name or name.upper() in _BASH_BUILTIN_VARS:
        return False
    return bool(_SENSITIVE_NAME_RE.search(name))


def _is_placeholder(value: str) -> bool:
    stripped = value.strip()
    if not stripped:
        return True
    if _PLACEHOLDER_LITERAL_RE.match(stripped):
        return True
    # 明显的 URL / 文件路径不算明文密钥（除非命中高危前缀）
    if not _HIGH_RISK_LITERAL_RE.search(stripped):
        if stripped.startswith(("http://", "https://", "/", "./", "../")) and "@" not in stripped:
            return True
    return False


def _extract_skeleton_paths(skeleton: Any) -> List[str]:
    if not isinstance(skeleton, dict):
        return []
    out: List[str] = []

    def walk(node: Any, prefix: str) -> None:
        if isinstance(node, list):
            if not node:
                if prefix:
                    out.append(prefix)
                return
            for idx, item in enumerate(node):
                path = f"{prefix}.{idx}" if prefix else str(idx)
                if isinstance(item, (dict, list)):
                    walk(item, path)
                else:
                    out.append(path)
            return
        if isinstance(node, dict):
            if not node:
                if prefix:
                    out.append(prefix)
                return
            for k, v in node.items():
                path = f"{prefix}.{k}" if prefix else str(k)
                if isinstance(v, (dict, list)):
                    walk(v, path)
                else:
                    out.append(path)
            return
        if prefix:
            out.append(prefix)

    walk(skeleton, "")
    return out


def collect_skill_script_files(skill_root: str) -> Tuple[List[Tuple[str, str]], bool]:
    """安全遍历技能目录下的 .py / .sh / .bash 文件，返回 ``([(相对路径, 文本内容)], 是否被截断)``。"""
    root_real = os.path.realpath(skill_root)
    if not root_real or not os.path.isdir(root_real):
        return [], False

    collected: List[Tuple[str, str]] = []
    hit_file_limit = False
    skipped_oversize = False

    for current, dirnames, filenames in os.walk(root_real, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and d not in SKIP_DIR_NAMES
        )
        for filename in sorted(filenames):
            _, ext = os.path.splitext(filename.lower())
            if ext not in AUDITABLE_EXTENSIONS:
                continue
            full_path = os.path.join(current, filename)
            if os.path.islink(full_path):
                continue
            real_file = os.path.realpath(full_path)
            try:
                if os.path.commonpath([root_real, real_file]) != root_real:
                    continue
            except ValueError:
                continue
            if len(collected) >= MAX_SCAN_FILES:
                hit_file_limit = True
                break
            try:
                if os.path.getsize(real_file) > MAX_FILE_BYTES:
                    skipped_oversize = True
                    continue
                with open(real_file, "r", encoding="utf-8", errors="ignore") as fh:
                    text = fh.read()
            except OSError:
                continue
            rel = os.path.relpath(real_file, root_real).replace(os.sep, "/")
            collected.append((rel, text))
        if hit_file_limit:
            break

    return collected, (hit_file_limit or skipped_oversize)


# ---------------------------------------------------------------------------
# Python 脚本静态分析（AST 为主，语法错误自动降级）
# ---------------------------------------------------------------------------


def _const_str(node: Optional[ast.AST]) -> Optional[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        parts: List[str] = [func.attr]
        cur: ast.AST = func.value
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""


def _extract_nanzi_get_key_from_call(
    call: ast.Call,
    helper_funcs: Set[str],
    json_helper_funcs: Set[str],
) -> Tuple[Optional[str], bool, bool, bool]:
    """从 Call 节点识别 `nanzi-credential get <key>`，返回 `(key, is_json_helper, has_timeout, is_direct_subprocess)`。"""
    name = _call_name(call)

    # 1. 经本地辅助函数 get_secret("key") / get_secret_json("key") 调用
    if name in helper_funcs or name in json_helper_funcs:
        key = _const_str(call.args[0]) if call.args else None
        if key is None:
            for kw in call.keywords:
                if kw.arg == "key":
                    key = _const_str(kw.value)
        return key, name in json_helper_funcs, True, False

    # 2. 直接调用 subprocess.run / subprocess.check_output(["nanzi-credential", "get", "key"])
    if name in {"subprocess.run", "subprocess.check_output", "run", "check_output"}:
        cmd_arg = call.args[0] if call.args else None
        if cmd_arg is None:
            for kw in call.keywords:
                if kw.arg == "args":
                    cmd_arg = kw.value
        key: Optional[str] = None
        if isinstance(cmd_arg, (ast.List, ast.Tuple)) and len(cmd_arg.elts) >= 3:
            c0 = _const_str(cmd_arg.elts[0]) or ""
            c1 = _const_str(cmd_arg.elts[1]) or ""
            if c0.endswith("nanzi-credential") and c1 == "get":
                key = _const_str(cmd_arg.elts[2])
        elif isinstance(cmd_arg, ast.Constant) and isinstance(cmd_arg.value, str):
            m = _NANZI_CMD_SH_RE.search(cmd_arg.value)
            if m:
                key = m.group(1) or m.group(2) or m.group(3)
        if key is not None:
            has_timeout = any(kw.arg == "timeout" for kw in call.keywords)
            return key, False, has_timeout, True

    return None, False, True, False


def _is_os_environ_node(node: ast.AST) -> bool:
    """判断节点是否指向 `os.environ`（或 `from os import environ` 后的 `environ`）。"""
    if isinstance(node, ast.Name) and node.id == "environ":
        return True
    if (
        isinstance(node, ast.Attribute)
        and node.attr == "environ"
        and isinstance(node.value, ast.Name)
        and node.value.id == "os"
    ):
        return True
    return False


def _extract_env_access_from_node(node: ast.AST) -> Optional[Tuple[Optional[str], Optional[str], str]]:
    """识别 AST 节点中的环境变量访问，返回 `(常量key, 动态形参名, 写法标签)`。

    覆盖 Python 中常见的全部读取写法：
    - `os.environ["KEY"]` / `environ["KEY"]`
    - `os.getenv("KEY", ...)` / `getenv("KEY", ...)`
    - `os.environ.get("KEY", ...)` / `environ.get("KEY", ...)`
    - `os.environ.setdefault("KEY", ...)` / `environ.setdefault("KEY", ...)`
    - `"KEY" in os.environ` / `"KEY" not in os.environ`
    """
    if isinstance(node, ast.Subscript) and _is_os_environ_node(node.value):
        key = _const_str(node.slice)
        param = node.slice.id if isinstance(node.slice, ast.Name) else None
        if key or param:
            return key, param, 'os.environ[...]'

    if isinstance(node, ast.Call):
        name = _call_name(node)
        if name in {
            "os.getenv",
            "getenv",
            "os.environ.get",
            "environ.get",
            "os.environ.setdefault",
            "environ.setdefault",
        }:
            arg0 = node.args[0] if node.args else None
            if arg0 is None:
                for kw in node.keywords:
                    if kw.arg == "key":
                        arg0 = kw.value
                        break
            if arg0 is not None:
                key = _const_str(arg0)
                param = arg0.id if isinstance(arg0, ast.Name) else None
                if key or param:
                    label = name if name.startswith("os.") else f"os.{name}"
                    return key, param, f"{label}(...)"

    if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
        if isinstance(node.ops[0], (ast.In, ast.NotIn)) and _is_os_environ_node(node.comparators[0]):
            key = _const_str(node.left)
            param = node.left.id if isinstance(node.left, ast.Name) else None
            if key or param:
                return key, param, "in os.environ"

    return None


def _extract_env_var_from_expr(node: ast.AST) -> Optional[str]:
    """兼容辅助：仅提取常量形式的环境变量名。"""
    hit = _extract_env_access_from_node(node)
    return hit[0] if hit and hit[0] else None


def _extract_subscript_chain(node: ast.AST) -> Tuple[Optional[str], List[str]]:
    """把 `_cfg["auth"]["token"]` 解析成 `("_cfg", ["auth", "token"])`。"""
    keys: List[str] = []
    cur = node
    while isinstance(cur, ast.Subscript):
        if isinstance(cur.slice, ast.Constant) and isinstance(cur.slice.value, (str, int)):
            keys.append(str(cur.slice.value))
        else:
            return None, []
        cur = cur.value
    if isinstance(cur, ast.Name) and keys:
        return cur.id, list(reversed(keys))
    return None, []


def _scan_python_script(
    rel_path: str,
    content: str,
    catalog: Dict[str, SecretCatalogEntry],
    seed: List[int],
) -> List[AuditFinding]:
    lines = content.splitlines()
    findings: List[AuditFinding] = []

    def next_id() -> str:
        seed[0] += 1
        return f"f-{seed[0]}"

    try:
        tree = ast.parse(content, filename=rel_path)
    except SyntaxError as exc:
        findings.append(
            AuditFinding(
                id=next_id(),
                severity="warn",
                rule_code="PYTHON_SYNTAX_ERROR",
                var_name=os.path.basename(rel_path),
                file=rel_path,
                line=int(exc.lineno or 1),
                lang="python",
                source_kind="语法解析失败",
                center_check="静态 AST 无法解析",
                title="Python 脚本存在语法错误，未能完整扫描凭据引用",
                reason=f"解析 {rel_path} 第 {exc.lineno or 1} 行时遇到语法错误：{exc.msg}。",
                advice="请先修正脚本语法错误，再重新运行凭据体检。",
                snippet_lines=_build_snippet(lines, int(exc.lineno or 1), hit_kind="warn"),
            )
        )
        return findings

    # 阶段 1：用 AST 精确找出封装了 nanzi-credential get 的本地辅助函数
    # 要求：函数体内 subprocess.run/check_output 的 nanzi-credential get 第 3 参数必须是该函数的形参
    # （而非硬编码常量字符串，也避免把注释/普通业务函数误当成 get_secret 包装函数）。
    helper_funcs: Set[str] = set()
    json_helper_funcs: Set[str] = set()
    helper_missing_timeout: Dict[str, int] = {}

    func_defs = [
        n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    for node in func_defs:
        param_names = {
            a.arg
            for a in (
                list(node.args.posonlyargs)
                + list(node.args.args)
                + list(node.args.kwonlyargs)
            )
        }
        if not param_names:
            continue
        is_nanzi_wrapper = False
        has_json_loads = False
        subprocess_missing_timeout = False

        def _mentions_param(expr: Optional[ast.AST]) -> bool:
            if expr is None:
                return False
            return any(
                isinstance(sub, ast.Name) and sub.id in param_names
                for sub in ast.walk(expr)
            )

        def _is_nanzi_argv(expr: Optional[ast.AST]) -> bool:
            if not isinstance(expr, (ast.List, ast.Tuple)) or len(expr.elts) < 3:
                return False
            c0 = _const_str(expr.elts[0]) or ""
            c1 = _const_str(expr.elts[1]) or ""
            return (
                c0.endswith("nanzi-credential")
                and c1 == "get"
                and _mentions_param(expr.elts[2])
            )

        # 常见写法是先把 argv 存进局部变量再交给 subprocess；只认内联
        # List/Tuple 会把这类规范 helper 整个漏掉（SECRET_NOT_FOUND 等都不报）。
        argv_var_names: Set[str] = set()
        for inner in ast.walk(node):
            if isinstance(inner, ast.Assign) and _is_nanzi_argv(inner.value):
                for target in inner.targets:
                    if isinstance(target, ast.Name):
                        argv_var_names.add(target.id)
            elif isinstance(inner, ast.AnnAssign) and _is_nanzi_argv(inner.value):
                if isinstance(inner.target, ast.Name):
                    argv_var_names.add(inner.target.id)

        for inner in ast.walk(node):
            if not isinstance(inner, ast.Call):
                continue
            cname = _call_name(inner)
            if cname == "json.loads":
                has_json_loads = True
            if cname in {
                "subprocess.run",
                "subprocess.check_output",
                "run",
                "check_output",
                "subprocess.check_call",
                "check_call",
                "subprocess.Popen",
                "Popen",
            }:
                cmd_arg = inner.args[0] if inner.args else None
                if cmd_arg is None:
                    for kw in inner.keywords:
                        if kw.arg == "args":
                            cmd_arg = kw.value
                matched_param = False
                if _is_nanzi_argv(cmd_arg):
                    matched_param = True
                elif (
                    isinstance(cmd_arg, ast.Name)
                    and cmd_arg.id in argv_var_names
                ):
                    matched_param = True
                if matched_param:
                    is_nanzi_wrapper = True
                    if not any(kw.arg == "timeout" for kw in inner.keywords):
                        subprocess_missing_timeout = True
        if is_nanzi_wrapper:
            helper_funcs.add(node.name)
            if has_json_loads:
                json_helper_funcs.add(node.name)
            if subprocess_missing_timeout:
                helper_missing_timeout[node.name] = node.lineno

    # 识别二层包装（如 `def get_secret_json(key): return json.loads(get_secret(key))`）
    for node in func_defs:
        if node.name in helper_funcs:
            continue
        param_names = {
            a.arg
            for a in (
                list(node.args.posonlyargs)
                + list(node.args.args)
                + list(node.args.kwonlyargs)
            )
        }
        if not param_names:
            continue
        has_json_loads = False
        called_helpers: List[str] = []
        for inner in ast.walk(node):
            if not isinstance(inner, ast.Call):
                continue
            cname = _call_name(inner)
            if cname == "json.loads":
                has_json_loads = True
            if cname in helper_funcs:
                arg0 = inner.args[0] if inner.args else None
                if isinstance(arg0, ast.Name) and arg0.id in param_names:
                    called_helpers.append(cname)
                else:
                    for kw in inner.keywords:
                        if kw.arg == "key" and isinstance(kw.value, ast.Name) and kw.value.id in param_names:
                            called_helpers.append(cname)
        if has_json_loads and called_helpers:
            json_helper_funcs.add(node.name)
            if all(fn in helper_missing_timeout for fn in called_helpers):
                helper_missing_timeout[node.name] = node.lineno

    # 识别一层环境变量包装函数（如 `def resolve(name, cli_val, env_key, ...): os.getenv(env_key)`）
    # 记录 func_name -> List[(pos_idx, param_name)]，以便在调用点解析实参字面量
    env_wrapper_params: Dict[str, List[Tuple[int, str]]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            all_args = list(node.args.posonlyargs) + list(node.args.args)
            param_index = {arg.arg: idx for idx, arg in enumerate(all_args)}
            if not param_index:
                continue
            matched_params: List[Tuple[int, str]] = []
            seen_p: Set[str] = set()
            for inner in ast.walk(node):
                access = _extract_env_access_from_node(inner)
                if access and access[1] and access[1] in param_index and access[1] not in seen_p:
                    seen_p.add(access[1])
                    matched_params.append((param_index[access[1]], access[1]))
            if matched_params:
                env_wrapper_params[node.name] = matched_params

    # 跟踪已解析的结构化 JSON 变量：var_name -> (secret_key, line, has_timeout)
    json_secret_vars: Dict[str, Tuple[str, int, bool]] = {}
    consumed_json_vars: Set[str] = set()
    # 记录简单赋值 `VAR = os.getenv("ENV_KEY")` 中 ENV_KEY 对应的本地变量名，保持变量名可读
    env_assign_targets: Dict[str, str] = {}
    # 跟踪所有已识别为凭据值的变量名，用于后续检测 print/logger 泄露
    sensitive_assigned_vars: Dict[str, Tuple[int, str]] = {}
    recorded_lines: Set[Tuple[int, str]] = set()

    def evaluate_key(
        var_name: str,
        line_no: int,
        secret_key: str,
        *,
        field_path: str = "",
        has_timeout: bool = True,
    ) -> None:
        if (line_no, var_name) in recorded_lines:
            return
        recorded_lines.add((line_no, var_name))
        sensitive_assigned_vars[var_name] = (line_no, secret_key)

        entry = catalog.get(secret_key.lower())
        if entry is None:
            findings.append(
                AuditFinding(
                    id=next_id(),
                    severity="error",
                    rule_code="SECRET_NOT_FOUND",
                    var_name=var_name,
                    file=rel_path,
                    line=line_no,
                    lang="python",
                    source_kind="nanzi-credential get",
                    secret_key=secret_key,
                    field_path=field_path,
                    center_check="当前可见凭据中不存在该标识",
                    title=f"引用的凭据标识「{secret_key}」在凭据中心不存在或未授权",
                    reason=(
                        f"脚本规范调用了 nanzi-credential get，但当前账号可见的个人与系统共享凭据中"
                        f"找不到标识 {secret_key}。可能是拼写错误、尚未创建，或属于其他人的私有凭据。"
                    ),
                    advice=(
                        f"请核对标识拼写并在凭据中心创建/授权 {secret_key}；"
                        "若该技能打算分享给他人，请在 SKILL.md 中写明使用者需自建的凭据标识。"
                    ),
                    snippet_lines=_build_snippet(lines, line_no, hit_kind="warn"),
                )
            )
            return

        if entry.is_inactive:
            findings.append(
                AuditFinding(
                    id=next_id(),
                    severity="error",
                    rule_code="SECRET_INACTIVE",
                    var_name=var_name,
                    file=rel_path,
                    line=line_no,
                    lang="python",
                    source_kind="nanzi-credential get",
                    secret_key=secret_key,
                    field_path=field_path,
                    center_check="凭据已停用或已过期",
                    title=f"引用的凭据「{secret_key}」已停用或已过期",
                    reason=f"凭据 {entry.name}（{secret_key}）当前不可用，脚本运行时会被凭据中心拒绝。",
                    advice="请前往凭据中心重新启用或轮换该凭据。",
                    snippet_lines=_build_snippet(lines, line_no, hit_kind="warn"),
                )
            )
            return

        if not entry.script_allowed:
            findings.append(
                AuditFinding(
                    id=next_id(),
                    severity="error",
                    rule_code="SECRET_SCENE_DISABLED",
                    var_name=var_name,
                    file=rel_path,
                    line=line_no,
                    lang="python",
                    source_kind="nanzi-credential get",
                    secret_key=secret_key,
                    field_path=field_path,
                    center_check="未勾选「脚本可用」场景",
                    title=f"凭据「{secret_key}」未勾选「脚本可用」场景",
                    reason=(
                        f"代码写法符合规范，但凭据 {entry.name}（{secret_key}）未启用「脚本可用」"
                        "（script_env），脚本执行时会被拒绝（denied_by_scenario）。"
                    ),
                    advice="请前往凭据中心编辑该凭据，勾选「脚本可用」场景后保存。",
                    snippet_lines=_build_snippet(lines, line_no, hit_kind="warn"),
                )
            )
            return

        # 若为结构化凭据且代码显式取了字段，核对字段路径是否存在
        if field_path and entry.value_format == "json" and entry.fields is not None:
            if field_path not in entry.fields:
                preview_fields = ", ".join(entry.fields[:8]) or "（无字段）"
                findings.append(
                    AuditFinding(
                        id=next_id(),
                        severity="error",
                        rule_code="JSON_FIELD_MISMATCH",
                        var_name=var_name,
                        file=rel_path,
                        line=line_no,
                        lang="python",
                        source_kind="nanzi-credential get",
                        secret_key=secret_key,
                        field_path=field_path,
                        center_check=f"字段 {field_path} 不存在（现有：{preview_fields}）",
                        title=f"结构化凭据「{secret_key}」不存在字段「{field_path}」",
                        reason=(
                            f"凭据 {entry.name}（{secret_key}）是结构化 JSON，实际可用字段为 "
                            f"[{preview_fields}]，脚本访问的键 \"{field_path}\" 不存在，运行时会触发 KeyError。"
                        ),
                        advice=f"请将字段名 \"{field_path}\" 改为实际存在的字段名，或在凭据中心勾选后一键重新生成代码。",
                        snippet_lines=_build_snippet(lines, line_no, hit_kind="warn"),
                    )
                )
                return

        if not has_timeout:
            findings.append(
                AuditFinding(
                    id=next_id(),
                    severity="warn",
                    rule_code="PY_SUBPROCESS_NO_TIMEOUT",
                    var_name=var_name,
                    file=rel_path,
                    line=line_no,
                    lang="python",
                    source_kind="nanzi-credential get",
                    secret_key=secret_key,
                    field_path=field_path,
                    center_check="生效中 · 已开启脚本可用",
                    title="调用 nanzi-credential 缺少 timeout 超时与报错封装",
                    reason="直接调用 subprocess 时未设置 timeout，若沙箱网络抖动可能导致脚本长时间挂起。",
                    advice="建议使用凭据中心生成的标准 get_secret() 封装（带 timeout=30 与中文 stderr 报错）。",
                    snippet_lines=_build_snippet(lines, line_no, hit_kind="warn"),
                )
            )
            return

        findings.append(
            AuditFinding(
                id=next_id(),
                severity="pass",
                rule_code="COMPLIANT",
                var_name=var_name,
                file=rel_path,
                line=line_no,
                lang="python",
                source_kind="nanzi-credential get",
                secret_key=secret_key,
                field_path=field_path,
                center_check=(
                    f"生效中 · 已开启脚本可用"
                    + (f" · 字段 {field_path} 已核验" if field_path else "")
                ),
                title="完全符合平台凭据取用规范",
                reason=(
                    f"通过 nanzi-credential get 读取 {entry.name}（{secret_key}），"
                    "凭据状态生效中且已开启脚本可用。"
                ),
                advice="无需修改，保持当前规范写法即可。",
                snippet_lines=_build_snippet(lines, line_no, hit_kind="good"),
            )
        )

    def _looks_like_non_secret_descriptor(lit: str) -> bool:
        """过滤阶段 2.45 字典/关键字参数中的明显非密钥文本（UI 中文文案、环境变量名、字段名/凭据标识）。"""
        text = lit.strip()
        if not text:
            return True
        # 含中文字符的多为表单/Schema 提示文案（如 "请输入登录密码"）
        if re.search(r"[\u4e00-\u9fff]", text):
            return True
        # 纯全大写下划线标识符多为环境变量名映射（如 {"api_key": "OPENAI_API_KEY"}）
        if re.match(r"^[A-Z][A-Z0-9_]{2,}$", text):
            return True
        # 纯小写下划线/点分字段名或凭据 key（如 "smtp_pass" / "jira.prod.token"）
        if re.match(r"^[a-z][a-z0-9_]*(?:[._-][a-z0-9_]+)+$", text):
            return True
        return False

    def record_hardcoded(
        var_label: str,
        line_no: int,
        lit: str,
        *,
        force_high_risk: bool = False,
        strict_context: bool = False,
    ) -> None:
        high_risk_hit = force_high_risk or bool(_HIGH_RISK_LITERAL_RE.search(lit))
        sensitive_name_hit = (
            _is_sensitive_var_name(var_label)
            and not _is_placeholder(lit)
            and len(lit.strip()) >= 4
            and (not strict_context or not _looks_like_non_secret_descriptor(lit))
        )
        if not (high_risk_hit or sensitive_name_hit):
            return
        lit_dedup = (line_no, f"hardcoded_lit:{lit[:64]}")
        dedup_key = (line_no, f"hardcoded:{var_label}")
        if lit_dedup in recorded_lines or dedup_key in recorded_lines:
            return
        recorded_lines.add(lit_dedup)
        recorded_lines.add(dedup_key)
        findings.append(
            AuditFinding(
                id=next_id(),
                severity="critical",
                rule_code="HARDCODED_TOKEN_PREFIX" if high_risk_hit else "HARDCODED_SECRET",
                var_name=var_label,
                file=rel_path,
                line=line_no,
                lang="python",
                source_kind="硬编码高危前缀密钥" if high_risk_hit else "硬编码明文字面量",
                center_check="未托管在凭据中心",
                title=f"检测到疑似硬编码明文凭据（{var_label}），存在泄露风险",
                reason=(
                    "源码中直接写入了明文密钥/密码字面量。技能一旦分享、导出或发布到"
                    "公共技能库，明文将直接暴露给所有可见成员与模型上下文。"
                ),
                advice="请立即删除源码中的明文值，将其录入「凭据中心」并勾选「脚本可用」，改用 nanzi-credential get 动态获取。",
                snippet_lines=_build_snippet(
                    lines, line_no, hit_kind="bad", redact_literals=[lit]
                ),
            )
        )

    def _extract_assign_target_name(tgt: ast.AST) -> Optional[str]:
        if isinstance(tgt, ast.Name):
            return tgt.id
        if isinstance(tgt, ast.Attribute):
            return tgt.attr
        if isinstance(tgt, ast.Subscript):
            return _const_str(tgt.slice)
        return None

    def _check_env_fallback_hardcoded(expr_node: ast.AST, var_label: str, line_no: int) -> None:
        """检查 os.getenv('K', 'sk-...') / os.environ.get('K', '...') / (os.getenv('K') or 'sk-...') 的明文兜底。"""
        if isinstance(expr_node, ast.Call):
            cname = _call_name(expr_node)
            if cname in {"os.getenv", "getenv", "os.environ.get", "environ.get", "os.environ.setdefault", "environ.setdefault"}:
                default_node: Optional[ast.AST] = None
                if len(expr_node.args) >= 2:
                    default_node = expr_node.args[1]
                else:
                    for kw in expr_node.keywords:
                        if kw.arg == "default":
                            default_node = kw.value
                lit_def = _const_str(default_node)
                if lit_def:
                    record_hardcoded(var_label, line_no, lit_def)
        elif isinstance(expr_node, ast.BoolOp) and isinstance(expr_node.op, ast.Or):
            for val in expr_node.values:
                lit_or = _const_str(val)
                if lit_or:
                    record_hardcoded(var_label, line_no, lit_or)
                else:
                    _check_env_fallback_hardcoded(val, var_label, line_no)

    # 阶段 2：按源码行号顺序遍历赋值语句（ast.walk 是广度优先，嵌套块可能导致先读后定义）
    assign_nodes = [
        n for n in ast.walk(tree) if isinstance(n, (ast.Assign, ast.AnnAssign))
    ]
    assign_nodes.sort(key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0)))

    for node in assign_nodes:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            target_names: List[str] = []
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    tname = _extract_assign_target_name(tgt)
                    if tname:
                        target_names.append(tname)
                value = node.value
            else:
                tname = _extract_assign_target_name(node.target)
                if tname:
                    target_names.append(tname)
                value = node.value
            if not target_names or value is None:
                continue

            var_name = target_names[0]
            line_no = node.lineno

            # 2.1 检查是否为 json.loads(nanzi-credential get ...) 或直接 nanzi-credential get ...
            # 需要逐层剥离常见的后处理链，例如：
            # - subprocess.check_output(...).strip()
            # - subprocess.check_output(...).decode().strip()
            # - subprocess.run(...).stdout.strip()
            # - json.loads(subprocess.check_output(...).strip())
            unwrapped_json = False
            expr: ast.AST = value
            for _ in range(6):
                if isinstance(expr, ast.Call):
                    cname = _call_name(expr)
                    if cname == "json.loads" and expr.args:
                        unwrapped_json = True
                        expr = expr.args[0]
                        continue
                    if (
                        isinstance(expr.func, ast.Attribute)
                        and expr.func.attr in {"strip", "rstrip", "lstrip", "decode"}
                    ):
                        expr = expr.func.value
                        continue
                    break
                if isinstance(expr, ast.Attribute) and expr.attr in {"stdout", "text"}:
                    expr = expr.value
                    continue
                break
            call_node: Optional[ast.Call] = expr if isinstance(expr, ast.Call) else None

            if call_node is not None:
                key, is_json_helper, has_timeout, _ = _extract_nanzi_get_key_from_call(
                    call_node, helper_funcs, json_helper_funcs
                )
                if key:
                    fn_name = _call_name(call_node)
                    effective_timeout = has_timeout and (fn_name not in helper_missing_timeout)
                    if unwrapped_json or is_json_helper:
                        json_secret_vars[var_name] = (key, line_no, effective_timeout)
                        sensitive_assigned_vars[var_name] = (line_no, key)
                        # 如果是 `_cfg = get_secret_json(...)` 先登记；若后面没有拆字段则会在阶段 3 补录
                        continue
                    evaluate_key(var_name, line_no, key, has_timeout=effective_timeout)
                    continue

            # 2.2 检查是否为已解析 JSON 凭据变量的字段读取：SMTP_PASS = _cfg["password"]
            root_var, path_parts = _extract_subscript_chain(value)
            if root_var and root_var in json_secret_vars:
                secret_key, _, json_has_timeout = json_secret_vars[root_var]
                consumed_json_vars.add(root_var)
                field_path = ".".join(path_parts)
                evaluate_key(
                    var_name,
                    line_no,
                    secret_key,
                    field_path=field_path,
                    has_timeout=json_has_timeout,
                )
                continue

            # 2.3 简单赋值读取环境变量：同时检测 os.getenv(..., "sk-...") 里的明文默认值
            env_key_direct = _extract_env_var_from_expr(value)
            if env_key_direct:
                env_assign_targets.setdefault(env_key_direct, var_name)
                _check_env_fallback_hardcoded(value, var_name, line_no)
                continue

            # 2.4 检查硬编码明文密钥/密码（支持 Name / self.attr / dict['key'] 及 BoolOp or 兜底）
            lit = _const_str(value)
            if lit is not None:
                record_hardcoded(var_name, line_no, lit)
            else:
                _check_env_fallback_hardcoded(value, var_name, line_no)

    # 阶段 2.45：全表达式硬编码明文补扫（覆盖字典字面量、函数关键字参数、非赋值语句中的 os.getenv 默认值、以及全局高危前缀串）
    _IGNORED_KWARG_CALLS = {
        "os.getenv",
        "getenv",
        "os.environ.get",
        "environ.get",
        "os.environ.setdefault",
        "environ.setdefault",
        "Field",
        "Query",
        "Header",
        "Body",
        "Column",
        "add_argument",
    } | helper_funcs | json_helper_funcs
    for n in ast.walk(tree):
        if isinstance(n, ast.Dict):
            for k_node, v_node in zip(n.keys, n.values):
                k_str = _const_str(k_node)
                v_str = _const_str(v_node)
                if k_str and v_str:
                    record_hardcoded(
                        k_str,
                        int(getattr(v_node, "lineno", getattr(n, "lineno", 1))),
                        v_str,
                        strict_context=True,
                    )
        elif isinstance(n, ast.Call):
            line_call = int(getattr(n, "lineno", 1))
            cname_call = _call_name(n)
            env_key_arg = _const_str(n.args[0]) if n.args else None
            if not env_key_arg:
                for kw in n.keywords:
                    if kw.arg == "key":
                        env_key_arg = _const_str(kw.value)
                        break
            _check_env_fallback_hardcoded(n, env_key_arg or "ENV_DEFAULT", line_call)
            if cname_call not in _IGNORED_KWARG_CALLS and not cname_call.endswith(".add_argument"):
                for kw in n.keywords:
                    if kw.arg:
                        v_str = _const_str(kw.value)
                        if v_str:
                            record_hardcoded(
                                kw.arg,
                                int(getattr(kw.value, "lineno", line_call)),
                                v_str,
                                strict_context=True,
                            )
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            lit_any = n.value
            if _HIGH_RISK_LITERAL_RE.search(lit_any):
                line_any = int(getattr(n, "lineno", 1))
                # 若同行尚未报过硬编码明文，兜底按高危前缀报出（脱敏）
                if not any(
                    f.line == line_any and f.rule_code in {"HARDCODED_TOKEN_PREFIX", "HARDCODED_SECRET"}
                    for f in findings
                ):
                    record_hardcoded("LITERAL_SECRET", line_any, lit_any, force_high_risk=True)

    # 阶段 2.5：全表达式扫描环境变量访问（覆盖字典下标赋值、函数参数、setdefault、in os.environ 及一层包装函数）
    # 按 env_key 聚合，避免同一变量在同文件多次出现时刷屏
    env_occurrences: Dict[str, Dict[str, Any]] = {}

    def record_env_occurrence(env_key: str, line_no: int, kind_label: str) -> None:
        if not env_key or _is_system_env_var(env_key):
            return
        slot = env_occurrences.get(env_key)
        if slot is None:
            env_occurrences[env_key] = {
                "first_line": line_no,
                "lines": [line_no],
                "kinds": [kind_label],
            }
        else:
            if line_no not in slot["lines"]:
                slot["lines"].append(line_no)
            if kind_label not in slot["kinds"]:
                slot["kinds"].append(kind_label)

    ordered_nodes = [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.Subscript, ast.Call, ast.Compare))
    ]
    ordered_nodes.sort(key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0)))

    for node in ordered_nodes:
        access = _extract_env_access_from_node(node)
        if access and access[0]:
            record_env_occurrence(access[0], getattr(node, "lineno", 1), access[2])
            continue
        if isinstance(node, ast.Call):
            fn_name = _call_name(node)
            wrapper_specs = env_wrapper_params.get(fn_name)
            if wrapper_specs:
                for pos_idx, pname in wrapper_specs:
                    arg_node: Optional[ast.AST] = None
                    if pos_idx < len(node.args):
                        arg_node = node.args[pos_idx]
                    else:
                        for kw in node.keywords:
                            if kw.arg == pname:
                                arg_node = kw.value
                                break
                    key_lit = _const_str(arg_node)
                    if key_lit:
                        record_env_occurrence(
                            key_lit,
                            getattr(node, "lineno", 1),
                            f"{fn_name}(...) 间接读取",
                        )

    for env_key, info in env_occurrences.items():
        first_line: int = info["first_line"]
        all_lines: List[int] = sorted(info["lines"])
        kinds_str = " / ".join(info["kinds"][:3])
        assigned_var = env_assign_targets.get(env_key, "")
        is_sensitive = _is_sensitive_var_name(env_key) or _is_sensitive_var_name(assigned_var)
        extra_lines_note = (
            f"（脚本内共出现 {len(all_lines)} 处：第 {', '.join(str(x) for x in all_lines[:6])} 行"
            f"{' 等' if len(all_lines) > 6 else ''}）"
            if len(all_lines) > 1
            else ""
        )

        if is_sensitive:
            display_var = assigned_var or env_key
            if (first_line, display_var) not in recorded_lines:
                recorded_lines.add((first_line, display_var))
                findings.append(
                    AuditFinding(
                        id=next_id(),
                        severity="critical",
                        rule_code="ENV_VAR_UNAVAILABLE_IN_SKILL",
                        var_name=display_var,
                        file=rel_path,
                        line=first_line,
                        lang="python",
                        source_kind=f"{kinds_str} 环境变量",
                        env_var=env_key,
                        center_check="Skill 通道无环境变量自动注入",
                        title=f"Skill 脚本误用环境变量 {env_key} 读取凭据（运行时必取空或报 KeyError）",
                        reason=(
                            "技能（Skill）里的 Python 脚本通过 Bash 工具运行，平台不会自动把凭据"
                            f"注入到 os.environ。此处通过 {kinds_str} 读取 {env_key}{extra_lines_note}"
                            "在实际会话中会拿不到值。"
                        ),
                        advice="改用平台沙箱内置的 nanzi-credential get <凭据标识> 动态读取，可在右侧一键生成规范替换代码。",
                        snippet_lines=_build_snippet(lines, first_line, hit_kind="bad"),
                    )
                )
        else:
            display_var = env_key
            if (first_line, f"env:{display_var}") not in recorded_lines:
                recorded_lines.add((first_line, f"env:{display_var}"))
                findings.append(
                    AuditFinding(
                        id=next_id(),
                        severity="warn",
                        rule_code="CUSTOM_ENV_VAR_IN_SKILL",
                        var_name=display_var,
                        file=rel_path,
                        line=first_line,
                        lang="python",
                        source_kind=f"{kinds_str} 环境变量",
                        env_var=env_key,
                        center_check="非敏感自定义环境变量（Skill 默认不注入）",
                        title=f"检测到自定义环境变量 {env_key}（Skill 运行时默认为空或走默认值）",
                        reason=(
                            f"脚本通过 {kinds_str} 读取了自定义环境变量 {env_key}{extra_lines_note}。"
                            "平台在 Skill 通道下不会自动注入自定义环境变量；若该项是需统一托管的配置参数或密钥，"
                            "运行时将拿不到外部注入值。"
                        ),
                        advice=(
                            f"若 {env_key} 属于跨会话复用的业务配置/凭据，建议存入凭据中心（变量或凭证）并通过 "
                            "nanzi-credential get 读取；若仅作可选覆盖项且已有命令行参数/默认值兜底，可保持现状。"
                        ),
                        snippet_lines=_build_snippet(lines, first_line, hit_kind="warn"),
                    )
                )

    # 阶段 3：未被拆解子字段的结构化 JSON 变量（整份字典使用）也要纳入体检结果
    for jvar, (skey, jline, jtimeout) in json_secret_vars.items():
        if jvar not in consumed_json_vars:
            evaluate_key(jvar, jline, skey, has_timeout=jtimeout)

    # 阶段 4：检查是否存在 print / logging 输出已提取凭据变量
    def _collect_exposed_names(expr_node: ast.AST) -> Set[str]:
        """收集直接暴露凭据值的变量引用，排除仅检查 len/bool/type 的安全调用。"""
        exposed: Set[str] = set()
        if isinstance(expr_node, ast.Name):
            if expr_node.id in sensitive_assigned_vars:
                exposed.add(expr_node.id)
            return exposed
        if isinstance(expr_node, ast.Call) and _call_name(expr_node) in {"len", "bool", "type"}:
            return exposed
        for child in ast.iter_child_nodes(expr_node):
            exposed.update(_collect_exposed_names(child))
        return exposed

    if sensitive_assigned_vars:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                cname = _call_name(node)
                if cname in {
                    "print",
                    "logging.info",
                    "logging.debug",
                    "logging.warning",
                    "logging.error",
                    "logger.info",
                    "logger.debug",
                    "logger.warning",
                    "logger.error",
                }:
                    ref_names: Set[str] = set()
                    for arg in node.args:
                        ref_names.update(_collect_exposed_names(arg))
                    # 排除 print("已加载 ...", ["VAR_NAME"]) 这种只打印字符串名的安全提示
                    for rname in sorted(ref_names):
                        line_no = node.lineno
                        if (line_no, f"print:{rname}") in recorded_lines:
                            continue
                        recorded_lines.add((line_no, f"print:{rname}"))
                        findings.append(
                            AuditFinding(
                                id=next_id(),
                                severity="warn",
                                rule_code="SECRET_LOG_EXPOSURE",
                                var_name=rname,
                                file=rel_path,
                                line=line_no,
                                lang="python",
                                source_kind="stdout / 日志输出",
                                secret_key=sensitive_assigned_vars[rname][1],
                                center_check="存在回显泄露风险",
                                title=f"疑似将凭据变量 {rname} 打印到标准输出或日志",
                                reason="虽然平台沙箱具备流式输出脱敏兜底，但在脚本中直接 print/log 凭据值仍违反最小暴露原则。",
                                advice=f"请移除日志中的 {rname} 明文输出，仅打印业务状态或脱敏提示。",
                                snippet_lines=_build_snippet(lines, line_no, hit_kind="warn"),
                            )
                        )

    return findings


# ---------------------------------------------------------------------------
# Bash / Shell 脚本静态分析
# ---------------------------------------------------------------------------


def _strip_sh_inline_comment(raw: str) -> str:
    """引号感知地剥离 Shell 语句行尾的 `# 注释`，避免干扰硬编码明文识别与打码。"""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(raw):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and not in_single:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or raw[idx - 1].isspace():
                return raw[:idx].rstrip()
    return raw.strip()


def _strip_sh_quotes(raw: str) -> str:
    text = _strip_sh_inline_comment(raw)
    if len(text) >= 2 and ((text[0] == '"' and text[-1] == '"') or (text[0] == "'" and text[-1] == "'")):
        return text[1:-1]
    return text


def _strip_sh_single_quoted(code_line: str) -> str:
    """将 Shell 代码行中单引号包裹的字面量替换为空白（保留引号外及双引号内可展开的 $VAR）。"""
    out: List[str] = []
    in_single = False
    in_double = False
    escaped = False
    for ch in code_line:
        if escaped:
            if not in_single:
                out.append(ch)
            escaped = False
            continue
        if ch == "\\" and not in_single:
            escaped = True
            out.append(ch)
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            out.append("'")
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            out.append(ch)
            continue
        if not in_single:
            out.append(ch)
    return "".join(out)


def _extract_sh_referenced_vars(expandable_line: str) -> List[str]:
    """从已剥离行尾注释与单引号的 Shell 行中提取精确的变量引用名列表。"""
    result: List[str] = []
    for m_ref in _SH_VAR_REF_RE.finditer(expandable_line):
        ref_var = m_ref.group(1) or m_ref.group(2) or ""
        if ref_var:
            result.append(ref_var)
    return result


def _scan_bash_script(
    rel_path: str,
    content: str,
    catalog: Dict[str, SecretCatalogEntry],
    seed: List[int],
) -> List[AuditFinding]:
    lines = content.splitlines()
    findings: List[AuditFinding] = []
    has_strict_mode = bool(_SH_STRICT_RE.search(content))

    def next_id() -> str:
        seed[0] += 1
        return f"f-{seed[0]}"

    defined_vars: Set[str] = set()
    secret_vars: Dict[str, str] = {}
    recorded_lines: Set[Tuple[int, str]] = set()
    uses_jq_with_secret = False
    heredoc_end_tag: Optional[str] = None

    for idx, raw_line in enumerate(lines, start=1):
        # 跳过 heredoc 内容块，避免把内嵌文本/Python 代码误当 Bash 行扫描
        if heredoc_end_tag is not None:
            # 但 heredoc 里写进磁盘的明文密钥不能一起忽略：例如
            # `cat > .env <<'EOF'\nAPI_TOKEN=sk-...\nEOF` 是真泄露。
            m_hr_heredoc = _HIGH_RISK_LITERAL_RE.search(raw_line)
            if m_hr_heredoc:
                hd_key = (idx, f"heredoc_hardcoded:{m_hr_heredoc.group(0)[:64]}")
                if hd_key not in recorded_lines:
                    recorded_lines.add(hd_key)
                    findings.append(
                        AuditFinding(
                            id=next_id(),
                            severity="critical",
                            rule_code="HARDCODED_TOKEN_PREFIX",
                            var_name="HEREDOC_LITERAL",
                            file=rel_path,
                            line=idx,
                            lang="bash",
                            source_kind="硬编码高危前缀密钥（heredoc）",
                            center_check="未托管在凭据中心",
                            title="检测到 heredoc 中写入疑似明文凭据，存在泄露风险",
                            reason=(
                                "heredoc 会把源码中的明文密钥写入文件或配置；技能分享、"
                                "导出或发布后将直接暴露给所有可见成员。"
                            ),
                            advice="请删除 heredoc 中的明文值，将其存入凭据中心并改用 nanzi-credential get 动态获取。",
                            snippet_lines=_build_snippet(
                                lines,
                                idx,
                                hit_kind="bad",
                                redact_literals=[m_hr_heredoc.group(0)],
                            ),
                        )
                    )
            if raw_line.strip() == heredoc_end_tag:
                heredoc_end_tag = None
            continue

        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        code_line = _strip_sh_inline_comment(raw_line)
        if not code_line:
            continue

        # 引号/算术感知地检测 heredoc：定位引号外、非 `<<<`、非 `$((...))` 内的 `<<`，
        # 再直接对原始 `code_line[pos:]` 匹配（保留 `<<'EOF'` / `<<"EOF"` / `<<\EOF` 分隔符）
        # 且确认后续行确实存在对应闭合标记，防止 `1 << SHIFT` 或引号内 `<<EOF` 误触发吞掉剩余脚本。
        if "<<" in code_line:
            _in_s = False
            _in_d = False
            _esc = False
            _arith_depth = 0
            _pos = 0
            _clen = len(code_line)
            while _pos < _clen:
                _ch = code_line[_pos]
                if _esc:
                    _esc = False
                    _pos += 1
                    continue
                if _ch == "\\" and not _in_s:
                    _esc = True
                    _pos += 1
                    continue
                if _ch == "'" and not _in_d:
                    _in_s = not _in_s
                    _pos += 1
                    continue
                if _ch == '"' and not _in_s:
                    _in_d = not _in_d
                    _pos += 1
                    continue
                if not _in_s and not _in_d:
                    if code_line[_pos : _pos + 3] == "$((":
                        _arith_depth += 1
                        _pos += 3
                        continue
                    if _arith_depth > 0 and code_line[_pos : _pos + 2] == "))":
                        _arith_depth -= 1
                        _pos += 2
                        continue
                    if _arith_depth == 0 and code_line[_pos : _pos + 2] == "<<":
                        # 跳过 here-string `<<<`
                        if _pos + 2 < _clen and code_line[_pos + 2] == "<":
                            _pos += 3
                            continue
                        m_hd = _SH_HEREDOC_RE.match(code_line[_pos:])
                        if m_hd:
                            candidate_tag = m_hd.group(1) or m_hd.group(2) or m_hd.group(3)
                            if candidate_tag and any(
                                future_line.strip() == candidate_tag for future_line in lines[idx:]
                            ):
                                heredoc_end_tag = candidate_tag
                                break
                        _pos += 2
                        continue
                _pos += 1

        expandable_line = _strip_sh_single_quoted(code_line)

        def _record_external_env_refs(scan_text: str) -> None:
            for ref_var in _extract_sh_referenced_vars(scan_text):
                if not ref_var or ref_var in defined_vars or ref_var in secret_vars:
                    continue
                if _is_system_env_var(ref_var):
                    continue
                if _is_sensitive_var_name(ref_var):
                    if (0, f"sh_env:{ref_var}") not in recorded_lines:
                        recorded_lines.add((0, f"sh_env:{ref_var}"))
                        findings.append(
                            AuditFinding(
                                id=next_id(),
                                severity="critical",
                                rule_code="ENV_VAR_UNAVAILABLE_IN_SKILL",
                                var_name=ref_var,
                                file=rel_path,
                                line=idx,
                                lang="bash",
                                source_kind=f"${ref_var} 外部环境变量",
                                env_var=ref_var,
                                center_check="Skill 通道无环境变量自动注入",
                                title=f"Skill 脚本引用了未定义的敏感环境变量 ${ref_var}",
                                reason=(
                                    "Skill 里的 Shell 脚本经 Bash 执行，平台不会自动把凭据注入到环境变量中，"
                                    f"未先通过 nanzi-credential 赋值时 ${ref_var} 运行期为空。"
                                ),
                                advice=f"请在脚本开头通过 `{ref_var}=$(nanzi-credential get '<标识>')` 动态获取。",
                                snippet_lines=_build_snippet(lines, idx, hit_kind="bad"),
                            )
                        )
                elif len(ref_var) >= 3 and ref_var.isupper() and (0, f"sh_env:{ref_var}") not in recorded_lines:
                    recorded_lines.add((0, f"sh_env:{ref_var}"))
                    findings.append(
                        AuditFinding(
                            id=next_id(),
                            severity="warn",
                            rule_code="CUSTOM_ENV_VAR_IN_SKILL",
                            var_name=ref_var,
                            file=rel_path,
                            line=idx,
                            lang="bash",
                            source_kind=f"${ref_var} 自定义环境变量",
                            env_var=ref_var,
                            center_check="非敏感自定义环境变量（Skill 默认不注入）",
                            title=f"检测到未定义的自定义环境变量 ${ref_var}（Skill 运行时默认为空）",
                            reason=(
                                f"Shell 脚本引用了未在脚本内赋值的环境变量 ${ref_var}，"
                                "Skill 通道默认不会自动注入自定义环境变量。"
                            ),
                            advice=(
                                f"若 {ref_var} 是需托管的业务参数，建议存入凭据中心并改用 "
                                f"`{ref_var}=$(nanzi-credential get '<标识>')`；若仅作可选开关可配合 `${{{ref_var}:-default}}` 兜底。"
                            ),
                            snippet_lines=_build_snippet(lines, idx, hit_kind="warn"),
                        )
                    )

        # 1. 赋值语句检测（支持 export / local / readonly / declare / typeset）
        m_assign = _SH_ASSIGN_RE.match(code_line)
        if m_assign:
            var_name = m_assign.group(1)
            rhs = m_assign.group(2).strip()
            rhs_expandable = _strip_sh_single_quoted(rhs)

            # 1a. 规范调用：VAR=$(nanzi-credential get 'key')
            m_cmd = _NANZI_CMD_SH_RE.search(rhs)
            if m_cmd:
                defined_vars.add(var_name)
                secret_key = (m_cmd.group(1) or m_cmd.group(2) or m_cmd.group(3) or "").strip()
                secret_vars[var_name] = secret_key
                entry = catalog.get(secret_key.lower())
                if entry is None:
                    findings.append(
                        AuditFinding(
                            id=next_id(),
                            severity="error",
                            rule_code="SECRET_NOT_FOUND",
                            var_name=var_name,
                            file=rel_path,
                            line=idx,
                            lang="bash",
                            source_kind="nanzi-credential get",
                            secret_key=secret_key,
                            center_check="当前可见凭据中不存在该标识",
                            title=f"引用的凭据标识「{secret_key}」不存在或未授权",
                            reason=f"Bash 脚本调用了 nanzi-credential get，但当前可见凭据中找不到 {secret_key}。",
                            advice="请核对标识拼写并在凭据中心创建/授权该凭据。",
                            snippet_lines=_build_snippet(lines, idx, hit_kind="warn"),
                        )
                    )
                elif entry.is_inactive:
                    findings.append(
                        AuditFinding(
                            id=next_id(),
                            severity="error",
                            rule_code="SECRET_INACTIVE",
                            var_name=var_name,
                            file=rel_path,
                            line=idx,
                            lang="bash",
                            source_kind="nanzi-credential get",
                            secret_key=secret_key,
                            center_check="凭据已停用或已过期",
                            title=f"引用的凭据「{secret_key}」已停用或已过期",
                            reason=f"凭据 {entry.name}（{secret_key}）当前不可用，执行时会被拒绝。",
                            advice="请前往凭据中心重新启用或轮换该凭据。",
                            snippet_lines=_build_snippet(lines, idx, hit_kind="warn"),
                        )
                    )
                elif not entry.script_allowed:
                    findings.append(
                        AuditFinding(
                            id=next_id(),
                            severity="error",
                            rule_code="SECRET_SCENE_DISABLED",
                            var_name=var_name,
                            file=rel_path,
                            line=idx,
                            lang="bash",
                            source_kind="nanzi-credential get",
                            secret_key=secret_key,
                            center_check="未勾选「脚本可用」场景",
                            title=f"凭据「{secret_key}」未勾选「脚本可用」场景",
                            reason=f"凭据 {entry.name}（{secret_key}）未开启脚本可用，运行时将被拒绝。",
                            advice="请前往凭据中心编辑该凭据并勾选「脚本可用」。",
                            snippet_lines=_build_snippet(lines, idx, hit_kind="warn"),
                        )
                    )
                elif not has_strict_mode:
                    findings.append(
                        AuditFinding(
                            id=next_id(),
                            severity="warn",
                            rule_code="BASH_MISSING_STRICT_MODE",
                            var_name=var_name,
                            file=rel_path,
                            line=idx,
                            lang="bash",
                            source_kind="nanzi-credential get",
                            secret_key=secret_key,
                            center_check="生效中 · 已开启脚本可用",
                            title="Bash 脚本未启用 set -euo pipefail，取凭据失败时可能带着空值继续执行",
                            reason="凭据中心核验正常，但脚本缺少 `set -euo pipefail`，一旦取凭据失败命令不会中断。",
                            advice="建议在脚本顶部加上 `set -euo pipefail`。",
                            snippet_lines=_build_snippet(lines, idx, hit_kind="warn"),
                        )
                    )
                else:
                    findings.append(
                        AuditFinding(
                            id=next_id(),
                            severity="pass",
                            rule_code="COMPLIANT",
                            var_name=var_name,
                            file=rel_path,
                            line=idx,
                            lang="bash",
                            source_kind="nanzi-credential get",
                            secret_key=secret_key,
                            center_check="生效中 · 已开启脚本可用",
                            title="完全符合平台凭据取用规范",
                            reason=f"已启用严格模式并通过 nanzi-credential get 读取 {entry.name}（{secret_key}）。",
                            advice="无需修改，保持当前规范写法即可。",
                            snippet_lines=_build_snippet(lines, idx, hit_kind="good"),
                        )
                    )
                recorded_lines.add((idx, var_name))
                continue

            # 1b. 检测是否用 jq 解析 JSON 凭据（按精确变量引用匹配，防 $TOKEN 误匹配 $TOKEN_LEN）
            rhs_ref_set = set(_extract_sh_referenced_vars(rhs_expandable))
            if _SH_JQ_RE.search(rhs_expandable) and (rhs_ref_set & set(secret_vars.keys())):
                defined_vars.add(var_name)
                uses_jq_with_secret = True
                findings.append(
                    AuditFinding(
                        id=next_id(),
                        severity="warn",
                        rule_code="BASH_JQ_DEPENDENCY",
                        var_name=var_name,
                        file=rel_path,
                        line=idx,
                        lang="bash",
                        source_kind="jq 解析结构化凭据",
                        center_check="依赖外部工具 jq",
                        title="Bash 脚本使用 jq 解析结构化凭据，精简沙箱环境可能未安装 jq",
                        reason="平台默认沙箱基于 python:3.11-slim，不保证预装 jq，可能导致 command not found。",
                        advice="建议改用凭据中心生成的 `python3 -c` 单行 JSON 解析写法（沙箱内置可用）。",
                        snippet_lines=_build_snippet(lines, idx, hit_kind="warn"),
                    )
                )
                continue

            # 1c. 硬编码明文赋值（含纯字面量以及自赋值 `${VAR:-sk-...}` 中的高危 fallback 明文）
            if "$" not in rhs_expandable and "`" not in rhs_expandable:
                defined_vars.add(var_name)
                unquoted = _strip_sh_quotes(rhs)
                high_risk_hit = bool(_HIGH_RISK_LITERAL_RE.search(unquoted))
                sensitive_name_hit = (
                    _is_sensitive_var_name(var_name)
                    and not _is_placeholder(unquoted)
                    and len(unquoted.strip()) >= 4
                )
                if high_risk_hit or sensitive_name_hit:
                    recorded_lines.add((idx, var_name))
                    findings.append(
                        AuditFinding(
                            id=next_id(),
                            severity="critical",
                            rule_code="HARDCODED_TOKEN_PREFIX" if high_risk_hit else "HARDCODED_SECRET",
                            var_name=var_name,
                            file=rel_path,
                            line=idx,
                            lang="bash",
                            source_kind="硬编码明文字面量",
                            center_check="未托管在凭据中心",
                            title=f"检测到疑似硬编码明文凭据（{var_name}），存在泄露风险",
                            reason="Shell 脚本中直接写死了明文密钥/密码，分享或发布后将直接暴露。",
                            advice="请删除明文，将其存入凭据中心并改为 `VAR=$(nanzi-credential get '<标识>')`。",
                            snippet_lines=_build_snippet(
                                lines, idx, hit_kind="bad", redact_literals=[unquoted]
                            ),
                        )
                    )
                continue

            # RHS 包含变量展开时：先扫描 RHS 外部变量引用与高危明文 fallback，再把 LHS 加入 defined_vars，
            # 防止 `API_KEY="${API_KEY:-sk-...}"` 因提前写入 defined_vars 而双漏报。
            m_hr_rhs = _HIGH_RISK_LITERAL_RE.search(rhs)
            if m_hr_rhs:
                recorded_lines.add((idx, var_name))
                findings.append(
                    AuditFinding(
                        id=next_id(),
                        severity="critical",
                        rule_code="HARDCODED_TOKEN_PREFIX",
                        var_name=var_name,
                        file=rel_path,
                        line=idx,
                        lang="bash",
                        source_kind="硬编码高危前缀密钥（含默认兜底值）",
                        center_check="未托管在凭据中心",
                        title=f"检测到疑似硬编码明文凭据（{var_name}），存在泄露风险",
                        reason="Shell 赋值表达式或默认兜底值中直接包含高危密钥前缀明文，分享或发布后将直接暴露。",
                        advice="请删除默认值中的明文密钥，将其存入凭据中心并改用凭据绑定或 nanzi-credential get。",
                        snippet_lines=_build_snippet(
                            lines, idx, hit_kind="bad", redact_literals=[m_hr_rhs.group(0)]
                        ),
                    )
                )
            _record_external_env_refs(rhs_expandable)
            defined_vars.add(var_name)
            continue

        # 2. 非赋值行：检测未定义直接引用外部环境变量（已剥离行尾注释与单引号字面量）
        _record_external_env_refs(expandable_line)

        # 3. 检测 echo / printf 直接打印已获取的凭据变量到终端输出（按精确变量引用匹配）
        if secret_vars and _SH_PRINT_RE.search(expandable_line):
            line_refs = set(_extract_sh_referenced_vars(expandable_line))
            for sv, skey in secret_vars.items():
                if sv in line_refs:
                    if (idx, f"echo:{sv}") not in recorded_lines:
                        recorded_lines.add((idx, f"echo:{sv}"))
                        findings.append(
                            AuditFinding(
                                id=next_id(),
                                severity="warn",
                                rule_code="SECRET_LOG_EXPOSURE",
                                var_name=sv,
                                file=rel_path,
                                line=idx,
                                lang="bash",
                                source_kind="echo / printf 输出",
                                secret_key=skey,
                                center_check="存在回显泄露风险",
                                title=f"疑似将凭据变量 ${sv} 直接打印到终端输出",
                                reason="即使平台输出脱敏会做兜底，也应避免在脚本里 echo/printf 敏感凭据值。",
                                advice=f"请删除调试输出中的 ${sv}。",
                                snippet_lines=_build_snippet(lines, idx, hit_kind="warn"),
                            )
                        )

    _ = uses_jq_with_secret
    return findings


# ---------------------------------------------------------------------------
# 凭据中心元数据加载（绝不返回明文）
# ---------------------------------------------------------------------------


async def _load_catalog(
    db: AsyncSession,
    *,
    user_id: str,
    dept_code: Optional[str],
    include_all_system: bool = False,
) -> Dict[str, SecretCatalogEntry]:
    from sqlalchemy import select

    from app.models.secret import UserSecret
    from app.services.secrets import center as secret_center
    from app.services.secrets.policy import SCOPE_SYSTEM

    rows = await secret_center.list_visible_secrets(
        db,
        user_id=user_id,
        dept_code=dept_code,
        only_active=False,
    )
    by_id: Dict[str, Any] = {str(r.id): r for r in rows}

    if include_all_system:
        sys_rows = (
            await db.execute(
                select(UserSecret).where(UserSecret.owner_scope == SCOPE_SYSTEM)
            )
        ).scalars().all()
        for r in sys_rows:
            by_id.setdefault(str(r.id), r)

    catalog: Dict[str, SecretCatalogEntry] = {}
    for row in by_id.values():
        key = str(getattr(row, "secret_key", "") or "").strip()
        if not key:
            continue
        fmt = str(getattr(row, "value_format", None) or "text")
        fields: Optional[List[str]] = None
        if fmt == "json":
            try:
                encrypted = getattr(row, "value_encrypted", None)
                if encrypted:
                    plain = secret_center.get_api_key_manager().decrypt_api_key(encrypted)
                    fields = secret_center.extract_json_field_paths(plain)
                elif include_all_system and getattr(row, "owner_scope", None) == SCOPE_SYSTEM:
                    struct = await secret_center.describe_value_structure(
                        db, secret_id=str(row.id)
                    )
                    fields = _extract_skeleton_paths(struct.get("skeleton"))
                else:
                    desc = await secret_center.describe_value_fields(
                        db,
                        secret_id=str(row.id),
                        user_id=user_id,
                        dept_code=dept_code,
                    )
                    raw_fields = desc.get("fields") or []
                    # 字段都能取（对象/数组节点也是合法的整段值），不要只留叶子
                    fields = [
                        str(item.get("name") or "")
                        for item in raw_fields
                        if isinstance(item, dict)
                        and item.get("name")
                    ]
                    if not fields:
                        fields = _extract_skeleton_paths(desc.get("skeleton"))
            except Exception:  # noqa: BLE001 - 单条结构解析失败不影响整份体检
                fields = None

        entry = SecretCatalogEntry(
            id=str(row.id),
            secret_key=key,
            name=str(getattr(row, "name", None) or key),
            owner_scope=str(getattr(row, "owner_scope", None) or "user"),
            status=str(getattr(row, "status", None) or "active"),
            expires_at=getattr(row, "expires_at", None),
            allowed_scenarios=set(getattr(row, "allowed_scenarios", None) or []),
            value_format=fmt,
            value_template=getattr(row, "value_template", None),
            fields=fields,
        )
        # 与运行时 SecretResolver.resolve_by_key 同口径：
        # 优先选择「生效且允许脚本使用」的记录，其次「生效」，再次才是个人凭据优先于系统凭据，
        # 避免停用的同名个人凭据遮蔽生效的系统凭据导致误报。
        k_lower = key.lower()
        existing = catalog.get(k_lower)
        if existing is None:
            catalog[k_lower] = entry
        else:
            new_rank = (
                not entry.is_inactive and entry.script_allowed,
                not entry.is_inactive,
                entry.owner_scope == "user",
            )
            old_rank = (
                not existing.is_inactive and existing.script_allowed,
                not existing.is_inactive,
                existing.owner_scope == "user",
            )
            if new_rank > old_rank:
                catalog[k_lower] = entry

    return catalog


def _compute_score(counts: Dict[str, int]) -> int:
    score = (
        100
        - counts.get("critical", 0) * 20
        - counts.get("error", 0) * 12
        - counts.get("warn", 0) * 6
    )
    return max(0, min(100, score))


async def audit_skill_directory(
    db: AsyncSession,
    *,
    skill_dir: str,
    skill_id: str,
    user_id: str,
    dept_code: Optional[str] = None,
    include_all_system: bool = False,
    scope: Optional[str] = None,
) -> Dict[str, Any]:
    """对技能目录（或审核快照目录）执行完整凭据规范扫描体检。

    当传入 ``scope``（``"global"`` / ``"personal"``）且存在有效数据库会话时，会联动查询该
    Skill 的环境变量绑定：已被有效绑定托管的环境变量读取自动升级为「托管合规（pass）」，
    并返回 ``detected_env_vars`` 供前端「环境变量绑定」面板一键导入。
    """
    files, truncated = await asyncio.to_thread(collect_skill_script_files, skill_dir)
    catalog = await _load_catalog(
        db,
        user_id=user_id,
        dept_code=dept_code,
        include_all_system=include_all_system,
    )

    bound_env_map: Dict[str, Dict[str, Any]] = {}
    if scope in {"global", "personal"} and db is not None and hasattr(db, "execute"):
        try:
            from app.services.skill_env_binding_service import get_bound_env_var_status_map

            bound_env_map = await get_bound_env_var_status_map(
                db,
                scope=scope,
                skill_id=skill_id,
                user_id=user_id,
                dept_code=dept_code,
                include_all_system=include_all_system,
            )
        except Exception as exc:  # noqa: BLE001 - 绑定查询失败不阻断体检主体
            logger.warning("[SkillAudit] 加载 Skill 环境变量绑定状态失败: %s", exc)
            bound_env_map = {}

    findings: List[AuditFinding] = []
    seed = [0]
    for rel_path, content in files:
        _, ext = os.path.splitext(rel_path.lower())
        if ext == ".py":
            findings.extend(_scan_python_script(rel_path, content, catalog, seed))
        else:
            findings.extend(_scan_bash_script(rel_path, content, catalog, seed))

    # 收集脚本中发现的全部自定义/敏感环境变量，并与 Skill 环境变量绑定对账
    detected_env_by_name: Dict[str, Dict[str, Any]] = {}
    for item in findings:
        if item.rule_code not in {"ENV_VAR_UNAVAILABLE_IN_SKILL", "CUSTOM_ENV_VAR_IN_SKILL"}:
            continue
        env_name = item.env_var or item.var_name
        is_sensitive = item.rule_code == "ENV_VAR_UNAVAILABLE_IN_SKILL"
        binding = bound_env_map.get(env_name)
        if env_name not in detected_env_by_name:
            detected_env_by_name[env_name] = {
                "var_name": env_name,
                "file": item.file,
                "line": item.line,
                "sensitive": is_sensitive,
                "bound": binding is not None,
                "ready": bool(binding and binding.get("ready")),
            }
        elif is_sensitive:
            detected_env_by_name[env_name]["sensitive"] = True

        if binding is None:
            continue

        strategy = str(binding.get("strategy") or "fixed")
        sec = binding.get("secret") or {}
        sec_key = sec.get("secret_key") or sec.get("name") or "已绑定凭据"
        vpath = binding.get("value_path") or ""
        layer = "平台全局默认" if binding.get("effective_source") == "global" else "个人覆盖"
        target_label = f"{sec_key}.{vpath}" if vpath else sec_key

        if binding.get("ready"):
            original_kind = "敏感凭据告警（高危）" if is_sensitive else "自定义环境变量提示（规范建议）"
            # 敏感密钥类变量误绑定为非敏感上下文属性（如 {user.email}）：绝不能升级为合规通过
            if strategy == "context" and is_sensitive:
                detected_env_by_name[env_name]["ready"] = False
                item.severity = "warn"
                item.rule_code = "ENV_CONTEXT_ON_SENSITIVE"
                item.secret_key = ""
                item.field_path = str(vpath)
                item.center_check = f"配置告警：敏感变量绑定了上下文属性（{vpath} · {layer}）"
                item.title = f"敏感变量 {env_name} 不建议使用上下文属性 {vpath} 托管"
                item.reason = (
                    f"{env_name} 疑似敏感凭据变量，但当前在「环境变量绑定」（{layer}）中绑定了非敏感用户上下文属性 {vpath}；"
                    "上下文属性不走凭据加密存储与输出脱敏，若误把密钥类环境变量绑到身份属性会导致运行时异常或掩盖安全风险。"
                )
                item.advice = "请前往「环境变量绑定」Tab 将该变量的值来源改为「固定凭据」或「按身份规则匹配」；若确认该变量仅承载普通用户身份而非密钥，可忽略此建议。"
                for sline in item.snippet_lines:
                    if sline.get("hit"):
                        sline["hit"] = "warn"
                continue

            item.severity = "pass"
            item.rule_code = "ENV_BOUND_COMPLIANT"
            if strategy == "rule":
                summary_txt = str(binding.get("rule_summary") or "按身份规则匹配")
                field_note = f" · 取字段 {vpath}" if vpath else ""
                item.secret_key = ""
                item.field_path = str(vpath)
                item.center_check = f"已通过身份规则托管（{summary_txt}{field_note} · {layer}）"
                item.title = f"已通过身份规则托管 {env_name}（运行期按用户身份动态匹配并自动注入）"
                item.reason = (
                    f"原脚本通过环境变量读取 {env_name}，未绑定时本应触发{original_kind}；"
                    f"但检测到已在「环境变量绑定」中配置身份匹配规则「{summary_txt}」{field_note}（{layer}），"
                    "运行期将按当前执行者身份自动定位凭据并按单命令作用域注入（当前静态体检仅核验规则格式合法性，实际命中以运行时执行者的可见凭据与授权结果为准；若取消绑定将恢复提示）。"
                )
            elif strategy == "context":
                item.secret_key = ""
                item.field_path = str(vpath)
                item.center_check = f"已通过上下文属性托管（{vpath} · {layer}）"
                item.title = f"已通过用户上下文属性托管 {env_name}（运行期自动注入 {vpath}）"
                item.reason = (
                    f"原脚本通过环境变量读取 {env_name}，未绑定时本应触发{original_kind}；"
                    f"但检测到已在「环境变量绑定」中绑定用户上下文属性 {vpath}（{layer}），"
                    "运行期将自动展开当前用户的身份属性并注入给脚本（若取消绑定将恢复提示）。"
                )
            else:
                item.secret_key = str(sec.get("secret_key") or "")
                item.field_path = str(vpath)
                item.center_check = f"已由 Skill 环境变量绑定托管（{target_label} · {layer}）"
                item.title = f"已通过 Skill 环境变量绑定托管 {env_name}（运行期单命令作用域自动注入）"
                item.reason = (
                    f"原脚本通过环境变量读取 {env_name}，未绑定时本应触发{original_kind}；"
                    f"但检测到已在「环境变量绑定」中关联就绪凭据 {target_label}（{layer}，状态生效且已开启「脚本可用」），"
                    "运行期将按单命令作用域自动注入并脱敏，因此判定为合规通过（若取消绑定将恢复提示）。"
                )
            item.advice = "无需修改脚本源码；如需更换值来源、修改规则或取消绑定，可前往「环境变量绑定」Tab 调整。"
            for sline in item.snippet_lines:
                if sline.get("hit"):
                    sline["hit"] = "good"
        else:
            item.severity = "error"
            item.rule_code = "ENV_BINDING_NOT_READY"
            item.secret_key = str(sec.get("secret_key") or "") if strategy == "fixed" else ""
            item.field_path = str(vpath)
            if strategy == "rule":
                not_ready_reason = "配置的身份匹配规则格式无效或包含 Skill 不支持的选项，请重新编辑规则"
            elif strategy == "context":
                not_ready_reason = f"上下文属性占位符 {vpath or '（空）'} 不合法"
            elif sec.get("status") == "unauthorized":
                not_ready_reason = "平台全局默认凭据尚未授权给当前账号，请覆盖绑定你自己的凭据或联系管理员授权"
            elif sec.get("is_inactive"):
                not_ready_reason = f"绑定的凭据 {sec_key} 已停用或已过期"
            elif not sec.get("script_allowed"):
                not_ready_reason = f"绑定的凭据 {sec_key} 尚未勾选「脚本可用」场景"
            elif sec.get("value_format") == "json" and not vpath:
                not_ready_reason = f"绑定的结构化凭据 {sec_key} 未指定要提取的 JSON 字段"
            elif binding.get("field_missing"):
                not_ready_reason = f"绑定的结构化凭据 {sec_key} 中已不存在字段 .{vpath}，请重新选择"
            elif sec.get("value_format") != "json" and vpath:
                not_ready_reason = f"绑定的单值凭据 {sec_key} 不支持填写字段路径 .{vpath}"
            else:
                not_ready_reason = "绑定的凭据当前不可用"
            item.center_check = f"绑定未就绪：{not_ready_reason}"
            item.title = f"环境变量 {env_name} 已绑定，但配置未就绪"
            item.reason = f"环境变量 {env_name} 已配置 Skill 绑定（{layer}），但运行时会被拒绝：{not_ready_reason}。"
            item.advice = "请前往「环境变量绑定」Tab 修正配置，或到凭据中心启用/勾选「脚本可用」。"
            for sline in item.snippet_lines:
                if sline.get("hit"):
                    sline["hit"] = "warn"

    # 严重级别排序：高危拦截 → 凭据异常 → 规范建议 → 合规通过
    order = {"critical": 0, "error": 1, "warn": 2, "pass": 3}
    findings.sort(key=lambda item: (order.get(item.severity, 9), item.file, item.line))

    counts = {"critical": 0, "error": 0, "warn": 0, "pass": 0}
    for item in findings:
        if item.severity in counts:
            counts[item.severity] += 1

    score = _compute_score(counts)
    available_secrets = [
        {
            "id": entry.id,
            "secret_key": entry.secret_key,
            "name": entry.name,
            "owner_scope": entry.owner_scope,
            "value_format": entry.value_format,
            "value_template": entry.value_template,
            "fields": entry.fields or [],
            "script_allowed": entry.script_allowed,
            "status": entry.status,
        }
        for entry in sorted(catalog.values(), key=lambda e: (e.owner_scope != "user", e.secret_key))
        if not entry.is_inactive
    ]

    return {
        "skill_id": skill_id,
        "score": score,
        "summary": {
            **counts,
            "total": len(findings),
            "scanned_files": len(files),
            "truncated": truncated,
        },
        "scanned_files": [rel for rel, _ in files],
        "findings": [item.to_dict() for item in findings],
        "detected_env_vars": list(detected_env_by_name.values()),
        "available_secrets": available_secrets,
    }
