"""Command line helpers — enough to bootstrap the first admin account."""

import sqlite3

import click
from flask.cli import with_appcontext

from .auth import hash_password
from .db import get_db, utcnow


def _grant_role(db, user_id: int, role_key: str) -> None:
    role = db.execute("SELECT id FROM roles WHERE key = ?", (role_key,)).fetchone()
    if role is None:
        raise click.ClickException(f"No role with key {role_key!r}.")
    db.execute(
        "INSERT OR IGNORE INTO user_roles (user_id, role_id) VALUES (?, ?)",
        (user_id, role["id"]),
    )


@click.command("create-user")
@click.option("--email", prompt=True)
@click.option("--name", prompt="Full name")
@click.option("--role", "roles", multiple=True, default=("admin",),
              help="Role key, repeatable. Defaults to admin.")
@click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
@with_appcontext
def create_user_command(email, name, roles, password):
    """Create a user. Use this once to make the first admin."""
    if len(password) < 8:
        raise click.ClickException("Password must be at least 8 characters.")
    db = get_db()
    try:
        with db:
            cursor = db.execute(
                "INSERT INTO users (email, name, password_hash, created_at) "
                "VALUES (?, ?, ?, ?)",
                (email.strip(), name.strip(), hash_password(password), utcnow()),
            )
            for role_key in roles:
                _grant_role(db, cursor.lastrowid, role_key)
    except sqlite3.IntegrityError:
        raise click.ClickException(f"A user with the email {email} already exists.")
    click.echo(f"Created {name} <{email}> with role(s): {', '.join(roles)}")


@click.command("add-client")
@click.argument("name")
@with_appcontext
def add_client_command(name):
    """Add a client to the list editors and designers pick from."""
    db = get_db()
    try:
        with db:
            db.execute(
                "INSERT INTO clients (name, created_at) VALUES (?, ?)",
                (name.strip(), utcnow()),
            )
    except sqlite3.IntegrityError:
        raise click.ClickException(f"{name} is already on the client list.")
    click.echo(f"Added client {name}.")


@click.command("list-roles")
@with_appcontext
def list_roles_command():
    """Show the role keys you can pass to --role."""
    for role in get_db().execute("SELECT * FROM roles ORDER BY name"):
        caps = [
            label
            for label, column in (
                ("admin", "is_admin"),
                ("video", "can_submit_video"),
                ("thumbnail", "can_submit_thumbnail"),
            )
            if role[column]
        ]
        click.echo(f"{role['key']:<20} {role['name']:<22} {', '.join(caps) or '-'}")


def init_app(app) -> None:
    app.cli.add_command(create_user_command)
    app.cli.add_command(add_client_command)
    app.cli.add_command(list_roles_command)
