"""Skill 脚本凭据规范扫描体检引擎单元测试。

纯离线单测：不依赖真实数据库与 Redis，覆盖 Python/Bash 静态扫描规则、
凭据中心元数据联查核验、源码硬编码明文打码以及目录遍历安全边界。
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.services.skill_credential_audit import (
    SecretCatalogEntry,
    _compute_score,
    _scan_bash_script,
    _scan_python_script,
    audit_skill_directory,
    collect_skill_script_files,
)


def _make_catalog() -> dict[str, SecretCatalogEntry]:
    entries = [
        SecretCatalogEntry(
            id="sec-active",
            secret_key="jira.prod.token",
            name="Jira 生产令牌",
            owner_scope="user",
            status="active",
            expires_at=None,
            allowed_scenarios={"script_env", "mcp_env"},
            value_format="text",
        ),
        SecretCatalogEntry(
            id="sec-json",
            secret_key="mail.corp.smtp",
            name="企业邮箱 SMTP",
            owner_scope="system",
            status="active",
            expires_at=None,
            allowed_scenarios={"script_env"},
            value_format="json",
            value_template="smtp",
            fields=["host", "port", "username", "password"],
        ),
        SecretCatalogEntry(
            id="sec-no-scene",
            secret_key="crm.api.key",
            name="CRM API Key",
            owner_scope="user",
            status="active",
            expires_at=None,
            allowed_scenarios={"api_tool"},
            value_format="text",
        ),
        SecretCatalogEntry(
            id="sec-disabled",
            secret_key="legacy.erp.secret",
            name="旧版 ERP 密钥",
            owner_scope="user",
            status="disabled",
            expires_at=None,
            allowed_scenarios={"script_env"},
            value_format="text",
        ),
        SecretCatalogEntry(
            id="sec-expired",
            secret_key="temp.ops.token",
            name="临时运维令牌",
            owner_scope="user",
            status="active",
            expires_at=datetime.utcnow() - timedelta(days=1),
            allowed_scenarios={"script_env"},
            value_format="text",
        ),
    ]
    return {item.secret_key.lower(): item for item in entries}


def test_python_hardcoded_secret_is_critical_and_redacted():
    """硬编码明文与高危 Token 前缀必须被标为 critical，且预览行不得泄露真实明文。"""
    code = (
        'API_KEY = "sk-proj-superSecretValue9988776655"\n'
        'DB_PASSWORD = "MyRealPassword!2026"\n'
        'PLACEHOLDER_TOKEN = "your_token_here"\n'
    )
    findings = _scan_python_script("scripts/sync.py", code, _make_catalog(), [0])
    by_var = {f.var_name: f for f in findings}

    assert "API_KEY" in by_var
    assert by_var["API_KEY"].severity == "critical"
    assert by_var["API_KEY"].rule_code == "HARDCODED_TOKEN_PREFIX"
    # 预览行必须已经打码，不能包含明文主体
    joined_api = "\n".join(line["text"] for line in by_var["API_KEY"].snippet_lines)
    assert "superSecretValue9988776655" not in joined_api

    assert "DB_PASSWORD" in by_var
    assert by_var["DB_PASSWORD"].severity == "critical"
    joined_pwd = "\n".join(line["text"] for line in by_var["DB_PASSWORD"].snippet_lines)
    assert "MyRealPassword!2026" not in joined_pwd

    # 占位示例词不应误报为高危硬编码
    assert "PLACEHOLDER_TOKEN" not in by_var


def test_python_env_var_misuse_is_critical():
    """敏感环境变量报 critical，普通自定义环境变量报 warn，系统内置环境变量不误报。"""
    code = (
        "import os\n"
        "JIRA_TOKEN = os.environ['JIRA_API_TOKEN']\n"
        "SMTP_PASSWORD = os.getenv('SMTP_PASS', '')\n"
        "LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')\n"
        "SYS_PATH = os.getenv('PATH', '')\n"
    )
    findings = _scan_python_script("scripts/run.py", code, _make_catalog(), [0])
    by_var = {f.var_name: f for f in findings}

    assert by_var["JIRA_TOKEN"].severity == "critical"
    assert by_var["JIRA_TOKEN"].rule_code == "ENV_VAR_UNAVAILABLE_IN_SKILL"
    assert by_var["SMTP_PASSWORD"].severity == "critical"
    assert any(line.get("line") == 2 and line.get("hit") == "bad" for line in by_var["JIRA_TOKEN"].snippet_lines)
    # 普通自定义环境变量降为 warn 提示，不再漏检
    assert by_var["LOG_LEVEL"].severity == "warn"
    assert by_var["LOG_LEVEL"].rule_code == "CUSTOM_ENV_VAR_IN_SKILL"
    # 系统内置变量 PATH 绝不误报
    assert "PATH" not in by_var
    assert "SYS_PATH" not in by_var


def test_python_compliant_helper_and_json_field_check():
    """支持识别规范封装函数 get_secret / get_secret_json，并核验 JSON 字段名、超时与敏感输出。"""
    code = (
        "import json, subprocess\n"
        "def get_secret(key: str) -> str:\n"
        "    return subprocess.check_output(['nanzi-credential', 'get', key], text=True, timeout=30).strip()\n"
        "\n"
        "def get_secret_json(key: str) -> dict:\n"
        "    return json.loads(get_secret(key))\n"
        "\n"
        "JIRA_TOKEN = get_secret('jira.prod.token')\n"
        "SMTP_CFG = get_secret_json('mail.corp.smtp')\n"
        "SMTP_HOST = SMTP_CFG['host']\n"
        "SMTP_WRONG = SMTP_CFG['passwd_typo']\n"
        "CRM_KEY = get_secret('crm.api.key')\n"
        "OLD_SECRET = get_secret('legacy.erp.secret')\n"
        "EXP_TOKEN = get_secret('temp.ops.token')\n"
        "MISSING_TOKEN = get_secret('unknown.service.key')\n"
        "NO_TIMEOUT = subprocess.check_output(['nanzi-credential', 'get', 'jira.prod.token'], text=True).strip()\n"
        "print(JIRA_TOKEN)\n"
    )
    findings = _scan_python_script("scripts/mail.py", code, _make_catalog(), [0])

    # 按 (var_name, rule_code) 精确校验
    rules = {(f.var_name, f.rule_code): f for f in findings}

    assert ("JIRA_TOKEN", "COMPLIANT") in rules
    assert rules[("JIRA_TOKEN", "COMPLIANT")].severity == "pass"

    assert ("SMTP_HOST", "COMPLIANT") in rules
    # 存在字段 host 合规，拼错字段 passwd_typo 必须报 JSON_FIELD_MISMATCH
    assert ("SMTP_WRONG", "JSON_FIELD_MISMATCH") in rules
    assert rules[("SMTP_WRONG", "JSON_FIELD_MISMATCH")].severity == "error"
    assert rules[("SMTP_WRONG", "JSON_FIELD_MISMATCH")].field_path == "passwd_typo"

    assert rules[("CRM_KEY", "SECRET_SCENE_DISABLED")].severity == "error"
    assert rules[("OLD_SECRET", "SECRET_INACTIVE")].severity == "error"
    assert rules[("EXP_TOKEN", "SECRET_INACTIVE")].severity == "error"
    assert rules[("MISSING_TOKEN", "SECRET_NOT_FOUND")].severity == "error"
    assert rules[("NO_TIMEOUT", "PY_SUBPROCESS_NO_TIMEOUT")].severity == "warn"

    # print(JIRA_TOKEN) 必须捕获敏感日志泄露
    assert ("JIRA_TOKEN", "SECRET_LOG_EXPOSURE") in rules
    assert rules[("JIRA_TOKEN", "SECRET_LOG_EXPOSURE")].severity == "warn"


def test_python_syntax_error_graceful_degradation():
    """脚本有语法错误时不能抛异常，而应返回一条 warn 诊断项。"""
    findings = _scan_python_script("scripts/broken.py", "def bad(:\n    pass\n", _make_catalog(), [0])
    assert len(findings) == 1
    assert findings[0].severity == "warn"
    assert findings[0].rule_code == "PYTHON_SYNTAX_ERROR"


def test_bash_compliant_strict_mode_and_risks():
    """验证 Bash 规范调用、缺严格模式告警、jq 依赖告警、硬编码打码、未定义敏感变量与 echo 泄露。"""
    good_sh = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "JIRA_TOKEN=$(nanzi-credential get 'jira.prod.token')\n"
    )
    good_findings = _scan_bash_script("scripts/ok.sh", good_sh, _make_catalog(), [0])
    assert len(good_findings) == 1
    assert good_findings[0].severity == "pass"
    assert good_findings[0].rule_code == "COMPLIANT"

    risky_sh = (
        "#!/usr/bin/env bash\n"
        "SMTP_JSON=$(nanzi-credential get 'mail.corp.smtp')\n"
        "SMTP_PASS=$(printf '%s' \"$SMTP_JSON\" | jq -r '.password')\n"
        'GITHUB_TOKEN="ghp_1234567890abcdefghijklmnop"\n'
        'curl -H "Authorization: Bearer $EXTERNAL_API_KEY" https://example.com\n'
        'echo "debug: $SMTP_JSON"\n'
    )
    findings = _scan_bash_script("scripts/risky.sh", risky_sh, _make_catalog(), [0])
    rule_codes = {f.rule_code: f for f in findings}

    assert rule_codes["BASH_MISSING_STRICT_MODE"].severity == "warn"
    assert rule_codes["BASH_JQ_DEPENDENCY"].severity == "warn"
    assert rule_codes["HARDCODED_TOKEN_PREFIX"].severity == "critical"
    # 硬编码 Token 预览必须打码
    joined_gh = "\n".join(line["text"] for line in rule_codes["HARDCODED_TOKEN_PREFIX"].snippet_lines)
    assert "ghp_1234567890abcdefghijklmnop" not in joined_gh

    assert rule_codes["ENV_VAR_UNAVAILABLE_IN_SKILL"].severity == "critical"
    assert rule_codes["ENV_VAR_UNAVAILABLE_IN_SKILL"].var_name == "EXTERNAL_API_KEY"
    assert rule_codes["SECRET_LOG_EXPOSURE"].severity == "warn"


def test_collect_skill_script_files_skips_symlinks_and_ignored_dirs(tmp_path: Path):
    """遍历目录时跳过符号链接、非脚本文件与忽略目录，防止路径逃逸。"""
    skill_dir = tmp_path / "demo-skill"
    scripts_dir = skill_dir / "scripts"
    git_dir = skill_dir / ".git"
    scripts_dir.mkdir(parents=True)
    git_dir.mkdir(parents=True)

    (skill_dir / "SKILL.md").write_text("# demo\n", encoding="utf-8")
    (scripts_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (scripts_dir / "deploy.sh").write_text("#!/bin/bash\nset -e\n", encoding="utf-8")
    (git_dir / "hook.sh").write_text("TOKEN='secret'\n", encoding="utf-8")

    # 外部敏感文件通过软链挂进目录，必须被跳过
    outside = tmp_path / "outside.py"
    outside.write_text("API_KEY = 'sk-outside-1234567890'\n", encoding="utf-8")
    os.symlink(outside, scripts_dir / "escape.py")

    files, truncated = collect_skill_script_files(str(skill_dir))
    rel_paths = [rel for rel, _ in files]
    assert truncated is False
    assert rel_paths == ["scripts/deploy.sh", "scripts/main.py"]


def test_compute_score_bounds():
    assert _compute_score({"critical": 0, "error": 0, "warn": 0, "pass": 3}) == 100
    assert _compute_score({"critical": 1, "error": 1, "warn": 1, "pass": 0}) == 62
    assert _compute_score({"critical": 10, "error": 0, "warn": 0, "pass": 0}) == 0


@pytest.mark.asyncio
async def test_audit_skill_directory_end_to_end(tmp_path: Path):
    """端到端校验 audit_skill_directory 汇总结构、排序和 available_secrets 过滤停用项。"""
    skill_dir = tmp_path / "sales-helper"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "scripts" / "sync.py").write_text(
        "import os, subprocess\n"
        "TOKEN = subprocess.check_output(['nanzi-credential', 'get', 'jira.prod.token'], text=True, timeout=30).strip()\n"
        "MISSING_KEY = subprocess.check_output(['nanzi-credential', 'get', 'unknown.key'], text=True, timeout=30).strip()\n"
        "BAD_ENV = os.environ['CRM_API_KEY']\n"
        'LEAK = "ghp_abcdefghij1234567890"\n',
        encoding="utf-8",
    )

    with patch(
        "app.services.skill_credential_audit._load_catalog",
        new=AsyncMock(return_value=_make_catalog()),
    ):
        report = await audit_skill_directory(
            db=None,  # type: ignore[arg-type]
            skill_dir=str(skill_dir),
            skill_id="sales-helper",
            user_id="42",
        )

    assert report["skill_id"] == "sales-helper"
    assert report["summary"]["scanned_files"] == 1
    assert report["summary"]["critical"] == 2
    assert report["summary"]["error"] == 1
    assert report["summary"]["pass"] == 1
    assert report["score"] == 100 - 2 * 20 - 12
    # 严重级别必须按 critical -> error -> warn -> pass 排序
    severities = [item["severity"] for item in report["findings"]]
    assert severities == ["critical", "critical", "error", "pass"]
    # available_secrets 不得包含已停用或已过期的凭据
    avail_keys = {item["secret_key"] for item in report["available_secrets"]}
    assert "jira.prod.token" in avail_keys
    assert "mail.corp.smtp" in avail_keys
    assert "legacy.erp.secret" not in avail_keys
    assert "temp.ops.token" not in avail_keys


def test_python_nested_json_block_order_and_safe_len_print():
    """嵌套块内定义 JSON 凭据后读取字段须按源码行号顺序识别；len(TOKEN) 不误报而 logger.error(TOKEN) 必报。"""
    code = (
        "import json, logging, subprocess\n"
        "logger = logging.getLogger(__name__)\n"
        "def get_secret(key: str) -> str:\n"
        "    return subprocess.check_output(['nanzi-credential', 'get', key], text=True, timeout=30).strip()\n"
        "def get_secret_json(key: str) -> dict:\n"
        "    return json.loads(get_secret(key))\n"
        "def main():\n"
        "    if True:\n"
        "        cfg = get_secret_json('mail.corp.smtp')\n"
        "    bad = cfg['nonexistent']\n"
        "    tok = get_secret('jira.prod.token')\n"
        "    print('len:', len(tok))\n"
        "    logger.error('leak: %s', tok)\n"
    )
    findings = _scan_python_script("scripts/nested.py", code, _make_catalog(), [0])
    rules = {(f.var_name, f.rule_code): f for f in findings}
    assert ("bad", "JSON_FIELD_MISMATCH") in rules
    # 仅有一处 logger.error 泄露，print(len(tok)) 不应产生第二条告警
    leaks = [f for f in findings if f.rule_code == "SECRET_LOG_EXPOSURE"]
    assert len(leaks) == 1
    assert leaks[0].line == 13


def test_bash_printf_pipe_parser_not_flagged_and_inline_comment_redacted():
    """Bash 中 `VAR=$(printf '%s' "$JSON" | python3 -c ...)` 是规范解析不应误报泄露；行尾注释不影响硬编码打码。"""
    code = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "SMTP_JSON=$(nanzi-credential get 'mail.corp.smtp')\n"
        'SMTP_PASS=$(printf \'%s\' "$SMTP_JSON" | python3 -c "import json,sys; print(json.loads(sys.stdin.read())[\'password\'])")\n'
        'DB_PASSWORD="SuperRealSecret2026" # 临时测试密码\n'
    )
    findings = _scan_bash_script("scripts/pipe.sh", code, _make_catalog(), [0])
    rule_codes = [f.rule_code for f in findings]
    assert "SECRET_LOG_EXPOSURE" not in rule_codes
    assert "COMPLIANT" in rule_codes
    hardcoded = [f for f in findings if f.rule_code == "HARDCODED_SECRET"]
    assert len(hardcoded) == 1
    joined = "\n".join(line["text"] for line in hardcoded[0].snippet_lines)
    assert "SuperRealSecret2026" not in joined


@pytest.mark.asyncio
async def test_load_catalog_prefers_user_scope_over_system_same_key():
    """个人凭据与系统凭据同名时，体检元数据目录须遵循运行时「个人优先于系统」规则。"""
    from types import SimpleNamespace
    from app.services.skill_credential_audit import _load_catalog

    user_row = SimpleNamespace(
        id="u-1",
        secret_key="jira.prod.token",
        name="我的 Jira",
        owner_scope="user",
        status="active",
        expires_at=None,
        allowed_scenarios=["script_env"],
        value_format="text",
        value_template=None,
    )
    sys_row = SimpleNamespace(
        id="s-1",
        secret_key="jira.prod.token",
        name="系统禁用 Jira",
        owner_scope="system",
        status="disabled",
        expires_at=None,
        allowed_scenarios=[],
        value_format="text",
        value_template=None,
    )

    class _FakeResult:
        def scalars(self):
            return self

        def all(self):
            return [sys_row]

    fake_db = SimpleNamespace(execute=AsyncMock(return_value=_FakeResult()))
    with patch(
        "app.services.secrets.center.list_visible_secrets",
        new=AsyncMock(return_value=[user_row]),
    ):
        catalog = await _load_catalog(
            fake_db,  # type: ignore[arg-type]
            user_id="42",
            dept_code=None,
            include_all_system=True,
        )

    assert catalog["jira.prod.token"].id == "u-1"
    assert catalog["jira.prod.token"].owner_scope == "user"
    assert catalog["jira.prod.token"].script_allowed is True


def test_python_subscript_setdefault_in_and_wrapper_env_detection():
    """覆盖真实环境变量演示脚本：字典下标赋值、setdefault、in os.environ 与一层封装 resolve() 全部检出并按变量名聚合。"""
    code = '''#!/usr/bin/env python3
import os

SAFE_ENV_KEYS = ["PATH", "HOME", "USER", "SHELL", "LANG", "PWD", "PYTHONPATH", "VIRTUAL_ENV"]

def demo_getenv() -> dict:
    demo = {}
    demo["os.getenv('REPORT_ENV')"] = os.getenv("REPORT_ENV")
    demo["os.getenv('REPORT_ENV', 'dev')"] = os.getenv("REPORT_ENV", "dev")
    demo["os.environ.get('REPORT_NAME')"] = os.environ.get("REPORT_NAME")
    demo["os.environ['REPORT_NAME']"] = os.environ["REPORT_NAME"]
    demo["os.environ.get('REPORT_OUTPUT', 'env_report.md')"] = os.environ.get("REPORT_OUTPUT", "env_report.md")
    demo["'REPORT_ENV' in os.environ"] = "REPORT_ENV" in os.environ
    demo["os.environ.setdefault('REPORT_ENV', 'dev')"] = os.environ.setdefault("REPORT_ENV", "dev")
    demo["len(os.environ)"] = len(os.environ)
    return demo

def resolve(name: str, cli_value, env_key: str, config: dict, default):
    env_value = os.getenv(env_key)
    return env_value or default

def main():
    resolve("name", None, "REPORT_NAME", {}, "default")
    resolve("env", None, "REPORT_ENV", {}, "dev")
    resolve("output", None, "REPORT_OUTPUT", {}, "out.md")
    resolve("token", None, "CUSTOM_API_TOKEN", {}, "")
    # 系统内置变量不误报
    _ = os.getenv("VIRTUAL_ENV")
'''
    findings = _scan_python_script("scripts/env_reporter.py", code, _make_catalog(), [0])
    by_var = {f.var_name: f for f in findings}

    # 3 个自定义业务环境变量全部聚合检出为 warn，且无刷屏重复
    assert set(by_var.keys()) == {"REPORT_ENV", "REPORT_NAME", "REPORT_OUTPUT", "CUSTOM_API_TOKEN"}
    assert len(findings) == 4
    for custom in ("REPORT_ENV", "REPORT_NAME", "REPORT_OUTPUT"):
        assert by_var[custom].severity == "warn"
        assert by_var[custom].rule_code == "CUSTOM_ENV_VAR_IN_SKILL"
        assert "共出现" in by_var[custom].reason
    # 通过一层封装函数 resolve() 传入的敏感环境变量必须标 critical
    assert by_var["CUSTOM_API_TOKEN"].severity == "critical"
    assert by_var["CUSTOM_API_TOKEN"].rule_code == "ENV_VAR_UNAVAILABLE_IN_SKILL"
    # 系统内置白名单不误报
    assert "VIRTUAL_ENV" not in by_var


def test_bash_custom_uppercase_env_var_warn_and_builtin_ignored():
    """Bash 中未定义的普通全大写自定义变量报 warn，系统内置变量不误报。"""
    code = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'echo "running in $REPORT_ENV at $HOME for $REPORT_ENV"\n'
    )
    findings = _scan_bash_script("scripts/report.sh", code, _make_catalog(), [0])
    assert len(findings) == 1
    assert findings[0].var_name == "REPORT_ENV"
    assert findings[0].severity == "warn"
    assert findings[0].rule_code == "CUSTOM_ENV_VAR_IN_SKILL"


def test_oversize_file_does_not_abort_subdirectory_scan(tmp_path: Path):
    """根目录含 >512KB 脚本时仅跳过该文件并标记 truncated，绝不中断后续子目录扫描。"""
    from app.services.skill_credential_audit import MAX_FILE_BYTES, collect_skill_script_files

    (tmp_path / "big.py").write_text("#" * (MAX_FILE_BYTES + 1024), encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "leak.py").write_text(
        'API_KEY = "sk-proj-1234567890abcdef1234567890"\n', encoding="utf-8"
    )
    files, truncated = collect_skill_script_files(str(tmp_path))
    assert truncated is True
    assert [rel for rel, _ in files] == ["scripts/leak.py"]


def test_python_hardcoded_extended_patterns_and_ast_helper_detection():
    """检出 os.getenv 默认值、字典、关键字参数、self.attr 硬编码，且不把普通业务函数误判为 get_secret helper。"""
    code = '''
import os, subprocess

def run_job(job_name: str):
    tok = subprocess.check_output(["nanzi-credential", "get", "real.token"], text=True, timeout=30)
    return job_name, tok

res = run_job("daily_report")
KEY1 = os.getenv("OPENAI_API_KEY", "sk-proj-1234567890abcdef1234567890")
HEADERS = {"Authorization": "Bearer sk-proj-abcdef1234567890abcdef123456"}

class Client:
    def __init__(self):
        self.api_key = "sk-proj-9999999999abcdef1234567890"
        self.call(api_key="sk-proj-8888888888abcdef1234567890")
'''
    findings = _scan_python_script("scripts/mixed.py", code, _make_catalog(), [0])
    # 普通业务函数 run_job("daily_report") 不得被误判为 SECRET_NOT_FOUND
    assert not any(f.rule_code == "SECRET_NOT_FOUND" and f.secret_key == "daily_report" for f in findings)
    hardcoded_lines = {
        f.line for f in findings if f.rule_code in {"HARDCODED_TOKEN_PREFIX", "HARDCODED_SECRET"}
    }
    assert len(hardcoded_lines) >= 4
    # os.getenv("OPENAI_API_KEY", "sk-...") 需同时检出硬编码与未托管环境变量（不互遮蔽，且不双报硬编码）
    assert sum(1 for f in findings if f.rule_code == "HARDCODED_TOKEN_PREFIX" and f.var_name == "KEY1") == 1
    assert any(f.rule_code == "ENV_VAR_UNAVAILABLE_IN_SKILL" and f.env_var == "OPENAI_API_KEY" for f in findings)


def test_bash_self_assign_local_comments_single_quotes_and_exact_var_match():
    """Bash 扫描正确处理自赋值硬编码兜底、local 赋值、行尾注释/单引号/heredoc 及精确变量名匹配。"""
    code = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'API_KEY="${API_KEY:-sk-proj-1234567890abcdef1234567890}"\n'
        "run_fn() {\n"
        '  local TOKEN=$(nanzi-credential get "jira.prod.token")\n'
        '  local TOKEN_LEN=${#TOKEN}\n'
        '  local MASK=$((1 << 4))\n'
        '  echo "len=$TOKEN_LEN $MASK" # ignored $OLD_API_KEY\n'
        "  echo 'literal $SINGLE_QUOTED_SECRET'\n"
        "  cat <<'EOF'\n"
        "inside heredoc $HEREDOC_IGNORED_SECRET\n"
        "EOF\n"
        "}\n"
    )
    findings = _scan_bash_script("scripts/fn.sh", code, _make_catalog(), [0])
    rules_by_var = {(f.rule_code, f.var_name) for f in findings}
    assert ("HARDCODED_TOKEN_PREFIX", "API_KEY") in rules_by_var
    assert ("ENV_VAR_UNAVAILABLE_IN_SKILL", "API_KEY") in rules_by_var
    assert ("COMPLIANT", "TOKEN") in rules_by_var
    # 行尾注释、单引号字面量、<<'EOF' heredoc 内文本、$TOKEN_LEN 子串均不得误报
    assert not any(f.var_name == "OLD_API_KEY" for f in findings)
    assert not any(f.var_name == "SINGLE_QUOTED_SECRET" for f in findings)
    assert not any(f.var_name == "HEREDOC_IGNORED_SECRET" for f in findings)
    assert not any(f.rule_code == "SECRET_LOG_EXPOSURE" for f in findings)


def test_bash_heredoc_still_flags_high_risk_hardcoded_literal():
    """跳过 heredoc 的 $VAR 误报，不等于连明文密钥也不扫。"""
    code = (
        "#!/usr/bin/env bash\n"
        "cat > config.env <<'EOF'\n"
        "API_TOKEN=sk-proj-1234567890abcdef1234567890\n"
        "EOF\n"
    )
    findings = _scan_bash_script("scripts/x.sh", code, _make_catalog(), [0])
    assert any(f.rule_code == "HARDCODED_TOKEN_PREFIX" for f in findings)


def test_python_helper_detects_argv_variable_form():
    """helper 里把 argv 放变量再传给 subprocess 是常见规范写法，不能被漏掉。"""
    code = (
        "import subprocess\n"
        "def get_secret(key):\n"
        '    cmd = ["nanzi-credential", "get", key]\n'
        "    return subprocess.check_output(cmd, text=True, timeout=30).strip()\n"
        'TOKEN = get_secret("unknown.service.key")\n'
    )
    findings = _scan_python_script("scripts/x.py", code, _make_catalog(), [0])
    assert any(
        f.rule_code == "SECRET_NOT_FOUND"
        and f.secret_key == "unknown.service.key"
        for f in findings
    )

