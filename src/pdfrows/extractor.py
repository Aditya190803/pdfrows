"""Rules-based table extraction from PDFs. No AI, fully deterministic.

Pipeline:
  1. read_layout   -> every word with its position on the page (pdfplumber, or the
                      optional Tesseract OCR step for scanned pages)
  2. group lines   -> words with (nearly) the same vertical position form a line
  3. split cells   -> inside a line, words separated by a wide gap are different cells
  4. detect columns-> the widest lines ("anchors") define column bands by x position;
                      other lines are assigned to those bands
  5. merge wraps   -> a line that leaves the row's always-filled columns empty and sits
                      right under a row is that row's wrapped text
  6. map fields    -> user mapping (or a saved template) turns detected columns into
                      the user's own ordered fields
"""
from __future__ import annotations

import io
import re
import statistics
from dataclasses import dataclass, field

import pdfplumber

from . import ocr as _ocr


class ExtractionError(Exception):
    """Raised with a message that is safe to show to the user."""


class NoTextError(ExtractionError):
    """The PDF (or the selected pages) has no selectable text, e.g. a scanned document."""


class PasswordError(ExtractionError):
    """The PDF is encrypted and no (or a wrong) password was given."""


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
    bottom: float = 0.0

    @property
    def text(self) -> str:
        return " ".join(c.text for c in self.cells)

    @property
    def height(self) -> float:
        return max(1.0, self.bottom - self.top)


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
    ocr_pages: list[int] = field(default_factory=list)   # 1-based pages that were OCR'd
    row_pages: list[int] = field(default_factory=list)   # 1-based page of each data row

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
            "ocr_pages": self.ocr_pages,
            "signature": self.signature(),
        }


# --------------------------------------------------------------------------- 1. read

def _to_bytes(pdf) -> bytes:
    if isinstance(pdf, (bytes, bytearray, memoryview)):
        return bytes(pdf)
    if hasattr(pdf, "read"):
        return pdf.read()
    with open(pdf, "rb") as f:
        return f.read()


def parse_pages(spec, page_count: int) -> list[int]:
    """'1-3,5' / [1, 2] / None -> sorted 0-based page indexes. Negative numbers count
    from the end (-1 = last page). Out-of-range pages are an error."""
    if spec is None or spec == "" or spec == "all":
        return list(range(page_count))
    if isinstance(spec, int):
        spec = [spec]
    if isinstance(spec, str):
        items: list[int] = []
        for part in spec.replace(" ", "").split(","):
            if not part:
                continue
            m = re.fullmatch(r"(-?\d+)(?:-(-?\d+))?", part)
            if not m:
                raise ValueError(f"Bad page range {part!r}: use e.g. 1-3,5 or -1 for the last page.")
            a = int(m.group(1))
            b = int(m.group(2)) if m.group(2) is not None else a
            a, b = (_page_no(a, page_count), _page_no(b, page_count))
            if a > b:
                raise ValueError(f"Bad page range {part!r}: start is after end.")
            items.extend(range(a, b + 1))
        spec = items
    out = sorted({_page_no(int(p), page_count) if int(p) < 1 else int(p) for p in spec})
    if not out:
        raise ValueError("No pages selected.")
    bad = [p for p in out if not 1 <= p <= page_count]
    if bad:
        raise ValueError(f"Page {bad[0]} does not exist (this PDF has {page_count} page(s)).")
    return [p - 1 for p in out]


def _page_no(n: int, page_count: int) -> int:
    if n < 0:
        return page_count + 1 + n
    if n == 0:
        raise ValueError("Pages are numbered from 1.")
    return n


def read_layout(pdf, *, password: str | None = None, pages=None, ocr: bool = False,
                max_pages: int | None = None, ocr_lang: str = "eng") -> tuple[list[Line], float, int]:
    """pdf: path, bytes or binary file object. Returns (lines, page_width, page_count).

    pages: 1-based page selection ("1-3,5", [1, 2]); default all pages.
    ocr: read pages that have no selectable text with Tesseract (must be installed).
    Raises NoTextError for scanned / image-only PDFs when OCR is off."""
    lines, width, count, _ = _read_layout(pdf, password, pages, ocr, max_pages, ocr_lang)
    return lines, width, count


def _read_layout(pdf, password, pages, ocr, max_pages, ocr_lang):
    pdf_bytes = _to_bytes(pdf)
    if b"%PDF" not in pdf_bytes[:1024]:
        raise ExtractionError("This file is not a PDF.")
    try:
        doc = pdfplumber.open(io.BytesIO(pdf_bytes), password=password or "")
        doc.pages  # noqa: B018  (forces the page tree to load; encrypted docs fail here)
    except Exception as exc:  # pdfminer raises many types
        if _is_password_error(exc):
            if password:
                raise PasswordError("The password for this PDF is wrong.") from exc
            raise PasswordError("This PDF is password-protected. Provide its password to open it.") from exc
        raise ExtractionError("Could not open this PDF. It may be damaged.") from exc

    lines: list[Line] = []
    images = 0
    ocr_pages: list[int] = []
    with doc:
        if not doc.pages:
            raise ExtractionError("This PDF has no pages.")
        page_count = len(doc.pages)
        selected = parse_pages(pages, page_count)
        if max_pages is not None and len(selected) > max_pages:
            raise ExtractionError(
                f"This PDF has {len(selected)} pages to read; the limit is {max_pages}. "
                "Select fewer pages.")
        page_width = float(doc.pages[selected[0]].width)
        for pno in selected:
            page = doc.pages[pno]
            try:
                words = page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False,
                                           use_text_flow=False)
            except Exception as exc:
                raise ExtractionError(f"Could not read page {pno + 1}. The PDF may be damaged.") from exc
            words = [w for w in words if w["text"].strip()]
            # Scale to the first selected page's width so columns line up across sizes.
            scale = page_width / float(page.width) if page.width else 1.0
            if not words:
                images += len(page.images)
                if ocr:
                    words = _ocr.ocr_page(pdf_bytes, pno, password=password, lang=ocr_lang)
                    if words:
                        ocr_pages.append(pno + 1)
            if scale != 1.0:
                words = [w | {k: w[k] * scale for k in ("x0", "x1", "top", "bottom")} for w in words]
            lines.extend(_group_lines(words, pno))

    if not lines:
        if images or ocr:
            if ocr:
                raise NoTextError("No text could be read from this PDF, even with OCR.")
            raise NoTextError(
                "This PDF looks scanned or image-only: it contains pictures of text but no "
                "selectable text. Turn on OCR to read it (needs Tesseract installed)."
            )
        raise NoTextError("No selectable text was found in this PDF.")
    return lines, page_width, page_count, ocr_pages


def _is_password_error(exc: BaseException) -> bool:
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        name = type(exc).__name__
        if "Password" in name or "password" in str(exc).lower():
            return True
        exc = exc.__cause__ or exc.__context__
    return False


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
        out.append(Line(page=page_no, top=min(w["top"] for w in g), cells=_split_cells(g),
                        bottom=max(w["bottom"] for w in g)))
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

_NUMERIC = re.compile(r"^[\s(+\-−]*[$€£₹¥]?\s*[\d.,]+\s*%?\)?\s*-?\s*(?:cr|dr|CR|DR|Cr|Dr)?$")
_DATEISH = re.compile(r"\d{1,4}[/\-.]\d{1,2}([/\-.]\d{1,4})?|\d{1,2}[\s\-]+[A-Za-z]{3,9}([\s\-,]+\d{2,4})?"
                      r"|[A-Za-z]{3,9}\s+\d{1,2}(,?\s+\d{2,4})?")


def _looks_like_data(text: str) -> bool:
    return bool(_NUMERIC.match(text) or _DATEISH.search(text))


def detect_table(pdf, *, password: str | None = None, pages=None, ocr: bool = False,
                 merge_wrapped: bool = True, max_pages: int | None = None,
                 ocr_lang: str = "eng") -> Table:
    """Detect the main table of a PDF.

    pdf: path, bytes or binary file object.
    pages: 1-based page selection ("1-3,5"); default all.
    ocr: OCR pages without selectable text (needs the Tesseract program).
    merge_wrapped: join text that wraps onto extra lines back into its row."""
    lines, page_width, page_count, ocr_pages = _read_layout(pdf, password, pages, ocr, max_pages, ocr_lang)
    table = detect_table_from_lines(lines, page_width, page_count, merge_wrapped=merge_wrapped)
    table.ocr_pages = ocr_pages
    if ocr_pages:
        table.warnings.append(
            f"Page(s) {', '.join(map(str, ocr_pages))} were read with OCR; check the values, "
            "OCR can misread characters.")
    return table


def detect_table_from_lines(lines: list[Line], page_width: float, page_count: int,
                            merge_wrapped: bool = True) -> Table:
    if not lines:
        raise NoTextError("No selectable text was found in this PDF.")
    max_cells = max(len(l.cells) for l in lines)
    if max_cells < 2:
        raise ExtractionError(
            "No table-like layout was found: every line has a single block of text, "
            "so there are no columns to extract."
        )

    # Anchors: the widest lines. They define the column bands.
    anchors = [l for l in lines if len(l.cells) >= max_cells]
    columns = _cluster([c for l in anchors for c in l.cells])

    # Ignore text above the first anchor on each page (titles, addresses, invoice headers).
    first_anchor_top: dict[int, float] = {}
    for l in anchors:
        first_anchor_top[l.page] = min(first_anchor_top.get(l.page, l.top), l.top)

    min_cells = 2 if max_cells <= 3 else max(2, (max_cells + 1) // 2)
    region: list[tuple[Line, list[str] | None]] = []   # every line of the table area, in order
    skipped = 0
    for l in lines:
        if l.page not in first_anchor_top or l.top < first_anchor_top[l.page] - 0.5:
            continue
        row = _assign(l.cells, columns)
        if row is None and len(l.cells) >= min_cells:
            skipped += 1
        region.append((l, row))

    candidates = [(i, l, row) for i, (l, row) in enumerate(region)
                  if row is not None and len(l.cells) >= min_cells]

    # Header: first candidate where no cell looks like data.
    header_values: list[str] | None = None
    header_pos = None
    for i, l, row in candidates[:3]:
        filled = [v for v in row if v]
        if len(filled) >= max(2, len(columns) // 2) and not any(_looks_like_data(v) for v in filled):
            header_values, header_pos = row, i
            break
    has_header = header_values is not None

    labels = list(header_values) if header_values else [""] * len(columns)
    header_like: set[int] = set()   # region positions that belong to (repeated) headers
    if has_header:
        pos_of = {id(l): j for j, (l, _) in enumerate(region)}
        for i, l, row in candidates:
            if row == header_values:
                header_like.add(i)
                for extra_line, _, _ in _header_extra_lines(lines, l, columns):
                    if id(extra_line) in pos_of:
                        header_like.add(pos_of[id(extra_line)])
        for _, row, above in _header_extra_lines(lines, region[header_pos][0], columns):
            for k, v in enumerate(row):
                if v:
                    labels[k] = f"{v} {labels[k]}".strip() if above else f"{labels[k]} {v}".strip()
    for i, col in enumerate(columns):
        col.label = labels[i] or f"Column {i + 1}"

    data_pos = [i for i, l, row in candidates if i not in header_like]
    data_rows = [region[i][1] for i in data_pos]
    anchor_cols = _anchor_columns(data_rows, len(columns)) if merge_wrapped else []
    data_like = _data_columns(data_rows, len(columns))

    rows: list[list[str]] = []
    row_pages: list[int] = []
    merged = 0
    if anchor_cols and data_pos:
        pitch = _row_pitch([region[i][0] for i in data_pos])
        data_set = set(data_pos)
        last_line: Line | None = None
        for j, (l, row) in enumerate(region):
            if j in header_like:
                continue
            filled = [k for k, v in enumerate(row or []) if v]
            if (row is not None and rows and last_line is not None and filled
                    and l.page == last_line.page and 0 < l.top - last_line.top <= pitch * 1.25
                    and not any(k in anchor_cols or k in data_like for k in filled)):
                # Wrapped text: no date/amount of its own, tight under the row above.
                for k in filled:
                    rows[-1][k] = f"{rows[-1][k]} {row[k]}".strip()
                merged += 1
                last_line = l
            elif j in data_set:
                rows.append(list(row))
                row_pages.append(l.page + 1)
                last_line = l
            else:
                last_line = None   # any other line ends the wrapping
    else:
        for i in data_pos:
            rows.append(list(region[i][1]))
            row_pages.append(region[i][0].page + 1)

    warnings = []
    if skipped:
        warnings.append(f"{skipped} line(s) did not fit the detected columns and were ignored.")
    if merged:
        warnings.append(f"{merged} wrapped line(s) were joined to the row above.")
    if not rows:
        warnings.append("Columns were found but no data rows.")
    return Table(columns, rows, page_width, has_header, page_count, warnings, row_pages=row_pages)


def _header_extra_lines(lines: list[Line], head: Line, columns: list[Column]):
    """Lines directly above/below a header line that continue its labels (two-line
    headers like 'Unit' over 'Price'). They must sit tight against the header, hold
    no data, and align with the columns. Yields (line, row, is_above), nearest first."""
    idx = next(i for i, l in enumerate(lines) if l is head)
    out = []
    for step in (-1, 1):
        prev = head
        j = idx + step
        while 0 <= j < len(lines) and len(out) < 4:
            l = lines[j]
            row = _assign(l.cells, columns)
            gap = (prev.top - l.bottom) if step < 0 else (l.top - prev.bottom)
            if (l.page != head.page or row is None or gap > head.height * 0.9
                    or not any(row) or any(_looks_like_data(v) for v in row if v)):
                break
            out.append((l, row, step < 0))
            prev = l
            j += step
    return out


def _data_columns(rows: list[list[str]], ncols: int) -> set[int]:
    """Columns whose values are mostly dates or numbers."""
    out = set()
    for k in range(ncols):
        vals = [r[k] for r in rows if r[k]]
        if vals and sum(1 for v in vals if _looks_like_data(v)) >= 0.8 * len(vals):
            out.add(k)
    return out


def _anchor_columns(rows: list[list[str]], ncols: int) -> list[int]:
    """Date/number columns filled in (almost) every data row. A line that leaves all of
    them empty and only adds text is the previous row's wrapped text."""
    if len(rows) < 3:
        return []
    data = _data_columns(rows, ncols)
    return [k for k in sorted(data) if sum(1 for r in rows if r[k]) >= 0.9 * len(rows)]


def _row_pitch(lines: list[Line]) -> float:
    gaps = [b.top - a.top for a, b in zip(lines, lines[1:]) if a.page == b.page and b.top > a.top]
    if not gaps:
        return max(l.height for l in lines) * 2
    return statistics.median(gaps)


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
                  required: list[str] | None = None, types: dict | None = None) -> list[list[str]]:
    """assign[i] is the field name for detected column i (None = skip).
    Several columns mapped to the same field are merged left-to-right with a space.
    Output columns follow `fields` exactly. `types` optionally normalises values
    per field (see pdfrows.normalize)."""
    from .normalize import convert

    required = [f for f in (required or []) if f in fields]
    types = {k: v for k, v in (types or {}).items() if k in fields and v and v != "text"}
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
        if types:
            values = [convert(v, types[f]) if f in types else v for f, v in zip(fields, values)]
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
    if value[0] in "=@\t\r|" or (value[0] in "+-" and not _NUMERIC.match(value)):
        return "'" + value
    return value
