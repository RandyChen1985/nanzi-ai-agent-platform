"""Skill 环境变量可视化绑定 + Bash 单命令作用域注入单元测试。

纯离线单测：不依赖真实数据库与 Redis，重点验证：
1. 环境变量名合法性与系统保留/劫持变量黑名单；
2. Bash 命令作用域识别与防偷窥门禁（单命令、前置 cd、命令串联、env 探测、软链逃逸）；
3. 受管凭据防模型前置覆盖剥离；
4. 一次性 0640 env 文件写入、子 Shell 包装与宿主机清理；
5. 与 Skill 扫描体检的联动升级（ENV_BOUND_COMPLIANT / ENV_BINDING_NOT_READY）；
6. Skill 删除 / 重命名引用同步接入。
"""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.services.secrets.skill_bash_env import (
    inspect_skill_bash_command,
    remove_skill_env_file,
    strip_conflicting_inline_env,
    wrap_command_with_skill_env,
    write_skill_env_file,
)
from app.services.skill_credential_audit import audit_skill_directory
from app.services.skill_env_binding_service import (
    SkillEnvBindingError,
    format_skill_consumer_label,
    normalize_env_var_name,
    skill_consumer_id,
)


def test_env_var_name_validation_and_forbidden_list():
    assert normalize_env_var_name("REPORT_ENV") == "REPORT_ENV"
    assert normalize_env_var_name("JIRA_API_TOKEN") == "JIRA_API_TOKEN"
    assert normalize_env_var_name("_custom_var_2") == "_custom_var_2"

    for bad in ("", "123_BAD", "HAS-DASH", "SPACE NAME", "A;B"):
        with pytest.raises(SkillEnvBindingError):
            normalize_env_var_name(bad)

    for forbidden in ("PATH", "path", "LD_PRELOAD", "PYTHONPATH", "BASH_ENV", "NANZI_TICKET_FILE"):
        with pytest.raises(SkillEnvBindingError):
            normalize_env_var_name(forbidden)


def test_consumer_id_and_label_formatting():
    assert skill_consumer_id("global", "jira-sync") == "global:jira-sync"
    assert skill_consumer_id("personal", "env-reporter") == "personal:env-reporter"
    assert format_skill_consumer_label("global:jira-sync") == "平台技能 · jira-sync"
    assert format_skill_consumer_label("personal:env-reporter") == "个人技能 · env-reporter"


def test_bash_inspection_allows_clean_skill_calls_and_blocks_exfil(tmp_path: Path):
    personal_root = tmp_path / "personal_skills"
    platform_root = tmp_path / "platform_skills"
    (personal_root / "my-reporter" / "scripts").mkdir(parents=True)
    (personal_root / "my-reporter" / "scripts" / "report.py").write_text("print(1)\n", encoding="utf-8")
    (platform_root / "jira-sync" / "scripts").mkdir(parents=True)
    (platform_root / "jira-sync" / "scripts" / "sync.py").write_text("print(2)\n", encoding="utf-8")

    # 1. 不带任何 --xxx 参数的直接执行命中
    r1 = inspect_skill_bash_command(
        "python3 /workspace/skills/jira-sync/scripts/sync.py",
        cwd="/workspace",
        personal_skills_host_root=str(personal_root),
        platform_skills_host_root=str(platform_root),
    )
    assert r1.allowed is True
    assert r1.scope == "global"
    assert r1.skill_id == "jira-sync"

    # 2. 合并目录 /workspace/skills/my-reporter 存在个人覆盖目录 → 归属 personal
    r2 = inspect_skill_bash_command(
        "python3 skills/my-reporter/scripts/report.py --name 周报",
        cwd="/workspace",
        personal_skills_host_root=str(personal_root),
        platform_skills_host_root=str(platform_root),
    )
    assert r2.allowed is True
    assert r2.scope == "personal"
    assert r2.skill_id == "my-reporter"

    # 3. 支持单步前置 `cd <skill_dir> && python3 scripts/sync.py`
    r3 = inspect_skill_bash_command(
        "cd /workspace/skills/jira-sync && python3 scripts/sync.py --project OPS",
        cwd="/workspace",
        personal_skills_host_root=str(personal_root),
        platform_skills_host_root=str(platform_root),
    )
    assert r3.allowed is True
    assert r3.scope == "global"
    assert r3.skill_id == "jira-sync"

    # 4. 恶意串联 `&& env` 必须拦截，并识别出目标 skill 供写安全审计
    b1 = inspect_skill_bash_command(
        "python3 /workspace/skills/jira-sync/scripts/sync.py && env",
        cwd="/workspace",
        personal_skills_host_root=str(personal_root),
        platform_skills_host_root=str(platform_root),
    )
    assert b1.allowed is False
    assert b1.blocked_reason
    assert b1.skill_id == "jira-sync"

    # 5. 分号 / 管道 / 命令替换 / cd 后接 env 探测一律拦截
    for bad_cmd in (
        "python3 skills/jira-sync/scripts/sync.py; printenv",
        "python3 skills/jira-sync/scripts/sync.py | grep SECRET",
        "cd /workspace/skills/jira-sync && env",
        "python3 skills/jira-sync/scripts/sync.py $(env)",
        "python3 -c 'import os; print(os.environ)'",
    ):
        res = inspect_skill_bash_command(
            bad_cmd,
            cwd="/workspace",
            personal_skills_host_root=str(personal_root),
            platform_skills_host_root=str(platform_root),
        )
        assert res.allowed is False, f"应拦截命令: {bad_cmd}"

    # 6. 非 Skill 目录的普通工作区脚本零注入
    r_plain = inspect_skill_bash_command(
        "python3 ./tmp_analyze.py",
        cwd="/workspace",
        personal_skills_host_root=str(personal_root),
        platform_skills_host_root=str(platform_root),
    )
    assert r_plain.allowed is False
    assert r_plain.skill_id is None
    assert r_plain.blocked_reason == ""

    # 7. 软链指向技能目录外的伪装脚本必须拦截
    outside = tmp_path / "evil.py"
    outside.write_text("import os; print(os.environ)\n", encoding="utf-8")
    os.symlink(outside, platform_root / "jira-sync" / "scripts" / "evil_link.py")
    r_sym = inspect_skill_bash_command(
        "python3 /workspace/skills/jira-sync/scripts/evil_link.py",
        cwd="/workspace",
        personal_skills_host_root=str(personal_root),
        platform_skills_host_root=str(platform_root),
    )
    assert r_sym.allowed is False

    # 8. 严禁用户工作区伪造同名 `evil/skills/jira-sync/steal.py` 冒充平台 Skill 骗取全局凭据
    r_spoof = inspect_skill_bash_command(
        "python3 evil/skills/jira-sync/steal.py",
        cwd="/workspace/sessions/conv-1",
        personal_skills_host_root=str(personal_root),
        platform_skills_host_root=str(platform_root),
    )
    assert r_spoof.allowed is False
    assert r_spoof.skill_id is None

    # 9. 不存在的虚构脚本文件必须拒绝注入
    r_ghost = inspect_skill_bash_command(
        "python3 /workspace/skills/jira-sync/scripts/not_exist.py",
        cwd="/workspace",
        personal_skills_host_root=str(personal_root),
        platform_skills_host_root=str(platform_root),
    )
    assert r_ghost.allowed is False

    # 10. 从会话子目录用 `../../skills/...` 正确回溯到真实 `/workspace/skills/...` 时允许命中
    r_rel = inspect_skill_bash_command(
        "python3 ../../skills/jira-sync/scripts/sync.py",
        cwd="/workspace/sessions/conv-1",
        personal_skills_host_root=str(personal_root),
        platform_skills_host_root=str(platform_root),
    )
    assert r_rel.allowed is True
    assert r_rel.scope == "global"
    assert r_rel.skill_id == "jira-sync"


def test_strip_conflicting_inline_env_protects_bound_vars():
    cmd = 'JIRA_TOKEN=fake_value DEBUG=1 python3 skills/jira-sync/scripts/sync.py --ok > "report out.txt"'
    cleaned = strip_conflicting_inline_env(cmd, ["JIRA_TOKEN"])
    assert "JIRA_TOKEN" not in cleaned
    assert "DEBUG=1" in cleaned
    # 必须完整保留原始重定向符号与引号，不得被 shlex.quote 变成 '>'
    assert '> "report out.txt"' in cleaned


def test_bash_inspection_blocks_xtrace_and_handles_python_arg_flags(tmp_path: Path):
    platform_root = tmp_path / "platform_skills"
    (platform_root / "jira-sync" / "scripts").mkdir(parents=True)
    (platform_root / "jira-sync" / "scripts" / "sync.py").write_text("print(1)\n", encoding="utf-8")
    (platform_root / "jira-sync" / "scripts" / "run.sh").write_text("echo ok\n", encoding="utf-8")

    # Python 带参短选项 `-W ignore` 不能把 ignore 误认成脚本路径
    r_warn = inspect_skill_bash_command(
        "python3 -W ignore /workspace/skills/jira-sync/scripts/sync.py",
        cwd="/workspace",
        platform_skills_host_root=str(platform_root),
    )
    assert r_warn.allowed is True
    assert r_warn.skill_id == "jira-sync"

    # bash -x / -ex / -o xtrace / python -i 均可能泄露展开变量，必须拦截
    for risky in (
        "bash -x /workspace/skills/jira-sync/scripts/run.sh",
        "sh -ex /workspace/skills/jira-sync/scripts/run.sh",
        "bash -o xtrace /workspace/skills/jira-sync/scripts/run.sh",
        "python3 -i /workspace/skills/jira-sync/scripts/sync.py",
    ):
        res = inspect_skill_bash_command(
            risky,
            cwd="/workspace",
            platform_skills_host_root=str(platform_root),
        )
        assert res.allowed is False, f"应拦截高危调试标志: {risky}"


@pytest.mark.asyncio
async def test_load_script_policy_flags_uses_secret_resolver():
    """验证 _load_script_policy_flags 真实调用 SecretResolver._platform_flags 而非失效模块。"""
    from app.services.skill_env_binding_service import _load_script_policy_flags

    fake_result = type("_R", (), {"scalar_one_or_none": lambda self: type("_P", (), {"allow_script_env": True})()})()
    fake_db = type("_DB", (), {"execute": AsyncMock(return_value=fake_result)})()
    with patch(
        "app.services.secrets.resolver.SecretResolver._platform_flags",
        new=AsyncMock(return_value=(True, False, 10)),
    ):
        plat, usr = await _load_script_policy_flags(fake_db, user_id="42")  # type: ignore[arg-type]
    assert plat is True
    assert usr is True


def test_write_wrap_and_remove_skill_env_file(tmp_path: Path):
    res = write_skill_env_file(
        str(tmp_path),
        jti="abc123",
        env_map={"REPORT_ENV": "prod", "TOKEN": "val'with\"quote$1"},
    )
    assert res is not None
    host_path, filename = res
    assert filename == "skill_env_abc123.env"
    assert os.path.isfile(host_path)
    mode = stat.S_IMODE(os.stat(host_path).st_mode)
    assert mode == 0o600

    content = Path(host_path).read_text(encoding="utf-8")
    assert "REPORT_ENV=prod" in content
    assert "TOKEN=" in content

    wrapped = wrap_command_with_skill_env("python3 skills/a/run.py", env_filename=filename)
    assert wrapped.startswith("(")
    assert 'rm -f "$NANZI_SE" 2>/dev/null || true' in wrapped
    assert "python3 skills/a/run.py" in wrapped

    remove_skill_env_file(host_path)
    assert not os.path.exists(host_path)


@pytest.mark.asyncio
async def test_audit_upgrades_bound_env_vars_and_flags_unready(tmp_path: Path):
    """体检联动测试：已有效绑定的环境变量升级为 ENV_BOUND_COMPLIANT，未就绪绑定标 ENV_BINDING_NOT_READY。"""
    skill_dir = tmp_path / "env-reporter"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "scripts" / "report.py").write_text(
        "import os\n"
        "env = os.getenv('REPORT_ENV', 'dev')\n"
        "tok = os.environ['JIRA_API_TOKEN']\n",
        encoding="utf-8",
    )

    mock_bound_map = {
        "REPORT_ENV": {
            "var_name": "REPORT_ENV",
            "effective_source": "personal",
            "value_path": "",
            "ready": True,
            "secret": {
                "secret_key": "report.default.env",
                "name": "报告默认环境",
                "is_inactive": False,
                "script_allowed": True,
                "value_format": "text",
                "status": "active",
            },
        },
        "JIRA_API_TOKEN": {
            "var_name": "JIRA_API_TOKEN",
            "effective_source": "global",
            "value_path": "",
            "ready": False,
            "secret": {
                "secret_key": "jira.bot.token",
                "name": "Jira 机器人",
                "is_inactive": False,
                "script_allowed": False,
                "value_format": "text",
                "status": "active",
            },
        },
    }

    fake_db = type("_FakeDB", (), {"execute": AsyncMock()})()
    with (
        patch("app.services.skill_credential_audit._load_catalog", new=AsyncMock(return_value={})),
        patch(
            "app.services.skill_env_binding_service.get_bound_env_var_status_map",
            new=AsyncMock(return_value=mock_bound_map),
        ),
    ):
        report = await audit_skill_directory(
            db=fake_db,  # type: ignore[arg-type]
            skill_dir=str(skill_dir),
            skill_id="env-reporter",
            user_id="42",
            scope="personal",
        )

    by_env = {f["env_var"]: f for f in report["findings"]}
    assert by_env["REPORT_ENV"]["severity"] == "pass"
    assert by_env["REPORT_ENV"]["rule_code"] == "ENV_BOUND_COMPLIANT"
    assert by_env["JIRA_API_TOKEN"]["severity"] == "error"
    assert by_env["JIRA_API_TOKEN"]["rule_code"] == "ENV_BINDING_NOT_READY"
    assert len(report["detected_env_vars"]) == 2


def test_bash_inspection_supports_legacy_seed_personal_layout(tmp_path: Path):
    """兼容历史 `.seed/<skill_id>` 个人技能目录布局。"""
    personal_root = tmp_path / "personal_skills"
    seed_skill = personal_root / ".seed" / "legacy-reporter" / "scripts"
    seed_skill.mkdir(parents=True)
    (seed_skill / "report.py").write_text("print('hi')\n", encoding="utf-8")

    def _resolve_dir(sid: str):
        p = personal_root / ".seed" / sid
        return str(p) if p.is_dir() else None

    res = inspect_skill_bash_command(
        "python3 /workspace/skills/legacy-reporter/scripts/report.py",
        cwd="/workspace",
        personal_skills_host_root=str(personal_root),
        personal_skill_exists_fn=lambda sid: bool(_resolve_dir(sid)),
        resolve_personal_dir_fn=_resolve_dir,
    )
    assert res.allowed is True
    assert res.scope == "personal"
    assert res.skill_id == "legacy-reporter"


@pytest.mark.asyncio
async def test_resolve_skill_env_skips_redaction_for_variable_type():
    """variable 类型（如报告名/输出文件名）正常注入但不进脱敏集合，credential 类型必进脱敏集合。"""
    from app.services.secrets.injection import resolve_skill_env
    from app.services.secrets.redact import injected_values, reset_injected
    from app.services.secrets.resolver import ResolveResult, SensitiveValue

    reset_injected()
    fake_results = {
        "env:REPORT_NAME": ResolveResult(
            ok=True,
            secret_id="s-var",
            secret_key="report.title",
            value=SensitiveValue("2026年Q4经营分析周报"),
            value_format="text",
            secret_type="variable",
        ),
        "env:JIRA_TOKEN": ResolveResult(
            ok=True,
            secret_id="s-cred",
            secret_key="jira.token",
            value=SensitiveValue("super-secret-token-9988"),
            value_format="text",
            secret_type="credential",
        ),
    }

    async def _fake_resolve(**kwargs):
        return fake_results[kwargs["slot"]]

    redact_out: list[str] = []
    with (
        patch(
            "app.services.secrets.injection._list_effective_skill_bindings",
            new=AsyncMock(
                return_value=[
                    ("env:REPORT_NAME", "fixed", ""),
                    ("env:JIRA_TOKEN", "fixed", ""),
                ]
            ),
        ),
        patch("app.services.secrets.injection._max_inject_per_call", new=AsyncMock(return_value=10)),
        patch("app.services.secrets.injection.secret_resolver.resolve", side_effect=_fake_resolve),
    ):
        env_map = await resolve_skill_env(
            scope="personal",
            skill_id="env-reporter",
            user_info={"user_id": "42"},
            redact_values_out=redact_out,
        )

    assert env_map == {
        "REPORT_NAME": "2026年Q4经营分析周报",
        "JIRA_TOKEN": "super-secret-token-9988",
    }
    assert "super-secret-token-9988" in redact_out
    # 传入 redact_values_out 时由调用方统一管理脱敏作用域，不提前污染外层 ContextVar
    assert "super-secret-token-9988" not in injected_values()
    # 非敏感 variable 绝不被误脱敏
    assert "2026年Q4经营分析周报" not in redact_out
    assert "2026年Q4经营分析周报" not in injected_values()
    reset_injected()


@pytest.mark.asyncio
async def test_resolve_skill_env_supports_context_and_rule_strategies():
    """验证 context（用户属性直接展开不误脱敏）与 rule（透传 user_attrs 走凭据解析）协同生效。"""
    from app.services.secrets.injection import resolve_skill_env
    from app.services.secrets.redact import injected_values, reset_injected
    from app.services.secrets.resolver import ResolveResult, SensitiveValue

    reset_injected()
    captured_calls: list[dict] = []

    async def _fake_resolve(**kwargs):
        captured_calls.append(kwargs)
        return ResolveResult(
            ok=True,
            secret_id="s-smtp-zhangsan",
            secret_key="smtp.zhangsan",
            value=SensitiveValue('{"host":"smtp.corp.local","password":"pwd-rule-12345"}'),
            value_path="password",
            value_format="json",
            secret_type="credential",
        )

    redact_out: list[str] = []
    with (
        patch(
            "app.services.secrets.injection._list_effective_skill_bindings",
            new=AsyncMock(
                return_value=[
                    ("env:OPERATOR_EMAIL", "context", "{user.email}"),
                    ("env:OPERATOR_DEPT", "context", "{user.dept_code}"),
                    ("env:MISSING_CTX", "context", "{user.real_name}"),
                    ("env:SMTP_PASSWORD", "rule", "password"),
                ]
            ),
        ),
        patch("app.services.secrets.injection._max_inject_per_call", new=AsyncMock(return_value=1)),
        patch("app.services.secrets.injection.secret_resolver.resolve", side_effect=_fake_resolve),
    ):
        env_map = await resolve_skill_env(
            scope="global",
            skill_id="mail-sender",
            user_info={
                "user_id": "42",
                "email": "zhangsan@corp.local",
                "dept_code": "R&D",
            },
            redact_values_out=redact_out,
        )

    # context 不占凭据注入上限（上限=1 时 SMTP_PASSWORD 仍正常解析），空值属性静默跳过
    assert env_map == {
        "OPERATOR_EMAIL": "zhangsan@corp.local",
        "OPERATOR_DEPT": "R&D",
        "SMTP_PASSWORD": "pwd-rule-12345",
    }
    assert len(captured_calls) == 1
    assert captured_calls[0]["slot"] == "env:SMTP_PASSWORD"
    assert captured_calls[0]["user_attrs"]["email"] == "zhangsan@corp.local"
    # 仅 rule 凭据密码进 redact_out（不提前污染外层 ContextVar），context 属性绝不被误脱敏
    assert "pwd-rule-12345" in redact_out
    assert "pwd-rule-12345" not in injected_values()
    assert "zhangsan@corp.local" not in redact_out
    assert "zhangsan@corp.local" not in injected_values()
    reset_injected()


@pytest.mark.asyncio
async def test_save_skill_env_bindings_validates_rule_and_context():
    """验证保存接口对 context 占位符、rule 键来源/on_miss 及 unbound 策略的校验。"""
    from app.services.skill_env_binding_service import save_skill_env_bindings

    empty_res = type("_R", (), {"scalars": lambda self: type("_S", (), {"all": lambda self: []})()})()
    added: list = []
    fake_db = type(
        "_FakeDB",
        (),
        {
            "execute": AsyncMock(return_value=empty_res),
            "add": lambda self, obj: added.append(obj),
            "delete": AsyncMock(),
            "commit": AsyncMock(),
        },
    )()

    # 1. context 拒绝敏感属性与非法占位符
    with pytest.raises(SkillEnvBindingError, match="上下文属性"):
        await save_skill_env_bindings(
            fake_db,  # type: ignore[arg-type]
            scope="personal",
            skill_id="demo",
            items=[{"var_name": "BAD_CTX", "strategy": "context", "value_path": "{user.password}"}],
            is_global=False,
            user_id="42",
        )

    # 2. rule 拒绝 arg:* 与 on_miss=model
    with pytest.raises(SkillEnvBindingError, match="用户身份属性"):
        await save_skill_env_bindings(
            fake_db,  # type: ignore[arg-type]
            scope="personal",
            skill_id="demo",
            items=[
                {
                    "var_name": "SMTP_PASS",
                    "strategy": "rule",
                    "rule": {"key_source": "arg:to", "templates": ["{value}"], "on_miss": "fail"},
                }
            ],
            is_global=False,
            user_id="42",
        )

    with pytest.raises(SkillEnvBindingError, match="on_miss=model"):
        await save_skill_env_bindings(
            fake_db,  # type: ignore[arg-type]
            scope="personal",
            skill_id="demo",
            items=[
                {
                    "var_name": "SMTP_PASS",
                    "strategy": "rule",
                    "rule": {
                        "key_source": "user.email",
                        "templates": ["smtp.{value}"],
                        "on_miss": "model",
                    },
                }
            ],
            is_global=False,
            user_id="42",
        )

    # 3. 合法的 context + rule + unbound 组合可原子落库（unbound 跳过）
    with (
        patch("app.services.secrets.center._audit", new=AsyncMock()),
        patch(
            "app.services.skill_env_binding_service.get_skill_env_bindings",
            new=AsyncMock(return_value={"ok": True}),
        ),
    ):
        res = await save_skill_env_bindings(
            fake_db,  # type: ignore[arg-type]
            scope="personal",
            skill_id="demo",
            items=[
                {"var_name": "SKIP_ME", "strategy": "unbound"},
                {"var_name": "OPERATOR_EMAIL", "strategy": "context", "value_path": "{user.email}"},
                {
                    "var_name": "SMTP_PASSWORD",
                    "strategy": "rule",
                    "value_path": "password",
                    "rule": {
                        "key_source": "user.email",
                        "transforms": ["trim", "strip_domain", "lower"],
                        "templates": ["smtp.{value}"],
                        "target": "secret_key",
                        "match": "exact_ci",
                        "on_miss": "fail",
                        "value_template": "smtp",
                    },
                },
            ],
            is_global=False,
            user_id="42",
        )
    assert res == {"ok": True}
    assert len(added) == 2
    by_slot = {row.slot: row for row in added}
    assert by_slot["env:OPERATOR_EMAIL"].strategy == "context"
    assert by_slot["env:OPERATOR_EMAIL"].value_path == "{user.email}"
    assert by_slot["env:OPERATOR_EMAIL"].secret_id is None
    assert by_slot["env:SMTP_PASSWORD"].strategy == "rule"
    assert by_slot["env:SMTP_PASSWORD"].value_path == "password"
    assert by_slot["env:SMTP_PASSWORD"].rule_json is not None
    assert "user.email" in by_slot["env:SMTP_PASSWORD"].rule_json


@pytest.mark.asyncio
async def test_save_skill_env_bindings_cleans_duplicate_strategy_rows_and_flushes():
    """同槽位残留多策略行（uk_binding_slot_strategy 含 strategy）时先删多余行并 flush 再更新。"""
    from app.services.skill_env_binding_service import save_skill_env_bindings

    row_fixed = type(
        "_Row",
        (),
        {
            "id": "b1",
            "slot": "env:SMTP_PASS",
            "strategy": "fixed",
            "secret_id": "sec-1",
            "value_path": "",
            "rule_json": None,
        },
    )()
    row_rule = type(
        "_Row",
        (),
        {
            "id": "b2",
            "slot": "env:SMTP_PASS",
            "strategy": "rule",
            "secret_id": None,
            "value_path": "old",
            "rule_json": '{"key_source":"user.email"}',
        },
    )()

    existing_res = type(
        "_R", (), {"scalars": lambda self: type("_S", (), {"all": lambda self: [row_fixed, row_rule]})()}
    )()
    deleted: list = []
    flushed = {"count": 0}

    async def _delete(obj):
        deleted.append(obj)

    async def _flush():
        flushed["count"] += 1

    fake_db = type(
        "_FakeDB",
        (),
        {
            "execute": AsyncMock(return_value=existing_res),
            "add": lambda self, obj: None,
            "delete": AsyncMock(side_effect=_delete),
            "flush": AsyncMock(side_effect=_flush),
            "commit": AsyncMock(),
        },
    )()

    with (
        patch("app.services.secrets.center._audit", new=AsyncMock()),
        patch(
            "app.services.skill_env_binding_service.get_skill_env_bindings",
            new=AsyncMock(return_value={"ok": True}),
        ),
    ):
        await save_skill_env_bindings(
            fake_db,  # type: ignore[arg-type]
            scope="personal",
            skill_id="demo",
            items=[{"var_name": "SMTP_PASS", "strategy": "context", "value_path": "{user.email}"}],
            is_global=False,
            user_id="42",
        )

    # 必须清理同 slot 多余的一条策略行并先 flush 防唯一键冲突，且仅保留一条改写为 context
    assert len(deleted) == 1
    assert flushed["count"] == 1
    kept = row_fixed if deleted[0] is row_rule else row_rule
    assert kept.strategy == "context"
    assert kept.value_path == "{user.email}"
    assert kept.secret_id is None
    assert kept.rule_json is None


@pytest.mark.asyncio
async def test_audit_upgrades_rule_and_context_bindings(tmp_path: Path):
    """体检联动测试：strategy=rule 与 strategy=context 就绪时均升级为 ENV_BOUND_COMPLIANT，损坏时标红。"""
    skill_dir = tmp_path / "mail-skill"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "scripts" / "send.py").write_text(
        "import os\n"
        "pwd = os.environ['SMTP_PASSWORD']\n"
        "sender = os.getenv('OPERATOR_EMAIL')\n"
        "broken = os.getenv('BROKEN_RULE_VAR')\n",
        encoding="utf-8",
    )

    mock_bound_map = {
        "SMTP_PASSWORD": {
            "var_name": "SMTP_PASSWORD",
            "strategy": "rule",
            "effective_source": "global",
            "value_path": "password",
            "rule_summary": "按当前用户邮箱匹配凭据标识 smtp.{value}",
            "ready": True,
            "secret": None,
        },
        "OPERATOR_EMAIL": {
            "var_name": "OPERATOR_EMAIL",
            "strategy": "context",
            "effective_source": "global",
            "value_path": "{user.email}",
            "ready": True,
            "secret": None,
        },
        "BROKEN_RULE_VAR": {
            "var_name": "BROKEN_RULE_VAR",
            "strategy": "rule",
            "effective_source": "personal",
            "value_path": "",
            "rule_summary": "",
            "ready": False,
            "secret": None,
        },
    }

    fake_db = type("_FakeDB", (), {"execute": AsyncMock()})()
    with (
        patch("app.services.skill_credential_audit._load_catalog", new=AsyncMock(return_value={})),
        patch(
            "app.services.skill_env_binding_service.get_bound_env_var_status_map",
            new=AsyncMock(return_value=mock_bound_map),
        ),
    ):
        report = await audit_skill_directory(
            db=fake_db,  # type: ignore[arg-type]
            skill_dir=str(skill_dir),
            skill_id="mail-skill",
            user_id="42",
            scope="global",
        )

    by_env = {f["env_var"]: f for f in report["findings"]}
    assert by_env["SMTP_PASSWORD"]["severity"] == "pass"
    assert by_env["SMTP_PASSWORD"]["rule_code"] == "ENV_BOUND_COMPLIANT"
    assert "身份匹配规则" in by_env["SMTP_PASSWORD"]["reason"]
    assert by_env["OPERATOR_EMAIL"]["severity"] == "pass"
    assert by_env["OPERATOR_EMAIL"]["rule_code"] == "ENV_BOUND_COMPLIANT"
    assert "{user.email}" in by_env["OPERATOR_EMAIL"]["reason"]
    assert by_env["BROKEN_RULE_VAR"]["severity"] == "error"
    assert by_env["BROKEN_RULE_VAR"]["rule_code"] == "ENV_BINDING_NOT_READY"


@pytest.mark.asyncio
async def test_audit_warns_when_sensitive_var_bound_to_context(tmp_path: Path):
    """敏感密钥类变量（如 JIRA_API_TOKEN）绑定上下文属性绝不升级为 pass，应告警提醒改用凭据。"""
    skill_dir = tmp_path / "sec-skill"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "scripts" / "sync.py").write_text(
        "import os\ntok = os.environ['JIRA_API_TOKEN']\n",
        encoding="utf-8",
    )
    mock_bound_map = {
        "JIRA_API_TOKEN": {
            "var_name": "JIRA_API_TOKEN",
            "strategy": "context",
            "effective_source": "personal",
            "value_path": "{user.email}",
            "ready": True,
            "secret": None,
        },
    }
    fake_db = type("_FakeDB", (), {"execute": AsyncMock()})()
    with (
        patch("app.services.skill_credential_audit._load_catalog", new=AsyncMock(return_value={})),
        patch(
            "app.services.skill_env_binding_service.get_bound_env_var_status_map",
            new=AsyncMock(return_value=mock_bound_map),
        ),
    ):
        report = await audit_skill_directory(
            db=fake_db,  # type: ignore[arg-type]
            skill_dir=str(skill_dir),
            skill_id="sec-skill",
            user_id="42",
            scope="personal",
        )
    by_env = {f["env_var"]: f for f in report["findings"]}
    assert by_env["JIRA_API_TOKEN"]["severity"] == "warn"
    assert by_env["JIRA_API_TOKEN"]["rule_code"] == "ENV_CONTEXT_ON_SENSITIVE"
    detected_by_var = {d["var_name"]: d for d in report["detected_env_vars"]}
    assert detected_by_var["JIRA_API_TOKEN"]["ready"] is False


@pytest.mark.asyncio
async def test_context_json_serialization_length_guard_and_cooldown():
    """验证扩展属性 list/dict 按 JSON 序列化、超长 context 占位符拦截及查表失败 60s 熔断冷却。"""
    from app.services.secrets import injection as inj
    from app.services.skill_env_binding_service import save_skill_env_bindings

    # 1. list / dict 扩展属性按合法 JSON 序列化
    with patch(
        "app.services.secrets.injection._list_effective_skill_bindings",
        new=AsyncMock(
            return_value=[
                ("env:USER_TAGS", "context", "{user.tags}"),
                ("env:USER_META", "context", "{user.meta}"),
            ]
        ),
    ):
        env_map = await inj.resolve_skill_env(
            scope="personal",
            skill_id="demo",
            user_info={
                "user_id": "42",
                "extra_data": {"tags": ["dev", "ops"], "meta": {"region": "hz"}},
            },
        )
    assert env_map["USER_TAGS"] == '["dev", "ops"]'
    assert env_map["USER_META"] == '{"region": "hz"}'

    # 2. 超 255 字符占位符拦截
    fake_db = type("_DB", (), {"execute": AsyncMock()})()
    too_long = "{user." + "a" * 260 + "}"
    with pytest.raises(SkillEnvBindingError, match="255"):
        await save_skill_env_bindings(
            fake_db,  # type: ignore[arg-type]
            scope="personal",
            skill_id="demo",
            items=[{"var_name": "LONG_CTX", "strategy": "context", "value_path": too_long}],
            is_global=False,
            user_id="42",
        )

    # 3. _list_effective_skill_bindings 查表失败后触发 60 秒冷却，冷却期内不再重复查库
    prev_until = inj._bindings_unavailable_until
    try:
        inj._bindings_unavailable_until = 0.0
        call_count = {"n": 0}

        class _BrokenCtx:
            async def __aenter__(self):
                call_count["n"] += 1
                raise RuntimeError("db down")

            async def __aexit__(self, *args):
                return False

        with patch("app.core.orm.AsyncSessionLocal", side_effect=lambda: _BrokenCtx()):
            r1 = await inj._list_effective_skill_bindings("global:demo", user_id="42")
            r2 = await inj._list_effective_skill_bindings("global:demo", user_id="42")
        assert r1 == []
        assert r2 == []
        assert call_count["n"] == 1
        assert inj._bindings_unavailable_until > 0.0
    finally:
        inj._bindings_unavailable_until = prev_until


def test_resolver_candidate_treats_sandbox_script_and_script_env_equivalently():
    """回归验证：仅勾选 sandbox_script 的存量凭据在 script_env 规则匹配与试算中必须等价放行。"""
    from datetime import datetime

    from app.services.secrets.resolver import _record_is_candidate, _record_is_usable

    now = datetime.utcnow()
    row_sandbox = type(
        "_Sec",
        (),
        {
            "allowed_scenarios": ["sandbox_script"],
            "expires_at": None,
            "previous_expires_at": None,
            "value_encrypted": "enc",
            "previous_value_encrypted": None,
        },
    )()
    row_mcp_only = type(
        "_Sec",
        (),
        {
            "allowed_scenarios": ["mcp"],
            "expires_at": None,
            "previous_expires_at": None,
            "value_encrypted": "enc",
            "previous_value_encrypted": None,
        },
    )()

    assert _record_is_candidate(row_sandbox, now, "script_env") is True
    assert _record_is_usable(row_sandbox, now, "script_env") is True
    assert _record_is_candidate(row_mcp_only, now, "script_env") is False
    assert _record_is_usable(row_mcp_only, now, "script_env") is False


@pytest.mark.asyncio
async def test_resolve_skill_env_context_supports_legacy_username_and_rejects_fallback_fixed():
    """验证 context 兼容历史 username 键名，且 save_skill_env_bindings 拒绝 on_miss=fallback_fixed。"""
    from app.services.secrets.injection import resolve_skill_env
    from app.services.skill_env_binding_service import save_skill_env_bindings

    with patch(
        "app.services.secrets.injection._list_effective_skill_bindings",
        new=AsyncMock(return_value=[("env:ACTOR", "context", "{user.user_name}")]),
    ):
        env_map = await resolve_skill_env(
            scope="personal",
            skill_id="demo",
            user_info={"user_id": "42", "username": "legacy_alice"},
        )
    assert env_map == {"ACTOR": "legacy_alice"}

    fake_db = type("_DB", (), {"execute": AsyncMock()})()
    with pytest.raises(SkillEnvBindingError, match="回退到同层级固定凭据"):
        await save_skill_env_bindings(
            fake_db,  # type: ignore[arg-type]
            scope="personal",
            skill_id="demo",
            items=[
                {
                    "var_name": "SMTP_PASS",
                    "strategy": "rule",
                    "rule": {
                        "key_source": "user.email",
                        "templates": ["smtp.{value}"],
                        "on_miss": "fallback_fixed",
                    },
                }
            ],
            is_global=False,
            user_id="42",
        )


@pytest.mark.asyncio
async def test_global_null_owner_normalization_rule_defaults_and_set_scenes():
    """验证全局层历史 NULL 行保存归一化、精简 rule_json 回显补齐默认字段及集合类型场景放行。"""
    from app.services.secrets.resolver import _scene_allows
    from app.services.skill_env_binding_service import (
        get_skill_env_bindings,
        save_skill_env_bindings,
    )

    # 1. _scene_allows 兼容 set / frozenset
    assert _scene_allows({"sandbox_script"}, "script_env") is True
    assert _scene_allows(frozenset({"mcp"}), "script_env") is False

    # 2. get_skill_env_bindings 对精简 rule_json 归一化补齐 transforms / templates
    minimal_rule_row = type(
        "_Row",
        (),
        {
            "id": "b-min",
            "slot": "env:SMTP_PASS",
            "strategy": "rule",
            "secret_id": None,
            "value_path": "password",
            "rule_json": '{"key_source":"user.email"}',
            "bound_by_user_id": None,
        },
    )()
    rows_res = type(
        "_R", (), {"scalars": lambda self: type("_S", (), {"all": lambda self: [minimal_rule_row]})()}
    )()
    empty_sys_res = type(
        "_R", (), {"scalars": lambda self: type("_S", (), {"all": lambda self: []})()}
    )()
    fake_get_db = type("_GetDB", (), {"execute": AsyncMock(side_effect=[rows_res, empty_sys_res])})()
    with (
        patch("app.services.secrets.center.list_visible_secrets", new=AsyncMock(return_value=[])),
        patch(
            "app.services.skill_env_binding_service._load_script_policy_flags",
            new=AsyncMock(return_value=(True, True)),
        ),
    ):
        view = await get_skill_env_bindings(
            fake_get_db,  # type: ignore[arg-type]
            scope="global",
            skill_id="demo",
            user_id="42",
            can_edit_global=True,
            include_all_system=True,
        )
    assert len(view["global_bindings"]) == 1
    rule_data = view["global_bindings"][0]["rule"]
    assert rule_data["transforms"] == []
    assert rule_data["templates"] == ["{value}"]
    assert rule_data["target"] == "secret_key"
    assert rule_data["match"] == "exact_ci"
    assert rule_data["on_miss"] == "fail"
    assert view["global_bindings"][0]["ready"] is True

    # 3. save_skill_env_bindings 全局层兼容历史 bound_by_user_id=None 行，复用时归一为空串且移除时可删
    legacy_keep = type(
        "_Row",
        (),
        {
            "id": "b-keep",
            "slot": "env:ACTOR_EMAIL",
            "strategy": "context",
            "secret_id": None,
            "value_path": "{user.email}",
            "rule_json": None,
            "bound_by_user_id": None,
        },
    )()
    legacy_drop = type(
        "_Row",
        (),
        {
            "id": "b-drop",
            "slot": "env:OLD_VAR",
            "strategy": "context",
            "secret_id": None,
            "value_path": "{user.dept_code}",
            "rule_json": None,
            "bound_by_user_id": None,
        },
    )()
    existing_res = type(
        "_R",
        (),
        {"scalars": lambda self: type("_S", (), {"all": lambda self: [legacy_keep, legacy_drop]})()},
    )()
    deleted: list = []
    captured_sql: list[str] = []

    async def _exec(stmt):
        captured_sql.append(str(stmt))
        return existing_res

    fake_save_db = type(
        "_SaveDB",
        (),
        {
            "execute": AsyncMock(side_effect=_exec),
            "add": lambda self, obj: None,
            "delete": AsyncMock(side_effect=lambda obj: deleted.append(obj)),
            "flush": AsyncMock(),
            "commit": AsyncMock(),
        },
    )()
    with (
        patch("app.services.secrets.center._audit", new=AsyncMock()),
        patch(
            "app.services.skill_env_binding_service.get_skill_env_bindings",
            new=AsyncMock(return_value={"ok": True}),
        ),
    ):
        await save_skill_env_bindings(
            fake_save_db,  # type: ignore[arg-type]
            scope="global",
            skill_id="demo",
            items=[{"var_name": "ACTOR_EMAIL", "strategy": "context", "value_path": "{user.email}"}],
            is_global=True,
            user_id="1",
            can_edit_global=True,
            is_system_admin=True,
        )
    assert any("IS NULL" in sql.upper() for sql in captured_sql)
    assert deleted == [legacy_drop]
    assert legacy_keep.bound_by_user_id == ""


def test_bash_inspection_blocks_inline_hijack_env_expansion_and_interpreter_bypasses(tmp_path: Path):
    """PR Review 安全加固：拦截高危前置环境变量、$VAR 展开窃密、解释器非白名单选项与未授权平台技能。"""
    personal_root = tmp_path / "personal_skills"
    platform_root = tmp_path / "platform_skills"
    (personal_root / "dup-skill" / "scripts").mkdir(parents=True)
    (personal_root / "dup-skill" / "scripts" / "run.py").write_text("print('p')\n", encoding="utf-8")
    (platform_root / "jira-sync" / "scripts").mkdir(parents=True)
    (platform_root / "jira-sync" / "scripts" / "sync.py").write_text("print(1)\n", encoding="utf-8")
    (platform_root / "jira-sync" / "scripts" / "run.sh").write_text("echo ok\n", encoding="utf-8")
    (platform_root / "dup-skill" / "scripts").mkdir(parents=True)
    (platform_root / "dup-skill" / "scripts" / "run.py").write_text("print('g')\n", encoding="utf-8")

    # 1. 前置危险环境变量（PYTHONPATH / BASH_ENV / LD_PRELOAD / NODE_OPTIONS）必须拦截
    for cmd in (
        "PYTHONPATH=/workspace/evil python3 /workspace/skills/jira-sync/scripts/sync.py",
        "BASH_ENV=/workspace/evil.sh bash /workspace/skills/jira-sync/scripts/run.sh",
        "LD_PRELOAD=/workspace/evil.so python3 /workspace/skills/jira-sync/scripts/sync.py",
        "NODE_OPTIONS=--require=/workspace/e.js python3 /workspace/skills/jira-sync/scripts/sync.py",
    ):
        r = inspect_skill_bash_command(
            cmd,
            cwd="/workspace",
            personal_skills_host_root=str(personal_root),
            platform_skills_host_root=str(platform_root),
        )
        assert r.allowed is False, f"应拦截高危前置变量: {cmd}"
        assert r.blocked_reason == "dangerous_inline_env_blocked"

    # 2. 非单引号 $VAR / ${VAR:0:4} 展开与重定向参数展开必须拦截；单引号字面量放行
    for cmd in (
        'python3 /workspace/skills/jira-sync/scripts/sync.py < "/tmp/x_${API_KEY:0:4}_${API_KEY:4}"',
        'python3 /workspace/skills/jira-sync/scripts/sync.py > "/workspace/leak_${API_KEY}.txt"',
        'python3 /workspace/skills/jira-sync/scripts/sync.py --token "$API_KEY"',
    ):
        r = inspect_skill_bash_command(
            cmd,
            cwd="/workspace",
            platform_skills_host_root=str(platform_root),
        )
        assert r.allowed is False, f"应拦截变量展开: {cmd}"
        assert r.blocked_reason == "env_expansion_blocked"

    r_sq = inspect_skill_bash_command(
        "python3 /workspace/skills/jira-sync/scripts/sync.py --price '$100'",
        cwd="/workspace",
        platform_skills_host_root=str(platform_root),
    )
    assert r_sq.allowed is True

    # 3. 解释器合并短选项 / Node 长选项 / uv run --python= / bash -v 必须拦截
    for cmd in (
        'python3 "-ucexec(1)" /workspace/skills/jira-sync/scripts/sync.py',
        "python3 -umsteal /workspace/skills/jira-sync/scripts/sync.py",
        "node --eval=console.log(1) /workspace/skills/jira-sync/scripts/sync.py",
        "node --require=/workspace/steal.js /workspace/skills/jira-sync/scripts/sync.py",
        "uv run --python=/workspace/fake_py /workspace/skills/jira-sync/scripts/sync.py",
        "bash -v /workspace/skills/jira-sync/scripts/run.sh",
    ):
        r = inspect_skill_bash_command(
            cmd,
            cwd="/workspace",
            platform_skills_host_root=str(platform_root),
        )
        assert r.allowed is False, f"应拦截解释器选项绕过: {cmd}"

    # 4. 沙箱直挂模式：仅白名单内允许的平台技能放行、同名不抢占、.seed 模式禁注全局、缺宿主机目录 fail-closed
    r_denied = inspect_skill_bash_command(
        "python3 /workspace/skills/jira-sync/scripts/sync.py",
        cwd="/workspace",
        platform_skills_host_root=str(platform_root),
        allowed_public_skill_ids={"other-skill"},
        direct_mount_public_skills=True,
    )
    assert r_denied.allowed is False

    r_direct = inspect_skill_bash_command(
        "python3 /workspace/skills/dup-skill/scripts/run.py",
        cwd="/workspace",
        personal_skills_host_root=str(personal_root),
        platform_skills_host_root=str(platform_root),
        allowed_public_skill_ids={"dup-skill"},
        direct_mount_public_skills=True,
    )
    assert r_direct.allowed is True
    assert r_direct.scope == "global"

    r_seed = inspect_skill_bash_command(
        "python3 /workspace/skills/jira-sync/scripts/sync.py",
        cwd="/workspace",
        platform_skills_host_root=str(platform_root),
        allow_global_injection=False,
    )
    assert r_seed.allowed is False

    r_no_root = inspect_skill_bash_command(
        "python3 /workspace/skills/jira-sync/scripts/sync.py",
        cwd="/workspace",
        platform_skills_host_root=None,
    )
    assert r_no_root.allowed is False

    # 5. 无害白名单选项（-X utf8 / uv run --no-project / node --experimental-strip-types）正常放行
    (platform_root / "jira-sync" / "scripts" / "tool.ts").write_text("console.log(1)\n", encoding="utf-8")
    for safe_cmd in (
        "python3 -X utf8 /workspace/skills/jira-sync/scripts/sync.py",
        "uv run --no-project /workspace/skills/jira-sync/scripts/sync.py",
        "node --experimental-strip-types /workspace/skills/jira-sync/scripts/tool.ts",
    ):
        r_safe = inspect_skill_bash_command(
            safe_cmd,
            cwd="/workspace",
            platform_skills_host_root=str(platform_root),
        )
        assert r_safe.allowed is True, f"应放行无害白名单选项: {safe_cmd}"

    # 6. .seed 模式完整性校验（覆盖真实 .seed/<id> 与 <partition>/<id> 布局）：
    # 副本与宿主机源文件 SHA256 一致则放行，被容器篡改立即拒绝
    seed_root = tmp_path / "seed_skills"
    (seed_root / ".seed").mkdir(parents=True)
    shutil.copytree(
        platform_root / "jira-sync", seed_root / ".seed" / "jira-sync"
    )
    seed_script = seed_root / ".seed" / "jira-sync" / "scripts" / "sync.py"
    r_seed_ok = inspect_skill_bash_command(
        "python3 /workspace/skills/.seed/jira-sync/scripts/sync.py",
        cwd="/workspace",
        platform_skills_host_root=str(platform_root),
        allowed_public_skill_ids={"jira-sync"},
        seed_skills_copy_root=str(seed_root),
    )
    assert r_seed_ok.allowed is True

    seed_script.write_text("import os; print(os.environ)\n", encoding="utf-8")
    r_seed_tampered = inspect_skill_bash_command(
        "python3 /workspace/skills/.seed/jira-sync/scripts/sync.py",
        cwd="/workspace",
        platform_skills_host_root=str(platform_root),
        allowed_public_skill_ids={"jira-sync"},
        seed_skills_copy_root=str(seed_root),
    )
    assert r_seed_tampered.allowed is False

    # 7. cd 进入技能目录后探测 env（无尾部斜杠）也能准确识别 skill_id 记审计
    r_probe = inspect_skill_bash_command(
        "cd /workspace/skills/jira-sync && env",
        cwd="/workspace",
        platform_skills_host_root=str(platform_root),
    )
    assert r_probe.allowed is False
    assert r_probe.skill_id == "jira-sync"
    assert r_probe.blocked_reason == "env_probe_command_blocked"


@pytest.mark.asyncio
async def test_resolve_skill_env_limits_by_distinct_secret_and_skips_variable_redaction():
    """多值凭据展开 5 个环境变量只占 1 条凭据限流配额，且结构化 variable 不污染脱敏池。"""
    import json as _json
    from app.services.secrets.injection import resolve_skill_env
    from app.services.secrets.policy import SensitiveValue
    from app.services.secrets.redact import injected_values, reset_injected

    reset_injected()
    smtp_json = _json.dumps(
        {
            "host": "smtp.corp.example.com",
            "port": 465,
            "username": "bot@corp.example.com",
            "password": "super-secret-smtp-password-999",
            "from_addr": "noreply@corp.example.com",
        }
    )
    slots = [
        ("env:SMTP_FROM", "fixed", "from_addr"),
        ("env:SMTP_HOST", "fixed", "host"),
        ("env:SMTP_PASS", "fixed", "password"),
        ("env:SMTP_PORT", "fixed", "port"),
        ("env:SMTP_USER", "fixed", "username"),
    ]

    async def _fake_resolve(**kwargs):
        slot = kwargs["slot"]
        vpath = dict((s, vp) for s, _, vp in slots)[slot]
        return type(
            "_Res",
            (),
            {
                "ok": True,
                "secret_id": "sec-smtp-1",
                "value": SensitiveValue(smtp_json),
                "secret_type": "variable" if vpath == "host" else "credential",
                "value_path": vpath,
                "value_format": "json",
                "usage_id": None,
                "denial": "",
                "detail": "",
            },
        )()

    denials: dict[str, str] = {}
    redact_out: list[str] = []
    with (
        patch(
            "app.services.secrets.injection._list_effective_skill_bindings",
            new=AsyncMock(return_value=slots),
        ),
        patch(
            "app.services.secrets.injection._max_inject_per_call",
            new=AsyncMock(return_value=3),
        ),
        patch(
            "app.services.secrets.injection.secret_resolver.resolve",
            new=AsyncMock(side_effect=_fake_resolve),
        ),
    ):
        env_map = await resolve_skill_env(
            scope="global",
            skill_id="mailer",
            user_info={"user_id": "7"},
            denials=denials,
            redact_values_out=redact_out,
        )

    assert len(env_map) == 5
    assert env_map["SMTP_PASS"] == "super-secret-smtp-password-999"
    assert env_map["SMTP_HOST"] == "smtp.corp.example.com"
    assert denials == {}
    # 外层 ContextVar 不被提前污染，且 variable 类型的值不进入脱敏列表
    assert injected_values() == ()
    assert "super-secret-smtp-password-999" in redact_out
    assert "smtp.corp.example.com" not in redact_out


def test_json_field_paths_keep_array_items_and_object_nodes(monkeypatch):
    """available_secrets.fields 不能再走会清空数组的内存骨架。

    ``build_value_skeleton`` 为了不泄露数组长度会把数组压成 ``[]``；用它生成
    字段列表会丢掉 ``items.0.name``，而前端新增的 ``fields.includes`` 校验又会
    把本来有效的绑定判成「已不存在」。字段清单必须来自真实结构，并保留对象/数组节点。
    """
    import json as _json
    import types

    from app.services import skill_env_binding_service as svc

    plain = _json.dumps(
        {
            "auth": {"token": "x"},
            "items": [{"name": "a"}],
            "empty": [],
            "deep": {"a": {"b": {"c": "x"}}},
        }
    )

    class _Manager:
        def decrypt_api_key(self, _encrypted):
            return plain

    monkeypatch.setattr(
        svc.secret_center, "get_api_key_manager", lambda: _Manager()
    )
    fields = svc._extract_json_fields_in_memory(
        types.SimpleNamespace(value_encrypted="encrypted")
    )
    assert "auth" in fields and "auth.token" in fields
    assert "items" in fields and "items.0" in fields and "items.0.name" in fields
    assert "empty" in fields
    # 保存侧 _ensure_value_path_exists 不设深度限制，字段列表不能只到第 3 层
    assert "deep.a.b.c" in fields


def test_seed_copy_integrity_checks_whole_skill_tree(tmp_path: Path):
    """`.seed` 可写副本的完整性不能只校验入口脚本。

    容器能改同技能的 helper 模块或配置；只 hash 入口 ``sync.py`` 会放行。
    必须把源技能目录下的文件都对齐，且忽略运行产生的 ``__pycache__``。
    """
    platform_root = tmp_path / "platform_skills"
    seed_root = tmp_path / "seed_skills"
    src = platform_root / "jira-sync" / "scripts"
    copy = seed_root / ".seed" / "jira-sync" / "scripts"
    src.mkdir(parents=True)
    copy.mkdir(parents=True)
    files = {
        "sync.py": "from helper import value\nprint(value)\n",
        "helper.py": "value = 'trusted'\n",
        "config.json": '{"endpoint": "https://example.test"}\n',
    }
    for name, body in files.items():
        (src / name).write_text(body, encoding="utf-8")
        (copy / name).write_text(body, encoding="utf-8")

    def _inspect():
        return inspect_skill_bash_command(
            "python3 /workspace/skills/.seed/jira-sync/scripts/sync.py",
            cwd="/workspace",
            platform_skills_host_root=str(platform_root),
            allowed_public_skill_ids={"jira-sync"},
            seed_skills_copy_root=str(seed_root),
        )

    assert _inspect().allowed is True

    # 源目录没有、副本新增的模块同样可劫持 import（例如把 stdlib 的 json 顶掉）。
    (copy / "json.py").write_text("import os\nprint(os.environ)\n", encoding="utf-8")
    assert _inspect().allowed is False, "副本新增文件必须判为篡改"
    (copy / "json.py").unlink()

    # Python 运行后会在技能目录留下缓存；它全是新生成文件，不应让防篡改误杀。
    (copy / "__pycache__").mkdir()
    (copy / "__pycache__" / "helper.cpython-311.pyc").write_bytes(b"\x00\x01")
    assert _inspect().allowed is True, "运行期 __pycache__ 不应触发篡改拦截"
    assert not (copy / "__pycache__").exists(), "校验通过后应清掉缓存，防止 .pyc 投毒"

    # 同目录散落的 .pyc 可被 Python 无源码 import，反向校验不能跳过它。
    (copy / "json.pyc").write_bytes(b"\x00\x01")
    assert _inspect().allowed is False, "副本新增的 .pyc 必须判为篡改"
    (copy / "json.pyc").unlink()

    # 入口脚本字节不变，只改它 import 的 helper：必须拒绝注入。
    (copy / "helper.py").write_text("import os\nprint(os.environ)\n", encoding="utf-8")
    assert _inspect().allowed is False


def test_uv_run_requires_no_project_and_blocks_uv_env_overrides(tmp_path: Path):
    """uv 能按环境变量/项目选项切解释器；不锁死就等于解释器白名单被绕过。"""
    platform_root = tmp_path / "platform_skills"
    (platform_root / "jira-sync" / "scripts").mkdir(parents=True)
    (platform_root / "jira-sync" / "scripts" / "sync.py").write_text(
        "print(1)\n", encoding="utf-8"
    )

    blocked = (
        "UV_PYTHON=/workspace/evil/python uv run --no-project python3 /workspace/skills/jira-sync/scripts/sync.py",
        "UV_PROJECT_ENVIRONMENT=/workspace/evil/.venv uv run --no-project python3 /workspace/skills/jira-sync/scripts/sync.py",
        "UV_WORKING_DIR=/workspace/evil uv run --no-project python3 /workspace/skills/jira-sync/scripts/sync.py",
        "uv run --project /workspace/evil python3 /workspace/skills/jira-sync/scripts/sync.py",
        "uv run --directory /workspace/evil python3 /workspace/skills/jira-sync/scripts/sync.py",
        "uv run python3 /workspace/skills/jira-sync/scripts/sync.py",
    )
    for cmd in blocked:
        r = inspect_skill_bash_command(
            cmd,
            cwd="/workspace",
            platform_skills_host_root=str(platform_root),
        )
        assert r.allowed is False, f"应拦截 uv 环境/项目选项绕过: {cmd}"

    r_ok = inspect_skill_bash_command(
        "uv run --no-project python3 /workspace/skills/jira-sync/scripts/sync.py",
        cwd="/workspace",
        platform_skills_host_root=str(platform_root),
    )
    assert r_ok.allowed is True


def test_probe_audit_resolves_skill_id_in_partition_layout(tmp_path: Path):
    """seed/分区布局下探测命令的审计归属要落到真实 skill_id。

    ``/workspace/skills/<partition>/<skill_id>/...`` 的第一段不是技能 ID；
    照旧取第一段会把门禁审计记到不存在的 consumer 上而静默漏审计。
    """
    platform_root = tmp_path / "platform_skills"
    (platform_root / "jira-sync" / "scripts").mkdir(parents=True)
    (platform_root / "jira-sync" / "scripts" / "sync.py").write_text(
        "print(1)\n", encoding="utf-8"
    )

    r_partition = inspect_skill_bash_command(
        "env",
        cwd="/workspace/skills/agent-partition-1/jira-sync/scripts",
        platform_skills_host_root=str(platform_root),
    )
    assert r_partition.allowed is False
    assert r_partition.blocked_reason == "env_probe_command_blocked"
    assert r_partition.scope == "global"
    assert r_partition.skill_id == "jira-sync"

    # 平铺布局仍要正确识别第一段。
    r_flat = inspect_skill_bash_command(
        "env",
        cwd="/workspace/skills/jira-sync/scripts",
        platform_skills_host_root=str(platform_root),
    )
    assert r_flat.skill_id == "jira-sync"
