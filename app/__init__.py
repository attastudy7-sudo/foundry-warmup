import os
from datetime import timedelta

from flask import Flask, render_template, request, redirect
from werkzeug.middleware.proxy_fix import ProxyFix

from . import auth, db, main, security


def create_app(config=None):
    app = Flask(__name__, instance_relative_config=True)
    env = os.environ.get("APP_ENV", "development")
    production = env == "production"

    app.config.update(
        APP_ENV=env,
        SECRET_KEY=os.environ.get("SECRET_KEY"),
        DATABASE_URL=os.environ.get("DATABASE_URL"),
        DATABASE_PATH=os.environ.get(
            "DATABASE_PATH", os.path.join(app.instance_path, "todo.db")
        ),
        SESSION_COOKIE_NAME="todo_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=production,
        PERMANENT_SESSION_LIFETIME=timedelta(
            days=int(os.environ.get("SESSION_DAYS", "14"))
        ),
        MAX_CONTENT_LENGTH=64 * 1024,
        SEED_DEMO=os.environ.get("SEED_DEMO") == "1",
        DEMO_EMAIL=os.environ.get("DEMO_EMAIL", "judge@example.com"),
        DEMO_PASSWORD=os.environ.get("DEMO_PASSWORD", "Judge-Test-2026!"),
    )
    if config:
        app.config.update(config)

    if not app.config["SECRET_KEY"]:
        # A hosted database means a real deployment, whatever APP_ENV says.
        if production or app.config["DATABASE_URL"]:
            raise RuntimeError(
                "SECRET_KEY must be set in production or with DATABASE_URL "
                "(generate one with: python -c \"import secrets; print(secrets.token_hex(32))\")"
            )
        # Development only. Never used in production.
        app.config["SECRET_KEY"] = "dev-only-not-secret"

    # Trust the platform's proxy headers (Render, Railway, Fly.io, Heroku...).
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    if not app.config["DATABASE_URL"]:
        os.makedirs(os.path.dirname(app.config["DATABASE_PATH"]) or ".", exist_ok=True)

    db.init_app(app)
    security.init_app(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(main.bp)

    @app.before_request
    def force_https():
        if (
            production
            and request.headers.get("X-Forwarded-Proto", "https") == "http"
            and request.path != "/healthz"
        ):
            return redirect(request.url.replace("http://", "https://", 1), code=301)

    for code in (400, 404, 405, 413, 429, 500):
        app.register_error_handler(code, _error_page)

    with app.app_context(), db.startup_db():
        db.init_db()
        if app.config["SEED_DEMO"]:
            from .seed import seed_demo

            seed_demo(app.config["DEMO_EMAIL"], app.config["DEMO_PASSWORD"])

    return app


def _error_page(error):
    code = getattr(error, "code", 500) or 500
    messages = {
        400: "That request could not be completed.",
        404: "We could not find that page.",
        405: "That action is not allowed.",
        413: "That request was too large.",
        429: "Too many attempts. Please wait a few minutes and try again.",
        500: "Something went wrong on our side.",
    }
    detail = getattr(error, "description", None) if code == 400 else None
    return (
        render_template(
            "error.html", code=code, message=detail or messages.get(code, "Error")
        ),
        code,
    )
