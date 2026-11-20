"""智能导入 analyzeDDL 超时契约：多表 YAML 切批后不可被 axios 默认 60s 掐断。"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]


def test_analyze_ddl_uses_extended_timeout():
    api = (ROOT / "frontend/src/api/metadata.ts").read_text(encoding="utf-8")

    assert "analyzeDDL" in api
    idx = api.index("analyzeDDL")
    snippet = api[idx : idx + 500]
    assert "tables/import" in snippet
    assert "timeout: 300000" in snippet


def test_import_requirements_mention_auto_batching():
    templates = (
        ROOT / "frontend/src/utils/metadataImportTemplates.ts"
    ).read_text(encoding="utf-8")
    assert "自动分批" in templates
