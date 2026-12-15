"""Optional web app: sign-in, admin approval, per-user templates. Needs pdfrows[web].

Run it with `pdfrows serve` (waitress), or any WSGI server:
    gunicorn -w 2 --timeout 120 'pdfrows.web:create_app()'

Settings (environment variables):
  PDFROWS_HOME            data folder (default ~/.pdfrows); the app uses <home>/web
  PDFROWS_DB              SQLite file (default <home>/web/pdfrows.sqlite)
  PDFROWS_SECRET_KEY      session signing key (default: generated once, stored 0600)
  PDFROWS_MAX_MB          upload limit in MB (default 20)
  PDFROWS_MAX_PAGES       pages read per PDF (default 300)
  PDFROWS_OCR             "0" disables OCR even when Tesseract is installed
  PDFROWS_SECURE_COOKIES  "1" when served over HTTPS (also sends HSTS)
  PDFROWS_TRUST_PROXY     number of reverse proxies in front (enables X-Forwarded-*)
  PDFROWS_SESSION_DAYS    sign-in lifetime in days (default 7)
  PDFROWS_REGISTRATION    "open" (default: anyone can sign up, admin approves) or
                          "closed" (only the very first account can sign up)
"""
import datetime
import io
import logging
import os
import secrets
from pathlib import Path

from flask import Flask, Request, request, send_from_directory
from werkzeug.exceptions import HTTPException

log = logging.getLogger("pdfrows.web")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


class InMemoryRequest(Request):
    """Keeps uploaded files in memory. Werkzeug's default writes any upload over 500 KB to a
    temporary file on disk; MAX_CONTENT_LENGTH already bounds the size held in memory."""

    def _get_file_stream(self, total_content_length, content_type, filename=None, content_length=None):
        return io.BytesIO()


def create_app(test_config: dict | None = None) -> Flask:
    home = Path(os.environ.get("PDFROWS_HOME") or Path.home() / ".pdfrows") / "web"
    app = Flask(__name__, instance_path=str(home.resolve()), static_folder="static")
    app.request_class = InMemoryRequest   # uploaded PDFs never touch the disk
    # Private folder: it holds the user database and the session key.
    Path(app.instance_path).mkdir(mode=0o700, parents=True, exist_ok=True)

    secure = os.environ.get("PDFROWS_SECURE_COOKIES") == "1"
    app.config.update(
        DATABASE=os.environ.get("PDFROWS_DB", os.path.join(app.instance_path, "pdfrows.sqlite")),
        MAX_CONTENT_LENGTH=int(os.environ.get("PDFROWS_MAX_MB", "20")) * 1024 * 1024,
        MAX_PAGES=int(os.environ.get("PDFROWS_MAX_PAGES", "300")),
        OCR_ENABLED=os.environ.get("PDFROWS_OCR", "1") != "0",
        REGISTRATION=os.environ.get("PDFROWS_REGISTRATION", "open"),
        SESSION_COOKIE_NAME="pdfrows_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=secure,
        PERMANENT_SESSION_LIFETIME=datetime.timedelta(days=int(os.environ.get("PDFROWS_SESSION_DAYS", "7"))),
        LOGIN_MAX_FAILURES=5,
        LOGIN_WINDOW_SECONDS=15 * 60,
        REGISTER_MAX_PER_HOUR=10,
        MAX_TEMPLATES_PER_USER=500,
    )
    app.config["SECRET_KEY"] = os.environ.get("PDFROWS_SECRET_KEY") or _persistent_secret(app.instance_path)
    if test_config:
        app.config.update(test_config)

    proxies = int(os.environ.get("PDFROWS_TRUST_PROXY", "0") or 0)
    if proxies:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies, x_proto=proxies, x_host=proxies)

    from . import api, auth, db

    db.init_app(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(api.bp)

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.after_request
    def security_headers(resp):
        h = resp.headers
        h.setdefault("Content-Security-Policy", CSP)
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "no-referrer")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if secure:
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.path.startswith("/api/"):
            h["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(413)
    def too_large(_e):
        mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        return {"error": f"File too large (limit {mb} MB)."}, 413

    @app.errorhandler(HTTPException)
    def http_error(e):
        if request.path.startswith("/api/"):
            return {"error": e.description or e.name}, e.code
        return e

    @app.errorhandler(Exception)
    def server_error(e):
        log.exception("Unhandled error on %s", request.path)
        return {"error": "Something went wrong on the server."}, 500

    return app


def _persistent_secret(instance_path: str) -> str:
    p = Path(instance_path) / "secret_key"
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    key = p.read_text().strip()
    if len(key) < 32:
        raise RuntimeError(f"{p} is empty or too short; delete it to generate a new key.")
    return key
