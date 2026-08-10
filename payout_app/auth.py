"""Session auth, role resolution and the permission decorators."""

import functools
import secrets

from flask import (
    Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
)
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db

bp = Blueprint("auth", __name__)


def hash_password(password: str) -> str:
    return generate_password_hash(password)


def roles_for(user_id: int) -> list:
    return get_db().execute(
        """SELECT r.* FROM roles r
           JOIN user_roles ur ON ur.role_id = r.id
           WHERE ur.user_id = ?
           ORDER BY r.name""",
        (user_id,),
    ).fetchall()


def load_logged_in_user() -> None:
    """Populate g.user / g.roles before every request."""
    user_id = session.get("user_id")
    g.user = None
    g.roles = []
    if user_id is None:
        return
    user = get_db().execute(
        "SELECT * FROM users WHERE id = ? AND is_active = 1", (user_id,)
    ).fetchone()
    if user is None:
        session.clear()
        return
    g.user = user
    g.roles = roles_for(user["id"])


def is_admin() -> bool:
    return any(r["is_admin"] for r in g.get("roles", []))


def can_submit(kind: str) -> bool:
    """Admins can submit too, so John can log a card on someone's behalf."""
    column = "can_submit_video" if kind == "video" else "can_submit_thumbnail"
    return is_admin() or any(r[column] for r in g.get("roles", []))


def login_required(view):
    @functools.wraps(view)
    def wrapped(**kwargs):
        if g.user is None:
            return redirect(url_for("auth.login", next=request.full_path))
        return view(**kwargs)

    return wrapped


def admin_required(view):
    @functools.wraps(view)
    @login_required
    def wrapped(**kwargs):
        if not is_admin():
            abort(403)
        return view(**kwargs)

    return wrapped


# --- CSRF -------------------------------------------------------------------

def csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def check_csrf() -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    sent = request.form.get("csrf_token", "")
    if not sent or not secrets.compare_digest(sent, session.get("csrf_token", "")):
        abort(400, "Invalid or missing CSRF token. Reload the page and try again.")


# --- Views ------------------------------------------------------------------

@bp.route("/login", methods=("GET", "POST"))
def login():
    if g.user is not None:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        user = get_db().execute(
            "SELECT * FROM users WHERE email = ?", (email,)
        ).fetchone()
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Wrong email or password.", "error")
        elif not user["is_active"]:
            flash("That account has been deactivated. Ask an admin to re-enable it.", "error")
        else:
            session.clear()
            session["user_id"] = user["id"]
            return redirect(url_for("main.dashboard"))
    return render_template("login.html")


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
