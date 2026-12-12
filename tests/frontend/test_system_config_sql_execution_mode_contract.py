import re
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
CONFIG_SCHEMA = Path(__file__).resolve().parents[2] / "frontend/src/constants/configSchema.ts"
SYSTEM_CONFIG = Path(__file__).resolve().parents[2] / "frontend/src/views/SystemConfig.vue"


def test_local_data_api_keeps_common_timeout_items_visible():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")

    assert "commonDataApiKeys" in source
    assert "data_api_timeout_seconds" in source
    assert "schema_api_timeout_seconds" in source
    assert "[modeItem, ...restItems.filter" in source


def test_remote_data_api_has_grouped_config_and_connection_test():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")

    # 三项成组由 configSchema.ts 的分区声明承载（一张分区卡片）
    schema = CONFIG_SCHEMA.read_text(encoding="utf-8")
    section_line = next(
        line for line in schema.splitlines()
        if "items:" in line and "'external_sql_api_url'" in line
    )
    ordered = re.findall(r"'([a-z0-9_]+)'", section_line.split("items:", 1)[1])
    for key in ("external_sql_api_key", "external_sql_data_source"):
        assert f"'{key}'" in section_line, f"{key} 应与 external_sql_api_url 同属一个分区"
    assert ordered.index("external_sql_api_url") < ordered.index("external_sql_api_key") \
        < ordered.index("external_sql_data_source"), f"远程 SQL 三件套顺序不对：{ordered}"
    assert "远程 SQL 执行配置" in CONFIG_SCHEMA.read_text(encoding="utf-8")
    assert "use_saved_external_sql_api_key" in source
    assert "仅测试连接，不会自动保存配置" in source
