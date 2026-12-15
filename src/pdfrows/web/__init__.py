import os
import secrets
from pathlib import Path

from flask import Flask, send_from_directory


def create_app(test_config: dict | None = None) -> Flask:
    home = Path(os.environ.get("PDFROWS_HOME") or Path.home() / ".pdfrows") / "web"
    app = Flask(__name__, instance_path=str(home.resolve()), static_folder="static")
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    app.config.update(
        DATABASE=os.environ.get("PDFROWS_DB", os.path.join(app.instance_path, "pdfrows.sqlite")),
        MAX_CONTENT_LENGTH=int(os.environ.get("PDFROWS_MAX_MB", "20")) * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("PDFROWS_SECURE_COOKIES") == "1",
    )
    app.config["SECRET_KEY"] = os.environ.get("PDFROWS_SECRET_KEY") or _persistent_secret(app.instance_path)
    if test_config:
        app.config.update(test_config)

    from . import api, auth, db

    db.init_app(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(api.bp)

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.errorhandler(413)
    def too_large(_e):
        mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
        return {"error": f"File too large (limit {mb} MB)."}, 413

    return app


def _persistent_secret(instance_path: str) -> str:
    p = Path(instance_path) / "secret_key"
    if not p.exists():
        p.write_text(secrets.token_hex(32))
        p.chmod(0o600)
    return p.read_text().strip()
