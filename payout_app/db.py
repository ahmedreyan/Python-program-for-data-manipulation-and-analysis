"""SQLite access layer for the Growth Initiative payout app."""

import sqlite3
from datetime import datetime, timezone

import click
from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    name          TEXT    NOT NULL,
    password_hash TEXT    NOT NULL,
    is_active     INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS roles (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    key                   TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    name                  TEXT    NOT NULL,
    is_admin              INTEGER NOT NULL DEFAULT 0,
    can_submit_video      INTEGER NOT NULL DEFAULT 0,
    can_submit_thumbnail  INTEGER NOT NULL DEFAULT 0,
    is_builtin            INTEGER NOT NULL DEFAULT 0,
    created_at            TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS user_roles (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, role_id)
);

CREATE TABLE IF NOT EXISTS clients (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    is_active  INTEGER NOT NULL DEFAULT 1,
    created_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS payout_pages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT    NOT NULL,
    created_at TEXT    NOT NULL,
    closed_at  TEXT
);

CREATE TABLE IF NOT EXISTS submissions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    payout_page_id  INTEGER NOT NULL REFERENCES payout_pages(id),
    user_id         INTEGER NOT NULL REFERENCES users(id),
    kind            TEXT    NOT NULL CHECK (kind IN ('video', 'thumbnail')),
    title           TEXT    NOT NULL,
    video_format    TEXT    CHECK (video_format IN ('short', 'long')),
    price_cents     INTEGER NOT NULL CHECK (price_cents >= 0),
    client_id       INTEGER NOT NULL REFERENCES clients(id),
    submitted_at    TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_submissions_page ON submissions(payout_page_id);
CREATE INDEX IF NOT EXISTS idx_submissions_user ON submissions(user_id);
-- At most one payout page may be open at a time. NULLs are distinct in a
-- unique index, so index the constant expression instead of the column.
CREATE UNIQUE INDEX IF NOT EXISTS idx_payout_pages_one_open
    ON payout_pages((closed_at IS NULL)) WHERE closed_at IS NULL;
"""

# The four roles the brief names, plus the admin role John and Jakub hold.
# Admins can create further roles at runtime; these are only the starting set.
BUILTIN_ROLES = [
    ("admin", "Admin", 1, 0, 0),
    ("editor", "Editor", 0, 1, 0),
    ("editing_manager", "Editing Manager", 0, 1, 0),
    ("thumbnail_designer", "Thumbnail Designer", 0, 0, 1),
    ("thumbnail_manager", "Thumbnail Manager", 0, 0, 1),
]


def utcnow() -> str:
    """Timestamp used for every auto-stamped column, in ISO-8601 UTC."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(
            current_app.config["DATABASE"],
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(exc=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    db = get_db()
    db.executescript(SCHEMA)
    for key, name, is_admin, video, thumb in BUILTIN_ROLES:
        db.execute(
            """INSERT INTO roles (key, name, is_admin, can_submit_video,
                                  can_submit_thumbnail, is_builtin, created_at)
               VALUES (?, ?, ?, ?, ?, 1, ?)
               ON CONFLICT(key) DO NOTHING""",
            (key, name, is_admin, video, thumb, utcnow()),
        )
    db.commit()


@click.command("init-db")
def init_db_command() -> None:
    """Create the database tables and the built-in roles."""
    init_db()
    click.echo("Initialised the database.")


def init_app(app) -> None:
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
