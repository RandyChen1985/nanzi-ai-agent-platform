from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.no_infrastructure


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_legacy_ppt_is_downloaded_not_read_as_text_in_chat_link_path():
    composable = _source("frontend/src/composables/chat/useWorkspaceCanvas.ts")
    # 判定实现已抽到零依赖模块 documentPreviewFormats.ts（workspaceFilePreview.ts 仅 re-export）
    preview = _source("frontend/src/utils/documentPreviewFormats.ts")

    # util 侧提供判定：仅在 OFFICE 但不在「Office 可预览」集合
    # （判定已从 DOCUMENT_VIEWER_EXTENSIONS 切到画布语义的 OFFICE_PREVIEW_EXTENSIONS：
    #  后者只含 Office 6 种，避免把 .md/.ts 等文本格式误判为下载或文档预览）
    assert "export function shouldDownloadInsteadOfPreview" in preview
    assert "OFFICE_EXTENSIONS.has(ext) && !OFFICE_PREVIEW_EXTENSIONS.has(ext)" in preview

    # 聊天链接路径必须用它拦截，且必须出现在文本兜底分支之前
    assert "shouldDownloadInsteadOfPreview(filename)" in composable
    # 文本兜底分支现在是「取字节 + 解码」（`const decoded = await axios`），锚点跟着更新；
    # 下载分支必须仍然排在它前面，否则 .ppt 会被当文本读进画布
    assert composable.index("shouldDownloadInsteadOfPreview(filename)") < composable.index(
        "const decoded = await axios"
    )


def test_canvas_copy_button_labels_documents_as_link():
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")

    # Office/PDF 复制的是链接，而不是「复制代码」
    assert "data?.type === 'image' || isDocumentPreview ? '复制链接' : '复制代码'" in canvas


def test_resolved_content_also_rewrites_document_urls():
    canvas = _source("frontend/src/components/embed/ChatCanvas.vue")

    assert "data.type === 'csv' || data.type === 'document'" in canvas
