import pytest

import pdfrows
from pdfrows import Template, check_type, convert


@pytest.mark.parametrize("value,spec,expected", [
    ("$1,234.50", "number", "1234.50"),
    ("(12.00)", "number", "-12.00"),
    ("45.10 DR", "number", "-45.10"),
    ("45.10 CR", "number", "45.10"),
    ("45.10-", "number", "-45.10"),
    ("−7.5", "number", "-7.5"),
    ("1,234", "number", "1234"),
    ("1.234,56", "number", "1234.56"),
    ("12,5", "number", "12.5"),
    ("1 234,56", "number:eu", "1234.56"),
    ("1.234", "number:eu", "1234"),
    ("1,234", "number:us", "1234"),
    ("INR 2,00,000.00", "number", "200000.00"),
    ("Rs. 500", "number", "500"),
    ("€ 12", "number", "12"),
    ("12 %", "number", "12"),
    ("-0.00", "number", "0.00"),
    ("abc", "number", "abc"),
    ("1.2.3,4,5", "number", "1.2.3,4,5"),
    ("03/11/2026", "date:dmy", "2026-11-03"),
    ("3 Nov 2026", "date:dmy", "2026-11-03"),
    ("03-Nov-26", "date:dmy", "2026-11-03"),
    ("Nov 3, 2026", "date:mdy", "2026-11-03"),
    ("11/03/26", "date:mdy", "2026-11-03"),
    ("2026-11-03", "date:ymd", "2026-11-03"),
    ("Mon 03 Nov 2026", "date:dmy", "2026-11-03"),
    ("3rd of November 2026", "date:dmy", "2026-11-03"),
    ("31/02/2026", "date:dmy", "31/02/2026"),
    ("03.11.2026", "date:%d.%m.%Y", "2026-11-03"),
    ("12 Nov", "date:dmy", "12 Nov"),
    ("", "number", ""),
    ("anything", "text", "anything"),
])
def test_convert(value, spec, expected):
    assert convert(value, spec) == expected


def test_check_type():
    assert check_type("Number") == "number"
    assert check_type("date:%Y%m%d") == "date:%Y%m%d"
    with pytest.raises(ValueError):
        check_type("money")


def test_types_in_template(samples, store):
    t = pdfrows.detect_table(samples["dir"] / "bank_statement.pdf")
    tpl = Template.from_mapping("Bank", t, {"Date": "Date", "Out": "Debit", "Balance": "Balance"},
                                required=["Date"], types={"Date": "date:dmy", "Out": "number", "Balance": "number"})
    store.save(tpl)
    loaded = store.get("Bank")
    assert loaded.types == {"Date": "date:dmy", "Out": "number", "Balance": "number"}
    rows = loaded.apply(t)
    first = samples["stmt_rows"][0]
    assert rows[0] == ["2026-11-01", first[2].replace(",", ""), first[4].replace(",", "")]
    with pytest.raises(ValueError, match="unknown field"):
        Template.from_mapping("x", t, {"Date": "Date"}, types={"Nope": "number"})
