"""pdfrows command line.

  pdfrows inspect FILE.pdf                      show detected columns + sample rows
  pdfrows extract FILE.pdf -o out.csv           auto-match a saved template
  pdfrows extract FILE.pdf -m Date=Date -m Description=Description \\
          -m Amount=Debit+Credit --require Date --save "My bank"   teach a layout
  pdfrows templates list | show NAME | delete NAME
  pdfrows serve                                 web app (pip install "pdfrows[web]")
"""
from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .extractor import ExtractionError, NoTextError, detect_table
from .templates import NoTemplateMatch, Result, Template, TemplateStore, to_csv


def _parse_maps(items: list[str]) -> dict[str, list[str]]:
    """-m 'Date=Date' -m 'Amount=Debit+Credit'  or  -m 'Date=0,Description=1'"""
    mapping: dict[str, list[str]] = {}
    for item in items:
        for part in item.split(","):
            part = part.strip()
            if not part:
                continue
            if "=" not in part:
                raise ValueError(f"Bad mapping {part!r}: use FIELD=COLUMN (COLUMN is a header label or 0-based index).")
            fname, cols = part.split("=", 1)
            fname = fname.strip()
            refs = [c.strip() for c in cols.split("+") if c.strip()]
            if not fname or not refs:
                raise ValueError(f"Bad mapping {part!r}.")
            mapping.setdefault(fname, []).extend(refs)
    return mapping


def _print_table(headers: list[str], rows: list[list[str]], limit: int | None = None, out=sys.stdout):
    shown = rows if limit is None else rows[:limit]
    widths = [len(h) for h in headers]
    for r in shown:
        for i, v in enumerate(r[: len(headers)]):
            widths[i] = min(40, max(widths[i], len(v)))
    fmt = lambda r: "  ".join(str(v)[:40].ljust(widths[i]) for i, v in enumerate(r))
    print(fmt(headers), file=out)
    print("  ".join("-" * w for w in widths), file=out)
    for r in shown:
        print(fmt(r), file=out)
    if limit is not None and len(rows) > limit:
        print(f"... {len(rows) - limit} more row(s)", file=out)


def _describe(table, out=sys.stdout):
    print(f"{table.pages} page(s), {len(table.columns)} column(s), {len(table.rows)} data row(s)"
          f"{'' if table.has_header else ' (no header row found)'}", file=out)
    for w in table.warnings:
        print(f"note: {w}", file=out)
    print(file=out)
    _print_table([f"[{i}] {c.label}" for i, c in enumerate(table.columns)], table.rows, limit=10, out=out)


def _emit(result: Result, args):
    if args.format == "json":
        text = json.dumps(result.to_dicts(), indent=2, ensure_ascii=False) + "\n"
    else:
        text = to_csv(result.fields, result.rows)
    if args.output and args.output != "-":
        with open(args.output, "w", encoding="utf-8", newline="") as f:
            f.write(("\ufeff" if args.bom and args.format == "csv" else "") + text)
        print(f"Wrote {len(result.rows)} row(s) to {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(text)


def cmd_inspect(args):
    _describe(detect_table(args.pdf))
    print("\nMap columns with:  pdfrows extract FILE -m FIELD=COLUMN [-m ...] [--save NAME]")
    return 0


def cmd_extract(args):
    store = TemplateStore(args.store)
    if args.map:
        mapping = _parse_maps(args.map)
        table = detect_table(args.pdf)
        tpl = Template.from_mapping(args.save or "unsaved", table, mapping, args.require or [])
        result = Result(tpl.fields, tpl.apply(table), tpl, None, table)
        if args.save:
            existed = store.get(args.save) is not None
            path = store.save(tpl)
            print(f"{'Updated' if existed else 'Saved'} template {args.save!r} -> {path}", file=sys.stderr)
    else:
        try:
            if args.template:
                tpl = store.get(args.template)
                if tpl is None:
                    print(f"error: no template named {args.template!r} in {store.path}", file=sys.stderr)
                    return 2
                table = detect_table(args.pdf)
                result = Result(tpl.fields, tpl.apply(table), tpl, tpl.score(table), table)
            else:
                from .templates import extract
                result = extract(args.pdf, store=store)
                print(f"Matched template {result.template.name!r} (similarity {result.score:.2f})", file=sys.stderr)
        except NoTemplateMatch as e:
            print("No saved template matches this layout. Detected:\n", file=sys.stderr)
            _describe(e.table, out=sys.stderr)
            print("\nTeach it once, e.g.:\n  pdfrows extract FILE -m Date=Date -m Description=Description "
                  "--save \"My layout\"", file=sys.stderr)
            return 3
    _emit(result, args)
    return 0


def cmd_templates(args):
    store = TemplateStore(args.store)
    if args.action == "list":
        ts = store.all()
        if not ts:
            print(f"No templates in {store.path}")
        for t in ts:
            print(f"{t.name}\tfields: {', '.join(t.fields)}\tused {t.times_used}x")
        return 0
    if not args.name:
        print("error: template name required", file=sys.stderr)
        return 2
    if args.action == "show":
        t = store.get(args.name)
        if t is None:
            print(f"error: no template named {args.name!r}", file=sys.stderr)
            return 1
        print(json.dumps(t.to_dict(), indent=2, ensure_ascii=False))
        return 0
    if args.action == "delete":
        ok = store.delete(args.name)
        print("Deleted." if ok else f"No template named {args.name!r}.")
        return 0 if ok else 1
    return 2


def cmd_serve(args):
    try:
        from .web import create_app
    except ImportError:
        print('error: the web app needs Flask. Install with:  pip install "pdfrows[web]"', file=sys.stderr)
        return 2
    create_app().run(host=args.host, port=args.port, debug=False)
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="pdfrows", description="Rules-based PDF table extraction with reusable templates. No AI.")
    p.add_argument("--version", action="version", version=f"pdfrows {__version__}")
    p.add_argument("--store", help="template directory (default: $PDFROWS_HOME/templates or ~/.pdfrows/templates)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("inspect", help="show the detected columns of a PDF")
    s.add_argument("pdf")
    s.set_defaults(func=cmd_inspect)

    s = sub.add_parser("extract", help="extract rows to CSV/JSON")
    s.add_argument("pdf")
    s.add_argument("-o", "--output", help="output file (default: stdout)")
    s.add_argument("-m", "--map", action="append", metavar="FIELD=COL[+COL]",
                   help="map a detected column (label or index) to an output field; repeat in output order")
    s.add_argument("--require", action="append", metavar="FIELD", help="drop rows where FIELD is empty")
    s.add_argument("--save", metavar="NAME", help="save the mapping as a template")
    s.add_argument("-t", "--template", help="use this template instead of auto-matching")
    s.add_argument("--format", choices=["csv", "json"], default="csv")
    s.add_argument("--bom", action="store_true", help="write a UTF-8 BOM (helps Excel)")
    s.set_defaults(func=cmd_extract)

    s = sub.add_parser("templates", help="manage saved templates")
    s.add_argument("action", choices=["list", "show", "delete"])
    s.add_argument("name", nargs="?")
    s.set_defaults(func=cmd_templates)

    s = sub.add_parser("serve", help="run the web app (needs pdfrows[web])")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.set_defaults(func=cmd_serve)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except NoTextError as e:
        print(f"error: {e}", file=sys.stderr)
        return 4
    except (ExtractionError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
