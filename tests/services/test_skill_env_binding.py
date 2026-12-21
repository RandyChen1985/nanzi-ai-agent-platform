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
            "app.services.secrets.injection.list_bound_slots",
            new=AsyncMock(return_value=["env:REPORT_NAME", "env:JIRA_TOKEN"]),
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
    assert "super-secret-token-9988" in injected_values()
    # 非敏感 variable 绝不被误脱敏
    assert "2026年Q4经营分析周报" not in redact_out
    assert "2026年Q4经营分析周报" not in injected_values()
    reset_injected()

