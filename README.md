# Tick: a to-do list web app

A small to-do list app with user accounts, built for the ATF AI Challenge warm-up exercise.
Users sign up, create lists, add items, tick them off, and see the same data from any device.

- **Live URL:** `https://YOUR-APP-URL-HERE` (add after deploying)
- **Repository:** https://github.com/attastudy7-sudo/foundry-warmup

## Test account for judges

| | |
|---|---|
| Email | `judge@example.com` |
| Password | `Judge-Test-2026!` |

It has three lists (Groceries, Work, Weekend) with a mix of done and open items.
It is created automatically at start-up when `SEED_DEMO=1` is set, so it comes back even if the
database is reset. This account is public on purpose; do not reuse the password anywhere else.

## What was built

All required features from the brief:

| Area | What the app does |
|---|---|
| Sign up and log in | Email and password. Clear errors for empty fields, invalid email, short password, duplicate account and wrong credentials. |
| Sessions | Signed cookie, kept across refreshes for 14 days or until log out. |
| Access control | Signed-out visitors are redirected to the login page and cannot reach any list data. |
| Lists | Create, rename, delete (with a confirmation page), and see only your own lists. |
| Items | Add, edit in place (click the text), drag to reorder, mark done and not done, delete. Done items are struck through and moved to the bottom. Each list shows how many items are open. |
| Data | Everything is stored on the server in a database, so any browser or device sees the same data. |
| Isolation | Every query is limited to the signed-in user. Opening another user's list or item, by URL or by a forged request, returns 404. This is covered by automated tests. |

Stretch goals included: drag-and-drop reordering, filter by All / Open / Done, a "Clear completed" button, dark mode (follows the
device setting), keyboard use and screen-reader labels, and automated tests that run on every push (GitHub Actions).

## Stack and hosting

- **Backend:** Python 3.12, Flask, server-rendered HTML (Jinja templates). A small script adds in-place editing, drag-to-reorder, live updates and animation; without it everything except reordering still works through plain forms.
- **Database:** Postgres (Neon) when `DATABASE_URL` is set; otherwise a SQLite file, so local runs need no setup.
- **Passwords:** hashed with scrypt (Werkzeug). Plain-text passwords are never stored.
- **Server:** gunicorn.
- **Hosting:** (fill in, for example Render / Railway / Fly.io) over HTTPS. The database is on Neon in AWS `us-east-2` (Ohio), so host the app in or near that region.

Security measures: CSRF tokens on every form, `HttpOnly` + `SameSite=Lax` + `Secure` cookies, HTTPS redirect and
HSTS in production, a Content Security Policy, `no-store` caching of pages, escaped output, a limit on repeated
failed logins, and no secrets in the repository (`SECRET_KEY` comes from the environment).

## Run it locally

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

SEED_DEMO=1 python -m flask --app wsgi run      # Windows PowerShell: $env:SEED_DEMO=1; python -m flask --app wsgi run
```

Open http://127.0.0.1:5000 and sign up, or log in with the test account above.

To run locally against the linked Neon database instead of SQLite (this is live data):

```bash
npm install
npx neon login                      # once
npx neon env pull                   # writes .env.local (ignored by git)
SECRET_KEY=any-long-string npx neon-env run -- python -m flask --app wsgi run
```

Run the tests:

```bash
python -m pytest -q
```

## Deploy

Any host that runs a Python web service works. The start command is in the `Procfile`:

```
gunicorn wsgi:app --bind 0.0.0.0:$PORT --workers 2
```

Example (Render, Railway or similar): create a web service from the GitHub repository and set

| Setting | Value |
|---|---|
| Build command | `pip install -r requirements.txt` |
| Start command | `gunicorn wsgi:app --bind 0.0.0.0:$PORT --workers 2` |
| `APP_ENV` | `production` |
| `SECRET_KEY` | a long random string: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `SEED_DEMO` | `1` (creates the judges' test account) |
| `DATABASE_URL` | the connection string from Neon (secret: set it on the host, never commit it) |

A `Dockerfile` is also included (for Fly.io or any container host). Set `DATABASE_URL` there too; without it
the database is a file in `/data`, which needs a mounted volume.

### Environment variables

| Variable | Purpose | Default |
|---|---|---|
| `APP_ENV` | `production` turns on secure cookies, the HTTPS redirect and HSTS, and requires `SECRET_KEY` | `development` |
| `SECRET_KEY` | Signs session cookies. Required in production. | none |
| `DATABASE_URL` | Postgres connection string. Requires `SECRET_KEY`. | none (use SQLite) |
| `DATABASE_PATH` | Location of the SQLite file | `instance/todo.db` |
| `SEED_DEMO` | `1` creates the test account at start-up if missing | off |
| `DEMO_EMAIL`, `DEMO_PASSWORD` | Override the test account's credentials | see above |
| `SESSION_DAYS` | How long a login lasts | `14` |

## Project layout

```
app/__init__.py      app factory, config, HTTPS redirect, error pages
app/auth.py          sign up, log in, log out, login_required
app/main.py          lists and items
app/security.py      CSRF protection and security headers
app/db.py, schema*.sql  database access and tables (SQLite and Postgres)
app/seed.py          the judges' test account
app/templates/, app/static/   pages, styles, script and the Geist font
tests/test_app.py    automated tests (23)
wsgi.py, Procfile, Dockerfile   deployment
```

## Known issues and limits

- **Without `DATABASE_URL`, data lives in a SQLite file**, which is lost on hosts with no persistent disk.
  A free Neon database may take a second or two to wake after being idle.
- **No password reset or email verification.** Accounts are not verified, and a forgotten password cannot be recovered.
- **Login rate limit is per server process**, so with several workers the limit is looser. It is a brake, not a full defence.
- **No due dates or list sharing.**
- The app was tested locally (automated tests and a real browser on desktop and phone widths). The deployed
  environment should be checked once after deploying: sign up, create a list, tick an item, log out and back in.
