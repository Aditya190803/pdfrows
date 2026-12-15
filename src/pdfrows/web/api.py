"""Extraction + template API. Uploaded PDFs are processed in memory and never written to disk."""
import json
import re
import sqlite3

from flask import Blueprint, Response, g, request

from .. import extractor as ex
from ..templates import MATCH_THRESHOLD, to_csv as rows_to_csv
from .auth import approved_required
from .db import get_db

bp = Blueprint("api", __name__, url_prefix="/api")

MAX_FIELDS = 50
MAX_ROWS = 100_000


# ----------------------------------------------------------------- helpers

def _template_json(t):
    return {
        "id": t["id"],
        "name": t["name"],
        "fields": json.loads(t["fields"]),
        "required": json.loads(t["required"]),
        "columns": json.loads(t["columns"]),
        "signature": json.loads(t["signature"]),
        "times_used": t["times_used"],
        "updated_at": t["updated_at"],
    }


def _clean_fields(raw) -> list[str]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("Add at least one output field.")
    fields = [str(f).strip() for f in raw]
    if any(not f for f in fields):
        raise ValueError("Field names cannot be empty.")
    if len(set(f.lower() for f in fields)) != len(fields):
        raise ValueError("Field names must be unique.")
    if len(fields) > MAX_FIELDS:
        raise ValueError(f"At most {MAX_FIELDS} fields.")
    return fields


def _clean_mapping(data):
    """Validate {fields, assign, required, rows?} from the client."""
    fields = _clean_fields(data.get("fields"))
    assign = data.get("assign")
    if not isinstance(assign, list):
        raise ValueError("Missing column mapping.")
    assign = [a if a in fields else None for a in assign]
    if not any(assign):
        raise ValueError("Map at least one detected column to a field.")
    required = [r for r in (data.get("required") or []) if r in fields]
    return fields, assign, required


def _clean_rows(raw) -> list[list[str]]:
    if not isinstance(raw, list) or len(raw) > MAX_ROWS:
        raise ValueError("Invalid rows.")
    return [[str(v) for v in r] for r in raw if isinstance(r, list)]


def _best_template(signature):
    rows = get_db().execute("SELECT * FROM templates WHERE user_id = ?", (g.user["id"],)).fetchall()
    best, best_score = None, 0.0
    for t in rows:
        s = ex.match_score(json.loads(t["signature"]), signature)
        if s > best_score:
            best, best_score = t, s
    return (best, best_score) if best_score >= MATCH_THRESHOLD else (None, best_score)


# ----------------------------------------------------------------- extraction

@bp.post("/extract")
@approved_required
def extract():
    f = request.files.get("file")
    if f is None or not f.filename:
        return {"error": "Choose a PDF file to upload."}, 400
    pdf_bytes = f.read()  # kept in memory only
    try:
        table = ex.detect_table(pdf_bytes)
    except ex.NoTextError as e:
        return {"error": str(e), "code": "no_text"}, 422
    except ex.ExtractionError as e:
        return {"error": str(e), "code": "no_table"}, 422
    finally:
        del pdf_bytes

    result = {"filename": f.filename, "table": table.to_dict(), "template": None, "output": None}
    if request.args.get("auto", "1") != "0":
        tpl, score = _best_template(table.signature())
        if tpl is not None:
            t = _template_json(tpl)
            assign = ex.resolve_template(t["columns"], table.signature())
            if any(assign):
                rows = ex.apply_mapping(table.rows, t["fields"], assign, t["required"])
                db = get_db()
                db.execute("UPDATE templates SET times_used = times_used + 1 WHERE id = ?", (t["id"],))
                db.commit()
                t["times_used"] += 1
                result["template"] = t | {"score": round(score, 3), "assign": assign}
                result["output"] = {"fields": t["fields"], "rows": rows}
    return result


@bp.post("/apply")
@approved_required
def apply():
    data = request.get_json(silent=True) or {}
    try:
        fields, assign, required = _clean_mapping(data)
        rows = _clean_rows(data.get("rows"))
    except ValueError as e:
        return {"error": str(e)}, 400
    return {"fields": fields, "rows": ex.apply_mapping(rows, fields, assign, required)}


@bp.post("/csv")
@approved_required
def to_csv():
    data = request.get_json(silent=True) or {}
    try:
        fields = _clean_fields(data.get("fields"))
        rows = _clean_rows(data.get("rows"))
    except ValueError as e:
        return {"error": str(e)}, 400
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(data.get("filename") or "extracted"))[:80]
    name = re.sub(r"\.pdf$", "", name, flags=re.I) + ".csv"
    # UTF-8 BOM so Excel opens non-ASCII text correctly.
    return Response("\ufeff" + rows_to_csv(fields, rows), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ----------------------------------------------------------------- templates

@bp.get("/templates")
@approved_required
def list_templates():
    rows = get_db().execute(
        "SELECT * FROM templates WHERE user_id = ? ORDER BY updated_at DESC", (g.user["id"],)
    ).fetchall()
    return {"templates": [_template_json(t) for t in rows]}


def _template_payload(data):
    name = (data.get("name") or "").strip()
    if not name or len(name) > 100:
        raise ValueError("Give the template a name (up to 100 characters).")
    fields, assign, required = _clean_mapping(data)
    signature = data.get("signature")
    if not isinstance(signature, list) or len(signature) != len(assign):
        raise ValueError("Missing layout signature.")
    sig = [{"label": str(c.get("label") or ""), "xc": float(c.get("xc") or 0)} for c in signature]
    columns = [s | {"field": a} for s, a in zip(sig, assign) if a]
    return name, fields, required, columns, sig


@bp.post("/templates")
@approved_required
def create_template():
    try:
        name, fields, required, columns, sig = _template_payload(request.get_json(silent=True) or {})
    except (ValueError, TypeError, AttributeError) as e:
        return {"error": str(e) or "Invalid template."}, 400
    db = get_db()
    try:
        cur = db.execute(
            "INSERT INTO templates (user_id, name, fields, required, columns, signature) VALUES (?,?,?,?,?,?)",
            (g.user["id"], name, json.dumps(fields), json.dumps(required), json.dumps(columns), json.dumps(sig)),
        )
        db.commit()
    except sqlite3.IntegrityError:
        return {"error": "You already have a template with that name."}, 409
    t = db.execute("SELECT * FROM templates WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"template": _template_json(t)}, 201


def _own_template(tid):
    return get_db().execute(
        "SELECT * FROM templates WHERE id = ? AND user_id = ?", (tid, g.user["id"])
    ).fetchone()


@bp.put("/templates/<int:tid>")
@approved_required
def update_template(tid):
    if _own_template(tid) is None:
        return {"error": "Template not found."}, 404
    try:
        name, fields, required, columns, sig = _template_payload(request.get_json(silent=True) or {})
    except (ValueError, TypeError, AttributeError) as e:
        return {"error": str(e) or "Invalid template."}, 400
    db = get_db()
    try:
        db.execute(
            "UPDATE templates SET name=?, fields=?, required=?, columns=?, signature=?, updated_at=datetime('now') "
            "WHERE id=? AND user_id=?",
            (name, json.dumps(fields), json.dumps(required), json.dumps(columns), json.dumps(sig), tid, g.user["id"]),
        )
        db.commit()
    except sqlite3.IntegrityError:
        return {"error": "You already have a template with that name."}, 409
    return {"template": _template_json(_own_template(tid))}


@bp.delete("/templates/<int:tid>")
@approved_required
def delete_template(tid):
    db = get_db()
    cur = db.execute("DELETE FROM templates WHERE id = ? AND user_id = ?", (tid, g.user["id"]))
    db.commit()
    if cur.rowcount == 0:
        return {"error": "Template not found."}, 404
    return {"ok": True}
