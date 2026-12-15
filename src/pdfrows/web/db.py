import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT UNIQUE NOT NULL COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    is_admin      INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS templates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    fields      TEXT NOT NULL,   -- JSON list of output field names, in order
    required    TEXT NOT NULL DEFAULT '[]',  -- JSON list of fields a row must have
    columns     TEXT NOT NULL,   -- JSON list of {label, xc, field}
    signature   TEXT NOT NULL,   -- JSON layout fingerprint
    times_used  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, name)
);
CREATE TABLE IF NOT EXISTS rate_events (
    key   TEXT NOT NULL,         -- e.g. 'login:ip:1.2.3.4', 'login:user:alice', 'register:ip:...'
    at    REAL NOT NULL           -- unix time
);
CREATE INDEX IF NOT EXISTS rate_events_key ON rate_events(key, at);
"""

# Columns added after 0.1.0: (table, column, definition). Applied once, in order.
MIGRATIONS = [
    ("templates", "types", "TEXT NOT NULL DEFAULT '{}'"),          # JSON {field: type}
    ("users", "session_version", "INTEGER NOT NULL DEFAULT 1"),    # bump to sign out everywhere
]


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def migrate(conn: sqlite3.Connection):
    conn.executescript(SCHEMA)
    for table, col, definition in MIGRATIONS:
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
    conn.commit()


def init_app(app):
    app.teardown_appcontext(close_db)
    conn = connect(app.config["DATABASE"])
    try:
        try:
            conn.execute("PRAGMA journal_mode = WAL")   # readers don't block the writer
        except sqlite3.OperationalError:
            pass   # e.g. network filesystems; the default journal still works
        migrate(conn)
    finally:
        conn.close()
