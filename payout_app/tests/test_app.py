"""End-to-end tests for the payout app, run with: python -m unittest discover"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from payout_app import create_app  # noqa: E402
from payout_app.auth import hash_password  # noqa: E402
from payout_app.db import get_db, utcnow  # noqa: E402
from payout_app.services import parse_price, ValidationError  # noqa: E402


class AppTestCase(unittest.TestCase):
    def setUp(self):
        handle, self.db_path = tempfile.mkstemp(suffix=".sqlite")
        os.close(handle)
        self.app = create_app({
            "TESTING": True,
            "DATABASE": self.db_path,
            "SECRET_KEY": "test-key",
            "WTF_CSRF": False,
        })
        self.client = self.app.test_client()
        with self.app.app_context():
            self.admin_id = self._make_user("john@gi.test", "John", ["admin"])
            self.editor_id = self._make_user("ed@gi.test", "Ed Editor", ["editor"])
            self.designer_id = self._make_user(
                "dee@gi.test", "Dee Designer", ["thumbnail_designer"]
            )
            self.client_id = self._make_client("Acme Media")

    def tearDown(self):
        os.unlink(self.db_path)

    # --- helpers ---

    def _make_user(self, email, name, role_keys):
        db = get_db()
        cursor = db.execute(
            "INSERT INTO users (email, name, password_hash, created_at) "
            "VALUES (?, ?, ?, ?)",
            (email, name, hash_password("password123"), utcnow()),
        )
        user_id = cursor.lastrowid
        for key in role_keys:
            role = db.execute("SELECT id FROM roles WHERE key = ?", (key,)).fetchone()
            db.execute(
                "INSERT INTO user_roles (user_id, role_id) VALUES (?, ?)",
                (user_id, role["id"]),
            )
        db.commit()
        return user_id

    def _make_client(self, name):
        db = get_db()
        cursor = db.execute(
            "INSERT INTO clients (name, created_at) VALUES (?, ?)", (name, utcnow())
        )
        db.commit()
        return cursor.lastrowid

    def _token(self):
        """Read the CSRF token the app put in the session."""
        with self.client.session_transaction() as session:
            return session.setdefault("csrf_token", "test-token")

    def login(self, email, password="password123"):
        return self.client.post(
            "/login",
            data={"email": email, "password": password, "csrf_token": self._token()},
            follow_redirects=True,
        )

    def post(self, url, data=None, **kwargs):
        payload = dict(data or {})
        payload["csrf_token"] = self._token()
        return self.client.post(url, data=payload, **kwargs)

    def submit_video(self, **overrides):
        data = {
            "title": "Why nobody finishes their to-do list",
            "video_format": "long",
            "price": "250",
            "client_id": str(self.client_id),
            "revisions_sent": "yes",
        }
        data.update(overrides)
        if data.get("revisions_sent") is None:
            data.pop("revisions_sent")
        return self.post("/submit/video", data, follow_redirects=True)

    def count_submissions(self):
        with self.app.app_context():
            return get_db().execute(
                "SELECT COUNT(*) AS n FROM submissions"
            ).fetchone()["n"]


class AuthTests(AppTestCase):
    def test_login_required(self):
        response = self.client.get("/", follow_redirects=False)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_wrong_password_is_rejected(self):
        response = self.login("ed@gi.test", "nope")
        self.assertIn(b"Wrong email or password", response.data)

    def test_deactivated_user_cannot_log_in(self):
        with self.app.app_context():
            db = get_db()
            db.execute("UPDATE users SET is_active = 0 WHERE id = ?", (self.editor_id,))
            db.commit()
        response = self.login("ed@gi.test")
        self.assertIn(b"deactivated", response.data)

    def test_csrf_token_is_required(self):
        self.login("ed@gi.test")
        response = self.client.post("/submit/video", data={"title": "x"})
        self.assertEqual(response.status_code, 400)


class PermissionTests(AppTestCase):
    def test_editor_cannot_reach_admin_pages(self):
        self.login("ed@gi.test")
        for url in ("/admin/users", "/admin/clients", "/admin/roles", "/payouts/"):
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_admin_can_reach_admin_pages(self):
        self.login("john@gi.test")
        for url in ("/admin/users", "/admin/clients", "/admin/roles", "/payouts/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_editor_cannot_add_clients_or_users(self):
        self.login("ed@gi.test")
        self.assertEqual(self.post("/admin/clients", {"name": "Sneaky"}).status_code, 403)
        self.assertEqual(
            self.post("/admin/users/new", {"name": "Sneaky", "email": "s@gi.test"}).status_code,
            403,
        )

    def test_designer_cannot_submit_video_cards(self):
        self.login("dee@gi.test")
        response = self.submit_video()
        self.assertIn(b"roles do not allow", response.data)
        self.assertEqual(self.count_submissions(), 0)

    def test_editor_cannot_submit_thumbnail_cards(self):
        self.login("ed@gi.test")
        response = self.post("/submit/thumbnail", {
            "title": "Thumb", "price": "40", "client_id": str(self.client_id),
        }, follow_redirects=True)
        self.assertIn(b"roles do not allow", response.data)
        self.assertEqual(self.count_submissions(), 0)


class SubmissionTests(AppTestCase):
    def test_video_requires_revision_confirmation(self):
        self.login("ed@gi.test")
        response = self.submit_video(revisions_sent=None)
        self.assertIn(b"first round of revisions", response.data)
        self.assertEqual(self.count_submissions(), 0)

    def test_video_submission_lands_on_the_open_page(self):
        self.login("ed@gi.test")
        self.submit_video()
        with self.app.app_context():
            row = get_db().execute(
                """SELECT s.*, p.closed_at FROM submissions s
                   JOIN payout_pages p ON p.id = s.payout_page_id"""
            ).fetchone()
        self.assertEqual(row["price_cents"], 25000)
        self.assertEqual(row["video_format"], "long")
        self.assertIsNone(row["closed_at"])

    def test_submitted_date_is_not_client_controlled(self):
        self.login("ed@gi.test")
        self.submit_video(submitted_at="1999-01-01T00:00:00+00:00")
        with self.app.app_context():
            stamped = get_db().execute(
                "SELECT submitted_at FROM submissions"
            ).fetchone()["submitted_at"]
        self.assertNotIn("1999", stamped)

    def test_video_format_must_be_chosen(self):
        self.login("ed@gi.test")
        response = self.submit_video(video_format="medium")
        self.assertIn(b"short form or long form", response.data)
        self.assertEqual(self.count_submissions(), 0)

    def test_bad_price_is_rejected(self):
        self.login("ed@gi.test")
        for price in ("abc", "-5", "0", "10.999", ""):
            self.submit_video(price=price)
        self.assertEqual(self.count_submissions(), 0)

    def test_inactive_client_is_rejected(self):
        with self.app.app_context():
            db = get_db()
            db.execute("UPDATE clients SET is_active = 0 WHERE id = ?", (self.client_id,))
            db.commit()
        self.login("ed@gi.test")
        response = self.submit_video()
        self.assertIn(b"Choose a client", response.data)
        self.assertEqual(self.count_submissions(), 0)

    def test_editor_only_sees_their_own_submissions(self):
        self.login("ed@gi.test")
        self.submit_video(title="Ed's video")
        self.client.post("/logout", data={"csrf_token": self._token()})
        self.login("dee@gi.test")
        response = self.client.get("/")
        self.assertNotIn(b"Ed&#39;s video", response.data)


class PayoutPageTests(AppTestCase):
    def test_new_page_closes_the_previous_one(self):
        self.login("ed@gi.test")
        self.submit_video(title="First cycle video")
        self.client.post("/logout", data={"csrf_token": self._token()})

        self.login("john@gi.test")
        self.post("/payouts/new", follow_redirects=True)
        with self.app.app_context():
            pages = get_db().execute(
                "SELECT * FROM payout_pages ORDER BY id"
            ).fetchall()
            open_pages = [p for p in pages if p["closed_at"] is None]
        self.assertEqual(len(pages), 2)
        self.assertEqual(len(open_pages), 1)
        self.assertEqual(open_pages[0]["id"], pages[-1]["id"])

    def test_cards_flow_into_the_newest_page(self):
        self.login("john@gi.test")
        self.post("/payouts/new", follow_redirects=True)
        self.client.post("/logout", data={"csrf_token": self._token()})
        self.login("ed@gi.test")
        self.submit_video(title="Second cycle video")
        with self.app.app_context():
            db = get_db()
            newest = db.execute(
                "SELECT id FROM payout_pages ORDER BY id DESC LIMIT 1"
            ).fetchone()["id"]
            page_id = db.execute(
                "SELECT payout_page_id FROM submissions"
            ).fetchone()["payout_page_id"]
        self.assertEqual(page_id, newest)

    def test_closed_pages_stay_browsable(self):
        self.login("ed@gi.test")
        self.submit_video(title="Archived video")
        self.client.post("/logout", data={"csrf_token": self._token()})
        self.login("john@gi.test")
        self.post("/payouts/new", follow_redirects=True)
        with self.app.app_context():
            first = get_db().execute(
                "SELECT id FROM payout_pages ORDER BY id LIMIT 1"
            ).fetchone()["id"]
        response = self.client.get(f"/payouts/{first}")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Archived video", response.data)

    def test_page_title_is_a_long_date(self):
        self.login("john@gi.test")
        self.client.get("/payouts/")
        with self.app.app_context():
            title = get_db().execute(
                "SELECT title FROM payout_pages ORDER BY id LIMIT 1"
            ).fetchone()["title"]
        self.assertRegex(title, r"^[A-Z][a-z]+ \d{1,2}, \d{4}$")


class CsvExportTests(AppTestCase):
    def test_export_contains_the_payout_columns(self):
        self.login("ed@gi.test")
        self.submit_video(title="Payout video", price="250.50")
        self.client.post("/logout", data={"csrf_token": self._token()})
        self.login("john@gi.test")
        with self.app.app_context():
            page_id = get_db().execute(
                "SELECT id FROM payout_pages ORDER BY id DESC LIMIT 1"
            ).fetchone()["id"]
        response = self.client.get(f"/payouts/{page_id}/export.csv")
        body = response.data.decode("utf-8-sig")
        self.assertEqual(response.mimetype, "text/csv")
        self.assertIn("attachment;", response.headers["Content-Disposition"])
        self.assertIn("Ed Editor", body)
        self.assertIn("Payout video", body)
        self.assertIn("250.50", body)
        self.assertIn("Acme Media", body)

    def test_export_is_admin_only(self):
        self.login("ed@gi.test")
        self.assertEqual(self.client.get("/payouts/1/export.csv").status_code, 403)


class AdminManagementTests(AppTestCase):
    def test_admin_creates_a_user_with_several_roles(self):
        self.login("john@gi.test")
        with self.app.app_context():
            role_ids = [
                str(get_db().execute(
                    "SELECT id FROM roles WHERE key = ?", (key,)
                ).fetchone()["id"])
                for key in ("editor", "thumbnail_designer")
            ]
        self.post("/admin/users/new", {
            "name": "Multi Hat", "email": "multi@gi.test",
            "password": "password123", "password2": "password123",
            "role_ids": role_ids,
        }, follow_redirects=True)
        self.client.post("/logout", data={"csrf_token": self._token()})
        self.login("multi@gi.test")
        response = self.client.get("/")
        self.assertIn(b"Video card", response.data)
        self.assertIn(b"Thumbnail card", response.data)

    def test_last_admin_cannot_drop_their_own_admin_role(self):
        self.login("john@gi.test")
        with self.app.app_context():
            editor_role = get_db().execute(
                "SELECT id FROM roles WHERE key = 'editor'"
            ).fetchone()["id"]
        response = self.post(f"/admin/users/{self.admin_id}/edit", {
            "name": "John", "email": "john@gi.test", "is_active": "yes",
            "role_ids": [str(editor_role)],
        }, follow_redirects=True)
        self.assertIn(b"only active admin", response.data)
        self.assertEqual(self.client.get("/admin/users").status_code, 200)

    def test_custom_role_can_be_created_and_used(self):
        self.login("john@gi.test")
        self.post("/admin/roles", {
            "name": "Motion Designer", "can_submit_video": "yes",
        }, follow_redirects=True)
        with self.app.app_context():
            role = get_db().execute(
                "SELECT * FROM roles WHERE key = 'motion_designer'"
            ).fetchone()
        self.assertIsNotNone(role)
        self.assertEqual(role["can_submit_video"], 1)
        self.assertEqual(role["is_builtin"], 0)

    def test_duplicate_client_is_refused(self):
        self.login("john@gi.test")
        response = self.post("/admin/clients", {"name": "Acme Media"},
                             follow_redirects=True)
        self.assertIn(b"already on the client list", response.data)


class PriceParsingTests(unittest.TestCase):
    def test_accepts_common_formats(self):
        self.assertEqual(parse_price("250"), 25000)
        self.assertEqual(parse_price("$1,250.50"), 125050)
        self.assertEqual(parse_price(" 40.5 "), 4050)

    def test_rejects_junk(self):
        for raw in ("", "abc", "-10", "0", "1.234", "1e5"):
            with self.assertRaises(ValidationError):
                parse_price(raw)


if __name__ == "__main__":
    unittest.main()
