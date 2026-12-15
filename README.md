# pdfrows

Pull table rows out of text-based PDFs (bank statements, invoices, receipts, reports) into
clean CSV, **without AI**. Extraction is rules-based and deterministic: the same PDF always
gives the same rows, and there is no per-document cost.

You teach a layout once by saying which detected columns go into which of *your* fields, in
*your* order. That mapping is saved as a **template**. Later PDFs with a matching layout are
extracted automatically.

pdfrows is a Python package with three front ends:

| Use it as | Install | For |
|---|---|---|
| Python library | `pip install pdfrows` | scripts, pipelines, notebooks |
| CLI (`pdfrows`) | `pip install pdfrows` | terminal and batch jobs |
| Web app (`pdfrows serve`) | `pip install "pdfrows[web]"` | non-programmers, teams with sign-in |

## Install (from this repo)

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[web]"        # or just -e . for library + CLI only
# development / tests:
pip install -e ".[dev]"
```

Requires Python 3.10+. The only core dependency is `pdfplumber`. Flask is needed only for the web app.

## CLI

```bash
python samples/make_samples.py               # writes sample PDFs into samples/

# 1. See what was detected
pdfrows inspect samples/bank_statement.pdf

# 2. Teach the layout: map FIELD=COLUMN in the output order you want, then save
pdfrows extract samples/bank_statement.pdf \
    -m Date=Date -m Description=Description -m Debit=Debit -m Credit=Credit -m Balance=Balance \
    --require Date --save "Example Bank" -o november.csv

# 3. Next time, nothing to set up: the template is matched automatically
pdfrows extract samples/bank_statement_2.pdf -o december.csv

pdfrows templates list | show NAME | delete NAME
```

Mapping rules:

- `-m FIELD=COLUMN`: COLUMN is the detected header label (case-insensitive) or a 0-based index from `inspect`. The order of `-m` options sets the CSV column order. You can also write `-m "Date=0,Amount=4"`.
- **Skip** a column by not mapping it.
- **Merge** columns with `+`: `-m "Item=SKU+Item"` joins them left to right with a space.
- `--require FIELD` drops rows where that field is empty, which removes totals and subtotal lines.
- `--format json` outputs JSON. `--bom` adds a UTF-8 BOM so Excel opens non-ASCII text correctly.
- `-t NAME` forces a specific template instead of auto-matching.

Exit codes: `0` ok, `1` error, `3` no template matches (the detected columns are printed to stderr), `4` scanned or image-only PDF.

Templates are JSON files in `~/.pdfrows/templates/`. Override the location with `PDFROWS_HOME` or `--store DIR`.
They are plain files, so you can commit or share them.

## Python API

```python
import pdfrows

table = pdfrows.detect_table("statement.pdf")        # path, bytes or file object
print([c.label for c in table.columns], len(table.rows))

tpl = pdfrows.Template.from_mapping(
    "Example Bank", table,
    {"Date": "Date", "Description": "Description", "Amount": ["Debit", "Credit"]},
    required=["Date"],
)
store = pdfrows.TemplateStore()                        # ~/.pdfrows/templates
store.save(tpl)

result = pdfrows.extract("next_statement.pdf", store=store)   # auto-match
result.to_csv("out.csv")
result.to_dicts()        # [{"Date": ..., "Description": ..., "Amount": ...}, ...]
```

`pdfrows.extract` raises `NoTemplateMatch` (with `.table` attached) when no template fits,
and `NoTextError` for scanned PDFs.

## Web app

```bash
pip install -e ".[web]"
pdfrows serve --host 127.0.0.1 --port 8000       # open http://127.0.0.1:8000
```

- **Accounts:** the first person to create an account becomes **admin** and is approved automatically. Everyone after that waits until an admin approves them on the **Users** tab.
- **Flow:** upload a PDF, rename, reorder, add or remove fields, pick a field (or *Skip*) for each detected column with a live preview, download the CSV, and save the mapping as a template. A PDF with a known layout goes straight to results, with an *Edit mapping* button.
- **Privacy:** templates are private to each user, stored in SQLite at `~/.pdfrows/web/pdfrows.sqlite`. Uploaded PDFs are processed in memory and never written to disk.
- **Config (env vars):** `PDFROWS_HOME`, `PDFROWS_DB`, `PDFROWS_SECRET_KEY` (otherwise a random key is generated and kept in the data dir), `PDFROWS_MAX_MB` (default 20), `PDFROWS_SECURE_COOKIES=1` behind HTTPS.
- `pdfrows serve` uses Flask's built-in server, which is fine for one person or a small team on a LAN. For production, run it under a WSGI server such as `gunicorn "pdfrows.web:create_app()"` behind HTTPS.

## How extraction works

1. **Read layout:** pdfplumber gives every word with its x/y position.
2. **Lines and cells:** words at the same height form a line. Inside a line, a gap wider than about 0.8× the font height starts a new cell.
3. **Columns:** the lines with the most cells (the header row and full data rows) define column bands by horizontal position. Other lines are placed into those bands. Text above the table on each page is ignored, such as titles, addresses and invoice details. So are lines whose text spans several columns, and lines with too few cells, such as page footers.
4. **Header:** the first row with no numbers or dates names the columns. If it repeats on later pages, it is removed.
5. **Template matching:** a layout's fingerprint is its header labels plus the relative x-position of each column. A template matches when its header labels overlap at least 75% with the new PDF's labels. For PDFs without headers, the columns must line up within 5% of the page width. Template columns are re-found by label first, then by position, so small layout shifts are fine.

CSV output is quoted correctly. Cells that would run as spreadsheet formulas, such as `=…` or `@…`, get a leading `'`. Negative numbers like `-12.50` are left as they are.

## Limits

- Only PDFs with real, selectable text. Scanned or image-only PDFs are rejected with a clear message. There is no OCR.
- Each row must sit on one line. Rows that wrap onto a second line lose the wrapped part, because single-cell lines are ignored.
- Very irregular layouts may need manual mapping or `--require` to filter stray lines.
- Not yet supported: header fields such as account number or invoice total.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The tests generate a 2-page bank statement, a second statement with the same layout, an
invoice, and an image-only PDF. They check that every row is extracted exactly and that field
order, skip, merge and required filters work. They check that a template taught on one
statement extracts the other automatically, that the scanned PDF is rejected, and that CLI
exit codes are right. For the web app, they check first-user-admin and approval, CSRF
protection, per-user template privacy, CSV download, and that no PDF is written to disk.
