"""Optional per-field value clean-up, applied after mapping.

Type specs (per output field):

  text          leave as is (default)
  number        amounts -> plain decimal: "$1,234.50" -> "1234.50", "(12.00)" -> "-12.00",
                "45.10 DR" -> "-45.10", "45.10-" -> "-45.10". "1,234" reads as 1234 and
                "1.234,56" as 1234.56; use number:eu when a lone comma is the decimal mark.
  number:us     "." is the decimal mark, "," groups thousands
  number:eu     "," is the decimal mark, "." / space / ' group thousands
  date:dmy      day-month-year  -> ISO "2026-11-03" (also "3 Nov 2026", "03-11-26")
  date:mdy      month-day-year  -> ISO
  date:ymd      year-month-day  -> ISO
  date:FORMAT   explicit strptime format, e.g. "date:%d.%m.%Y"

A value that cannot be read with its type is left unchanged, so nothing is lost.
"""
from __future__ import annotations

import datetime as _dt
import re
from decimal import Decimal, InvalidOperation

TYPES = ("text", "number", "number:us", "number:eu", "date:dmy", "date:mdy", "date:ymd")

_MONTHS = {m: i for i, names in enumerate(
    [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
     ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
     ("oct", "october"), ("nov", "november"), ("dec", "december")], start=1) for m in names}
_WEEKDAYS = {"mon", "tue", "tues", "wed", "thu", "thur", "thurs", "fri", "sat", "sun", "monday",
             "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}


def check_type(spec: str) -> str:
    """Validate a type spec; returns it normalised or raises ValueError."""
    spec = (spec or "text").strip()
    low = spec.lower()
    if low in TYPES:
        return low
    if low.startswith("date:") and "%" in spec:
        try:
            _dt.date(2001, 2, 3).strftime(spec[5:])
        except ValueError as exc:
            raise ValueError(f"Bad date format {spec[5:]!r}.") from exc
        return spec
    raise ValueError(f"Unknown type {spec!r}. Use one of: {', '.join(TYPES)} or date:<strftime format>.")


def convert(value: str, spec: str) -> str:
    if not value or not spec or spec == "text":
        return value
    low = spec.lower()
    try:
        if low.startswith("number"):
            out = parse_number(value, low.partition(":")[2] or "auto")
        elif low.startswith("date:"):
            out = parse_date(value, spec[5:])
        else:
            out = None
    except (ValueError, InvalidOperation, OverflowError):
        out = None
    return value if out is None else out


# ---------------------------------------------------------------- numbers

_CURRENCY = re.compile(r"^(?:[A-Z]{3}|Rs\.?|RS\.?|[$€£₹¥¢₩₽₺₪₫฿])\s*|\s*(?:[A-Z]{3}|[$€£₹¥¢₩₽₺₪₫฿])$")


def parse_number(value: str, mode: str = "auto") -> str | None:
    s = value.strip().replace("−", "-").replace(" ", " ").replace(" ", " ")
    neg = False
    m = re.search(r"(?i)\s*\b(cr|dr)\.?$", s)
    if m:
        neg = m.group(1).lower() == "dr"
        s = s[: m.start()].strip()
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1].strip()
    for _ in range(2):
        s = _CURRENCY.sub("", s).strip()
        if s.startswith("-"):
            neg, s = True, s[1:].strip()
        elif s.startswith("+"):
            s = s[1:].strip()
        if s.endswith("-"):
            neg, s = True, s[:-1].strip()
    s = s.rstrip("%").strip()
    s = re.sub(r"[ ']", "", s)
    if not re.fullmatch(r"\d[\d.,]*|[.,]\d+", s):
        return None

    if mode == "us":
        dec = "."
    elif mode == "eu":
        dec = ","
    else:
        dots, commas = s.count("."), s.count(",")
        if dots and commas:
            dec = "." if s.rfind(".") > s.rfind(",") else ","
        elif commas == 1 and not re.search(r",\d{3}$", s):
            dec = ","          # "12,5" / "12,50": a lone comma not followed by 3 digits
        elif dots > 1:
            dec = ","          # "1.234.567"
        else:
            dec = "."
    thou = "," if dec == "." else "."
    if s.count(dec) > 1:
        return None
    s = s.replace(thou, "")
    if dec == ",":
        s = s.replace(",", ".")
    d = Decimal(s)
    text = format(d, "f")
    if neg and d != 0:
        text = "-" + text
    return text


# ---------------------------------------------------------------- dates

def parse_date(value: str, fmt: str) -> str | None:
    v = value.strip()
    if "%" in fmt:
        return _dt.datetime.strptime(v, fmt).date().isoformat()
    order = fmt.lower()
    if order not in ("dmy", "mdy", "ymd"):
        raise ValueError(fmt)
    tokens = [t for t in re.findall(r"[A-Za-z]+|\d+", v) if t.lower() not in _WEEKDAYS]
    tokens = [t for t in tokens if not (t.isalpha() and t.lower() in ("st", "nd", "rd", "th", "of"))]
    if len(tokens) != 3:
        return None
    month = None
    nums = []
    for t in tokens:
        if t.isalpha():
            if month is not None or t.lower() not in _MONTHS:
                return None
            month = _MONTHS[t.lower()]
        else:
            nums.append(t)
    if month is not None:
        if len(nums) != 2:
            return None
        if order == "ymd" or len(nums[0]) == 4:
            y, d = nums
        else:
            d, y = nums
    else:
        a, b, c = nums
        if order == "dmy":
            d, month, y = a, b, c
        elif order == "mdy":
            month, d, y = a, b, c
        else:
            y, month, d = a, b, c
    year = int(y)
    if len(y) <= 2:
        year += 2000 if year < 70 else 1900
    elif len(y) != 4:
        return None
    return _dt.date(year, int(month), int(d)).isoformat()
