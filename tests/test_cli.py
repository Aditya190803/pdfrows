import csv
import io

from pdfrows.cli import main


def test_cli_teach_then_auto(samples, tmp_path, capsys):
    st = ["--store", str(tmp_path / "t")]
    d = samples["dir"]
    assert main(st + ["extract", str(d / "bank_statement.pdf")]) == 3  # nothing learned yet
    capsys.readouterr()
    out = tmp_path / "a.csv"
    assert main(st + ["extract", str(d / "bank_statement.pdf"), "-m", "Date=Date,Description=Description",
                      "-m", "Balance=Balance", "--require", "Date", "--save", "Bank", "-o", str(out)]) == 0
    rows = list(csv.reader(out.open(encoding="utf-8")))
    assert rows[0] == ["Date", "Description", "Balance"] and len(rows) == 46

    capsys.readouterr()
    assert main(st + ["extract", str(d / "bank_statement_2.pdf")]) == 0
    got = list(csv.reader(io.StringIO(capsys.readouterr().out)))
    assert got[0] == ["Date", "Description", "Balance"]
    assert got[1] == [samples["stmt2_rows"][0][i] for i in (0, 1, 4)]


def test_cli_scanned(samples, capsys):
    assert main(["inspect", str(samples["dir"] / "scanned.pdf")]) == 4
    assert "image-only" in capsys.readouterr().err


import json  # noqa: E402

import pytest  # noqa: E402

from pdfrows import ocr  # noqa: E402


def _teach(st, d, tmp_path):
    out = tmp_path / "t.csv"
    assert main(st + ["extract", str(d / "bank_statement.pdf"), "-m", "Date=Date,Description=Description",
                      "-m", "Amount=Debit+Credit", "-m", "Balance=Balance", "--require", "Date",
                      "--type", "Date=date:dmy", "--type", "Balance=number", "--save", "Bank", "-o", str(out)]) == 0
    return list(csv.reader(out.open(encoding="utf-8")))


def test_cli_types_merge_and_save(samples, tmp_path, capsys):
    rows = _teach(["--store", str(tmp_path / "s")], samples["dir"], tmp_path)
    first = samples["stmt_rows"][0]
    assert rows[0] == ["Date", "Description", "Amount", "Balance"]
    assert rows[1] == ["2026-11-01", first[1], first[2] or first[3], first[4].replace(",", "")]


def test_cli_batch_folder_with_source_column(samples, tmp_path, capsys):
    st = ["--store", str(tmp_path / "s")]
    _teach(st, samples["dir"], tmp_path)
    folder = tmp_path / "in"
    folder.mkdir()
    for n in ("bank_statement.pdf", "bank_statement_2.pdf", "invoice.pdf"):
        (folder / n).write_bytes((samples["dir"] / n).read_bytes())
    out = tmp_path / "all.csv"
    capsys.readouterr()
    code = main(st + ["extract", str(folder), "--source-column", "File", "-o", str(out)])
    err = capsys.readouterr().err
    assert code == 3   # invoice.pdf has no template; the others are still written
    assert "invoice.pdf: no saved template" in err
    rows = list(csv.reader(out.open(encoding="utf-8")))
    assert rows[0] == ["File", "Date", "Description", "Amount", "Balance"]
    assert len(rows) == 1 + 45 + 30
    assert {r[0] for r in rows[1:]} == {"bank_statement.pdf", "bank_statement_2.pdf"}


@pytest.mark.parametrize("fmt", ["json", "jsonl", "tsv"])
def test_cli_formats(samples, tmp_path, capsys, fmt):
    capsys.readouterr()
    assert main(["--store", str(tmp_path), "extract", str(samples["dir"] / "invoice.pdf"),
                 "-m", "Item=Item,Amount=Amount", "--format", fmt]) == 0
    out = capsys.readouterr().out
    if fmt == "json":
        assert json.loads(out)[0] == {"Item": "Blue widget, large", "Amount": "50.00"}
    elif fmt == "jsonl":
        assert json.loads(out.splitlines()[1]) == {"Item": "Red widget, small", "Amount": "32.50"}
    else:
        assert out.splitlines()[:2] == ["Item\tAmount", "Blue widget, large\t50.00"]


def test_cli_bom(samples, tmp_path):
    out = tmp_path / "b.csv"
    main(["--store", str(tmp_path), "extract", str(samples["dir"] / "invoice.pdf"), "-m", "Item=Item",
          "--bom", "-o", str(out)])
    assert out.read_bytes().startswith(b"\xef\xbb\xbfItem\r\n")


def test_cli_password_and_pages(samples, tmp_path, capsys, monkeypatch):
    enc = str(samples["dir"] / "encrypted.pdf")
    assert main(["inspect", enc]) == 5
    assert "password" in capsys.readouterr().err
    assert main(["inspect", enc, "--password", "secret", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["rows"]) == len(samples["enc_rows"])
    monkeypatch.setenv("PDFROWS_PASSWORD", "secret")
    assert main(["inspect", enc]) == 0
    capsys.readouterr()
    assert main(["inspect", str(samples["dir"] / "bank_statement.pdf"), "--pages", "9"]) == 1
    assert "does not exist" in capsys.readouterr().err


@pytest.mark.skipif(not ocr.available(), reason="Tesseract is not installed")
def test_cli_ocr(samples, capsys):
    path = str(samples["dir"] / "scanned_statement.pdf")
    assert main(["inspect", path]) == 4
    assert "OCR" in capsys.readouterr().err
    assert main(["inspect", path, "--ocr", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["ocr_pages"] == [1]


def test_cli_templates_commands(samples, tmp_path, capsys):
    st = ["--store", str(tmp_path / "s")]
    _teach(st, samples["dir"], tmp_path)
    capsys.readouterr()
    assert main(st + ["templates", "list"]) == 0
    assert "Bank\tfields: Date, Description, Amount, Balance" in capsys.readouterr().out
    assert main(st + ["templates", "show", "Bank"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["types"] == {"Date": "date:dmy", "Balance": "number"} and shown["format"] == 2
    exported = tmp_path / "bank.json"
    assert main(st + ["templates", "export", "Bank", str(exported)]) == 0
    other = ["--store", str(tmp_path / "other")]
    assert main(other + ["templates", "import", str(exported)]) == 0
    capsys.readouterr()
    assert main(other + ["extract", str(samples["dir"] / "bank_statement_2.pdf")]) == 0
    assert capsys.readouterr().out.startswith("Date,Description,Amount,Balance\r\n2026-12-01,")
    assert main(st + ["templates", "delete", "Bank"]) == 0
    assert main(st + ["templates", "delete", "Bank"]) == 1


def test_cli_usage_errors(samples, tmp_path, capsys):
    pdf = str(samples["dir"] / "invoice.pdf")
    assert main(["--store", str(tmp_path), "extract", pdf, "--save", "X"]) == 2
    assert main(["--store", str(tmp_path), "extract", pdf, "-m", "Item"]) == 2
    assert main(["--store", str(tmp_path), "extract", pdf, "-m", "Item=Nope"]) == 1
    assert "No detected column named 'Nope'" in capsys.readouterr().err
    assert main(["--store", str(tmp_path), "extract", pdf, "-m", "Item=Item", "--type", "Item=money"]) == 2
    assert main(["--store", str(tmp_path), "extract", pdf, "-t", "missing"]) == 2
    assert main(["inspect", str(tmp_path / "nope.pdf")]) == 1


def test_cli_check(capsys):
    assert main(["check"]) == 0
    out = capsys.readouterr().out
    assert "pdfplumber" in out and "OCR (Tesseract)" in out
