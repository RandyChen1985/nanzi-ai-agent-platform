"""事件来源详情页：Markdown 导入/导出入口与密钥警告文案契约。"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.no_infrastructure

ROOT = Path(__file__).resolve().parents[2]
DETAIL = ROOT / "frontend/src/views/EventSourceDetail.vue"
API = ROOT / "frontend/src/api/eventIngress.ts"


def _read(path: Path) -> str:
    assert path.exists(), f"缺少文件：{path}"
    return path.read_text(encoding="utf-8")


def test_event_ingress_api_has_md_helpers():
    src = _read(API)
    assert "exportMarkdown" in src
    assert "previewImport" in src
    assert "applyImport" in src
    assert "/export.md" in src
    assert "/import/preview" in src
    assert "/import/apply" in src


def test_detail_has_export_import_entry_points():
    src = _read(DETAIL)
    assert "导出配置 Markdown" in src
    assert "导入配置 Markdown" in src
    assert "openExportMd" in src
    assert "openImportMd" in src
    assert "eventIngressApi.exportMarkdown" in src
    assert "eventIngressApi.previewImport" in src
    assert "eventIngressApi.applyImport" in src


def test_detail_export_secret_warning_copy():
    src = _read(DETAIL)
    assert "包含明文密钥（仅本机，勿提交 Git）" in src
    assert "此来源还没有映射草稿或已发布映射" in src
    assert "canExportMd" in src
    assert "exportIncludeSecret" in src
    assert "切勿提交仓库" in src or "勿提交" in src


def test_detail_import_draft_toast_copy():
    src = _read(DETAIL)
    assert "映射已入草稿，请试投后发布" in src
    # apply 必须以预览 document 为准，避免脏 MD 二次解析
    assert "document: importPreview.value.document" in src or "document: importPreview.value.document as" in src
    assert "use_ai: false" in src
    assert "importKeepEnabled" in src
    assert "保持当前启用状态" in src


def test_detail_uses_product_confirm_not_native_window():
    src = _read(DETAIL)
    assert "useConfirm" in src
    assert "window.confirm" not in src
    assert "确认应用 Markdown 配置" in src
