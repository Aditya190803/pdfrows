"""Harder layouts and PDF edge cases."""
import io

import pytest

import pdfrows
from pdfrows import ExtractionError, NoTextError, PasswordError, Template


def test_wrapped_rows_are_joined(samples):
    t = pdfrows.detect_table(samples["dir"] / "wrapped_statement.pdf")
    assert [c.label for c in t.columns] == ["Date", "Details", "Paid out", "Paid in", "Balance"]
    assert t.rows == samples["wrapped_rows"]
    assert any("wrapped line" in w for w in t.warnings)
    # the footer under the table is not glued onto the last row
    assert "sample" not in t.rows[-1][1]


def test_wrapped_rows_can_be_kept_separate(samples):
    t = pdfrows.detect_table(samples["dir"] / "wrapped_statement.pdf", merge_wrapped=False)
    assert len(t.rows) == len(samples["wrapped_rows"])
    for got, exp in zip(t.rows, samples["wrapped_rows"]):
        assert got[0] == exp[0] and got[4] == exp[4] and exp[1].startswith(got[1])
    assert any(got != exp for got, exp in zip(t.rows, samples["wrapped_rows"]))
    assert not any("wrapped line" in w for w in t.warnings)


def test_two_line_header(samples):
    t = pdfrows.detect_table(samples["dir"] / "two_line_header.pdf")
    assert [c.label for c in t.columns] == ["Part No.", "Description", "Quantity", "Unit Price", "Line Total"]
    assert t.rows == [list(r) for r in samples["po_items"]]


def test_no_header_table_and_position_matching(samples, store):
    path = samples["dir"] / "no_header.pdf"
    t = pdfrows.detect_table(path)
    assert not t.has_header
    assert [c.label for c in t.columns] == ["Column 1", "Column 2", "Column 3", "Column 4"]
    assert t.rows == [list(r) for r in samples["plain_rows"]]
    store.save(Template.from_mapping("Meter", t, {"Day": 0, "Reading": 2}, types={"Reading": "number"}))
    r = pdfrows.extract(path, store=store)
    assert r.template.name == "Meter" and r.score == 1.0
    assert r.rows[0] == ["2026-10-01", "1007"]


def test_encrypted_pdf(samples):
    path = samples["dir"] / "encrypted.pdf"
    with pytest.raises(PasswordError, match="password-protected"):
        pdfrows.detect_table(path)
    with pytest.raises(PasswordError, match="wrong"):
        pdfrows.detect_table(path, password="nope")
    t = pdfrows.detect_table(path, password="secret")
    assert t.rows == [list(r) for r in samples["enc_rows"]]


def test_page_selection(samples):
    path = samples["dir"] / "bank_statement.pdf"
    full = pdfrows.detect_table(path)
    assert set(full.row_pages) == {1, 2}
    p2 = pdfrows.detect_table(path, pages="2")
    assert set(p2.row_pages) == {2}
    assert p2.rows == [r for r, p in zip(full.rows, full.row_pages) if p == 2]
    assert pdfrows.detect_table(path, pages="-1").rows == p2.rows
    assert pdfrows.detect_table(path, pages=[1, 2]).rows == full.rows
    for bad in ("3", "0", "2-1", "x"):
        with pytest.raises(ValueError):
            pdfrows.detect_table(path, pages=bad)


def test_parse_pages_rules():
    from pdfrows import parse_pages

    assert parse_pages(None, 5) == [0, 1, 2, 3, 4]
    assert parse_pages("1-3,5", 5) == [0, 1, 2, 4]
    assert parse_pages("-1", 5) == [4]
    assert parse_pages("-5", 5) == [0]
    assert parse_pages("-2--1", 5) == [3, 4]
    assert parse_pages("2-3,3,1", 5) == [0, 1, 2]
    assert parse_pages([1, -1], 5) == [0, 4]
    # A negative number past the first page is an error, not some other page.
    for bad in ("-6", "-10", "6", "0", "3-1", "1-6", [6], [-6], [0]):
        with pytest.raises(ValueError):
            parse_pages(bad, 5)


def test_parse_pages_huge_range_is_rejected_quickly():
    from pdfrows import parse_pages

    # Used to build a list of every number in the range before checking it.
    with pytest.raises(ValueError, match="does not exist"):
        parse_pages("1-999999999999", 5)
    with pytest.raises(ValueError, match="does not exist"):
        parse_pages("-999999999999--1", 5)


def test_page_limit(samples):
    with pytest.raises(ExtractionError, match="limit is 1"):
        pdfrows.detect_table(samples["dir"] / "bank_statement.pdf", max_pages=1)


def test_inputs_path_bytes_fileobj(samples):
    path = samples["dir"] / "invoice.pdf"
    data = path.read_bytes()
    a = pdfrows.detect_table(str(path)).rows
    assert pdfrows.detect_table(data).rows == a
    assert pdfrows.detect_table(io.BytesIO(data)).rows == a
    with open(path, "rb") as f:
        assert pdfrows.detect_table(f).rows == a


def test_damaged_pdf():
    with pytest.raises(ExtractionError, match="damaged"):
        pdfrows.detect_table(b"%PDF-1.7\n this is not really a pdf")


def test_truncated_pdf(samples):
    data = (samples["dir"] / "invoice.pdf").read_bytes()
    with pytest.raises(ExtractionError):
        pdfrows.detect_table(data[: len(data) // 3])


def test_single_column_text(tmp_path):
    from reportlab.pdfgen import canvas

    p = tmp_path / "letter.pdf"
    c = canvas.Canvas(str(p))
    for i, line in enumerate(["Dear customer,", "Thank you for your order.", "Regards"]):
        c.drawString(72, 700 - i * 16, line)
    c.save()
    with pytest.raises(ExtractionError, match="No table-like layout"):
        pdfrows.detect_table(p)


def test_blank_page_pdf(tmp_path):
    from reportlab.pdfgen import canvas

    p = tmp_path / "blank.pdf"
    c = canvas.Canvas(str(p))
    c.showPage()
    c.save()
    with pytest.raises(NoTextError, match="No selectable text"):
        pdfrows.detect_table(p)


def test_mixed_page_sizes(tmp_path):
    """Page 2 is printed on a smaller page at a smaller scale; columns still line up."""
    from reportlab.pdfgen import canvas

    p = tmp_path / "mixed.pdf"
    rows = [("01/01/2026", "Alpha item", "10.00"), ("02/01/2026", "Beta item", "20.00"),
            ("03/01/2026", "Gamma item", "30.00"), ("04/01/2026", "Delta item", "40.00")]
    c = canvas.Canvas(str(p), pagesize=(600, 800))
    for page, (w, scale) in enumerate([(600, 1.0), (450, 0.75)]):
        c.setPageSize((w, 800))
        c.setFont("Helvetica", 10 * scale)
        y = 760
        for x, t, right in [(40, "Date", False), (140, "Item", False), (400, "Amount", True)]:
            (c.drawRightString if right else c.drawString)(x * scale, y, t)
        for r in rows[page * 2: page * 2 + 2]:
            y -= 16 * scale
            c.drawString(40 * scale, y, r[0])
            c.drawString(140 * scale, y, r[1])
            c.drawRightString(400 * scale, y, r[2])
        c.showPage()
    c.save()
    t = pdfrows.detect_table(p)
    assert [c.label for c in t.columns] == ["Date", "Item", "Amount"]
    assert t.rows == [list(r) for r in rows]
