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
    return {"dir": d, "stmt_rows": stmt_rows, "stmt2_rows": stmt2_rows, "inv_items": inv_items}


@pytest.fixture
def store(tmp_path):
    from pdfrows import TemplateStore
    return TemplateStore(tmp_path / "templates")
