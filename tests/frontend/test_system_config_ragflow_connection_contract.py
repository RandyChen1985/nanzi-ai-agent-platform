import re
from pathlib import Path

import pytest


pytestmark = pytest.mark.no_infrastructure
ROOT = Path(__file__).resolve().parents[2]
SYSTEM_CONFIG = ROOT / "frontend/src/views/SystemConfig.vue"
CONFIG_SCHEMA = ROOT / "frontend/src/constants/configSchema.ts"


def test_system_config_exposes_ragflow_connection_group_and_test_state():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")

    assert "ragflowConnectionTesting" in source
    assert "testRagflowMetadataConnection" in source
    assert "/api/portal/system/test-connection/ragflow_metadata" in source
    # 分区标题已迁到 configSchema.ts（分区卡片头），断言落在分区声明上
    assert "RAGFlow 连接配置" in CONFIG_SCHEMA.read_text(encoding="utf-8")
    assert "ragflow_api_url" in source
    assert "ragflow_api_key" in source
    assert "测试连接" in source
    assert "测试中..." in source
    assert "连接成功" in source
    assert "连接失败" in source


def test_system_config_ragflow_test_does_not_save_config_automatically():
    source = SYSTEM_CONFIG.read_text(encoding="utf-8")

    test_start = source.index("const testRagflowMetadataConnection")
    test_end = source.index("\nconst ", test_start + 1)
    test_source = source[test_start:test_end]

    assert "saveConfigs" not in test_source
    assert "use_saved_api_key" in test_source


def test_system_config_ragflow_rows_share_one_section_card():
    """地址与密钥要成组展示。

    旧实现用 `!-mt-4` / `!mt-0` 抵消父级间距把两行拼成一块；重做后分组由
    configSchema.ts 的分区声明承载（一张分区卡片），因此断言落到分区声明上。
    """
    schema = CONFIG_SCHEMA.read_text(encoding="utf-8")

    section_line = next(
        line for line in schema.splitlines()
        if "items:" in line and "'ragflow_api_url'" in line
    )
    ordered = re.findall(r"'([a-z0-9_]+)'", section_line.split("items:", 1)[1])
    assert "'ragflow_api_key'" in section_line, "RAGFlow 地址与密钥应同属一个分区"
    assert ordered.index("ragflow_api_url") < ordered.index("ragflow_api_key"), f"地址应在密钥之前：{ordered}"
