"""Web app: security headers, sign-in limits, sessions, validation and upload options."""
import io
import os
import sqlite3

import pytest

from pdfrows import ocr
from pdfrows.web import create_app

H = {"X-Requested-With": "pdfrows"}


def make(tmp_path, **cfg):
    return create_app({"TESTING": True, "DATABASE": str(tmp_path / "t.sqlite"), **cfg})


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("PDFROWS_HOME", str(tmp_path))
    return make(tmp_path)


def reg(c, name, pw="password123"):
    return c.post("/api/register", json={"username": name, "password": pw}, headers=H)


def login(c, name, pw="password123"):
    return c.post("/api/login", json={"username": name, "password": pw}, headers=H)


def upload(c, path, **form):
    with open(path, "rb") as f:
        return c.post("/api/extract", data={"file": (f, path.name), **form}, headers=H,
                      content_type="multipart/form-data")


def test_security_headers_and_health(app):
    c = app.test_client()
    r = c.get("/")
    assert r.status_code == 200
    csp = r.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "unsafe-inline" not in csp
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert c.get("/api/me").headers["Cache-Control"] == "no-store"
    assert c.get("/healthz").json == {"ok": True}
    nf = c.get("/api/nothing-here")
    assert nf.status_code == 404 and "error" in nf.json


def test_session_cookie_flags(app):
    c = app.test_client()
    r = reg(c, "alice")
    cookie = r.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_bad_json_bodies(app):
    c = app.test_client()
    for body in ([1, 2], "text", None, 5):
        assert c.post("/api/register", json=body, headers=H).status_code == 400
        assert c.post("/api/login", json=body, headers=H).status_code == 401
    reg(c, "alice")
    for body in ([1], {"fields": "x"}, {"fields": ["A"], "assign": "x"}, {"fields": ["A"], "assign": ["A"],
                                                                         "rows": "x"}):
        assert c.post("/api/apply", json=body, headers=H).status_code == 400
    r = c.post("/api/templates", json={"name": "T", "fields": ["A"], "assign": ["A"],
                                       "signature": [{"label": "x", "xc": float("nan")}]}, headers=H)
    assert r.status_code == 400
    r = c.post("/api/templates", json={"name": "T", "fields": ["A"], "assign": ["A"],
                                       "signature": [{"label": "x", "xc": 7}]}, headers=H)
    assert r.status_code == 400
    r = c.post("/api/templates", json={"name": "T", "fields": ["A"], "assign": ["A"], "types": {"A": "money"},
                                       "signature": [{"label": "x", "xc": 0.5}]}, headers=H)
    assert r.status_code == 400


def test_login_rate_limit(app):
    c = app.test_client()
    reg(c, "alice")
    c.post("/api/logout", headers=H)
    for _ in range(5):
        assert login(c, "alice", "wrong-password").status_code == 401
    r = login(c, "alice")
    assert r.status_code == 429      # locked even with the right password
    assert login(c, "bob", "whatever1").status_code == 401   # other names are not locked yet


def test_login_success_clears_failures(app):
    c = app.test_client()
    reg(c, "alice")
    for _ in range(4):
        login(c, "alice", "wrong-password")
    assert login(c, "alice").status_code == 200
    for _ in range(4):
        assert login(c, "alice", "wrong-password").status_code == 401


def test_password_change_signs_out_other_sessions(app):
    a1, a2 = app.test_client(), app.test_client()
    reg(a1, "alice")
    login(a2, "alice")
    assert a2.get("/api/templates").status_code == 200
    r = a1.post("/api/password", json={"current_password": "nope", "new_password": "newpassword1"}, headers=H)
    assert r.status_code == 400
    r = a1.post("/api/password", json={"current_password": "password123", "new_password": "short"}, headers=H)
    assert r.status_code == 400
    r = a1.post("/api/password", json={"current_password": "password123", "new_password": "newpassword1"},
                headers=H)
    assert r.status_code == 200
    assert a1.get("/api/templates").status_code == 200     # this browser stays signed in
    assert a2.get("/api/templates").status_code == 401     # the other one is signed out
    assert login(a2, "alice").status_code == 401
    assert login(a2, "alice", "newpassword1").status_code == 200


def test_admin_sign_out_and_reject(app):
    admin, bob = app.test_client(), app.test_client()
    reg(admin, "alice")
    reg(bob, "bob")
    admin.post("/api/admin/users/2", json={"action": "approve"}, headers=H)
    assert bob.get("/api/templates").status_code == 200
    admin.post("/api/admin/users/2", json={"action": "sign_out"}, headers=H)
    assert bob.get("/api/templates").status_code == 401
    login(bob, "bob")
    admin.post("/api/admin/users/2", json={"action": "reject"}, headers=H)
    assert bob.get("/api/templates").status_code == 401
    assert login(bob, "bob").status_code == 403
    assert admin.post("/api/admin/users/1", json={"action": "delete"}, headers=H).status_code == 400
    assert admin.post("/api/admin/users/2", json={"action": "explode"}, headers=H).status_code == 400
    assert admin.post("/api/admin/users/99", json={"action": "approve"}, headers=H).status_code == 404


def test_registration_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("PDFROWS_HOME", str(tmp_path))
    app = make(tmp_path, REGISTRATION="closed")
    c = app.test_client()
    assert c.get("/api/me").json["registration"] == "open"     # the first user can still sign up
    assert reg(c, "alice").status_code == 201
    other = app.test_client()
    assert other.get("/api/me").json["registration"] == "closed"
    assert reg(other, "bob").status_code == 403


def test_registration_rate_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("PDFROWS_HOME", str(tmp_path))
    app = make(tmp_path, REGISTER_MAX_PER_HOUR=2)
    c = app.test_client()
    assert reg(c, "user1").status_code == 201
    assert reg(c, "user2").status_code == 201
    assert reg(c, "user3").status_code == 429


def test_types_saved_and_applied(app, samples):
    c = app.test_client()
    reg(c, "alice")
    d = samples["dir"]
    t = upload(c, d / "bank_statement.pdf").json["table"]
    fields, assign = ["Date", "Balance"], ["Date", None, None, None, "Balance"]
    types = {"Date": "date:dmy", "Balance": "number", "Nope": "number"}
    r = c.post("/api/templates", json={"name": "Bank", "fields": fields, "assign": assign, "types": types,
                                       "signature": t["signature"]}, headers=H)
    assert r.status_code == 201
    assert c.get("/api/templates").json["templates"][0]["types"] == {"Date": "date:dmy", "Balance": "number"}
    out = upload(c, d / "bank_statement_2.pdf").json["output"]
    assert out["rows"][0][0] == "2026-12-01" and "," not in out["rows"][0][1]


def test_upload_password_pages_and_bad_files(app, samples):
    c = app.test_client()
    reg(c, "alice")
    d = samples["dir"]
    r = upload(c, d / "encrypted.pdf")
    assert r.status_code == 422 and r.json["code"] == "password"
    r = upload(c, d / "encrypted.pdf", password="secret")
    assert r.status_code == 200 and len(r.json["table"]["rows"]) == len(samples["enc_rows"])
    r = upload(c, d / "bank_statement.pdf", pages="1")
    assert r.status_code == 200 and 0 < len(r.json["table"]["rows"]) < 45
    assert upload(c, d / "bank_statement.pdf", pages="0").json["code"] == "bad_pages"
    junk = d.parent / "junk.pdf"
    junk.write_bytes(b"hello, not a pdf")
    try:
        r = upload(c, junk)
        assert r.status_code == 422 and r.json["code"] == "no_table"
    finally:
        junk.unlink()
    assert c.post("/api/extract", data={}, headers=H).status_code == 400


def test_page_limit(tmp_path, monkeypatch, samples):
    monkeypatch.setenv("PDFROWS_HOME", str(tmp_path))
    c = make(tmp_path, MAX_PAGES=1).test_client()
    reg(c, "alice")
    r = upload(c, samples["dir"] / "bank_statement.pdf")
    assert r.status_code == 422 and "page" in r.json["error"]


def test_upload_too_large(tmp_path, monkeypatch, samples):
    monkeypatch.setenv("PDFROWS_HOME", str(tmp_path))
    c = make(tmp_path, MAX_CONTENT_LENGTH=1000).test_client()
    reg(c, "alice")
    r = upload(c, samples["dir"] / "bank_statement.pdf")
    assert r.status_code == 413 and "error" in r.json


def test_ocr_switched_off(tmp_path, monkeypatch, samples):
    monkeypatch.setenv("PDFROWS_HOME", str(tmp_path))
    c = make(tmp_path, OCR_ENABLED=False).test_client()
    reg(c, "alice")
    assert c.get("/api/me").json["features"]["ocr"] is False
    assert upload(c, samples["dir"] / "scanned_statement.pdf", ocr="1").json["code"] == "no_ocr"
    r = upload(c, samples["dir"] / "scanned_statement.pdf")
    assert r.json["code"] == "no_text" and r.json["ocr_available"] is False and "Tesseract" not in r.json["error"]


@pytest.mark.skipif(not ocr.available(), reason="Tesseract is not installed")
def test_ocr_upload(app, samples):
    c = app.test_client()
    reg(c, "alice")
    assert c.get("/api/me").json["features"]["ocr"] is True
    r = upload(c, samples["dir"] / "scanned_statement.pdf", ocr="1")
    assert r.status_code == 200
    assert r.json["table"]["rows"] == [list(x) for x in samples["scan_rows"]]


def test_template_limit_and_csv_name(tmp_path, monkeypatch):
    monkeypatch.setenv("PDFROWS_HOME", str(tmp_path))
    c = make(tmp_path, MAX_TEMPLATES_PER_USER=1).test_client()
    reg(c, "alice")
    body = {"fields": ["A"], "assign": ["A"], "signature": [{"label": "x", "xc": 0.5}]}
    assert c.post("/api/templates", json={"name": "one", **body}, headers=H).status_code == 201
    assert c.post("/api/templates", json={"name": "two", **body}, headers=H).status_code == 400
    r = c.post("/api/csv", json={"fields": ["A"], "rows": [["=1+1"]], "filename": '../"evil".pdf'}, headers=H)
    assert r.headers["Content-Disposition"] == 'attachment; filename="evil_.csv"'
    assert r.data.decode("utf-8-sig") == "A\r\n'=1+1\r\n"


def test_migrates_0_1_database(tmp_path, monkeypatch):
    """A database made by 0.1.0 (no types / session_version columns) is upgraded in place."""
    monkeypatch.setenv("PDFROWS_HOME", str(tmp_path))
    db = sqlite3.connect(tmp_path / "t.sqlite")
    db.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
            password_hash TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL DEFAULT (datetime('now')));
        CREATE TABLE templates (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, name TEXT NOT NULL,
            fields TEXT NOT NULL, required TEXT NOT NULL DEFAULT '[]', columns TEXT NOT NULL, signature TEXT NOT NULL,
            times_used INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE(user_id, name));
    """)
    from werkzeug.security import generate_password_hash
    db.execute("INSERT INTO users (username, password_hash, is_admin, status) VALUES ('alice', ?, 1, 'approved')",
               (generate_password_hash("password123"),))
    db.execute("INSERT INTO templates (user_id, name, fields, columns, signature) VALUES "
               "(1, 'Old', '[\"A\"]', '[{\"label\": \"x\", \"xc\": 0.5, \"field\": \"A\"}]', "
               "'[{\"label\": \"x\", \"xc\": 0.5}]')")
    db.commit()
    db.close()
    c = make(tmp_path).test_client()
    assert login(c, "alice").status_code == 200
    t = c.get("/api/templates").json["templates"][0]
    assert t["name"] == "Old" and t["types"] == {}


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_data_folder_is_private(tmp_path, monkeypatch):
    monkeypatch.setenv("PDFROWS_HOME", str(tmp_path / "home"))
    create_app()
    web = tmp_path / "home" / "web"
    assert web.stat().st_mode & 0o077 == 0
    assert (web / "secret_key").stat().st_mode & 0o077 == 0


def test_uploads_stay_in_memory(app, monkeypatch):
    """Werkzeug spools uploads over 500 KB to a temporary file; the app must not."""
    import werkzeug.formparser as formparser
    from flask import request

    def no_disk(*_a, **_kw):
        raise AssertionError("upload was written to a temporary file")

    monkeypatch.setattr(formparser, "SpooledTemporaryFile", no_disk)
    monkeypatch.setattr(formparser, "TemporaryFile", no_disk, raising=False)   # only on some platforms
    big = b"%PDF-1.4\n" + b"0" * 2_000_000
    with app.test_request_context("/api/extract", method="POST", headers=H,
                                  data={"file": (io.BytesIO(big), "big.pdf")},
                                  content_type="multipart/form-data"):
        f = request.files["file"]
        assert isinstance(f.stream, io.BytesIO)
        assert f.read() == big
