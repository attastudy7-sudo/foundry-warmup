import re
import time
from collections import defaultdict, deque
from functools import wraps
from urllib.parse import urlparse

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import IntegrityError, get_db

bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PASSWORD_MIN = 8
PASSWORD_MAX = 128

# Hash used to keep login timing the same whether or not the email exists.
_DUMMY_HASH = generate_password_hash("not-a-real-password")

# Simple in-memory brake on repeated failed logins (per process).
_FAILS = defaultdict(deque)
_WINDOW_SECONDS = 300
_MAX_FAILS = 8


def _fail_key(email):
    return (request.remote_addr or "?", email)


def _is_blocked(key):
    now = time.time()
    attempts = _FAILS[key]
    while attempts and now - attempts[0] > _WINDOW_SECONDS:
        attempts.popleft()
    return len(attempts) >= _MAX_FAILS


def _record_failure(key):
    if len(_FAILS) > 10000:
        _FAILS.clear()
    _FAILS[key].append(time.time())


def safe_next(target):
    """Only allow redirects to paths on this site."""
    if not target:
        return None
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc:
        return None
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return None
    return target


def _start_session(user_id):
    session.clear()
    session["user_id"] = user_id
    session.permanent = True


@bp.before_app_request
def load_user():
    g.user = None
    if request.endpoint == "static":
        return  # no database round trip for the stylesheet, script or font
    user_id = session.get("user_id")
    if user_id is not None:
        row = get_db().execute(
            "SELECT id, email FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if row is None:
            session.clear()
        else:
            g.user = row


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            target = None
            if request.method == "GET":
                target = request.path
                if request.query_string:
                    target += "?" + request.query_string.decode("utf-8", "ignore")
            return redirect(url_for("auth.login", next=target))
        return view(*args, **kwargs)

    return wrapped


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if g.user:
        return redirect(url_for("main.lists_index"))
    errors = {}
    email = ""
    if request.method == "POST":
        email = request.form.get("email", "").replace("\x00", "").strip().lower()
        password = request.form.get("password", "")

        if not email:
            errors["email"] = "Enter your email address."
        elif len(email) > 254 or not EMAIL_RE.match(email):
            errors["email"] = "Enter a valid email address."

        if not password:
            errors["password"] = "Enter a password."
        elif len(password) < PASSWORD_MIN:
            errors["password"] = f"Use at least {PASSWORD_MIN} characters."
        elif len(password) > PASSWORD_MAX:
            errors["password"] = f"Use no more than {PASSWORD_MAX} characters."

        if not errors:
            db = get_db()
            exists = db.execute(
                "SELECT 1 FROM users WHERE email = ?", (email,)
            ).fetchone()
            if exists:
                errors["email"] = "An account with this email already exists. Try logging in."
            else:
                try:
                    user_id = db.execute(
                        "INSERT INTO users (email, password_hash) VALUES (?, ?) RETURNING id",
                        (email, generate_password_hash(password)),
                    ).fetchone()["id"]
                    db.commit()
                except IntegrityError:
                    db.rollback()
                    errors["email"] = "An account with this email already exists. Try logging in."
                else:
                    _start_session(user_id)
                    flash("Welcome! Your account is ready. Create your first list below.", "success")
                    return redirect(url_for("main.lists_index"))
        return render_template("signup.html", errors=errors, email=email), 400
    return render_template("signup.html", errors=errors, email=email)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("main.lists_index"))
    errors = {}
    email = ""
    next_url = safe_next(request.values.get("next"))
    if request.method == "POST":
        email = request.form.get("email", "").replace("\x00", "").strip().lower()
        password = request.form.get("password", "")

        if not email:
            errors["email"] = "Enter your email address."
        if not password:
            errors["password"] = "Enter your password."

        if not errors:
            key = _fail_key(email)
            if _is_blocked(key):
                errors["form"] = "Too many failed attempts. Wait a few minutes and try again."
                return render_template("login.html", errors=errors, email=email, next_url=next_url), 429

            user = get_db().execute(
                "SELECT id, password_hash FROM users WHERE email = ?", (email,)
            ).fetchone()
            hash_to_check = user["password_hash"] if user else _DUMMY_HASH
            ok = check_password_hash(hash_to_check, password)
            if user and ok:
                _FAILS.pop(key, None)
                _start_session(user["id"])
                return redirect(next_url or url_for("main.lists_index"))
            _record_failure(key)
            errors["form"] = "Incorrect email or password."
        return render_template("login.html", errors=errors, email=email, next_url=next_url), 400
    return render_template("login.html", errors=errors, email=email, next_url=next_url)


@bp.post("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("auth.login"))
