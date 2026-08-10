# Growth Initiative — Payout App

Editors and thumbnail designers submit finished work with its price. Every card
lands on the payout page that is currently open. At payout time John or Jakub
open that page and download a CSV instead of chasing numbers.

Built by Reyan. Flask + SQLite, no build step, no external services.

---

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r payout_app/requirements.txt

export SECRET_KEY="$(python3 -c 'import secrets;print(secrets.token_hex(32))')"
export DATABASE_PATH=/var/lib/gi-payouts/payout.sqlite   # optional, defaults to instance/

# First admin — repeat for the second one
.venv/bin/flask --app payout_app create-user --email john@growthinitiative.com --name "John" --role admin
.venv/bin/flask --app payout_app create-user --email jakub@growthinitiative.com --name "Jakub" --role admin

.venv/bin/flask --app payout_app run          # http://127.0.0.1:5000
```

The database and the five built-in roles are created automatically on first
start. Everything after the first admin — users, clients, extra roles — is done
in the browser.

Other commands: `add-client "Acme Media"`, `list-roles`, `init-db`.

Tests:

```bash
.venv/bin/python -m unittest discover -s payout_app/tests -t .
```

For production, run it behind a real WSGI server and HTTPS, and set
`SESSION_COOKIE_SECURE=1`:

```bash
.venv/bin/pip install gunicorn
SECRET_KEY=... SESSION_COOKIE_SECURE=1 .venv/bin/gunicorn 'payout_app:create_app()'
```

---

## How it works

### Roles

| Role | Can do |
| --- | --- |
| Admin | Everything: users, clients, roles, all payout pages, CSV export |
| Editor | Submit video cards |
| Editing Manager | Submit video cards — same as Editor, no extra visibility |
| Thumbnail Designer | Submit thumbnail cards |
| Thumbnail Manager | Submit thumbnail cards — same as Designer, no extra visibility |

A user can hold several roles at once and gets the union of their permissions —
give someone Editor + Thumbnail Designer and both cards appear on their
dashboard. Admins assign roles when creating a user and can change them later.

Custom roles are created on the **Roles** page: pick a name and tick what it can
do (submit videos, submit thumbnails, full admin, or nothing at all). Built-in
roles cannot be deleted; a custom role can be deleted once nobody holds it.

Only admins can add or edit users and clients — an editor who goes straight to
`/admin/...` gets a 403.

### The submission rule

A video can only be submitted **once the first round of revisions has been
sent** — i.e. once the frame.io link has gone to John. The app cannot see
frame.io, so the video form carries a required confirmation box, and the server
refuses the card if it is not ticked (not just the browser — the check is in
`main.py`, so removing the attribute in devtools does not get past it).

Thumbnail cards have no such gate.

### Cards

Video card: title, short form / long form, price, client, date submitted.
Thumbnail card: title, price, client, date submitted.

The date is stamped by the server when the card is saved and is never read from
the form, so it cannot be edited or backdated. Clients come from the list admins
maintain. Prices are stored in cents, so totals never drift.

### Payout pages

- One page is open at a time; every new card flows into it.
- **+ New Payout Page** (top right) closes the current page and opens a fresh
  one, in a single transaction. This maps to the biweekly cycle — click it when
  you run payout.
- Each page is auto-titled with the date it was created: `August 10, 2026`. Two
  pages on the same day get a `(2)` suffix.
- Closed pages stay in the list and stay readable — nothing is archived away.
- Page view shows per-person subtotals as well as every card, which is what a
  payout run actually needs.
- Admin-only, all of it.

### CSV export

**↓ Download CSV**, top left of the payout page. Columns:

```
Name, Type, Title, Format, Client, Price (USD), Date Submitted
```

Name is the editor or designer who submitted it. Price is a bare number so it
sums in a spreadsheet; the last row is the page total. The file is UTF-8 with a
BOM so Excel opens accented names correctly, and it is named after the page:
`payout-august-10-2026.csv`.

---

## Layout

```
payout_app/
├── app.py         application factory, error pages, template globals
├── db.py          schema + SQLite helpers
├── auth.py        login, role resolution, permission decorators, CSRF
├── services.py    price parsing, payout page lifecycle, card creation
├── main.py        submitter dashboard and the submission rule
├── admin.py       users, roles, clients
├── payouts.py     payout pages and the CSV export
├── cli.py         create-user / add-client / list-roles
├── templates/     Jinja templates
├── static/        one stylesheet
└── tests/         28 tests covering the rules above
```

## Notes and deliberate gaps

- **Times are UTC.** Dates are what matter here and a payout page spans two
  weeks, so a timezone setting would add configuration for no real benefit.
- **No card editing or deletion.** The brief does not ask for it. If a wrong
  price gets submitted today, the fix is a database edit; say the word and it is
  a small feature to add properly (with an audit trail, since it touches money).
- **Users are deactivated, not deleted**, so their cards stay attached to the
  payout pages they were paid on.
- **The last active admin cannot demote or deactivate themselves**, otherwise
  the app would become unmanageable.
- Passwords are hashed with Werkzeug's PBKDF2. Sessions are signed cookies;
  set `SECRET_KEY` in production or everyone is logged out on every restart.
- Every state-changing form is POST and CSRF-protected.
