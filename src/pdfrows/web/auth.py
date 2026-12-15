"""Accounts: username + password. The first account becomes admin and is approved
automatically; every later account waits for an admin to approve it."""
import functools
import re
import sqlite3

from flask import Blueprint, abort, g, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db

bp = Blueprint("auth", __name__, url_prefix="/api")

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.@-]{3,64}$")


@bp.before_app_request
def load_user():
    g.user = None
    uid = session.get("uid")
    if uid is not None:
        g.user = get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if g.user is None:
            session.clear()
    # CSRF defence for the JSON API: state-changing requests must carry a custom
    # header, which browsers will not send cross-site without a CORS preflight.
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.path.startswith("/api/"):
        if request.headers.get("X-Requested-With") != "pdfrows":
            abort(403)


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


@bp.get("/me")
def me():
    if g.user is None:
        has_users = get_db().execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None
        return {"user": None, "first_user": not has_users}
    return {"user": user_json(g.user)}


@bp.post("/register")
def register():
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if not USERNAME_RE.match(username):
        return {"error": "Username must be 3-64 characters: letters, digits, _ . @ -"}, 400
    if len(password) < 8:
        return {"error": "Password must be at least 8 characters."}, 400

    db = get_db()
    try:
        # BEGIN IMMEDIATE so two simultaneous first sign-ups cannot both become admin.
        db.execute("BEGIN IMMEDIATE")
        first = db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        cur = db.execute(
            "INSERT INTO users (username, password_hash, is_admin, status) VALUES (?, ?, ?, ?)",
            (username, generate_password_hash(password), int(first), "approved" if first else "pending"),
        )
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        return {"error": "That username is taken."}, 409
    session.clear()
    session["uid"] = cur.lastrowid
    u = db.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"user": user_json(u)}, 201


@bp.post("/login")
def login():
    data = request.get_json(silent=True) or {}
    u = get_db().execute("SELECT * FROM users WHERE username = ?", ((data.get("username") or "").strip(),)).fetchone()
    if u is None or not check_password_hash(u["password_hash"], data.get("password") or ""):
        return {"error": "Wrong username or password."}, 401
    if u["status"] == "rejected":
        return {"error": "This account was not approved."}, 403
    session.clear()
    session["uid"] = u["id"]
    return {"user": user_json(u)}


@bp.post("/logout")
def logout():
    session.clear()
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
    data = request.get_json(silent=True) or {}
    if uid == g.user["id"]:
        return {"error": "You cannot change your own account here."}, 400
    db = get_db()
    if db.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() is None:
        return {"error": "No such user."}, 404
    action = data.get("action")
    if action == "approve":
        db.execute("UPDATE users SET status = 'approved' WHERE id = ?", (uid,))
    elif action == "reject":
        db.execute("UPDATE users SET status = 'rejected' WHERE id = ?", (uid,))
    elif action == "make_admin":
        db.execute("UPDATE users SET is_admin = 1, status = 'approved' WHERE id = ?", (uid,))
    elif action == "revoke_admin":
        db.execute("UPDATE users SET is_admin = 0 WHERE id = ?", (uid,))
    elif action == "delete":
        db.execute("DELETE FROM users WHERE id = ?", (uid,))
    else:
        return {"error": "Unknown action."}, 400
    db.commit()
    return {"ok": True}
