"""事件中心对接帮助：管理员面板 + 对外 Markdown 导出入口契约。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "frontend/src/utils/eventIntegrationGuide.ts"
DRAWER = ROOT / "frontend/src/components/events/EventCenterOpsHelpDrawer.vue"
EXPORT_MODAL = ROOT / "frontend/src/components/events/EventIntegrationGuideExportModal.vue"
SOURCES = ROOT / "frontend/src/views/EventSources.vue"
DETAIL = ROOT / "frontend/src/views/EventSourceDetail.vue"
READABLE = ROOT / "app/services/events/source_md_ai.py"


def _read(path: Path) -> str:
    assert path.exists(), f"缺少文件：{path}"
    return path.read_text(encoding="utf-8")


def test_integration_guide_builder_covers_ingest_and_outcome():
    src = _read(GUIDE)
    assert "buildGenericIntegrationMarkdown" in src
    assert "buildSourceIntegrationMarkdown" in src
    assert "SOURCE_SECRET_PLACEHOLDER" in src
    assert "/api/v1/events/in/" in src
    assert "/api/v1/events/" in src
    assert "不提供主动回调" in src or "不主动回调" in src
    assert "runs[].summary" in src
    assert "Authorization: Bearer" in src
    # 密钥不得以明文示例写入（占位符除外）
    assert "whsec_" not in src


def test_ops_help_drawer_and_export_modal_exist():
    drawer = _read(DRAWER)
    assert "平台操作帮助" in drawer
    assert "导出通用对接手册" in drawer
    assert "导出本源对接文档" in drawer
    assert "试投" in drawer
    assert "import-md" in drawer

    modal = _read(EXPORT_MODAL)
    assert "复制 Markdown" in modal
    assert "buildGenericIntegrationMarkdown" in modal
    assert "buildSourceIntegrationMarkdown" in modal
    assert "downloadIntegrationMarkdown" in modal


def test_workbench_wires_ops_help_and_generic_export():
    sources = _read(SOURCES)
    assert "EventCenterOpsHelpDrawer" in sources
    assert "EventIntegrationGuideExportModal" in sources
    assert "平台操作帮助" in sources
    assert "导出对接手册" in sources
    assert "openGenericGuideExport" in sources
    assert "showOpsHelp" in sources


def test_detail_wires_source_guide_and_ops_help():
    detail = _read(DETAIL)
    assert "EventCenterOpsHelpDrawer" in detail
    assert "EventIntegrationGuideExportModal" in detail
    assert "平台操作帮助" in detail
    assert "导出本源对接文档" in detail
    assert "openSourceGuideExport" in detail
    assert "integrationSourceContext" in detail
    # 配置 MD 与对接文档入口并存且分离
    assert "导出 MD" in detail
    assert "导入 MD" in detail


def test_readable_config_md_mentions_outcome_loop():
    body = _read(READABLE)
    assert "外部对接（查结局）" in body
    assert "不**主动回调" in body or "不主动回调" in body
    assert "导出本源对接文档" in body
