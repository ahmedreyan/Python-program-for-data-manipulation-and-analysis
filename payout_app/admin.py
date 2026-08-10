"""Admin-only management: users, roles and clients."""

import sqlite3

from flask import (
    Blueprint, abort, flash, redirect, render_template, request, url_for
)

from .auth import admin_required, hash_password
from .db import get_db, utcnow
from .services import ValidationError

bp = Blueprint("admin", __name__, url_prefix="/admin")

MIN_PASSWORD_LENGTH = 8


def _all_roles():
    return get_db().execute(
        "SELECT * FROM roles ORDER BY is_admin DESC, name COLLATE NOCASE"
    ).fetchall()


def _admin_count(exclude_user_id=None) -> int:
    """How many active admins there are — used to prevent locking everyone out."""
    sql = """SELECT COUNT(DISTINCT u.id) AS n
             FROM users u
             JOIN user_roles ur ON ur.user_id = u.id
             JOIN roles r ON r.id = ur.role_id
             WHERE r.is_admin = 1 AND u.is_active = 1"""
    params = []
    if exclude_user_id is not None:
        sql += " AND u.id != ?"
        params.append(exclude_user_id)
    return get_db().execute(sql, params).fetchone()["n"]


def _validate_password(password: str, confirm: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValidationError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
        )
    if password != confirm:
        raise ValidationError("The two passwords do not match.")


def _selected_role_ids(form) -> list:
    ids = [int(v) for v in form.getlist("role_ids") if v.isdigit()]
    if not ids:
        raise ValidationError("Pick at least one role.")
    known = {r["id"] for r in _all_roles()}
    unknown = set(ids) - known
    if unknown:
        raise ValidationError("One of the selected roles no longer exists.")
    return ids


def _set_roles(db, user_id: int, role_ids: list) -> None:
    db.execute("DELETE FROM user_roles WHERE user_id = ?", (user_id,))
    db.executemany(
        "INSERT INTO user_roles (user_id, role_id) VALUES (?, ?)",
        [(user_id, rid) for rid in role_ids],
    )


# --- Users ------------------------------------------------------------------

@bp.route("/users")
@admin_required
def users():
    rows = get_db().execute(
        """SELECT u.*, GROUP_CONCAT(r.name, ', ') AS role_names
           FROM users u
           LEFT JOIN user_roles ur ON ur.user_id = u.id
           LEFT JOIN roles r ON r.id = ur.role_id
           GROUP BY u.id
           ORDER BY u.name COLLATE NOCASE""",
    ).fetchall()
    return render_template("admin_users.html", users=rows)


@bp.route("/users/new", methods=("GET", "POST"))
@admin_required
def user_new():
    if request.method == "POST":
        form = request.form
        email = form.get("email", "").strip()
        name = form.get("name", "").strip()
        try:
            if not email or "@" not in email:
                raise ValidationError("A valid email address is required.")
            if not name:
                raise ValidationError("Name is required.")
            _validate_password(form.get("password", ""), form.get("password2", ""))
            role_ids = _selected_role_ids(form)
            db = get_db()
            with db:
                cursor = db.execute(
                    """INSERT INTO users (email, name, password_hash, created_at)
                       VALUES (?, ?, ?, ?)""",
                    (email, name, hash_password(form["password"]), utcnow()),
                )
                _set_roles(db, cursor.lastrowid, role_ids)
        except ValidationError as exc:
            flash(str(exc), "error")
        except sqlite3.IntegrityError:
            flash(f"A user with the email {email} already exists.", "error")
        else:
            flash(f"Created {name}.", "success")
            return redirect(url_for("admin.users"))
    return render_template("admin_user_form.html", roles=_all_roles(), edit_user=None,
                           assigned_ids=set())


@bp.route("/users/<int:user_id>/edit", methods=("GET", "POST"))
@admin_required
def user_edit(user_id):
    db = get_db()
    edit_user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if edit_user is None:
        abort(404)
    assigned = {
        row["role_id"]
        for row in db.execute(
            "SELECT role_id FROM user_roles WHERE user_id = ?", (user_id,)
        )
    }

    if request.method == "POST":
        form = request.form
        name = form.get("name", "").strip()
        email = form.get("email", "").strip()
        is_active = 1 if form.get("is_active") == "yes" else 0
        password = form.get("password", "")
        try:
            if not email or "@" not in email:
                raise ValidationError("A valid email address is required.")
            if not name:
                raise ValidationError("Name is required.")
            role_ids = _selected_role_ids(form)
            keeps_admin = any(
                r["is_admin"] for r in _all_roles() if r["id"] in role_ids
            )
            # Losing every admin would make the app unmanageable, so block the
            # last admin from demoting or deactivating themselves.
            if (not keeps_admin or not is_active) and _admin_count(exclude_user_id=user_id) == 0:
                raise ValidationError(
                    "This is the only active admin — give someone else the Admin "
                    "role before changing this account."
                )
            if password:
                _validate_password(password, form.get("password2", ""))
            with db:
                db.execute(
                    "UPDATE users SET name = ?, email = ?, is_active = ? WHERE id = ?",
                    (name, email, is_active, user_id),
                )
                if password:
                    db.execute(
                        "UPDATE users SET password_hash = ? WHERE id = ?",
                        (hash_password(password), user_id),
                    )
                _set_roles(db, user_id, role_ids)
        except ValidationError as exc:
            flash(str(exc), "error")
        except sqlite3.IntegrityError:
            flash(f"Another user already uses the email {email}.", "error")
        else:
            flash(f"Updated {name}.", "success")
            return redirect(url_for("admin.users"))
        assigned = set(int(v) for v in form.getlist("role_ids") if v.isdigit())

    return render_template("admin_user_form.html", roles=_all_roles(),
                           edit_user=edit_user, assigned_ids=assigned)


# --- Roles ------------------------------------------------------------------

@bp.route("/roles", methods=("GET", "POST"))
@admin_required
def roles():
    db = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        key = name.lower().replace(" ", "_")
        try:
            if not name:
                raise ValidationError("Role name is required.")
            with db:
                db.execute(
                    """INSERT INTO roles (key, name, is_admin, can_submit_video,
                                          can_submit_thumbnail, is_builtin, created_at)
                       VALUES (?, ?, ?, ?, ?, 0, ?)""",
                    (
                        key,
                        name,
                        1 if request.form.get("is_admin") == "yes" else 0,
                        1 if request.form.get("can_submit_video") == "yes" else 0,
                        1 if request.form.get("can_submit_thumbnail") == "yes" else 0,
                        utcnow(),
                    ),
                )
        except ValidationError as exc:
            flash(str(exc), "error")
        except sqlite3.IntegrityError:
            flash(f"A role called {name} already exists.", "error")
        else:
            flash(f"Created the {name} role.", "success")
            return redirect(url_for("admin.roles"))

    rows = db.execute(
        """SELECT r.*, COUNT(ur.user_id) AS member_count
           FROM roles r
           LEFT JOIN user_roles ur ON ur.role_id = r.id
           GROUP BY r.id
           ORDER BY r.is_builtin DESC, r.name COLLATE NOCASE"""
    ).fetchall()
    return render_template("admin_roles.html", roles=rows)


@bp.post("/roles/<int:role_id>/delete")
@admin_required
def role_delete(role_id):
    db = get_db()
    role = db.execute("SELECT * FROM roles WHERE id = ?", (role_id,)).fetchone()
    if role is None:
        abort(404)
    if role["is_builtin"]:
        flash("Built-in roles cannot be deleted.", "error")
        return redirect(url_for("admin.roles"))
    members = db.execute(
        "SELECT COUNT(*) AS n FROM user_roles WHERE role_id = ?", (role_id,)
    ).fetchone()["n"]
    if members:
        flash(
            f"{role['name']} is still assigned to {members} user(s). "
            "Reassign them first.",
            "error",
        )
        return redirect(url_for("admin.roles"))
    with db:
        db.execute("DELETE FROM roles WHERE id = ?", (role_id,))
    flash(f"Deleted the {role['name']} role.", "success")
    return redirect(url_for("admin.roles"))


# --- Clients ----------------------------------------------------------------

@bp.route("/clients", methods=("GET", "POST"))
@admin_required
def clients():
    db = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        try:
            if not name:
                raise ValidationError("Client name is required.")
            with db:
                db.execute(
                    "INSERT INTO clients (name, created_at) VALUES (?, ?)",
                    (name, utcnow()),
                )
        except ValidationError as exc:
            flash(str(exc), "error")
        except sqlite3.IntegrityError:
            flash(f"{name} is already on the client list.", "error")
        else:
            flash(f"Added {name}.", "success")
            return redirect(url_for("admin.clients"))

    rows = db.execute(
        """SELECT c.*, COUNT(s.id) AS card_count
           FROM clients c
           LEFT JOIN submissions s ON s.client_id = c.id
           GROUP BY c.id
           ORDER BY c.is_active DESC, c.name COLLATE NOCASE"""
    ).fetchall()
    return render_template("admin_clients.html", clients=rows)


@bp.post("/clients/<int:client_id>/edit")
@admin_required
def client_edit(client_id):
    db = get_db()
    client = db.execute("SELECT * FROM clients WHERE id = ?", (client_id,)).fetchone()
    if client is None:
        abort(404)
    name = request.form.get("name", "").strip()
    is_active = 1 if request.form.get("is_active") == "yes" else 0
    if not name:
        flash("Client name is required.", "error")
        return redirect(url_for("admin.clients"))
    try:
        with db:
            db.execute(
                "UPDATE clients SET name = ?, is_active = ? WHERE id = ?",
                (name, is_active, client_id),
            )
    except sqlite3.IntegrityError:
        flash(f"Another client is already called {name}.", "error")
    else:
        flash(f"Updated {name}.", "success")
    return redirect(url_for("admin.clients"))
