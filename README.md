# pdfrows

Pull table rows out of PDFs (bank statements, invoices, receipts, reports) into clean CSV,
**without AI**. Extraction is rules-based and deterministic: the same PDF always gives the same
rows, nothing is sent anywhere, and there is no per-document cost.

You teach a layout once by saying which detected columns go into which of *your* fields, in
*your* order. That mapping is saved as a **template**. Later PDFs with a matching layout are
extracted automatically.

| Use it as | Install | For |
|---|---|---|
| Python library | `pip install pdfrows` | scripts, pipelines, notebooks |
| CLI (`pdfrows`) | `pip install pdfrows` | terminal and batch jobs |
| Web app (`pdfrows serve`) | `pip install "pdfrows[web]"` | non-programmers, teams with sign-in |

What it handles:

- Multi-page tables, repeated page headers, titles and footers around the table.
- Rows whose description wraps onto a second or third line (joined back into one row).
- Two-line column headers, tables with no header row, empty cells, landscape and mixed page sizes.
- Scanned or image-only pages, with optional OCR (Tesseract).
- Password-protected PDFs, page selection, page limits.
- Value cleaning per field: dates to ISO `YYYY-MM-DD`, amounts to plain numbers
  (`1,234.56`, `1.234,56`, `(12.50)`, `12.50 DR`, `₹ 1,00,000`).
- Batch runs over many files or whole folders, with a source-file column.
- CSV, TSV, JSON and JSON Lines output, with spreadsheet formula injection neutralised.

## Install

```bash
pip install pdfrows                # library + CLI
pip install "pdfrows[web]"         # + web app (Flask and the waitress server)
```

From this repository:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"            # everything, plus test and lint tools
```

Requires Python 3.10 or newer. The only core dependency is `pdfplumber`.

**OCR is optional.** To read scanned PDFs, install Tesseract and turn OCR on per run:

| System | Command |
|---|---|
| Ubuntu / Debian | `sudo apt install tesseract-ocr` (add `tesseract-ocr-deu` etc. for other languages) |
| macOS | `brew install tesseract` |
| Windows | the installer from the UB Mannheim Tesseract build, then add it to `PATH` or set `PDFROWS_TESSERACT` to `tesseract.exe` |

`pdfrows check` shows what is installed and available.

## CLI

```bash
python samples/make_samples.py               # writes sample PDFs into samples/

# 1. See what was detected
pdfrows inspect samples/bank_statement.pdf

# 2. Teach the layout: map FIELD=COLUMN in the output order you want, clean values, save
pdfrows extract samples/bank_statement.pdf \
    -m Date=Date -m Description=Description -m Amount=Debit+Credit -m Balance=Balance \
    --require Date --type Date=date:dmy --type Amount=number --type Balance=number \
    --save "Example Bank" -o november.csv

# 3. Next time, nothing to set up: the template is matched automatically
pdfrows extract samples/bank_statement_2.pdf -o december.csv

# 4. A whole folder at once, one CSV, with the file each row came from
pdfrows extract statements/ --source-column File -o all.csv
```

Mapping:

- `-m FIELD=COLUMN`: COLUMN is the detected header label (case-insensitive) or a 0-based index from `inspect`. The order of `-m` options sets the output column order. `-m "Date=0,Amount=4"` also works.
- **Skip** a column by not mapping it. **Merge** columns with `+`: `-m "Item=SKU+Item"`.
- `--require FIELD` drops rows where that field is empty, which removes totals and subtotal lines.
- `--type FIELD=TYPE` cleans values. Types: `number` (auto-detects `1,234.56` vs `1.234,56`), `number:us`, `number:eu`, `date:dmy`, `date:mdy`, `date:ymd`, or an exact format such as `date:%d.%m.%Y`. A value that can't be read is left as it was, never dropped.
- `-t NAME` forces a template instead of auto-matching.

Reading options (for `inspect` and `extract`):

- `--pages 1-3,5` or `--pages -1` (last page). `--password` or the `PDFROWS_PASSWORD` variable for encrypted files.
- `--ocr` reads pages that have no text layer, `--ocr-lang eng+deu` picks languages.
- `--no-merge-wrapped` keeps wrapped text lines as separate rows.

Output: `--format csv|tsv|json|jsonl`, `-o FILE` (default stdout), `--bom` for Excel.

Templates: `pdfrows templates list | show NAME | delete NAME | export NAME FILE | import FILE`.
They are JSON files in `~/.pdfrows/templates/` (override with `PDFROWS_HOME` or `--store DIR`),
so you can commit them or share them.

Exit codes: `0` ok, `1` error, `2` bad command line, `3` no template matches (detected columns
are printed to stderr), `4` scanned or image-only PDF (use `--ocr`), `5` wrong or missing
password. In a batch run, the other files are still processed and the first failure's code is
returned.

## Python API

```python
import pdfrows

table = pdfrows.detect_table("statement.pdf")         # path, bytes or file object
# options: password=, pages="1-3", ocr=True, ocr_lang="eng", max_pages=, merge_wrapped=True
print([c.label for c in table.columns], len(table.rows))

tpl = pdfrows.Template.from_mapping(
    "Example Bank", table,
    {"Date": "Date", "Description": "Description", "Amount": ["Debit", "Credit"]},
    required=["Date"],
    types={"Date": "date:dmy", "Amount": "number"},
)
store = pdfrows.TemplateStore()                         # ~/.pdfrows/templates
store.save(tpl)

result = pdfrows.extract("next_statement.pdf", store=store)   # auto-match
result.to_csv("out.csv")
result.to_dicts()        # [{"Date": "2026-12-01", "Description": ..., "Amount": "-12.50"}, ...]

pdfrows.convert("1.234,56", "number")   # "1234.56"
```

Errors: `NoTemplateMatch` (with `.table` attached), `NoTextError` (scanned, OCR off or
unavailable), `PasswordError`, and `ExtractionError` (the base class; damaged files, no table).

## Web app

```bash
pip install "pdfrows[web]"
pdfrows serve                         # http://127.0.0.1:8000
```

- **Accounts:** the first account becomes **admin** and is approved automatically. Everyone after that waits until an admin approves them on the **Users** tab. Admins can reject, delete, promote, and sign a user out everywhere. Anyone can change their password on **Account**, which signs out their other browsers.
- **Flow:** upload a PDF (with optional pages, password and OCR), rename, reorder, add or remove fields, set each field's type, pick a field or *Skip* for each detected column with a live preview, download the CSV, and save the mapping as a template. A PDF with a known layout goes straight to results.
- **Privacy:** templates are private to each user. Uploaded PDFs are processed in memory and never written to disk. Data lives in SQLite at `~/.pdfrows/web/` (a folder only its owner can read).

`pdfrows serve` uses waitress, a production WSGI server, when it is installed (it comes with
`pdfrows[web]`). You can also use any WSGI server: `gunicorn -w 2 --timeout 120 'pdfrows.web:create_app()'`.

### Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `PDFROWS_HOME` | `~/.pdfrows` | data folder; the web app uses `<home>/web` |
| `PDFROWS_DB` | `<home>/web/pdfrows.sqlite` | database file |
| `PDFROWS_SECRET_KEY` | generated once and stored | key that signs sign-in cookies |
| `PDFROWS_MAX_MB` | `20` | upload size limit |
| `PDFROWS_MAX_PAGES` | `300` | pages read per PDF |
| `PDFROWS_OCR` | `1` | `0` turns OCR off even if Tesseract is installed |
| `PDFROWS_TESSERACT` | found on `PATH` | path to the `tesseract` program |
| `PDFROWS_SECURE_COOKIES` | off | `1` when served over HTTPS (also sends HSTS) |
| `PDFROWS_TRUST_PROXY` | `0` | number of reverse proxies in front, to trust `X-Forwarded-*` |
| `PDFROWS_SESSION_DAYS` | `7` | how long a sign-in lasts |
| `PDFROWS_REGISTRATION` | `open` | `closed` lets only the very first account sign up |

### Running it for a team

1. Run it behind an HTTPS reverse proxy (Caddy, nginx, a cloud load balancer). Set
   `PDFROWS_SECURE_COOKIES=1` and `PDFROWS_TRUST_PROXY=1`.
2. Create your admin account first, then consider `PDFROWS_REGISTRATION=closed`.
3. Back up the `PDFROWS_HOME` folder; it holds the database and the cookie key.
4. One process with several threads is the simplest setup. SQLite runs in WAL mode, so a
   few processes sharing one database also work.

A `Dockerfile` is included (Python 3.12, Tesseract, waitress, non-root user, data in `/data`):

```bash
docker build -t pdfrows .
docker run -p 8000:8000 -v pdfrows-data:/data pdfrows
```

Security details are in [SECURITY.md](SECURITY.md).

## How extraction works

1. **Read layout:** pdfplumber gives every word with its position. Pages with no text layer are read with Tesseract when OCR is on.
2. **Lines and cells:** words at the same height form a line. Inside a line, a gap wider than about 0.8× the font height starts a new cell.
3. **Columns:** the lines with the most cells define column bands by horizontal position. Other lines are placed into those bands. Text above the table (titles, addresses, invoice details), lines that span several columns, and footers are ignored.
4. **Header:** the first row with no numbers or dates names the columns, and a header split over two lines is joined. A header repeated on later pages is removed. With no header row, columns are numbered.
5. **Rows:** "key" columns are those that hold dates or numbers in almost every row. A line with nothing in the key columns, close under the previous row, is a wrapped continuation and is joined to it.
6. **Template matching:** a layout's fingerprint is its header labels plus each column's relative position. A template matches when the labels overlap at least 75%; for tables without headers, the columns must line up within 5% of the page width. Columns are re-found by label first, then by position, so small layout shifts are fine.

## Limits

- Fields outside the table, such as account number, statement period or invoice total, are not extracted.
- Tables whose columns are not separated by clear gaps (for example, values touching each other) can merge columns. Map them anyway and check the preview, or use `-m` with merges.
- One table per page area: two different tables side by side, or a page with several unrelated tables, will be read as one.
- OCR quality depends on the scan. Clean scans at 200 dpi or more read well. Photos, skewed pages and handwriting do not.
- A row that wraps across a page break is kept as two rows.

## Development

```bash
pip install -e ".[dev]"
python samples/make_samples.py
pytest                 # about 250 tests; OCR tests are skipped if Tesseract is missing
ruff check src tests samples
python -m build && twine check dist/*
```

The tests generate sample PDFs (statements, invoices, wrapped rows, two-line headers, no
header, encrypted, scanned) and check every row exactly. A randomized suite builds 150 tables
with random columns, widths, empty cells, wrapped text, landscape pages and page breaks, and
checks that each one round-trips exactly. CI runs on Linux, macOS and Windows with Python
3.10 to 3.13 (see `.github/workflows/ci.yml`).

## License

MIT
