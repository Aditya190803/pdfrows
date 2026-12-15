# Changelog

## 0.2.0 (2026-12-15)

Extraction
- Wrapped rows: a description that continues on the next line is joined to its row (`--no-merge-wrapped` to keep lines apart).
- Two-line column headers are joined; tables with no header row get numbered columns.
- Rows with empty cells, sparse rows and tables that start without a header on later pages are kept.
- Optional OCR for scanned and image-only pages with Tesseract (`--ocr`, `--ocr-lang`).
- Password-protected PDFs (`--password`, `PDFROWS_PASSWORD`), page selection (`--pages 1-3,5`, `-1`), page limit.
- Damaged, truncated and non-PDF files fail with a clear error instead of a traceback.

Output
- Per-field value types: ISO dates and plain numbers (`--type`, `types=` in templates and the web app).
- Batch runs over several files and folders, with `--source-column`.
- TSV and JSON Lines output. `|` added to the characters that are neutralised against spreadsheet formulas.

Templates
- Format version 2 (adds `types`); version 1 files still load.
- `templates export` and `templates import`. Names that differ only by case are one template on every system.

Web app
- Sign-in rate limits per user and per address, sign-up rate limit, optional closed sign-up.
- Password change and admin "sign out everywhere"; rejecting a user ends their sessions.
- Security headers (CSP, frame denial, no-referrer, HSTS over HTTPS), JSON errors, input size limits.
- Upload options for pages, password and OCR; field types in the mapping screen.
- `/healthz`, waitress as the default server, database migrations from 0.1.0, private data folder.

Project
- About 250 tests, including 150 randomized table layouts, OCR, CLI and web security.
- CI for Linux, macOS and Windows on Python 3.10 to 3.13, ruff linting, build checks, Dockerfile.

## 0.1.0 (2026-12-14)

First version: rules-based table detection, templates, CLI, Python API and web app.
