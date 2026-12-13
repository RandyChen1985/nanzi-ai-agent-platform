import re
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
SYSTEM_CONFIG = ROOT / "frontend/src/views/SystemConfig.vue"
CONFIG_SCHEMA = ROOT / "frontend/src/constants/configSchema.ts"
EMBED_KEYS = ("embed_api_url", "embed_api_key", "embed_model_name", "embed_dimensions")


def _section_items(source: str, key: str) -> str:
    line = next((l for l in source.splitlines() if "items:" in l and f"'{key}'" in l), "")
    assert line, f"configSchema.ts 里没有分区声明 {key}"
    return line.split("items:", 1)[1]


def test_system_config_can_load_embed_from_model_registry():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")

    assert "loadEmbedConfigFromModel" in source
    assert "embeddingModelsForConfig" in source
    assert "加载配置" in source
    assert "从模型管理选择 Embedding" in source
    assert "selectedEmbedModelId" in source


def test_system_config_places_embed_test_below_optional_api_key():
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


def test_system_config_groups_embedding_mode_fields_with_context_hint():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")
    schema = CONFIG_SCHEMA.read_text(encoding="utf-8")

    hint = "向量模式配置"

    assert hint in source
    assert "用于会话记忆向量化以及 Redis 模式下元数据向量化" in source
    assert "item.key === 'embed_model_name'" in source
    assert "item.key === 'embed_dimensions'" in source
    url_block = source.index("item.key === 'embed_api_url'")
    key_block = source.index("item.key === 'embed_api_key'")
    model_block = source.index("item.key === 'embed_model_name'")
    dimensions_block = source.index("item.key === 'embed_dimensions'")
    assert url_block < key_block < model_block < dimensions_block
    assert source.index(hint) > url_block
    # 分组容器由 configSchema.ts 的分区声明承载；顺序同样锁在 schema 的 items 里
    # （只断言模板里类型分支的先后没有意义——渲染顺序现在由 schema 决定）
    ordered = re.findall(r"'([a-z0-9_]+)'", _section_items(schema, "embed_api_url"))
    embed_order = [k for k in ordered if k in EMBED_KEYS]
    assert embed_order == list(EMBED_KEYS), f"Embedding 分区顺序不对：{embed_order}"
