"""Business rules shared by the views: money parsing and payout page lifecycle."""

import re
import sqlite3
from datetime import datetime, timezone

from .db import get_db, utcnow

MAX_PRICE_CENTS = 100_000_000  # $1,000,000 — a typo guard, not a policy limit


class ValidationError(ValueError):
    """Raised when submitted form data cannot be accepted."""


def parse_price(raw: str) -> int:
    """Turn '$1,250.50' into 125050 cents. Rejects anything that isn't money."""
    text = (raw or "").strip().replace("$", "").replace(",", "").replace(" ", "")
    if not text:
        raise ValidationError("Price is required.")
    if not re.fullmatch(r"\d+(\.\d{1,2})?", text):
        raise ValidationError("Price must be a number like 250 or 250.50.")
    whole, _, frac = text.partition(".")
    cents = int(whole) * 100 + int((frac or "0").ljust(2, "0"))
    if cents <= 0:
        raise ValidationError("Price must be greater than zero.")
    if cents > MAX_PRICE_CENTS:
        raise ValidationError("That price looks like a typo — it is too large.")
    return cents


def format_money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def format_stamp(iso: str) -> str:
    """Render a stored UTC timestamp as 'August 10, 2026'."""
    try:
        return long_date(datetime.fromisoformat(iso))
    except ValueError:
        return iso


def long_date(moment: datetime) -> str:
    """'August 10, 2026' — built by hand because %-d is not portable."""
    return f"{moment:%B} {moment.day}, {moment:%Y}"


def page_title_for(now: datetime) -> str:
    return long_date(now)


def get_open_page():
    return get_db().execute(
        "SELECT * FROM payout_pages WHERE closed_at IS NULL"
    ).fetchone()


def ensure_open_page():
    """Return the active payout page, opening the very first one if needed.

    Every submitted card flows into whichever page is open, so there always has
    to be one. Only the first page is ever created implicitly — after that an
    admin opens a new one with '+ New Payout Page'.
    """
    page = get_open_page()
    if page is not None:
        return page
    return open_new_page()


def open_new_page():
    """Close the current page (if any) and start a fresh one, atomically."""
    db = get_db()
    now = datetime.now(timezone.utc)
    with db:  # commits on success, rolls back on error
        db.execute(
            "UPDATE payout_pages SET closed_at = ? WHERE closed_at IS NULL",
            (utcnow(),),
        )
        title = page_title_for(now)
        # Two pages opened on the same day would otherwise be indistinguishable.
        existing = db.execute(
            "SELECT COUNT(*) AS n FROM payout_pages WHERE title = ? OR title LIKE ?",
            (title, f"{title} (%)"),
        ).fetchone()["n"]
        if existing:
            title = f"{title} ({existing + 1})"
        cursor = db.execute(
            "INSERT INTO payout_pages (title, created_at) VALUES (?, ?)",
            (title, utcnow()),
        )
        page_id = cursor.lastrowid
    return db.execute("SELECT * FROM payout_pages WHERE id = ?", (page_id,)).fetchone()


def submissions_for_page(page_id: int) -> list:
    return get_db().execute(
        """SELECT s.*, u.name AS user_name, u.email AS user_email, c.name AS client_name
           FROM submissions s
           JOIN users u ON u.id = s.user_id
           JOIN clients c ON c.id = s.client_id
           WHERE s.payout_page_id = ?
           ORDER BY s.submitted_at DESC, s.id DESC""",
        (page_id,),
    ).fetchall()


def totals_by_person(rows) -> list:
    """Per-person subtotals, which is what a payout run actually needs."""
    people = {}
    for row in rows:
        entry = people.setdefault(
            row["user_name"], {"name": row["user_name"], "cards": 0, "cents": 0}
        )
        entry["cards"] += 1
        entry["cents"] += row["price_cents"]
    return sorted(people.values(), key=lambda e: e["name"].lower())


def create_submission(*, user_id, kind, title, video_format, price_cents, client_id):
    """Insert a card into the currently open payout page."""
    title = (title or "").strip()
    if not title:
        raise ValidationError("Title is required.")
    if len(title) > 300:
        raise ValidationError("Title is too long (300 characters max).")
    if kind == "video":
        if video_format not in ("short", "long"):
            raise ValidationError("Choose short form or long form.")
    else:
        video_format = None

    db = get_db()
    client = db.execute(
        "SELECT * FROM clients WHERE id = ? AND is_active = 1", (client_id,)
    ).fetchone()
    if client is None:
        raise ValidationError("Choose a client from the list.")

    page = ensure_open_page()
    try:
        with db:
            db.execute(
                """INSERT INTO submissions (payout_page_id, user_id, kind, title,
                                            video_format, price_cents, client_id,
                                            submitted_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (page["id"], user_id, kind, title, video_format, price_cents,
                 client["id"], utcnow()),
            )
    except sqlite3.IntegrityError as exc:  # pragma: no cover - defensive
        raise ValidationError(f"Could not save that card: {exc}") from exc
    return page
