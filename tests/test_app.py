import os
import re
import sqlite3

import pytest

from app import create_app
from app import auth as auth_module
from app.db import get_db

# Set this to an empty, throwaway Postgres database to run the tests against it.
POSTGRES_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.fixture(autouse=True)
def database(monkeypatch):
    """Each test starts empty, and never touches the DATABASE_URL of a real app."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    if not POSTGRES_URL:
        return
    import psycopg

    with psycopg.connect(POSTGRES_URL) as conn:
        if conn.execute("SELECT to_regclass('users')").fetchone()[0]:
            real = conn.execute(
                "SELECT COUNT(*) FROM users WHERE email NOT LIKE '%@example.com'"
            ).fetchone()[0]
            assert not real, "TEST_DATABASE_URL has real accounts; refusing to wipe it"
            conn.execute("TRUNCATE users RESTART IDENTITY CASCADE")
    monkeypatch.setenv("DATABASE_URL", POSTGRES_URL)


def query(app, sql, params=()):
    with app.app_context():
        rows = get_db().execute(sql, params).fetchall()
        return [tuple(row.values()) if isinstance(row, dict) else tuple(row) for row in rows]


@pytest.fixture()
def app(tmp_path):
    auth_module._FAILS.clear()
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(tmp_path / "test.db"),
            "SESSION_COOKIE_SECURE": False,
        }
    )


@pytest.fixture()
def client(app):
    return app.test_client()


def csrf(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no csrf token found on " + path
    return match.group(1)


def signup(client, email="a@example.com", password="correct-horse"):
    return client.post(
        "/signup",
        data={"email": email, "password": password, "csrf_token": csrf(client, "/signup")},
        follow_redirects=False,
    )


def login(client, email="a@example.com", password="correct-horse"):
    return client.post(
        "/login",
        data={"email": email, "password": password, "csrf_token": csrf(client, "/login")},
        follow_redirects=False,
    )


def post(client, url, data=None, page="/lists"):
    payload = dict(data or {})
    payload["csrf_token"] = csrf(client, page)
    return client.post(url, data=payload, follow_redirects=False)


def make_list(client, name="Groceries"):
    resp = post(client, "/lists", {"name": name})
    assert resp.status_code == 302
    return int(resp.headers["Location"].rstrip("/").split("/")[-1].split("?")[0])


def add_item(client, list_id, text):
    return post(client, f"/lists/{list_id}/items", {"text": text}, page=f"/lists/{list_id}")


def item_ids(app, list_id):
    return [r[0] for r in query(app, "SELECT id FROM items WHERE list_id=? ORDER BY id", (list_id,))]


# ---- Authentication ---------------------------------------------------------


def test_signup_logs_in_and_hashes_password(app, client):
    resp = signup(client)
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/lists")
    assert client.get("/lists").status_code == 200
    stored = query(app, "SELECT password_hash FROM users")[0][0]
    assert "correct-horse" not in stored
    assert stored.startswith(("scrypt:", "pbkdf2:"))


def test_signup_errors(client):
    resp = client.post("/signup", data={"email": "", "password": "", "csrf_token": csrf(client, "/signup")})
    body = resp.get_data(as_text=True)
    assert resp.status_code == 400
    assert "Enter your email address." in body and "Enter a password." in body

    resp = signup(client, email="not-an-email")
    assert "valid email" in resp.get_data(as_text=True)

    resp = signup(client, email="b@example.com", password="short")
    assert "at least 8 characters" in resp.get_data(as_text=True)


def test_duplicate_account(client):
    assert signup(client).status_code == 302
    client.post("/logout", data={"csrf_token": csrf(client, "/lists")})
    resp = signup(client, email="A@Example.com")  # same email, different case
    assert resp.status_code == 400
    assert "already exists" in resp.get_data(as_text=True)


def test_login_logout_and_errors(client):
    signup(client)
    post(client, "/logout")
    assert client.get("/lists").status_code == 302  # signed out

    resp = login(client, password="wrong-password")
    assert resp.status_code == 400
    assert "Incorrect email or password." in resp.get_data(as_text=True)

    resp = login(client, email="nobody@example.com")
    assert "Incorrect email or password." in resp.get_data(as_text=True)

    resp = client.post("/login", data={"email": "", "password": "", "csrf_token": csrf(client)})
    body = resp.get_data(as_text=True)
    assert "Enter your email address." in body and "Enter your password." in body

    assert login(client).status_code == 302
    assert client.get("/lists").status_code == 200
    post(client, "/logout")
    assert client.get("/lists").status_code == 302


def test_session_persists_across_requests(client):
    signup(client)
    for _ in range(3):
        assert client.get("/lists").status_code == 200


def test_signed_out_cannot_reach_data(client):
    for url in ("/lists", "/lists/1", "/lists/1/delete"):
        resp = client.get(url)
        assert resp.status_code == 302 and "/login" in resp.headers["Location"]
    token = csrf(client)
    for url in ("/lists", "/lists/1/items", "/items/1/toggle", "/items/1/delete"):
        resp = client.post(url, data={"csrf_token": token, "name": "x", "text": "x"})
        assert resp.status_code == 302 and "/login" in resp.headers["Location"]


def test_login_rejects_offsite_redirect(client):
    signup(client)
    post(client, "/logout")
    resp = client.post(
        "/login",
        data={"email": "a@example.com", "password": "correct-horse", "next": "//evil.example", "csrf_token": csrf(client)},
    )
    assert resp.headers["Location"].endswith("/lists")


def test_login_rate_limit(client):
    signup(client)
    post(client, "/logout")
    codes = [login(client, password="bad-password").status_code for _ in range(10)]
    assert 429 in codes
    assert login(client).status_code == 429  # even the right password waits


def test_csrf_required(client):
    signup(client)
    assert client.post("/lists", data={"name": "No token"}).status_code == 400


# ---- Lists ------------------------------------------------------------------


def test_list_create_rename_delete_with_confirmation(client):
    signup(client)
    assert post(client, "/lists", {"name": "  "}).status_code == 302  # empty -> flash, no list
    assert "no lists yet" in client.get("/lists").get_data(as_text=True)

    list_id = make_list(client, "Groceries")
    assert "Groceries" in client.get("/lists").get_data(as_text=True)

    post(client, f"/lists/{list_id}/rename", {"name": "Shopping"}, page=f"/lists/{list_id}")
    assert "Shopping" in client.get(f"/lists/{list_id}").get_data(as_text=True)

    confirm = client.get(f"/lists/{list_id}/delete")
    assert confirm.status_code == 200 and "cannot be undone" in confirm.get_data(as_text=True)
    assert "Shopping" in client.get("/lists").get_data(as_text=True)  # GET alone deletes nothing

    post(client, f"/lists/{list_id}/delete", page=f"/lists/{list_id}/delete")
    assert client.get(f"/lists/{list_id}").status_code == 404
    assert "no lists yet" in client.get("/lists").get_data(as_text=True)


# ---- Items ------------------------------------------------------------------


def test_item_lifecycle_and_open_count(app, client):
    signup(client)
    list_id = make_list(client)
    for text in ("Milk", "Eggs", "Bread"):
        add_item(client, list_id, text)
    assert add_item(client, list_id, "   ").status_code == 302  # empty ignored

    page = client.get(f"/lists/{list_id}").get_data(as_text=True)
    assert "<strong>3</strong> open" in page
    assert "3 open" in client.get("/lists").get_data(as_text=True)

    milk, eggs, bread = item_ids(app, list_id)
    post(client, f"/items/{milk}/toggle", page=f"/lists/{list_id}")
    page = client.get(f"/lists/{list_id}").get_data(as_text=True)
    assert "<strong>2</strong> open" in page
    assert 'class="item is-done"' in page
    # done items are moved to the bottom
    assert page.index("Eggs") < page.index("Milk")

    post(client, f"/items/{milk}/toggle", page=f"/lists/{list_id}")  # undo
    assert "<strong>3</strong> open" in client.get(f"/lists/{list_id}").get_data(as_text=True)

    post(client, f"/items/{eggs}/edit", {"text": "Free-range eggs"}, page=f"/lists/{list_id}")
    assert "Free-range eggs" in client.get(f"/lists/{list_id}").get_data(as_text=True)

    post(client, f"/items/{bread}/delete", page=f"/lists/{list_id}")
    assert "Bread" not in client.get(f"/lists/{list_id}").get_data(as_text=True)


def test_filters_and_clear_completed(app, client):
    signup(client)
    list_id = make_list(client)
    add_item(client, list_id, "Open one")
    add_item(client, list_id, "Done one")
    _, done_id = item_ids(app, list_id)
    post(client, f"/items/{done_id}/toggle", page=f"/lists/{list_id}")

    open_page = client.get(f"/lists/{list_id}?show=open").get_data(as_text=True)
    assert "Open one" in open_page and "Done one" not in open_page
    done_page = client.get(f"/lists/{list_id}?show=done").get_data(as_text=True)
    assert "Done one" in done_page and "Open one" not in done_page

    post(client, f"/lists/{list_id}/clear-completed", page=f"/lists/{list_id}")
    page = client.get(f"/lists/{list_id}").get_data(as_text=True)
    assert "Done one" not in page and "Open one" in page


def reorder(client, list_id, ids):
    return post(client, f"/lists/{list_id}/reorder", {"order": ids}, page=f"/lists/{list_id}")


def shown_order(client, url):
    html = client.get(url).get_data(as_text=True)
    return [int(i) for i in re.findall(r'<li class="item[^"]*" data-id="(\d+)"', html)]


def test_reorder_items(app, client):
    signup(client)
    list_id = make_list(client)
    for text in ("One", "Two", "Three"):
        add_item(client, list_id, text)
    one, two, three = item_ids(app, list_id)

    assert reorder(client, list_id, [three, one, two]).status_code == 302
    assert shown_order(client, f"/lists/{list_id}") == [three, one, two]

    add_item(client, list_id, "Four")  # new items still go to the end
    four = item_ids(app, list_id)[-1]
    assert shown_order(client, f"/lists/{list_id}") == [three, one, two, four]

    # Reordering a filtered view leaves the hidden item in its place.
    post(client, f"/items/{one}/toggle", page=f"/lists/{list_id}")
    reorder(client, list_id, [four, two, three, 999999, four])
    assert shown_order(client, f"/lists/{list_id}?show=open") == [four, two, three]
    post(client, f"/items/{one}/toggle", page=f"/lists/{list_id}")
    assert shown_order(client, f"/lists/{list_id}") == [four, one, two, three]


@pytest.mark.skipif(bool(POSTGRES_URL), reason="SQLite upgrade path")
def test_old_database_gains_item_order(tmp_path):
    path = str(tmp_path / "old.db")
    with sqlite3.connect(path) as db:
        db.executescript(
            """CREATE TABLE items (id INTEGER PRIMARY KEY, list_id INTEGER NOT NULL,
                 text TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0,
                 created_at TEXT, done_at TEXT);
               INSERT INTO items (list_id, text) VALUES (1, 'kept');"""
        )
    for _ in range(2):  # upgrading twice is harmless
        create_app({"SECRET_KEY": "x", "DATABASE_PATH": path})
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT text, position FROM items").fetchall() == [("kept", 0)]


def test_hosted_database_requires_secret_key(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app({"DATABASE_URL": "postgresql://unused.invalid/db"})


def test_null_characters_are_dropped(client):
    signup(client)
    list_id = make_list(client, "Nul\x00list")
    assert add_item(client, list_id, "a\x00b").status_code == 302
    page = client.get(f"/lists/{list_id}").get_data(as_text=True)
    assert "Nullist" in page and ">ab<" in page


def test_text_is_escaped(client):
    signup(client)
    list_id = make_list(client, "<script>alert(1)</script>")
    add_item(client, list_id, "<img src=x onerror=alert(1)>")
    page = client.get(f"/lists/{list_id}").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page
    assert "<img src=x" not in page


# ---- Data isolation ----------------------------------------------------------


def test_users_cannot_touch_each_others_data(app):
    alice = app.test_client()
    bob = app.test_client()

    signup(alice, "alice@example.com")
    alice_list = make_list(alice, "Alice secret")
    add_item(alice, alice_list, "Alice private item")
    (alice_item,) = item_ids(app, alice_list)

    signup(bob, "bob@example.com")
    assert "Alice secret" not in bob.get("/lists").get_data(as_text=True)

    assert bob.get(f"/lists/{alice_list}").status_code == 404
    assert bob.get(f"/lists/{alice_list}/delete").status_code == 404
    for url, data in [
        (f"/lists/{alice_list}/rename", {"name": "pwned"}),
        (f"/lists/{alice_list}/delete", {}),
        (f"/lists/{alice_list}/items", {"text": "pwned"}),
        (f"/lists/{alice_list}/clear-completed", {}),
        (f"/lists/{alice_list}/reorder", {"order": [alice_item]}),
        (f"/items/{alice_item}/toggle", {}),
        (f"/items/{alice_item}/edit", {"text": "pwned"}),
        (f"/items/{alice_item}/delete", {}),
    ]:
        assert post(bob, url, data).status_code == 404, url

    page = alice.get(f"/lists/{alice_list}").get_data(as_text=True)
    assert "Alice secret" in page and "Alice private item" in page and "pwned" not in page


def test_data_visible_from_another_browser(app):
    first = app.test_client()
    signup(first)
    list_id = make_list(first, "Synced list")
    add_item(first, list_id, "Same everywhere")

    second = app.test_client()  # a different browser or device
    assert login(second).status_code == 302
    page = second.get(f"/lists/{list_id}").get_data(as_text=True)
    assert "Synced list" in page and "Same everywhere" in page


# ---- Security headers, health, seed -----------------------------------------


def test_security_headers_and_health(client):
    resp = client.get("/login")
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in resp.headers["Content-Security-Policy"]
    assert resp.headers["Cache-Control"] == "no-store"
    assert client.get("/healthz").status_code == 200
    assert client.get("/does-not-exist").status_code == 404


def test_production_requires_secret_key(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(RuntimeError):
        create_app({"DATABASE_PATH": str(tmp_path / "x.db")})


def test_https_redirect_in_production(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    prod = create_app({"SECRET_KEY": "x", "DATABASE_PATH": str(tmp_path / "p.db")})
    resp = prod.test_client().get("/login", headers={"X-Forwarded-Proto": "http"})
    assert resp.status_code == 301 and resp.headers["Location"].startswith("https://")
    ok = prod.test_client().get("/login", headers={"X-Forwarded-Proto": "https"}, base_url="https://localhost")
    assert ok.status_code == 200
    assert "max-age" in ok.headers["Strict-Transport-Security"]


def test_seed_creates_test_account_once(tmp_path):
    seeded = create_app(
        {
            "SECRET_KEY": "x",
            "DATABASE_PATH": str(tmp_path / "s.db"),
            "SEED_DEMO": True,
            "SESSION_COOKIE_SECURE": False,
        }
    )
    again = create_app(
        {
            "SECRET_KEY": "x",
            "DATABASE_PATH": str(tmp_path / "s.db"),
            "SEED_DEMO": True,
            "SESSION_COOKIE_SECURE": False,
        }
    )  # running it twice must not duplicate anything
    c = again.test_client()
    assert login(c, "judge@example.com", "Judge-Test-2026!").status_code == 302
    page = c.get("/lists").get_data(as_text=True)
    assert "Groceries" in page and "Work" in page and "Weekend" in page
    assert query(again, "SELECT COUNT(*) FROM users")[0][0] == 1
    assert query(again, "SELECT COUNT(*) FROM lists")[0][0] == 3
    assert query(again, "SELECT COUNT(*) FROM items WHERE done=1")[0][0] >= 1
    assert query(again, "SELECT COUNT(*) FROM items WHERE done=0")[0][0] >= 1


@pytest.mark.skipif(
    not (POSTGRES_URL and hasattr(os, "fork")), reason="needs Postgres and fork()"
)
def test_workers_forked_after_startup_can_connect(app):
    """gunicorn --preload (Render's default) builds the app, then forks."""
    assert "pg_pool" not in app.extensions  # nothing for the workers to inherit
    pid = os.fork()
    if pid == 0:
        status = 1
        try:
            status = 0 if app.test_client().get("/healthz").status_code == 200 else 1
        finally:
            os._exit(status)
    assert os.waitpid(pid, 0)[1] == 0
