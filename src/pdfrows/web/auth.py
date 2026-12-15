"""Accounts: username + password. The first account becomes admin and is approved
automatically; every later account waits for an admin to approve it."""
import functools
import re
import sqlite3
import time

from flask import Blueprint, abort, current_app, g, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from .. import ocr
from .db import get_db


def _body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


bp = Blueprint("auth", __name__, url_prefix="/api")

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.@-]{3,64}$")
MAX_PASSWORD = 1024
# Checked against when the username does not exist, so both paths take the same time.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


@bp.before_app_request
def load_user():
    g.user = None
    uid = session.get("uid")
    if uid is not None:
        u = get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if u is None or session.get("sv") != u["session_version"]:
            session.clear()   # deleted user, or signed out everywhere (password change)
        else:
            g.user = u
    # CSRF defence for the JSON API: state-changing requests must carry a custom
    # header, which browsers will not send cross-site without a CORS preflight.
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path.startswith("/api/"):
        if request.headers.get("X-Requested-With") != "pdfrows":
            abort(403, "Missing request header.")


def user_json(u):
    return {"id": u["id"], "username": u["username"], "is_admin": bool(u["is_admin"]), "status": u["status"]}


def approved_required(view):
    @functools.wraps(view)
    def wrapped(*a, **kw):
        if g.user is None:
            return {"error": "Please sign in."}, 401
        if g.user["status"] != "approved":
            return {"error": "Your account is waiting for admin approval."}, 403
        return view(*a, **kw)
    return wrapped


def admin_required(view):
    @functools.wraps(view)
    @approved_required
    def wrapped(*a, **kw):
        if not g.user["is_admin"]:
            return {"error": "Admins only."}, 403
        return view(*a, **kw)
    return wrapped


def _sign_in(u):
    session.clear()
    session.permanent = True
    session["uid"] = u["id"]
    session["sv"] = u["session_version"]


# ----------------------------------------------------------------- rate limits

def _client_ip() -> str:
    return request.remote_addr or "unknown"


def _recent(key: str, window: float) -> int:
    db = get_db()
    now = time.time()
    db.execute("DELETE FROM rate_events WHERE at < ?", (now - 24 * 3600,))
    db.commit()
    return db.execute("SELECT COUNT(*) FROM rate_events WHERE key = ? AND at >= ?", (key, now - window)).fetchone()[0]


def _record(*keys: str):
    db = get_db()
    now = time.time()
    db.executemany("INSERT INTO rate_events (key, at) VALUES (?, ?)", [(k, now) for k in keys])
    db.commit()


def _clear(*keys: str):
    db = get_db()
    db.executemany("DELETE FROM rate_events WHERE key = ?", [(k,) for k in keys])
    db.commit()


def _too_many(message: str):
    return {"error": message}, 429


# ----------------------------------------------------------------- endpoints

@bp.get("/me")
def me():
    cfg = current_app.config
    features = {"ocr": bool(cfg["OCR_ENABLED"] and ocr.available()),
                "max_mb": cfg["MAX_CONTENT_LENGTH"] // (1024 * 1024), "max_pages": cfg["MAX_PAGES"]}
    if g.user is None:
        has_users = get_db().execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None
        return {"user": None, "first_user": not has_users,
                "registration": "open" if not has_users or cfg["REGISTRATION"] != "closed" else "closed",
                "features": features}
    return {"user": user_json(g.user), "features": features}


def _check_password(password) -> str | None:
    if not isinstance(password, str) or len(password) < 8:
        return "Password must be at least 8 characters."
    if len(password) > MAX_PASSWORD:
        return "Password is too long."
    return None


@bp.post("/register")
def register():
    data = _body()
    username = str(data.get("username") or "").strip()
    password = data.get("password") or ""
    if not USERNAME_RE.match(username):
        return {"error": "Username must be 3-64 characters: letters, digits, _ . @ -"}, 400
    err = _check_password(password)
    if err:
        return {"error": err}, 400
    ip_key = f"register:ip:{_client_ip()}"
    if _recent(ip_key, 3600) >= current_app.config["REGISTER_MAX_PER_HOUR"]:
        return _too_many("Too many sign-ups from this address. Try again later.")

    db = get_db()
    try:
        # BEGIN IMMEDIATE so two simultaneous first sign-ups cannot both become admin.
        db.execute("BEGIN IMMEDIATE")
        first = db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        if not first and current_app.config["REGISTRATION"] == "closed":
            db.rollback()
            return {"error": "Sign-ups are closed. Ask an admin for an account."}, 403
        cur = db.execute(
            "INSERT INTO users (username, password_hash, is_admin, status) VALUES (?, ?, ?, ?)",
            (username, generate_password_hash(password), int(first), "approved" if first else "pending"),
        )
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        return {"error": "That username is taken."}, 409
    _record(ip_key)
    u = db.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
    _sign_in(u)
    return {"user": user_json(u)}, 201


@bp.post("/login")
def login():
    data = _body()
    username = str(data.get("username") or "").strip()[:64]
    password = data.get("password") or ""
    if not isinstance(password, str):
        password = ""
    cfg = current_app.config
    ip_key, user_key = f"login:ip:{_client_ip()}", f"login:user:{username.lower()}"
    window = cfg["LOGIN_WINDOW_SECONDS"]
    if (_recent(user_key, window) >= cfg["LOGIN_MAX_FAILURES"]
            or _recent(ip_key, window) >= cfg["LOGIN_MAX_FAILURES"] * 4):
        return _too_many("Too many failed sign-ins. Wait 15 minutes and try again.")

    u = get_db().execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    ok = check_password_hash(u["password_hash"] if u else _DUMMY_HASH, password[:MAX_PASSWORD])
    if u is None or not ok:
        _record(ip_key, user_key)
        return {"error": "Wrong username or password."}, 401
    _clear(user_key)
    if u["status"] == "rejected":
        return {"error": "This account was not approved."}, 403
    _sign_in(u)
    return {"user": user_json(u)}


@bp.post("/logout")
def logout():
    session.clear()
    return {"ok": True}


@bp.post("/password")
def change_password():
    if g.user is None:
        return {"error": "Please sign in."}, 401
    data = _body()
    current = data.get("current_password") or ""
    new = data.get("new_password") or ""
    if not isinstance(current, str) or not check_password_hash(g.user["password_hash"], current[:MAX_PASSWORD]):
        return {"error": "Your current password is wrong."}, 400
    err = _check_password(new)
    if err:
        return {"error": err}, 400
    db = get_db()
    db.execute("UPDATE users SET password_hash = ?, session_version = session_version + 1 WHERE id = ?",
               (generate_password_hash(new), g.user["id"]))
    db.commit()
    _sign_in(db.execute("SELECT * FROM users WHERE id = ?", (g.user["id"],)).fetchone())
    return {"ok": True}


# ----------------------------------------------------------------- admin

@bp.get("/admin/users")
@admin_required
def list_users():
    rows = get_db().execute("SELECT * FROM users ORDER BY status = 'pending' DESC, created_at").fetchall()
    return {"users": [user_json(r) | {"created_at": r["created_at"]} for r in rows]}


@bp.post("/admin/users/<int:uid>")
@admin_required
def update_user(uid):
    data = _body()
    if uid == g.user["id"]:
        return {"error": "You cannot change your own account here."}, 400
    db = get_db()
    if db.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() is None:
        return {"error": "No such user."}, 404
    action = data.get("action")
    if action == "approve":
        db.execute("UPDATE users SET status = 'approved' WHERE id = ?", (uid,))
    elif action == "reject":
        db.execute("UPDATE users SET status = 'rejected', is_admin = 0, session_version = session_version + 1 "
                   "WHERE id = ?", (uid,))
    elif action == "make_admin":
        db.execute("UPDATE users SET is_admin = 1, status = 'approved' WHERE id = ?", (uid,))
    elif action == "revoke_admin":
        db.execute("UPDATE users SET is_admin = 0 WHERE id = ?", (uid,))
    elif action == "sign_out":
        db.execute("UPDATE users SET session_version = session_version + 1 WHERE id = ?", (uid,))
    elif action == "delete":
        db.execute("DELETE FROM users WHERE id = ?", (uid,))
    else:
        return {"error": "Unknown action."}, 400
    db.commit()
    return {"ok": True}
