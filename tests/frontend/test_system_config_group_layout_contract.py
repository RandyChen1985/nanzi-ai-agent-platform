import re
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
SYSTEM_CONFIG = ROOT / "frontend/src/views/SystemConfig.vue"
CONFIG_SCHEMA = ROOT / "frontend/src/constants/configSchema.ts"

EMBED_KEYS = ("embed_api_url", "embed_api_key", "embed_model_name", "embed_dimensions")


def _section_items(schema: str, key: str) -> list[str]:
    """取声明了该键的那个分区的 items 顺序。"""
    line = next(
        (l for l in schema.splitlines() if "items:" in l and f"'{key}'" in l),
        "",
    )
    assert line, f"configSchema.ts 里没有分区声明 {key}"
    return re.findall(r"'([a-z0-9_]+)'", line.split("items:", 1)[1])


def test_embedding_config_rows_form_one_continuous_group():
    """Embedding 四字段要拼成一个视觉组，且顺序是 URL → Key → 模型 → 维度。

    重做前：靠 `embed-config-group rounded-t-xl / border-x / !mt-0` 逐行拼边界；
    重做后：由 configSchema.ts 的分区声明承载，页面按分区渲染成一张卡。
    因此这里锁两件事——① 四字段在同一分区的同一行声明里、且顺序正确；
    ② 页面确实是「分区 → 行」两层渲染（而不是又退回逐行特判）。
    """
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")
    schema = CONFIG_SCHEMA.read_text(encoding="utf-8")

    items = _section_items(schema, "embed_api_url")
    assert set(EMBED_KEYS).issubset(set(items)), items
    positions = [items.index(key) for key in EMBED_KEYS]
    assert positions == sorted(positions), f"Embedding 四字段顺序被打乱：{items}"

    # 页面按「分区 → 行」渲染
    assert 'v-for="cfgSection in activeSectionsToRender"' in source
    assert 'v-for="item in cfgSection.items"' in source
    assert "{{ cfgSection.title }}" in source
    assert "data-config-section" in source

    # 旧的浅靛蓝分组样式不许回来
    assert "embed-config-group bg-indigo-50/30 rounded-lg" not in source
