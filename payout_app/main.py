"""What editors and designers see: submit a card, review what you submitted."""

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .auth import can_submit, login_required
from .db import get_db
from .services import ValidationError, create_submission, parse_price

bp = Blueprint("main", __name__)

# An editor may only log a video once the first round of revisions has gone out
# (the frame.io link has reached John). Nothing in the app can observe that, so
# the submitter attests to it and we store nothing that contradicts it: the box
# has to be ticked or the card is refused.
REVISION_ATTESTATION = (
    "First round of revisions has been sent — the frame.io link has gone to John."
)


@bp.route("/")
@login_required
def dashboard():
    db = get_db()
    clients = db.execute(
        "SELECT * FROM clients WHERE is_active = 1 ORDER BY name COLLATE NOCASE"
    ).fetchall()
    mine = db.execute(
        """SELECT s.*, c.name AS client_name, p.title AS page_title, p.closed_at
           FROM submissions s
           JOIN clients c ON c.id = s.client_id
           JOIN payout_pages p ON p.id = s.payout_page_id
           WHERE s.user_id = ?
           ORDER BY s.submitted_at DESC, s.id DESC
           LIMIT 100""",
        (g.user["id"],),
    ).fetchall()
    return render_template(
        "dashboard.html",
        clients=clients,
        submissions=mine,
        revision_attestation=REVISION_ATTESTATION,
    )


@bp.post("/submit/<kind>")
@login_required
def submit(kind):
    if kind not in ("video", "thumbnail"):
        flash("Unknown card type.", "error")
        return redirect(url_for("main.dashboard"))
    if not can_submit(kind):
        flash(f"Your roles do not allow submitting {kind} cards.", "error")
        return redirect(url_for("main.dashboard"))

    form = request.form
    try:
        if kind == "video" and form.get("revisions_sent") != "yes":
            raise ValidationError(
                "A video can only be submitted once the first round of revisions "
                "has been sent. Tick the confirmation box."
            )
        create_submission(
            user_id=g.user["id"],
            kind=kind,
            title=form.get("title", ""),
            video_format=form.get("video_format"),
            price_cents=parse_price(form.get("price", "")),
            client_id=form.get("client_id", type=int),
        )
    except ValidationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.dashboard"))

    flash(f"{kind.capitalize()} card added to the current payout page.", "success")
    return redirect(url_for("main.dashboard"))
