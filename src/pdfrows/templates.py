"""Templates: a saved mapping from a detected layout to the user's own ordered fields."""
from __future__ import annotations

import csv
import io
import json
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import extractor as ex
from .normalize import check_type

MATCH_THRESHOLD = 0.75
FORMAT_VERSION = 2


@dataclass
class Template:
    name: str
    fields: list[str]
    columns: list[dict]                 # [{label, xc, field}] for mapped columns only
    signature: list[dict]               # layout fingerprint of the PDF it was taught on
    required: list[str] = field(default_factory=list)
    times_used: int = 0
    types: dict[str, str] = field(default_factory=dict)   # field -> "number" / "date:dmy" / ...

    # ---------------------------------------------------------------- build

    @classmethod
    def from_assign(cls, name: str, table: ex.Table, fields: Sequence[str],
                    assign: Sequence[str | None], required: Iterable[str] = (),
                    types: Mapping[str, str] | None = None) -> Template:
        """assign[i] = field name for detected column i, or None to skip."""
        name = _check_name(name)
        fields = _check_fields(fields)
        assign = [a if a in fields else None for a in assign]
        if len(assign) != len(table.columns):
            raise ValueError(f"Expected {len(table.columns)} column assignments, got {len(assign)}.")
        if not any(assign):
            raise ValueError("Map at least one detected column to a field.")
        sig = table.signature()
        cols = [s | {"field": a} for s, a in zip(sig, assign) if a]
        return cls(name, list(fields), cols, sig, [r for r in required if r in fields],
                   types=_check_types(types, fields))

    @classmethod
    def from_mapping(cls, name: str, table: ex.Table, mapping: Mapping[str, str | int | Sequence[str | int]],
                     required: Iterable[str] = (), types: Mapping[str, str] | None = None) -> Template:
        """mapping = {field: column or [columns]} in output order. A column is its header
        label (case-insensitive) or 0-based index. Several columns are merged.
        types = {field: "number" | "date:dmy" | ...} optional value clean-up."""
        assign: list[str | None] = [None] * len(table.columns)
        for fname, refs in mapping.items():
            if isinstance(refs, (str, int)):
                refs = [refs]
            for ref in refs:
                i = table.column_index(ref)
                if assign[i] is not None and assign[i] != fname:
                    raise ValueError(f"Column {ref!r} is mapped to both {assign[i]!r} and {fname!r}.")
                assign[i] = fname
        return cls.from_assign(name, table, list(mapping), assign, required, types)

    # ---------------------------------------------------------------- use

    def score(self, table: ex.Table) -> float:
        return ex.match_score(self.signature, table.signature())

    def assignment(self, table: ex.Table) -> list[str | None]:
        return ex.resolve_template(self.columns, table.signature())

    def apply(self, table: ex.Table) -> list[list[str]]:
        return ex.apply_mapping(table.rows, self.fields, self.assignment(table), self.required, self.types)

    def to_dict(self) -> dict:
        return {"format": FORMAT_VERSION} | asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Template:
        return cls(name=d["name"], fields=list(d["fields"]), columns=list(d["columns"]),
                   signature=list(d["signature"]), required=list(d.get("required") or []),
                   times_used=int(d.get("times_used") or 0), types=dict(d.get("types") or {}))


def _check_name(name: str) -> str:
    name = str(name).strip()
    if not name or len(name) > 100:
        raise ValueError("Template names must be 1-100 characters.")
    return name


def _check_types(types: Mapping[str, str] | None, fields: Sequence[str]) -> dict[str, str]:
    out = {}
    for f, t in (types or {}).items():
        if f not in fields:
            raise ValueError(f"Type given for unknown field {f!r}.")
        t = check_type(t)
        if t != "text":
            out[f] = t
    return out


def _check_fields(fields: Sequence[str]) -> list[str]:
    fields = [str(f).strip() for f in fields]
    if not fields or any(not f for f in fields):
        raise ValueError("Field names cannot be empty.")
    if len({f.lower() for f in fields}) != len(fields):
        raise ValueError("Field names must be unique.")
    return fields


def default_store_dir() -> Path:
    return Path(os.environ.get("PDFROWS_HOME") or Path.home() / ".pdfrows") / "templates"


class TemplateStore:
    """Templates as one JSON file each in a directory (default ~/.pdfrows/templates)."""

    def __init__(self, path: str | os.PathLike | None = None):
        self.path = Path(path) if path else default_store_dir()

    def _file(self, name: str) -> Path:
        slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._") or "template"
        return self.path / f"{slug}.json"

    def all(self) -> list[Template]:
        if not self.path.is_dir():
            return []
        out = []
        for p in sorted(self.path.glob("*.json")):
            try:
                out.append(Template.from_dict(json.loads(p.read_text(encoding="utf-8"))))
            except (ValueError, KeyError, TypeError):
                continue  # ignore unreadable files rather than failing every extraction
        return out

    def get(self, name: str) -> Template | None:
        p = self._file(name)
        if p.exists():
            return Template.from_dict(json.loads(p.read_text(encoding="utf-8")))
        return next((t for t in self.all() if t.name.lower() == name.lower()), None)

    def save(self, tpl: Template) -> Path:
        self.path.mkdir(parents=True, exist_ok=True)
        p = self._file(tpl.name)
        # File names compare case-insensitively on macOS and Windows, so do the same everywhere:
        # "Bank" and "bank" are one template, and saving either updates the same file.
        p = next((f for f in self.path.glob("*.json") if f.name.lower() == p.name.lower()), p)
        if p.exists():
            try:
                other = json.loads(p.read_text(encoding="utf-8")).get("name", "")
            except ValueError:
                other = tpl.name
            if other.lower() != tpl.name.lower():
                raise ValueError(f"Template name {tpl.name!r} clashes with existing template {other!r}; "
                                 "pick another name.")
        tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(tpl.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        return p

    def delete(self, name: str) -> bool:
        t = self.get(name)
        if t is None:
            return False
        self._file(t.name).unlink(missing_ok=True)
        return True

    def match(self, table: ex.Table, threshold: float = MATCH_THRESHOLD) -> tuple[Template | None, float]:
        best, best_score = None, 0.0
        for t in self.all():
            s = t.score(table)
            if s > best_score:
                best, best_score = t, s
        return (best, best_score) if best_score >= threshold else (None, best_score)


# -------------------------------------------------------------------- results

@dataclass
class Result:
    fields: list[str]
    rows: list[list[str]]
    template: Template | None = None
    score: float | None = None
    table: ex.Table | None = None

    def to_csv(self, path: str | os.PathLike | None = None, bom: bool = False) -> str:
        text = to_csv(self.fields, self.rows)
        if path is not None:
            Path(path).write_text(("\ufeff" if bom else "") + text, encoding="utf-8", newline="")
        return text

    def to_dicts(self) -> list[dict]:
        return [dict(zip(self.fields, r)) for r in self.rows]


def to_csv(fields: Sequence[str], rows: Iterable[Sequence[str]], delimiter: str = ",") -> str:
    """CSV text (RFC 4180, CRLF line ends). Cells that a spreadsheet would run as a formula
    are prefixed with ' so opening the file is safe."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n", delimiter=delimiter)
    w.writerow([ex.csv_safe(f) for f in fields])
    for r in rows:
        r = list(r)
        w.writerow([ex.csv_safe(v) for v in (r + [""] * len(fields))[: len(fields)]])
    return buf.getvalue()


def extract(pdf, store: TemplateStore | None = None, template: Template | str | None = None,
            mapping: Mapping | None = None, required: Iterable[str] = (),
            save_as: str | None = None, types: Mapping[str, str] | None = None,
            **detect_options) -> Result:
    """One-call extraction.

    - `mapping` given: use it (and save it as template `save_as` if given).
    - `template` given (object or name in `store`): use that template.
    - otherwise: auto-match against the templates in `store`; raises NoTemplateMatch
      (carrying the detected table) if none matches.

    detect_options go to detect_table: password, pages, ocr, merge_wrapped, max_pages.
    """
    table = ex.detect_table(pdf, **detect_options)
    store = store or TemplateStore()
    if mapping is not None:
        tpl = Template.from_mapping(save_as or "unsaved", table, mapping, required, types)
        if save_as:
            store.save(tpl)
        return Result(tpl.fields, tpl.apply(table), tpl if save_as else None, None, table)
    score = None
    if isinstance(template, str):
        name = template
        template = store.get(name)
        if template is None:
            raise KeyError(f"No template named {name!r} in {store.path}")
    if template is None:
        template, score = store.match(table)
        if template is None:
            raise NoTemplateMatch(table, score)
        template.times_used += 1
        store.save(template)
    return Result(template.fields, template.apply(table), template, score, table)


class NoTemplateMatch(ex.ExtractionError):
    def __init__(self, table: ex.Table, best_score: float):
        super().__init__("No saved template matches this layout. Map its columns first.")
        self.table = table
        self.best_score = best_score
