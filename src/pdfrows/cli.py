"""pdfrows command line.

  pdfrows inspect FILE.pdf                      show detected columns + sample rows
  pdfrows extract FILE.pdf -o out.csv           auto-match a saved template
  pdfrows extract FILE.pdf -m Date=Date -m Description=Description \\
          -m Amount=Debit+Credit --require Date --save "My bank"   teach a layout
  pdfrows extract statements/ -o year.csv --source-column File      many PDFs -> one CSV
  pdfrows templates list | show NAME | delete NAME | export NAME FILE | import FILE
  pdfrows check                                 show what is installed (OCR, web)
  pdfrows serve                                 web app (pip install "pdfrows[web]")

Exit codes: 0 ok, 1 error, 2 bad usage, 3 no template matches, 4 no selectable text
(scanned PDF without --ocr), 5 password missing or wrong. With several PDFs the first
failure's code is returned after all files were tried.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from .extractor import ExtractionError, NoTextError, PasswordError, detect_table
from .normalize import check_type
from .templates import NoTemplateMatch, Result, Template, TemplateStore, to_csv

EXIT_ERROR, EXIT_USAGE, EXIT_NO_MATCH, EXIT_NO_TEXT, EXIT_PASSWORD = 1, 2, 3, 4, 5


class UsageError(Exception):
    pass


def _parse_maps(items: list[str]) -> dict[str, list[str]]:
    """-m 'Date=Date' -m 'Amount=Debit+Credit'  or  -m 'Date=0,Description=1'"""
    mapping: dict[str, list[str]] = {}
    for item in items:
        for part in item.split(","):
            part = part.strip()
            if not part:
                continue
            if "=" not in part:
                raise UsageError(f"Bad mapping {part!r}: use FIELD=COLUMN (COLUMN is a header label or 0-based index).")
            fname, cols = part.split("=", 1)
            fname = fname.strip()
            refs = [c.strip() for c in cols.split("+") if c.strip()]
            if not fname or not refs:
                raise UsageError(f"Bad mapping {part!r}.")
            mapping.setdefault(fname, []).extend(refs)
    return mapping


def _parse_types(items: list[str] | None) -> dict[str, str]:
    out = {}
    for item in items or []:
        if "=" not in item:
            raise UsageError(f"Bad type {item!r}: use FIELD=TYPE, e.g. Amount=number or Date=date:dmy.")
        f, t = item.split("=", 1)
        try:
            out[f.strip()] = check_type(t)
        except ValueError as e:
            raise UsageError(str(e)) from e
    return out


def _print_table(headers: list[str], rows: list[list[str]], limit: int | None = None, out=None):
    out = out or sys.stdout
    shown = rows if limit is None else rows[:limit]
    widths = [len(h) for h in headers]
    for r in shown:
        for i, v in enumerate(r[: len(headers)]):
            widths[i] = min(40, max(widths[i], len(v)))
    fmt = lambda r: "  ".join(str(v)[:40].ljust(widths[i]) for i, v in enumerate(r))  # noqa: E731
    print(fmt(headers), file=out)
    print("  ".join("-" * w for w in widths), file=out)
    for r in shown:
        print(fmt(r), file=out)
    if limit is not None and len(rows) > limit:
        print(f"... {len(rows) - limit} more row(s)", file=out)


def _describe(table, out=None, limit: int = 10):
    out = out or sys.stdout
    print(f"{table.pages} page(s), {len(table.columns)} column(s), {len(table.rows)} data row(s)"
          f"{'' if table.has_header else ' (no header row found)'}", file=out)
    for w in table.warnings:
        print(f"note: {w}", file=out)
    print(file=out)
    _print_table([f"[{i}] {c.label}" for i, c in enumerate(table.columns)], table.rows, limit=limit, out=out)


def _detect_opts(args) -> dict:
    password = args.password
    if password is None and os.environ.get("PDFROWS_PASSWORD"):
        password = os.environ["PDFROWS_PASSWORD"]
    return {"password": password, "pages": args.pages, "ocr": args.ocr,
            "merge_wrapped": not args.no_merge_wrapped, "ocr_lang": args.ocr_lang}


def _expand_inputs(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        path = Path(p)
        if path.is_dir():
            found = sorted(q for q in path.iterdir() if q.suffix.lower() == ".pdf" and q.is_file())
            if not found:
                raise UsageError(f"No .pdf files in folder {p}.")
            out.extend(found)
        else:
            out.append(path)
    return out


def cmd_inspect(args):
    table = detect_table(args.pdf, **_detect_opts(args))
    if args.json:
        print(json.dumps(table.to_dict(), indent=2, ensure_ascii=False))
        return 0
    _describe(table, limit=args.rows)
    print("\nMap columns with:  pdfrows extract FILE -m FIELD=COLUMN [-m ...] [--save NAME]")
    return 0


def _extract_one(path: Path, args, store: TemplateStore, mapping, types, saved: list):
    opts = _detect_opts(args)
    if mapping:
        table = detect_table(path, **opts)
        tpl = Template.from_mapping(args.save or "unsaved", table, mapping, args.require or [], types)
        if args.save and not saved:
            existed = store.get(args.save) is not None
            where = store.save(tpl)
            saved.append(where)
            print(f"{'Updated' if existed else 'Saved'} template {args.save!r} -> {where}", file=sys.stderr)
        return Result(tpl.fields, tpl.apply(table), tpl, None, table)
    if args.template:
        tpl = store.get(args.template)
        if tpl is None:
            raise UsageError(f"No template named {args.template!r} in {store.path}")
        table = detect_table(path, **opts)
        return Result(tpl.fields, tpl.apply(table), tpl, tpl.score(table), table)
    from .templates import extract

    result = extract(path, store=store, **opts)
    print(f"{path.name}: matched template {result.template.name!r} (similarity {result.score:.2f})",
          file=sys.stderr)
    return result


def cmd_extract(args):
    store = TemplateStore(args.store)
    mapping = _parse_maps(args.map) if args.map else None
    types = _parse_types(args.type)
    if types and not mapping:
        raise UsageError("--type needs a mapping (-m). Saved templates keep their own types.")
    if args.save and not mapping:
        raise UsageError("--save needs a mapping (-m) to save.")
    inputs = _expand_inputs(args.pdf)
    many = len(inputs) > 1

    fields: list[str] | None = None
    all_rows: list[list[str]] = []
    first_failure = 0
    saved: list = []
    for path in inputs:
        try:
            result = _extract_one(path, args, store, mapping, types, saved)
        except NoTemplateMatch as e:
            print(f"{path.name}: no saved template matches this layout. Detected:\n", file=sys.stderr)
            _describe(e.table, out=sys.stderr)
            print("\nTeach it once, e.g.:\n  pdfrows extract FILE -m Date=Date -m Description=Description "
                  "--save \"My layout\"", file=sys.stderr)
            first_failure = first_failure or EXIT_NO_MATCH
            continue
        except (ExtractionError, ValueError, OSError) as e:
            if not many:
                raise
            print(f"{path.name}: error: {e}", file=sys.stderr)
            first_failure = first_failure or _exit_code(e)
            continue
        for w in result.table.warnings if result.table else []:
            print(f"{path.name}: note: {w}", file=sys.stderr)
        out_fields = list(result.fields)
        rows = result.rows
        if args.source_column:
            out_fields = [args.source_column] + out_fields
            rows = [[path.name] + r for r in rows]
        if fields is None:
            fields = out_fields
        elif out_fields != fields:
            print(f"{path.name}: error: its fields ({', '.join(out_fields)}) differ from the first file's "
                  f"({', '.join(fields)}); extract it separately.", file=sys.stderr)
            first_failure = first_failure or EXIT_ERROR
            continue
        all_rows.extend(rows)

    if fields is not None:
        _emit(fields, all_rows, args)
    return first_failure


def _emit(fields: list[str], rows: list[list[str]], args):
    if args.format == "json":
        text = json.dumps([dict(zip(fields, r)) for r in rows], indent=2, ensure_ascii=False) + "\n"
    elif args.format == "jsonl":
        text = "".join(json.dumps(dict(zip(fields, r)), ensure_ascii=False) + "\n" for r in rows)
    else:
        text = to_csv(fields, rows, delimiter="\t" if args.format == "tsv" else ",")
    if args.output and args.output != "-":
        with open(args.output, "w", encoding="utf-8", newline="") as f:
            f.write(("﻿" if args.bom and args.format in ("csv", "tsv") else "") + text)
        print(f"Wrote {len(rows)} row(s) to {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(text)
        sys.stdout.flush()


def cmd_templates(args):
    store = TemplateStore(args.store)
    if args.action == "list":
        ts = store.all()
        if not ts:
            print(f"No templates in {store.path}")
        for t in ts:
            print(f"{t.name}\tfields: {', '.join(t.fields)}\tused {t.times_used}x")
        return 0
    if args.action == "import":
        if not args.name:
            raise UsageError("templates import needs a JSON file.")
        data = json.loads(Path(args.name).read_text(encoding="utf-8"))
        items = data if isinstance(data, list) else [data]
        for d in items:
            t = Template.from_dict(d)
            Template.from_dict(t.to_dict())  # round-trip check
            print(f"Imported {t.name!r} -> {store.save(t)}")
        return 0
    if not args.name:
        raise UsageError("Template name required.")
    t = store.get(args.name)
    if t is None:
        print(f"error: no template named {args.name!r}", file=sys.stderr)
        return EXIT_ERROR
    if args.action == "show":
        print(json.dumps(t.to_dict(), indent=2, ensure_ascii=False))
        return 0
    if args.action == "export":
        text = json.dumps(t.to_dict(), indent=2, ensure_ascii=False) + "\n"
        if args.file and args.file != "-":
            Path(args.file).write_text(text, encoding="utf-8")
            print(f"Exported {t.name!r} -> {args.file}", file=sys.stderr)
        else:
            sys.stdout.write(text)
        return 0
    if args.action == "delete":
        store.delete(args.name)
        print("Deleted.")
        return 0
    return EXIT_USAGE


def cmd_check(_args):
    import platform

    import pdfplumber

    from . import ocr

    print(f"pdfrows {__version__} on Python {platform.python_version()} ({platform.system()})")
    print(f"pdfplumber {pdfplumber.__version__}")
    tess = ocr.tesseract_cmd()
    print(f"OCR (Tesseract): {tess or 'not found; scanned PDFs need it (see README)'}")
    try:
        from importlib.metadata import version

        import flask

        print(f"Web app: available (Flask {version('flask')})")
        del flask
    except ImportError:
        print('Web app: not installed (pip install "pdfrows[web]")')
    try:
        import waitress  # noqa: F401
        print("Production server: waitress")
    except ImportError:
        print("Production server: none (pdfrows serve will use the Flask development server)")
    print(f"Templates: {TemplateStore().path}")
    return 0


def cmd_serve(args):
    try:
        from .web import create_app
    except ImportError:
        print('error: the web app needs Flask. Install with:  pip install "pdfrows[web]"', file=sys.stderr)
        return EXIT_USAGE
    app = create_app()
    try:
        from waitress import serve
    except ImportError:
        print("warning: waitress is not installed, using Flask's development server. "
              'For real use: pip install "pdfrows[web]"', file=sys.stderr)
        app.run(host=args.host, port=args.port, debug=False)
        return 0
    print(f"pdfrows web app on http://{args.host}:{args.port}/  (Ctrl+C to stop)", file=sys.stderr)
    serve(app, host=args.host, port=args.port, threads=args.threads, ident="pdfrows")
    return 0


def _add_detect_options(s):
    g = s.add_argument_group("reading the PDF")
    g.add_argument("--pages", help="pages to read, e.g. 1-3,5 or -1 for the last (default: all)")
    g.add_argument("--password", help="password of an encrypted PDF (or set PDFROWS_PASSWORD)")
    g.add_argument("--ocr", action="store_true", help="read scanned pages with OCR (needs Tesseract)")
    g.add_argument("--ocr-lang", default="eng", help="Tesseract language(s), e.g. eng+deu (default: eng)")
    g.add_argument("--no-merge-wrapped", action="store_true",
                   help="keep wrapped text lines separate instead of joining them to the row above")


def build_parser():
    p = argparse.ArgumentParser(prog="pdfrows",
                                description="Rules-based PDF table extraction with reusable templates. No AI.")
    p.add_argument("--version", action="version", version=f"pdfrows {__version__}")
    p.add_argument("--store", help="template directory (default: $PDFROWS_HOME/templates or ~/.pdfrows/templates)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("inspect", help="show the detected columns of a PDF")
    s.add_argument("pdf")
    s.add_argument("--json", action="store_true", help="print the detected table as JSON")
    s.add_argument("--rows", type=int, default=10, help="sample rows to show (default 10)")
    _add_detect_options(s)
    s.set_defaults(func=cmd_inspect)

    s = sub.add_parser("extract", help="extract rows to CSV/JSON")
    s.add_argument("pdf", nargs="+", help="PDF file(s) or folder(s) of PDFs")
    s.add_argument("-o", "--output", help="output file (default: stdout)")
    s.add_argument("-m", "--map", action="append", metavar="FIELD=COL[+COL]",
                   help="map a detected column (label or index) to an output field; repeat in output order")
    s.add_argument("--require", action="append", metavar="FIELD", help="drop rows where FIELD is empty")
    s.add_argument("--type", action="append", metavar="FIELD=TYPE",
                   help="clean values: number, number:eu, number:us, date:dmy, date:mdy, date:ymd, date:%%d.%%m.%%Y")
    s.add_argument("--save", metavar="NAME", help="save the mapping as a template")
    s.add_argument("-t", "--template", help="use this template instead of auto-matching")
    s.add_argument("--format", choices=["csv", "tsv", "json", "jsonl"], default="csv")
    s.add_argument("--bom", action="store_true", help="write a UTF-8 BOM (helps Excel)")
    s.add_argument("--source-column", metavar="NAME", help="add a first column with each row's PDF file name")
    _add_detect_options(s)
    s.set_defaults(func=cmd_extract)

    s = sub.add_parser("templates", help="manage saved templates")
    s.add_argument("action", choices=["list", "show", "delete", "export", "import"])
    s.add_argument("name", nargs="?", help="template name (for import: a JSON file)")
    s.add_argument("file", nargs="?", help="export: output JSON file (default: stdout)")
    s.set_defaults(func=cmd_templates)

    s = sub.add_parser("check", help="show versions and optional features (OCR, web app)")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("serve", help="run the web app (needs pdfrows[web])")
    s.add_argument("--host", default="127.0.0.1",
                   help="address to listen on (default 127.0.0.1; use 0.0.0.0 in a container)")
    s.add_argument("--port", type=int, default=8000, help="port (default 8000)")
    s.add_argument("--threads", type=int, default=4, help="worker threads (waitress)")
    s.set_defaults(func=cmd_serve)
    return p


def _exit_code(e: BaseException) -> int:
    if isinstance(e, PasswordError):
        return EXIT_PASSWORD
    if isinstance(e, NoTextError):
        return EXIT_NO_TEXT
    if isinstance(e, UsageError):
        return EXIT_USAGE
    return EXIT_ERROR


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ExtractionError, UsageError, ValueError, OSError, KeyError) as e:
        msg = e.args[0] if isinstance(e, KeyError) and e.args else e
        print(f"error: {msg}", file=sys.stderr)
        return _exit_code(e)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        # Output piped into e.g. `head`: stop quietly.
        try:
            sys.stdout = open(os.devnull, "w")
        except OSError:
            pass
        return 0


if __name__ == "__main__":
    sys.exit(main())
