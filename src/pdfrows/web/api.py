"""Extraction + template API. Uploaded PDFs are processed in memory and never written to disk."""
import json
import math
import re
import sqlite3

from flask import Blueprint, Response, current_app, g, request

from .. import extractor as ex
from .. import ocr
from ..normalize import check_type
from ..templates import MATCH_THRESHOLD
from ..templates import to_csv as rows_to_csv
from .auth import approved_required
from .db import get_db


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


bp = Blueprint("api", __name__, url_prefix="/api")

MAX_FIELDS = 50
MAX_ROWS = 100_000
MAX_COLUMNS = 200
MAX_CELL = 10_000


# ----------------------------------------------------------------- helpers

def _template_json(t):
    return {
        "id": t["id"],
        "name": t["name"],
        "fields": json.loads(t["fields"]),
        "required": json.loads(t["required"]),
        "columns": json.loads(t["columns"]),
        "signature": json.loads(t["signature"]),
        "types": json.loads(t["types"] or "{}"),
        "times_used": t["times_used"],
        "updated_at": t["updated_at"],
    }


def _clean_fields(raw) -> list[str]:
    if not isinstance(raw, list) or not raw:
        raise ValueError("Add at least one output field.")
    fields = [str(f).strip() for f in raw]
    if any(not f or len(f) > 100 for f in fields):
        raise ValueError("Field names must be 1-100 characters.")
    if len(set(f.lower() for f in fields)) != len(fields):
        raise ValueError("Field names must be unique.")
    if len(fields) > MAX_FIELDS:
        raise ValueError(f"At most {MAX_FIELDS} fields.")
    return fields


def _clean_mapping(data):
    """Validate {fields, assign, required, types, rows?} from the client."""
    fields = _clean_fields(data.get("fields"))
    assign = data.get("assign")
    if not isinstance(assign, list) or len(assign) > MAX_COLUMNS:
        raise ValueError("Missing column mapping.")
    assign = [a if isinstance(a, str) and a in fields else None for a in assign]
    if not any(assign):
        raise ValueError("Map at least one detected column to a field.")
    req = data.get("required") or []
    required = [r for r in req if isinstance(r, str) and r in fields] if isinstance(req, list) else []
    return fields, assign, required, _clean_types(data.get("types"), fields)


def _clean_types(raw, fields) -> dict:
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("Invalid field types.")
    out = {}
    for f, t in raw.items():
        if f in fields and isinstance(t, str):
            t = check_type(t)
            if t != "text":
                out[f] = t
    return out


def _clean_rows(raw) -> list[list[str]]:
    if not isinstance(raw, list) or len(raw) > MAX_ROWS:
        raise ValueError("Invalid rows.")
    return [[str(v)[:MAX_CELL] for v in r[:MAX_COLUMNS]] for r in raw if isinstance(r, list)]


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
    cfg = current_app.config
    want_ocr = request.form.get("ocr") == "1"
    ocr_ok = bool(cfg["OCR_ENABLED"] and ocr.available())
    if want_ocr and not ocr_ok:
        return {"error": "OCR is not available on this server.", "code": "no_ocr"}, 400
    pdf_bytes = f.read()  # kept in memory only
    try:
        table = ex.detect_table(pdf_bytes, password=request.form.get("password") or None,
                                pages=(request.form.get("pages") or "").strip() or None,
                                ocr=want_ocr, max_pages=cfg["MAX_PAGES"])
    except ex.PasswordError as e:
        return {"error": str(e), "code": "password"}, 422
    except ex.NoTextError as e:
        msg = str(e) if ocr_ok else str(e).replace(
            " Turn on OCR to read it (needs Tesseract installed).", " OCR is not available on this server.")
        return {"error": msg, "code": "no_text", "ocr_available": ocr_ok}, 422
    except ex.ExtractionError as e:
        return {"error": str(e), "code": "no_table"}, 422
    except ValueError as e:   # bad page selection
        return {"error": str(e), "code": "bad_pages"}, 400
    finally:
        del pdf_bytes

    result = {"filename": f.filename, "table": table.to_dict(), "template": None, "output": None}
    if request.args.get("auto", "1") != "0":
        tpl, score = _best_template(table.signature())
        if tpl is not None:
            t = _template_json(tpl)
            assign = ex.resolve_template(t["columns"], table.signature())
            if any(assign):
                rows = ex.apply_mapping(table.rows, t["fields"], assign, t["required"], t["types"])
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
    data = _body()
    try:
        fields, assign, required, types = _clean_mapping(data)
        rows = _clean_rows(data.get("rows"))
    except ValueError as e:
        return {"error": str(e)}, 400
    return {"fields": fields, "rows": ex.apply_mapping(rows, fields, assign, required, types)}


@bp.post("/csv")
@approved_required
def to_csv():
    data = _body()
    try:
        fields = _clean_fields(data.get("fields"))
        rows = _clean_rows(data.get("rows"))
    except ValueError as e:
        return {"error": str(e)}, 400
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(data.get("filename") or "extracted"))[:80].strip("._") or "extracted"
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
    name = str(data.get("name") or "").strip()
    if not name or len(name) > 100:
        raise ValueError("Give the template a name (up to 100 characters).")
    fields, assign, required, types = _clean_mapping(data)
    signature = data.get("signature")
    if not isinstance(signature, list) or len(signature) != len(assign):
        raise ValueError("Missing layout signature.")
    sig = []
    for c in signature:
        xc = float(c.get("xc") or 0)
        if not math.isfinite(xc) or not 0 <= xc <= 1:
            raise ValueError("Invalid layout signature.")
        sig.append({"label": str(c.get("label") or "")[:200], "xc": xc})
    columns = [s | {"field": a} for s, a in zip(sig, assign) if a]
    return name, fields, required, columns, sig, types


@bp.post("/templates")
@approved_required
def create_template():
    try:
        name, fields, required, columns, sig, types = _template_payload(_body())
    except ValueError as e:
        return {"error": str(e) or "Invalid template."}, 400
    except (TypeError, AttributeError):
        return {"error": "Invalid template."}, 400
    db = get_db()
    count = db.execute("SELECT COUNT(*) FROM templates WHERE user_id = ?", (g.user["id"],)).fetchone()[0]
    if count >= current_app.config["MAX_TEMPLATES_PER_USER"]:
        return {"error": "You have reached the template limit. Delete some first."}, 400
    try:
        cur = db.execute(
            "INSERT INTO templates (user_id, name, fields, required, columns, signature, types) "
            "VALUES (?,?,?,?,?,?,?)",
            (g.user["id"], name, json.dumps(fields), json.dumps(required), json.dumps(columns), json.dumps(sig),
             json.dumps(types)),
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
        name, fields, required, columns, sig, types = _template_payload(_body())
    except ValueError as e:
        return {"error": str(e) or "Invalid template."}, 400
    except (TypeError, AttributeError):
        return {"error": "Invalid template."}, 400
    db = get_db()
    try:
        db.execute(
            "UPDATE templates SET name=?, fields=?, required=?, columns=?, signature=?, types=?, "
            "updated_at=datetime('now') WHERE id=? AND user_id=?",
            (name, json.dumps(fields), json.dumps(required), json.dumps(columns), json.dumps(sig),
             json.dumps(types), tid, g.user["id"]),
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
