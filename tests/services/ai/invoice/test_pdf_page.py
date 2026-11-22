import pytest

pytestmark = pytest.mark.no_infrastructure


def test_missing_renderer_raises(monkeypatch, tmp_path):
    import sys

    monkeypatch.setitem(sys.modules, "pypdfium2", None)
    monkeypatch.setattr(
        "app.services.ai.invoice.pdf_page.shutil.which",
        lambda _name: None,
    )
    from app.services.ai.invoice.pdf_page import PdfRenderError, render_pdf_first_page_to_png

    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4 minimal")
    with pytest.raises(PdfRenderError):
        render_pdf_first_page_to_png(str(pdf), str(tmp_path / "out.png"))
