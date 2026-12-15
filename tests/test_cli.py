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
