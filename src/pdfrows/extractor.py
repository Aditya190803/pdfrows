"""Rules-based table extraction from text PDFs. No AI, fully deterministic.

Pipeline:
  1. read_layout   -> every word with its position on the page (pdfplumber)
  2. group lines   -> words with (nearly) the same vertical position form a line
  3. split cells   -> inside a line, words separated by a wide gap are different cells
  4. detect columns-> the widest lines ("anchors") define column bands by x position;
                      other lines are assigned to those bands
  5. map fields    -> user mapping (or a saved template) turns detected columns into
                      the user's own ordered fields
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import pdfplumber


class ExtractionError(Exception):
    """Raised with a message that is safe to show to the user."""


class NoTextError(ExtractionError):
    pass


# --------------------------------------------------------------------------- data

@dataclass
class Cell:
    text: str
    x0: float
    x1: float

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Line:
    page: int
    top: float
    cells: list[Cell]

    @property
    def text(self) -> str:
        return " ".join(c.text for c in self.cells)


@dataclass
class Column:
    x0: float
    x1: float
    label: str = ""

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Table:
    columns: list[Column]
    rows: list[list[str]]          # data rows, one value per column
    page_width: float
    has_header: bool
    pages: int
    warnings: list[str] = field(default_factory=list)

    def signature(self) -> list[dict]:
        """Layout fingerprint used to match templates."""
        return [
            {"label": c.label if self.has_header else "", "xc": round(c.xc / self.page_width, 4)}
            for c in self.columns
        ]

    def column_index(self, ref) -> int:
        """Find a column by 0-based index or header label (case/punctuation-insensitive)."""
        if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
            i = int(ref)
            if 0 <= i < len(self.columns):
                return i
            raise ValueError(f"Column index {i} out of range (0-{len(self.columns) - 1}).")
        key = _norm(str(ref))
        for i, c in enumerate(self.columns):
            if _norm(c.label) == key:
                return i
        labels = ", ".join(c.label for c in self.columns)
        raise ValueError(f"No detected column named {ref!r}. Columns: {labels}")

    def to_dict(self) -> dict:
        return {
            "columns": [
                {"index": i, "label": c.label, "xc": round(c.xc / self.page_width, 4)}
                for i, c in enumerate(self.columns)
            ],
            "rows": self.rows,
            "has_header": self.has_header,
            "pages": self.pages,
            "warnings": self.warnings,
            "signature": self.signature(),
        }


# --------------------------------------------------------------------------- 1. read

def _to_bytes(pdf) -> bytes:
    if isinstance(pdf, (bytes, bytearray)):
        return bytes(pdf)
    if hasattr(pdf, "read"):
        return pdf.read()
    with open(pdf, "rb") as f:
        return f.read()


def read_layout(pdf) -> tuple[list[Line], float, int]:
    """pdf: path, bytes or binary file object. Returns (lines, page_width, page_count).
    Raises NoTextError for scanned / image-only PDFs."""
    pdf_bytes = _to_bytes(pdf)
    if not pdf_bytes.startswith(b"%PDF"):
        raise ExtractionError("This file is not a PDF.")
    try:
        pdf = pdfplumber.open(io.BytesIO(pdf_bytes))
    except Exception as exc:  # pdfminer raises many types
        raise ExtractionError("Could not open this PDF. It may be damaged or password-protected.") from exc

    lines: list[Line] = []
    images = 0
    with pdf:
        if not pdf.pages:
            raise ExtractionError("This PDF has no pages.")
        page_width = float(pdf.pages[0].width)
        for pno, page in enumerate(pdf.pages):
            images += len(page.images)
            words = page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False, use_text_flow=False)
            words = [w for w in words if w["text"].strip()]
            lines.extend(_group_lines(words, pno))
        page_count = len(pdf.pages)

    if not lines:
        if images:
            raise NoTextError(
                "This PDF looks scanned or image-only: it contains pictures of text but no "
                "selectable text. Only PDFs with real, selectable text are supported."
            )
        raise NoTextError("No selectable text was found in this PDF.")
    return lines, page_width, page_count


def _group_lines(words: list[dict], page_no: int) -> list[Line]:
    words = sorted(words, key=lambda w: (round(w["top"], 1), w["x0"]))
    groups: list[list[dict]] = []
    for w in words:
        if groups:
            g = groups[-1]
            ref_top = sum(x["top"] for x in g) / len(g)
            height = max(1.0, w["bottom"] - w["top"])
            if abs(w["top"] - ref_top) <= max(2.0, height * 0.4):
                g.append(w)
                continue
        groups.append([w])

    out = []
    for g in groups:
        g.sort(key=lambda w: w["x0"])
        out.append(Line(page=page_no, top=min(w["top"] for w in g), cells=_split_cells(g)))
    return out


def _split_cells(words: list[dict]) -> list[Cell]:
    """Join words into cells; a gap wider than ~0.8 x font height starts a new cell."""
    cells: list[Cell] = []
    prev = None
    for w in words:
        height = max(1.0, w["bottom"] - w["top"])
        if prev is not None and w["x0"] - prev["x1"] <= height * 0.8:
            c = cells[-1]
            c.text += " " + w["text"]
            c.x1 = max(c.x1, w["x1"])
        else:
            cells.append(Cell(w["text"], float(w["x0"]), float(w["x1"])))
        prev = w
    return cells


# --------------------------------------------------------------------------- 2. detect

_NUMERIC = re.compile(r"^[\s(+\-−]*[$€£₹¥]?\s*[\d.,]+\s*%?\)?\s*(?:cr|dr|CR|DR)?$")
_DATEISH = re.compile(r"\d{1,4}[/\-.]\d{1,2}([/\-.]\d{1,4})?|\d{1,2}\s+[A-Za-z]{3,9}(\s+\d{2,4})?")


def _looks_like_data(text: str) -> bool:
    return bool(_NUMERIC.match(text) or _DATEISH.search(text))


def detect_table(pdf) -> Table:
    """pdf: path, bytes or binary file object."""
    lines, page_width, page_count = read_layout(pdf)
    return detect_table_from_lines(lines, page_width, page_count)


def detect_table_from_lines(lines: list[Line], page_width: float, page_count: int) -> Table:
    max_cells = max(len(l.cells) for l in lines)
    if max_cells < 2:
        raise ExtractionError(
            "No table-like layout was found: every line has a single block of text, "
            "so there are no columns to extract."
        )

    # Anchors: the widest lines. They define the column bands.
    anchors = [l for l in lines if len(l.cells) == max_cells]
    columns = _cluster([c for l in anchors for c in l.cells])

    # Ignore text above the first anchor on each page (titles, addresses, invoice headers).
    first_anchor_top: dict[int, float] = {}
    for l in anchors:
        first_anchor_top.setdefault(l.page, l.top)
        first_anchor_top[l.page] = min(first_anchor_top[l.page], l.top)

    min_cells = 2 if max_cells <= 3 else max(2, (max_cells + 1) // 2)
    grid_rows: list[tuple[Line, list[str]]] = []
    skipped = 0
    for l in lines:
        if len(l.cells) < min_cells:
            continue
        if l.page in first_anchor_top and l.top < first_anchor_top[l.page] - 0.5:
            continue
        row = _assign(l.cells, columns)
        if row is None:
            skipped += 1
            continue
        grid_rows.append((l, row))

    # Header: first row where no cell looks like data.
    has_header = False
    header_values: list[str] | None = None
    for l, row in grid_rows[:3]:
        filled = [v for v in row if v]
        if len(filled) >= max(2, len(columns) // 2) and not any(_looks_like_data(v) for v in filled):
            header_values = row
            has_header = True
            break

    for i, col in enumerate(columns):
        col.label = (header_values[i] if header_values and header_values[i] else f"Column {i + 1}")

    data = []
    for _, row in grid_rows:
        if header_values is not None and row == header_values:
            continue  # header (also when repeated on later pages)
        data.append(row)

    warnings = []
    if skipped:
        warnings.append(f"{skipped} line(s) did not fit the detected columns and were ignored.")
    if not data:
        warnings.append("Columns were found but no data rows.")
    return Table(columns, data, page_width, has_header, page_count, warnings)


def _cluster(cells: list[Cell]) -> list[Column]:
    """Union of overlapping x-intervals -> column bands, left to right."""
    cols: list[Column] = []
    for c in sorted(cells, key=lambda c: c.x0):
        if cols and c.x0 <= cols[-1].x1 + 1.0:
            cols[-1].x1 = max(cols[-1].x1, c.x1)
        else:
            cols.append(Column(c.x0, c.x1))
    return cols


def _assign(cells: list[Cell], columns: list[Column], tol: float = 30.0) -> list[str] | None:
    """Put each cell into a column. Returns None when a cell spans several columns."""
    row = [""] * len(columns)
    for c in cells:
        hits = [i for i, col in enumerate(columns) if c.x0 < col.x1 and c.x1 > col.x0]
        if len(hits) > 1:
            # Allow slight overlap into a neighbour; reject real spanning text.
            best = max(hits, key=lambda i: min(c.x1, columns[i].x1) - max(c.x0, columns[i].x0))
            others = [i for i in hits if i != best]
            if any(min(c.x1, columns[i].x1) - max(c.x0, columns[i].x0) > 3 for i in others):
                return None
            hits = [best]
        if not hits:
            dist = [max(col.x0 - c.x1, c.x0 - col.x1) for col in columns]
            i = min(range(len(columns)), key=lambda i: dist[i])
            if dist[i] > tol:
                return None
            hits = [i]
        i = hits[0]
        row[i] = f"{row[i]} {c.text}".strip()
    return row


# --------------------------------------------------------------------------- 3. map

def apply_mapping(rows: list[list[str]], fields: list[str], assign: list[str | None],
                  required: list[str] | None = None) -> list[list[str]]:
    """assign[i] is the field name for detected column i (None = skip).
    Several columns mapped to the same field are merged left-to-right with a space.
    Output columns follow `fields` exactly."""
    required = [f for f in (required or []) if f in fields]
    out = []
    for row in rows:
        rec = {f: [] for f in fields}
        for i, val in enumerate(row):
            f = assign[i] if i < len(assign) else None
            if f in rec and val:
                rec[f].append(val)
        values = [" ".join(rec[f]) for f in fields]
        if not any(values):
            continue
        if any(not rec[f] for f in required):
            continue
        out.append(values)
    return out


def _norm(label: str) -> str:
    return re.sub(r"[^a-z0-9]", "", label.lower())


def match_score(template_sig: list[dict], table_sig: list[dict]) -> float:
    """0..1 similarity between a template's layout and a detected layout."""
    t_labels = {_norm(c["label"]) for c in template_sig if c["label"]}
    d_labels = {_norm(c["label"]) for c in table_sig if c["label"]}
    if t_labels and d_labels:
        return len(t_labels & d_labels) / len(t_labels | d_labels)
    # No headers: compare column positions.
    if len(template_sig) != len(table_sig):
        return 0.0
    worst = max(abs(a["xc"] - b["xc"]) for a, b in zip(template_sig, table_sig))
    return max(0.0, 1.0 - worst / 0.05) if worst < 0.05 else 0.0


def resolve_template(template_cols: list[dict], table_sig: list[dict]) -> list[str | None]:
    """Turn a template's per-column mapping into an assignment for this table's columns.
    Columns are matched by header label first, then by nearest position."""
    assign: list[str | None] = [None] * len(table_sig)
    used = set()
    by_label = {}
    for i, c in enumerate(table_sig):
        if c["label"]:
            by_label.setdefault(_norm(c["label"]), i)
    pending = []
    for tc in template_cols:
        key = _norm(tc.get("label") or "")
        if key and key in by_label and by_label[key] not in used:
            i = by_label[key]
            used.add(i)
            assign[i] = tc.get("field")
        else:
            pending.append(tc)
    for tc in pending:
        free = [i for i in range(len(table_sig)) if i not in used]
        if not free:
            break
        i = min(free, key=lambda i: abs(table_sig[i]["xc"] - tc["xc"]))
        if abs(table_sig[i]["xc"] - tc["xc"]) <= 0.06:
            used.add(i)
            assign[i] = tc.get("field")
    return assign


# --------------------------------------------------------------------------- 4. csv

def csv_safe(value: str) -> str:
    """Stop spreadsheet formula injection without mangling negative numbers."""
    if not value:
        return value
    if value[0] in "=@\t\r" or (value[0] in "+-" and not _NUMERIC.match(value)):
        return "'" + value
    return value
