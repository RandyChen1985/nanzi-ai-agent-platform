"""PDF 首页渲染为 PNG。"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from typing import Optional

logger = logging.getLogger(__name__)


class PdfRenderError(RuntimeError):
    """无法渲染 PDF 首页。"""


def render_pdf_first_page_to_png(pdf_path: str, dest_png_path: str) -> None:
    if not os.path.isfile(pdf_path):
        raise PdfRenderError(f"PDF 不存在: {pdf_path}")
    os.makedirs(os.path.dirname(os.path.abspath(dest_png_path)) or ".", exist_ok=True)

    if _try_pypdfium2(pdf_path, dest_png_path):
        return
    if _try_pdftoppm(pdf_path, dest_png_path):
        return
    raise PdfRenderError(
        "当前环境无法渲染 PDF 首页，请改传图片或安装 pypdfium2 / poppler(pdftoppm)"
    )


def _try_pypdfium2(pdf_path: str, dest_png_path: str) -> bool:
    try:
        import pypdfium2 as pdfium  # type: ignore
    except Exception:
        return False
    try:
        import PIL  # noqa: F401  # to_pil() 硬依赖
    except Exception as exc:
        logger.warning("pypdfium2 已安装但缺少 Pillow，无法 to_pil 落盘 PNG: %s", exc)
        return False
    try:
        doc = pdfium.PdfDocument(pdf_path)
        if len(doc) < 1:
            raise PdfRenderError("PDF 无页面")
        page = doc[0]
        bitmap = page.render(scale=2)
        pil_image = bitmap.to_pil()
        pil_image.save(dest_png_path, format="PNG")
        return True
    except PdfRenderError:
        raise
    except Exception as exc:
        logger.warning("pypdfium2 render failed: %s", exc)
        return False


def _try_pdftoppm(pdf_path: str, dest_png_path: str) -> bool:
    binary = shutil.which("pdftoppm")
    if not binary:
        return False
    prefix = dest_png_path[:-4] if dest_png_path.lower().endswith(".png") else dest_png_path
    try:
        subprocess.run(
            [binary, "-f", "1", "-l", "1", "-png", "-singlefile", pdf_path, prefix],
            check=True,
            capture_output=True,
            timeout=60,
        )
        produced = prefix + ".png"
        if produced != dest_png_path and os.path.isfile(produced):
            os.replace(produced, dest_png_path)
        return os.path.isfile(dest_png_path)
    except Exception as exc:
        logger.warning("pdftoppm render failed: %s", exc)
        return False
