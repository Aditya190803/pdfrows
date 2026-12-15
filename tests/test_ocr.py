import io

import pytest

import pdfrows
from pdfrows import NoTextError, ocr


def test_scanned_rejected_without_ocr(samples):
    with pytest.raises(NoTextError, match="Turn on OCR"):
        pdfrows.detect_table(samples["dir"] / "scanned_statement.pdf")


@pytest.mark.ocr
def test_scanned_statement_with_ocr(samples):
    t = pdfrows.detect_table(samples["dir"] / "scanned_statement.pdf", ocr=True)
    assert t.ocr_pages == [1]
    assert [c.label for c in t.columns] == ["Date", "Description", "Debit", "Credit", "Balance"]
    assert t.rows == [list(r) for r in samples["scan_rows"]]
    assert any("OCR" in w for w in t.warnings)


@pytest.mark.ocr
def test_ocr_is_deterministic(samples):
    path = samples["dir"] / "scanned_statement.pdf"
    assert pdfrows.detect_table(path, ocr=True).rows == pdfrows.detect_table(path, ocr=True).rows


@pytest.mark.ocr
def test_ocr_leaves_text_pages_alone(samples):
    t = pdfrows.detect_table(samples["dir"] / "invoice.pdf", ocr=True)
    assert t.ocr_pages == []
    assert t.rows == [list(r) for r in samples["inv_items"]]


def test_missing_tesseract_message(samples, monkeypatch):
    monkeypatch.setenv("PDFROWS_TESSERACT", "/nonexistent/tesseract")
    assert not ocr.available()
    with pytest.raises(pdfrows.ExtractionError, match="needs the Tesseract program"):
        pdfrows.detect_table(samples["dir"] / "scanned_statement.pdf", ocr=True)


def test_parse_tsv_scales_boxes():
    tsv = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
           "1\t1\t0\t0\t0\t0\t0\t0\t2480\t3508\t-1\t\n"
           "5\t1\t1\t1\t1\t1\t300\t600\t150\t30\t95.1\tHello\n"
           "5\t1\t1\t1\t1\t2\t500\t600\t150\t30\t12.0\t~\n")
    words = ocr.parse_tsv(tsv, scale=300 / 72)
    assert [w["text"] for w in words] == ["Hello"]
    assert words[0]["x0"] == pytest.approx(72.0) and words[0]["top"] == pytest.approx(144.0)


def test_render_scale_caps_huge_pages():
    a4 = ocr.render_scale(595, 842)
    assert a4 == pytest.approx(300 / 72)   # normal pages keep full resolution
    big = ocr.render_scale(14400, 14400)    # 200 x 200 inches, the PDF maximum
    assert (14400 * big) ** 2 <= ocr.MAX_PIXELS * 1.0001


def test_huge_page_renders_within_limit(tmp_path):
    from reportlab.pdfgen import canvas

    path = tmp_path / "huge.pdf"
    c = canvas.Canvas(str(path), pagesize=(14400, 14400))
    c.rect(10, 10, 100, 100, fill=1)
    c.showPage()
    c.save()
    png, scale = ocr._render(path.read_bytes(), 0, None, ocr.DPI)
    from PIL import Image

    w, h = Image.open(io.BytesIO(png)).size
    assert w * h <= ocr.MAX_PIXELS * 1.001
    assert scale == pytest.approx(ocr.render_scale(14400, 14400))
