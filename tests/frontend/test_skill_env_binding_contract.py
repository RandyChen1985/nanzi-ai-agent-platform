"""Skill 环境变量可视化绑定 + Bash 作用域自动注入前后端契约测试。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_mysql_and_pg_migrations_widen_consumer_id_consistently():
    mysql_sql = (ROOT / "db-prod/V238-widen-secret-consumer-id-for-skill.sql").read_text(encoding="utf-8")
    pg_sql = (ROOT / "db-prod-pg/V136-widen-secret-consumer-id-for-skill.sql").read_text(encoding="utf-8")
    model_src = (ROOT / "app/models/secret.py").read_text(encoding="utf-8")

    for table in ("sys_secret_bindings", "sys_secret_usage_logs"):
        assert table in mysql_sql
        assert table in pg_sql
    assert "VARCHAR(160)" in mysql_sql
    assert "VARCHAR(160)" in pg_sql
    assert "consumer_id = Column(String(160), nullable=False)" in model_src
    assert "consumer_id = Column(String(160), nullable=True)" in model_src


def test_backend_skill_env_binding_endpoints_and_lifecycle_cleanup():
    skills_api = (ROOT / "app/api/portal/endpoints/skills.py").read_text(encoding="utf-8")
    personal_api = (ROOT / "app/api/portal/endpoints/personal_skills.py").read_text(encoding="utf-8")
    rename_svc = (ROOT / "app/services/skill_rename_service.py").read_text(encoding="utf-8")
    workspace_src = (ROOT / "app/services/ai/runtime/agentscope/workspace.py").read_text(encoding="utf-8")

    assert '@router.get("/{skill_id}/env-bindings"' in skills_api
    assert '@router.put("/{skill_id}/env-bindings"' in skills_api
    assert 'strategy: str = "fixed"' in skills_api
    assert "rule: Optional[Dict[str, Any]] = None" in skills_api
    assert '@router.get("/{skill_id}/env-bindings"' in personal_api
    assert '@router.put("/{skill_id}/env-bindings"' in personal_api
    assert "is_global=False" in personal_api

    # 删除 / 下架 / 重命名必须同步清理或更新 sys_secret_bindings
    assert "remove_skill_secret_bindings" in rename_svc
    assert "rename_skill_secret_bindings" in rename_svc
    assert 'report["synced"]["secret_bindings"]' in rename_svc

    # Bash 包装器必须接入 Skill 单命令作用域注入与兜底清理
    assert "_prepare_skill_env" in workspace_src
    env_prepare_body = workspace_src.split(
        "async def _prepare_skill_env(", 1
    )[1].split("    async def _cleanup(", 1)[0]
    # 不能把外层 Bash 上下文 ctx（workdir/jti）被 AgentContext 覆盖掉
    assert "ctx = get_current_agent_context()" not in [
        line.strip() for line in env_prepare_body.splitlines()
    ]
    assert "agent_ctx = get_current_agent_context()" in env_prepare_body
    assert "write_skill_env_file(ctx.workdir, jti=ctx.jti" in env_prepare_body
    assert "wrap_command_with_skill_env" in workspace_src
    assert "remove_skill_env_file" in workspace_src

    # Review 加固红线：全局默认绑定严格限定系统管理员，env 写删走 safe_workdir_io + remove_ticket_file
    env_svc = (ROOT / "app/services/skill_env_binding_service.py").read_text(encoding="utf-8")
    bash_env = (ROOT / "app/services/secrets/skill_bash_env.py").read_text(encoding="utf-8")
    assert "SecretResolver._platform_flags()" in env_svc
    assert "policy_store" not in env_svc
    assert "can_edit_global and is_system_admin" in env_svc
    assert "write_private_file" in bash_env
    assert "remove_ticket_file" in bash_env


def test_frontend_wires_skill_env_bindings_panel_and_audit_jump():
    panel = (ROOT / "frontend/src/components/skill/SkillEnvBindingsPanel.vue").read_text(encoding="utf-8")
    audit = (ROOT / "frontend/src/components/skill/SkillCredentialAuditPanel.vue").read_text(encoding="utf-8")
    view = (ROOT / "frontend/src/views/SkillsManagement.vue").read_text(encoding="utf-8")

    assert "requestSeq" in panel
    assert "FORBIDDEN_VARS" in panel
    assert "importDetectedVars" in panel
    assert "editLayer" in panel
    assert "platform_allow_script" in panel
    # 四选一值来源（暂不绑定 / 固定凭据 / 按身份规则匹配 / 上下文属性）与多值凭据一键展开
    assert "SecretLocatorEditor" in panel
    assert "ruleSummary" in panel
    assert "BUILTIN_USER_VARIABLES" in panel
    assert "applyMultiExpand" in panel
    assert "暂不绑定（由用户自配/留空）" in panel
    assert "按身份规则匹配" in panel
    assert "上下文属性" in panel
    assert ':allow-model-choice="false"' in panel
    assert ':allow-fallback-fixed="false"' in panel
    assert ':z-index="9992"' in panel
    assert 'consumer-type="skill"' in panel
    # Review 加固红线：保存规则必关弹窗、复用公共敏感属性校验、多值展开不跨层串用、自定义属性不弹回、实质覆盖才划线
    assert "locatorOpen.value = false" in panel
    assert "isSensitiveUserVariableKey" in panel
    assert "extractUserVariableKey" in panel
    assert "hasEffectivePersonalOverride" in panel
    assert "multiValueSecrets.value.find(" in panel
    assert "onContextSelectChange" in panel
    assert "isSkillRuleSupported" in panel
    assert "isValidValuePath" in panel
    assert "batchUsedNames" in panel
    assert "未选凭据（保存后沿用全局默认）" in panel
    assert "payloadItems.length > MAX_SKILL_ENV_BINDINGS" in panel

    locator = (ROOT / "frontend/src/components/secrets/SecretLocatorEditor.vue").read_text(encoding="utf-8")
    assert "window.addEventListener('keydown', onKeydown, true)" in locator
    assert "e.stopPropagation()" in locator
    assert "e.defaultPrevented" in locator
    assert "if (props.argOptions.length > 0)" in locator
    assert "Array.isArray(props.rule.transforms)" in locator
    assert "!props.allowModelChoice && draft.value.on_miss === 'model'" in locator
    assert "取用字段路径格式不合法" in locator

    assert "bind-env" in audit
    assert "去环境变量绑定" in audit

    assert "SkillEnvBindingsPanel" in view
    assert "drawerEnvBindingsEndpoint" in view
    assert "/env-bindings" in view
    assert '@bind-env="openEnvBindingsFromAudit"' in view
    assert '@saved="handleEnvBindingsSaved"' in view
