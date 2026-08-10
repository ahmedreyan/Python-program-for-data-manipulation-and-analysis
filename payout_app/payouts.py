"""Admin-only payout pages: the biweekly collection point and its CSV export."""

import csv
import io
import re
from datetime import datetime

from flask import (
    Blueprint, Response, abort, flash, redirect, render_template, url_for
)

from .auth import admin_required
from .db import get_db
from .services import (
    ensure_open_page, open_new_page, submissions_for_page, totals_by_person
)

bp = Blueprint("payouts", __name__, url_prefix="/payouts")

CSV_HEADER = [
    "Name", "Type", "Title", "Format", "Client", "Price (USD)", "Date Submitted"
]


@bp.route("/")
@admin_required
def index():
    ensure_open_page()  # there is always somewhere for the next card to land
    pages = get_db().execute(
        """SELECT p.*, COUNT(s.id) AS card_count,
                  COALESCE(SUM(s.price_cents), 0) AS total_cents
           FROM payout_pages p
           LEFT JOIN submissions s ON s.payout_page_id = p.id
           GROUP BY p.id
           ORDER BY p.created_at DESC, p.id DESC"""
    ).fetchall()
    return render_template("payouts.html", pages=pages)


@bp.route("/<int:page_id>")
@admin_required
def detail(page_id):
    page = _get_page(page_id)
    rows = submissions_for_page(page_id)
    return render_template(
        "payout_detail.html",
        page=page,
        submissions=rows,
        people=totals_by_person(rows),
        total_cents=sum(r["price_cents"] for r in rows),
    )


@bp.post("/new")
@admin_required
def new_page():
    page = open_new_page()
    flash(
        f"Started a new payout page: {page['title']}. "
        "New cards will collect here.",
        "success",
    )
    return redirect(url_for("payouts.detail", page_id=page["id"]))


@bp.route("/<int:page_id>/export.csv")
@admin_required
def export_csv(page_id):
    """The file John or Jakub sends on or processes the payout run from."""
    page = _get_page(page_id)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_HEADER)
    rows = submissions_for_page(page_id)
    for row in rows:
        writer.writerow([
            row["user_name"],
            "Video" if row["kind"] == "video" else "Thumbnail",
            row["title"],
            {"short": "Short form", "long": "Long form"}.get(row["video_format"], ""),
            row["client_name"],
            f"{row['price_cents'] / 100:.2f}",
            _csv_date(row["submitted_at"]),
        ])
    writer.writerow([])
    writer.writerow(["", "", "", "", "Total", f"{sum(r['price_cents'] for r in rows) / 100:.2f}", ""])

    # utf-8-sig so Excel opens names with accents correctly.
    payload = buffer.getvalue().encode("utf-8-sig")
    return Response(
        payload,
        mimetype="text/csv",
        headers={
            "Content-Disposition":
                f'attachment; filename="{_filename_for(page["title"])}"',
        },
    )


def _get_page(page_id: int):
    page = get_db().execute(
        "SELECT * FROM payout_pages WHERE id = ?", (page_id,)
    ).fetchone()
    if page is None:
        abort(404)
    return page


def _csv_date(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso).strftime("%Y-%m-%d")
    except ValueError:  # pragma: no cover - stored values are always ISO
        return iso


def _filename_for(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return f"payout-{slug or 'page'}.csv"
