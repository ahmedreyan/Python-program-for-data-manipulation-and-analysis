"""Application factory for the Growth Initiative payout app."""

import os
import secrets

from flask import Flask, g, render_template

from . import admin, auth, cli, db, main, payouts
from .services import format_money, format_stamp


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
        DATABASE=os.environ.get("DATABASE_PATH")
        or os.path.join(app.instance_path, "payout.sqlite"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "").lower()
        in ("1", "true", "yes"),
    )
    if test_config:
        app.config.update(test_config)

    if not os.environ.get("SECRET_KEY") and not app.config.get("TESTING"):
        app.logger.warning(
            "SECRET_KEY is not set — a random one was generated, so everyone "
            "will be logged out on restart. Set SECRET_KEY in production."
        )

    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)
    cli.init_app(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(main.bp)
    app.register_blueprint(admin.bp)
    app.register_blueprint(payouts.bp)

    with app.app_context():
        db.init_db()

    @app.before_request
    def _before():
        auth.check_csrf()
        auth.load_logged_in_user()

    @app.context_processor
    def _template_globals():
        return {
            "user": g.get("user"),
            "roles": g.get("roles", []),
            "is_admin": auth.is_admin(),
            "can_submit": auth.can_submit,
            "csrf_token": auth.csrf_token,
            "money": format_money,
            "stamp": format_stamp,
        }

    @app.errorhandler(403)
    def _forbidden(_exc):
        return render_template("error.html", code=403,
                               message="You do not have access to that page."), 403

    @app.errorhandler(404)
    def _not_found(_exc):
        return render_template("error.html", code=404,
                               message="Page not found."), 404

    @app.errorhandler(400)
    def _bad_request(exc):
        return render_template("error.html", code=400,
                               message=getattr(exc, "description",
                                               "Bad request.")), 400

    return app
