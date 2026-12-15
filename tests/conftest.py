import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "samples"))
import make_samples  # noqa: E402


@pytest.fixture(scope="session")
def samples(tmp_path_factory):
    d = tmp_path_factory.mktemp("samples")
    stmt_rows = make_samples.bank_statement(d / "bank_statement.pdf", month=11, seed=1)
    stmt2_rows = make_samples.bank_statement(d / "bank_statement_2.pdf", month=12, seed=7, n=30)
    inv_items = make_samples.invoice(d / "invoice.pdf")
    make_samples.scanned(d / "scanned.pdf")
    return {
        "dir": d, "stmt_rows": stmt_rows, "stmt2_rows": stmt2_rows, "inv_items": inv_items,
        "wrapped_rows": make_samples.wrapped_statement(d / "wrapped_statement.pdf"),
        "po_items": make_samples.two_line_header(d / "two_line_header.pdf"),
        "plain_rows": make_samples.no_header(d / "no_header.pdf"),
        "scan_rows": make_samples.scanned_statement(d / "scanned_statement.pdf"),
        "enc_rows": make_samples.encrypted(d / "encrypted.pdf"),
    }


@pytest.fixture
def store(tmp_path):
    from pdfrows import TemplateStore
    return TemplateStore(tmp_path / "templates")


def pytest_collection_modifyitems(config, items):
    from pdfrows import ocr

    if ocr.available():
        return
    skip = pytest.mark.skip(reason="Tesseract is not installed")
    for item in items:
        if "ocr" in item.keywords:
            item.add_marker(skip)
