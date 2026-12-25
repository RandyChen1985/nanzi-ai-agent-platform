"""模型管理 › API Key 来源二选一（手动输入 / 从凭据选择）契约测试。

锁住面：
1. 数据列与两端迁移成对、可空、无外键、幂等；
2. 新增「model」凭据场景，并同时出现在两端凭据中心的场景清单；
3. 解析器是唯一读取入口（模型接口 / 运行时），凭据不可用不得回落手填 key；
4. 前端来源 tab、凭据选择器（过滤 / 空态 / 来源 URL）、切来源确认与列表徽标；
5. 管理端凭据中心能看到模型引用数（model_ref_count）。
"""

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "frontend/src/components/system/ModelRegistry.vue"
PICKER = ROOT / "frontend/src/components/secrets/CredentialPicker.vue"
MODEL_API = ROOT / "frontend/src/api/model.ts"
MODEL_CRED_UTIL = ROOT / "frontend/src/utils/modelCredentialSource.ts"
ADMIN_SECRET = ROOT / "frontend/src/views/AdminSecretCenter.vue"
SECRET_CENTER = ROOT / "frontend/src/views/SecretCenter.vue"
RESOLVER = ROOT / "app/services/ai/model_credential_resolver.py"
MODELS_ENDPOINT = ROOT / "app/api/portal/endpoints/models.py"
MYSQL_MIGRATION = ROOT / "db-prod/V239-add-ai-model-api-key-credential.sql"
PG_MIGRATION = ROOT / "db-prod-pg/V137-add-ai-model-api-key-credential.sql"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run_node(script: str) -> str:
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", script],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_source_pure_functions_run_in_node():
    output = _run_node("tests/frontend/model_credential_source.mjs")
    assert "model_credential_source: all assertions passed" in output


class TestSchemaAndMigration:
    def test_ai_model_has_nullable_credential_reference_without_foreign_key(self):
        from app.models.ai_model import AIModel

        column = AIModel.__table__.columns["api_key_credential_id"]
        assert column.nullable is True
        assert not column.foreign_keys

    def test_both_migrations_add_idempotent_nullable_column(self):
        mysql_sql = _text(MYSQL_MIGRATION)
        pg_sql = _text(PG_MIGRATION)
        for sql in (mysql_sql, pg_sql):
            assert "api_key_credential_id" in sql
            assert "ai_models" in sql
            assert "FOREIGN KEY" not in sql.upper()
            assert "REFERENCES" not in sql.upper()
            assert "NOT NULL" not in sql.split("api_key_credential_id")[1][:120].upper()

        # MySQL：普通 DDL（不写 PREPARE/EXECUTE 动态 SQL），重放安全由 apply_sql.py
        # 按语句粒度忽略 1060（列已存在）/ 1061（索引名已存在）保证。
        assert "PREPARE" not in mysql_sql.upper()
        assert "EXECUTE" not in mysql_sql.upper()
        assert "INFORMATION_SCHEMA" not in mysql_sql.upper()
        assert "1060" in mysql_sql and "1061" in mysql_sql
        assert "ALTER TABLE" in mysql_sql.upper()
        assert "CREATE INDEX" in mysql_sql.upper()
        # PG：原生 IF NOT EXISTS 的普通 DDL，可直接重复执行。
        assert "ADD COLUMN IF NOT EXISTS" in pg_sql.upper()
        assert "CREATE INDEX IF NOT EXISTS" in pg_sql.upper()

    def test_model_scene_constant_is_registered(self):
        from app.services.secrets.policy import ALL_SCENES, SCENE_MODEL

        assert SCENE_MODEL == "model"
        assert SCENE_MODEL in ALL_SCENES


class TestResolverIsSingleSourceOfTruth:
    def test_resolver_refuses_to_fall_back_to_manual_key(self):
        source = _text(RESOLVER)
        assert "api_key_credential_id" in source
        assert "ModelCredentialError" in source
        assert "return decrypt_model_api_key(getattr(model, \"api_key\", None))" in source
        # 凭据分支失败必须抛错（抛错后不会走到手工解密），并透传 target_url 校验 allowed_hosts
        assert "resolve_model_credential_value(" in source
        assert "host_allowed(" in source
        assert "has_credential_ref" in _text(ROOT / "app/schemas/ai_model.py")

    def test_model_endpoints_do_not_decrypt_ai_model_api_key_directly(self):
        source = _text(MODELS_ENDPOINT)
        assert "decrypt_model_api_key" not in source
        assert "resolve_model_api_key(" in source
        assert "resolve_model_credential_value(" in source
        assert "@router.get(\"/credential-options\")" in source

    def test_runtime_readers_use_the_resolver(self):
        for rel in (
            "app/services/ai/config.py",
            "app/core/llm/client.py",
            "app/services/ai/embedding_client.py",
            "app/services/ai/stt_service.py",
        ):
            source = _text(ROOT / rel)
            assert "decrypt_model_api_key(getattr(registered, \"api_key\", None))" not in source, rel
            assert "resolve_model_api_key" in source, rel

    def test_runtime_credential_error_is_surfaced_and_not_swallowed(self):
        config_source = _text(ROOT / "app/services/ai/config.py")
        assert 'credential_error: str | None = None' in config_source
        # getattr：测试里的 RuntimeModelInfo stub 可能没有这个新字段
        assert 'getattr(runtime_model_info, "credential_error", None)' in config_source
        assert "ModelCredentialError" in config_source
        embedding_source = _text(ROOT / "app/services/ai/embedding_client.py")
        assert "except (ModelRegistryError, ModelCredentialError):" in embedding_source
        stt_source = _text(ROOT / "app/services/ai/stt_service.py")
        assert "credential_error" in stt_source
        assert "语音模型引用的凭据不可用" in stt_source


class TestModelApiShape:
    def test_model_types_expose_credential_reference_and_meta(self):
        source = _text(MODEL_API)
        for field in (
            "api_key_credential_id",
            "api_key_credential_name",
            "api_key_credential_status",
            "api_key_credential_reason",
        ):
            assert field in source
        # 创建 / 更新 / 测试 / 发现都带得上引用 id
        assert source.count("api_key_credential_id") >= 5

    def test_response_never_returns_raw_api_key(self):
        from app.schemas.ai_model import AIModelResponse

        assert "api_key" not in AIModelResponse.model_fields
        assert "api_key_credential_id" in AIModelResponse.model_fields
        assert "api_key_credential_name" in AIModelResponse.model_fields


class TestPickerReuse:
    def test_picker_supports_custom_filter_empty_hint_and_endpoint(self):
        source = _text(PICKER)
        assert "itemFilter?: (item: CredentialPickerItem) => boolean" in source
        assert "emptyHint?: string" in source
        assert "pickerEndpoint?: string" in source
        assert "pickerParams?: Record<string, string | number | boolean | null | undefined>" in source
        assert "await axios.get(props.pickerEndpoint, { params: props.pickerParams })" in source
        # 过滤必须同时作用于 rows 与计数分母
        assert "mineSceneAll = computed" in source and "sharedSceneAll = computed" in source
        assert ".filter(passesItemFilter)" in source

    def test_model_registry_reuses_picker_with_model_scope_and_endpoint(self):
        source = _text(REGISTRY)
        assert 'import CredentialPicker from \'../secrets/CredentialPicker.vue\'' in source
        assert 'picker-endpoint="/api/portal/models/credential-options"' in source
        assert 'scene="model"' in source
        assert ':item-filter="isModelCredentialEligible"' in source
        assert 'empty-hint=' in source

    def test_model_registry_passes_target_context_and_ignores_stale_host_status(self):
        picker_source = _text(PICKER)
        registry_source = _text(REGISTRY)
        assert "watch(\n  () => props.pickerParams," in picker_source
        assert ":picker-params=\"modelCredentialTargetParams\"" in registry_source
        assert "const modelCredentialTargetParams = computed" in registry_source
        assert "credentialStatusContextKey" in registry_source
        assert "apiKeyCredentialNeedsRecheck" in registry_source
        assert "credentialStatusContextKey.value !== currentCredentialTargetKey.value" in registry_source
        assert "model_type: String(modelForm.value.type || '')" in registry_source
        assert "type: modelForm.value.type," in registry_source
        target_key_block = registry_source[
            registry_source.index("const currentCredentialTargetKey = computed"):
            registry_source.index("const credentialStatusContextKey = ref")
        ]
        assert "modelForm.value.type" in target_key_block


class TestRegistrySourceSwitch:
    def test_source_tabs_and_manual_controls_exist(self):
        source = _text(REGISTRY)
        assert 'role="tablist" aria-label="API Key 来源"' in source
        assert "setApiKeySource('manual')" in source
        assert "setApiKeySource('credential')" in source
        assert "apiKeySource === 'manual'" in source
        assert "apiKeySource === 'credential'" in source
        # 手动路径沿用原输入框，保证旧契约（v-model=apiKey）仍成立
        assert 'v-model="modelForm.api_key"' in source
        assert 'ref="apiKeyInputRef"' in source

    def test_source_is_restored_from_saved_model_and_defaults_to_manual(self):
        source = _text(REGISTRY)
        assert "apiKeySource.value = resolveApiKeySource(modelForm.value)" in source
        assert "apiKeySourceBeforeEdit.value = apiKeySource.value" in source
        assert "resolveApiKeySource" in _text(MODEL_CRED_UTIL)

    def test_save_payload_is_mutually_exclusive(self):
        source = _text(REGISTRY)
        assert "if (apiKeySource.value === 'credential') {" in source
        assert "payload.api_key_credential_id = apiKeyCredentialId.value" in source
        assert "payload.api_key = modelForm.value.api_key" in source
        assert "payload.api_key_credential_id = null" in source

    def test_changed_target_sends_explicit_empty_key_instead_of_deleting_it(self):
        source = _text(REGISTRY)
        assert "canReuseSavedApiKey.value" in source
        # 目标已变且原 Key 无法沿用：免 Key 供应商应显式清空旧 Key；必填 Key
        # 供应商则要省略字段，让后端继续按「目标已变、不能沿用旧 Key」拦停，
        # 而不是悄悄把旧 Key 清空后保存成功。
        assert (
            "if (payload.api_key === '' && (canReuseSavedApiKey.value || !editingId || providerRequiresApiKey.value))"
            in source
        )

    def test_clearing_manual_key_requires_confirmation(self):
        source = _text(REGISTRY)
        assert "showClearManualKeyConfirm" in source
        assert "清空原 API Key 并改用凭据？" in source
        assert "confirmClearManualKeySave" in source

    def test_invalid_credential_blocks_save_test_and_discover(self):
        source = _text(REGISTRY)
        assert "const ensureApiKeySourceReady = " in source
        assert "apiKeyCredentialInvalidReason" in source
        assert "所选凭据不可用：" in source
        assert "改为手动输入" in source

    def test_switching_back_to_manual_blocks_actions_until_new_key_entered(self):
        """凭据 → 手动：需要 Key 的编辑模型须填新 Key；免 Key 供应商可留空且不带 model_config_id。"""

        source = _text(REGISTRY)
        assert "const switchedFromCredentialToManual = computed(() => (" in source
        assert "const manualKeyRequiredAfterCredentialSwitch = computed(() => (" in source
        assert "providerRequiresApiKey.value" in source
        assert "switchedFromCredentialToManual.value ? undefined :" in source
        assert source.count("manualKeyRequiredAfterCredentialSwitch.value") >= 3

    def test_system_config_embed_shortcut_understands_credential_source(self):
        source = _text(ROOT / "frontend/src/views/SystemConfig.vue")
        helper = _text(ROOT / "frontend/src/utils/embedConfigSource.ts")
        assert "describeEmbedModelAuth" in source
        assert "所选模型引用的凭据不可用" in source
        assert "model.api_key_credential_id" in helper
        assert "api_key_credential_status === 'unavailable'" in helper
        assert "凭据已失效" in helper
        assert "引用凭据" in helper

    def test_list_shows_key_source_badge(self):
        source = _text(REGISTRY)
        assert "modelApiKeySourceLabel(m)" in source
        assert "modelApiKeySourceTitle(m)" in source
        assert "keySourceBadgeClass" in source

    def test_admin_secret_center_shows_model_reference_count(self):
        source = _text(ADMIN_SECRET)
        assert "model_ref_count" in source
        assert "模型引用" in source
        assert "正在引用它（API Key 来自凭据）" in source
        assert "disableTarget.model_ref_count" in source
        assert "(item.binding_count || item.model_ref_count)" in source
        # 场景标签与创建场景清单都要有
        assert "model: '模型管理'" in source
        assert "key: 'model'" in source

    def test_personal_secret_center_exposes_model_scene_label(self):
        source = _text(SECRET_CENTER)
        assert "key: 'model', label: '模型管理'" in source
