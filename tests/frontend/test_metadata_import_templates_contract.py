"""智能元数据导入：导入要求说明与模板下载契约。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "frontend/src/utils/metadataImportTemplates.ts"
WIZARD = ROOT / "frontend/src/components/metadata/SmartImportWizard.vue"


def _read(path: Path) -> str:
    assert path.exists(), f"缺少文件：{path}"
    return path.read_text(encoding="utf-8")


def test_import_templates_cover_requirements_sql_and_yaml():
    src = _read(TEMPLATES)
    assert "METADATA_IMPORT_REQUIREMENTS_MD" in src
    assert "METADATA_IMPORT_TEMPLATE_SQL" in src
    assert "METADATA_IMPORT_TEMPLATE_YAML" in src
    assert "CREATE TABLE" in src
    assert "physical_name" in src
    assert "downloadMetadataImportRequirements" in src
    assert "downloadMetadataImportPack" in src
    assert "自动分批" in src or "不宜过多" in src


def test_wizard_exposes_download_import_template_entry():
    src = _read(WIZARD)
    assert "downloadMetadataImport" in src
    assert "下载导入模板" in src
    assert "导入要求说明" in src
    assert "SQL DDL 模板" in src
    assert "YAML 结构模板" in src
    assert "一次下载全部" in src


def test_wizard_yaml_uses_deterministic_parse_copy():
    """标准 YAML 输入按钮为「解析导入」，不暗示必须走 AI。"""
    src = _read(WIZARD)
    assert "looksLikeStructuredMetadataYaml" in src
    assert "normalizeYamlInput" in src
    assert "isStructuredYamlInput" in src
    assert "解析导入" in src
    assert "开始智能识别" in src
    assert "analyzeActionLabel" in src
    assert "检测到标准元数据 YAML" in src
    assert "不调用大模型" in src
    # 成功提示以后端 _parse_mode 为准，避免前端误判 yamlMode 却实际走了 AI
    assert "_parse_mode === 'yaml_deterministic'" in src
    assert "未调用模型" in src
    assert "\\uFEFF" in src or "uFEFF" in src


def test_api_analyze_ddl_supports_force_ai():
    api = _read(ROOT / "frontend/src/api/metadata.ts")
    assert "forceAi" in api
    assert "force_ai" in api
