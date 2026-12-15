import pytest

import pdfrows
from pdfrows import NoTemplateMatch, NoTextError, Template


def test_statement_detected_exactly(samples):
    t = pdfrows.detect_table(samples["dir"] / "bank_statement.pdf")
    assert t.pages == 2
    assert [c.label for c in t.columns] == ["Date", "Description", "Debit", "Credit", "Balance"]
    # every generated row, in order, across both pages; repeated header and closing line excluded
    assert t.rows == [list(r) for r in samples["stmt_rows"]]


def test_invoice_ignores_header_block_and_totals(samples):
    t = pdfrows.detect_table(samples["dir"] / "invoice.pdf")
    assert [c.label for c in t.columns] == ["SKU", "Item", "Qty", "Unit Price", "Amount"]
    assert t.rows == [list(r) for r in samples["inv_items"]]


def test_scanned_pdf_rejected(samples):
    with pytest.raises(NoTextError, match="scanned or image-only"):
        pdfrows.detect_table(samples["dir"] / "scanned.pdf")


def test_not_a_pdf():
    with pytest.raises(pdfrows.ExtractionError, match="not a PDF"):
        pdfrows.detect_table(b"hello")


def test_field_order_skip_and_merge(samples):
    t = pdfrows.detect_table(samples["dir"] / "invoice.pdf")
    tpl = Template.from_mapping("inv", t, {"Amount": "Amount", "Item": ["SKU", "Item"], "Qty": 2})
    rows = tpl.apply(t)
    assert tpl.fields == ["Amount", "Item", "Qty"]
    assert rows[0] == ["50.00", "WID-100 Blue widget, large", "4"]


def test_template_learned_and_reused(samples, store):
    t = pdfrows.detect_table(samples["dir"] / "bank_statement.pdf")
    with pytest.raises(NoTemplateMatch):
        pdfrows.extract(samples["dir"] / "bank_statement.pdf", store=store)
    fields = {"Date": "Date", "Description": "Description", "Debit": "Debit", "Credit": "Credit", "Balance": "Balance"}
    store.save(Template.from_mapping("Example Bank", t, fields, required=["Date"]))

    r = pdfrows.extract(samples["dir"] / "bank_statement_2.pdf", store=store)
    assert r.template.name == "Example Bank" and r.score == 1.0
    assert r.fields == list(fields)
    assert r.rows == [list(x) for x in samples["stmt2_rows"]]
    assert store.get("Example Bank").times_used == 1
    # Different layout does not match the bank template
    with pytest.raises(NoTemplateMatch):
        pdfrows.extract(samples["dir"] / "invoice.pdf", store=store)


def test_required_drops_rows():
    rows = [["01/01", "x", "1"], ["", "Total", "9"]]
    out = pdfrows.apply_mapping(rows, ["D", "A"], ["D", None, "A"], required=["D"])
    assert out == [["01/01", "1"]]


def test_csv_quoting_and_injection():
    text = pdfrows.to_csv(["A", "B"], [["=SUM(A1)", "-12.50"], ["1,234.00", 'say "hi"']])
    lines = text.splitlines()
    assert lines[0] == "A,B"
    assert lines[1] == "'=SUM(A1),-12.50"
    assert lines[2] == '"1,234.00","say ""hi"""'
