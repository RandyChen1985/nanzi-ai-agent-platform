"""系统配置 › AI 能力 › Embedding 向量「来源二选一（模型管理 / 手动填写）」方案 A 契约测试。"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SYSTEM_CONFIG = ROOT / "frontend/src/views/SystemConfig.vue"
CONFIG_SCHEMA = ROOT / "frontend/src/constants/configSchema.ts"
MYSQL_MIGRATION = ROOT / "db-prod/V240-add-embed-source-config.sql"
PG_MIGRATION = ROOT / "db-prod-pg/V138-add-embed-source-config.sql"
EMBED_KEYS = ("embed_api_url", "embed_api_key", "embed_model_name", "embed_dimensions")


def _section_items(source: str, key: str) -> str:
    line = next((l for l in source.splitlines() if "items:" in l and f"'{key}'" in l), "")
    assert line, f"configSchema.ts 里没有分区声明 {key}"
    return line.split("items:", 1)[1]


@pytest.mark.skipif(shutil.which("node") is None, reason="需要 node 才能执行纯函数行为测试")
def test_embed_config_source_helpers_behaviour_via_node():
    proc = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", "tests/frontend/embed_config_source.mjs"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "embed_config_source: all assertions passed" in proc.stdout


def test_system_config_uses_exclusive_two_way_embed_source_switcher():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")
    schema = CONFIG_SCHEMA.read_text(encoding="utf-8")

    # 方案 A：分区头部二选一分段器（从模型管理选择 / 手动填写）
    assert 'aria-label="Embedding 配置来源"' in source
    assert "switchEmbedSource('registry')" in source
    assert "switchEmbedSource('manual')" in source
    assert "从模型管理选择" in source
    assert "手动填写" in source
    assert "onSelectEmbedRegistryModel" in source
    assert "selectedEmbedModelId" in source
    assert "embeddingModelsForConfig" in source
    # 模型管理模式下隐藏手动三行，只渲染模型选择行 + 只读摘要卡
    assert "EMBED_MANUAL_ONLY_KEYS.has(item.key)" in source
    assert "去模型管理编辑" in source
    assert "所选模型引用的凭据不可用" in source
    # embed_source 登记在隐藏键集合中，不单独占行也不掉进未归类参数
    assert "'embed_source'" in schema
    assert "EMBED_SOURCE_CONFIG_KEY" in source
    # 审阅抽屉人话翻译、单行撤销联动与搜索兜底定位
    assert "if (item.key === EMBED_SOURCE_CONFIG_KEY)" in source
    assert "if (key === EMBED_SOURCE_CONFIG_KEY || EMBED_MANUAL_ONLY_KEYS.has(key))" in source
    assert "el = document.getElementById('config-item-embed_model_name')" in source


def test_system_config_places_embed_test_below_optional_api_key_with_dimension_adopt():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")

    key_block = source.index("item.key === 'embed_api_key'")
    test_button = source.index('@click="testGlobalEmbed"')
    secret_branch = source.index("item.is_secret")
    assert "item.is_secret && item.key !== 'embed_api_key'" in source
    assert "item.key === 'embed_dimensions'" in source
    assert secret_branch < key_block
    assert test_button > source.index("item.key === 'embed_dimensions'")
    assert "API Key 可留空" in source
    assert source.count('@click="testGlobalEmbed"') == 1
    # 测试连接按来源透传参数，存量隐式态保留 embed_source='' 兼容回退，并支持实测维度一键采用
    assert "embed_source: 'registry'" in source
    assert "embed_source: 'manual'" in source
    assert "isLegacyImplicitEmbedSource" in source
    assert "shouldPersistEmbedSourceOnSave" in source
    assert "adoptMeasuredEmbedDimensions" in source
    assert "EMBED_DIMENSION_PRESETS" in source


def test_system_config_embed_test_result_is_invalidated_by_connection_changes():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")
    assert "const embedTestConnectionSignature = computed" in source
    assert "watch(embedTestConnectionSignature" in source
    assert "let embedTestRequestSeq = 0" in source
    assert "embedTestRequestSeq += 1" in source
    assert "if (requestSeq !== embedTestRequestSeq || requestSignature !== embedTestConnectionSignature.value) return" in source
    assert "const embeddingModelsLoadError = ref('')" in source
    assert "const embeddingModelsLoading = ref(false)" in source
    assert "const legacyEmbedConnectionEdited = computed" in source
    assert "provider: selectedEmbedModel.value.provider || ''" in source
    assert "type: selectedEmbedModel.value.type || ''" in source
    # 点已激活来源 tab 也意味着用户明确确认了 legacy 来源，不能因为 source 相同就 early-return。
    assert "if (!normalizeStoredEmbedSource(originalConfigs.value[EMBED_SOURCE_CONFIG_KEY]) && !embedSourceTouched.value)" in source


def test_embed_source_cannot_be_confirmed_from_legacy_before_models_load():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")
    assert "const embedSourceUnresolved = computed" in source
    assert "if (next === 'registry' && embedSourceUnresolved.value)" in source
    assert ':disabled="!canSave || embedSourceUnresolved"' in source
    reset_block = source[source.index("const resetSingleConfigItem"):source.index("const metadataProvider")]
    assert "if (key === EMBED_SOURCE_CONFIG_KEY) embedSourceTouched.value = false" in reset_block


def test_confirming_legacy_registry_syncs_selected_model_id_before_save():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")
    switch_block = source[source.index("const switchEmbedSource"):source.index("const adoptMeasuredEmbedDimensions")]
    same_tab_block = switch_block[:switch_block.index("const sourceItem = findConfigItemByKey(EMBED_SOURCE_CONFIG_KEY)\n  const urlItem")]
    assert "if (next === 'registry' && selectedEmbedModel.value)" in same_tab_block
    assert "applyEmbedRegistryModelToConfig(selectedEmbedModel.value)" in same_tab_block
    save_block = source[source.index("const saveConfigs = async () =>"):source.index("const changedConfigsList = computed")]
    assert "applyEmbedRegistryModelToConfig(model)" in save_block


def test_switching_from_manual_to_registry_prefers_current_model_name():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")
    block = source[source.index("if (next === 'registry')"):source.index("embedSource.value = 'manual'")]
    assert block.index("matchRegisteredEmbedModel(embeddingModelsForConfig.value, nameItem?.value)") < block.index(
        "embeddingModelsForConfig.value.find((m) => m.id === selectedEmbedModelId.value)"
    )


def test_system_config_preserves_embedding_schema_order_and_migrations():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")
    schema = CONFIG_SCHEMA.read_text(encoding="utf-8")

    url_block = source.index("item.key === 'embed_api_url'")
    key_block = source.index("item.key === 'embed_api_key'")
    model_block = source.index("item.key === 'embed_model_name'")
    dimensions_block = source.index("item.key === 'embed_dimensions'")
    assert url_block < key_block < model_block < dimensions_block

    ordered = re.findall(r"'([a-z0-9_]+)'", _section_items(schema, "embed_api_url"))
    embed_order = [k for k in ordered if k in EMBED_KEYS]
    assert embed_order == list(EMBED_KEYS), f"Embedding 分区顺序不对：{embed_order}"

    # 双库幂等迁移 SQL 成对存在
    mysql_sql = MYSQL_MIGRATION.read_text(encoding="utf-8")
    pg_sql = PG_MIGRATION.read_text(encoding="utf-8")
    assert "INSERT IGNORE INTO `system_configs`" in mysql_sql
    assert "'embed_source'" in mysql_sql
    assert 'ON CONFLICT ("key") DO NOTHING' in pg_sql
    assert "'embed_source'" in pg_sql
