"""Database access: Postgres when DATABASE_URL is set, otherwise a SQLite file."""
import os
import sqlite3
import threading
from contextlib import contextmanager

from flask import current_app, g

try:
    import psycopg
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
except ImportError:  # only needed with DATABASE_URL
    psycopg = None

HERE = os.path.dirname(__file__)
_pool_lock = threading.Lock()

Error = (sqlite3.Error,) + ((psycopg.Error,) if psycopg else ())
IntegrityError = (sqlite3.IntegrityError,) + ((psycopg.IntegrityError,) if psycopg else ())


class Database:
    """The same few calls for both databases. SQL is written with ? placeholders."""

    def __init__(self, conn, postgres, pool=None):
        self.conn = conn
        self.postgres = postgres
        self.pool = pool  # where the connection goes back to, if anywhere

    def _sql(self, sql):
        return sql.replace("?", "%s") if self.postgres else sql

    def execute(self, sql, params=()):
        return self.conn.execute(self._sql(sql), params)

    def executemany(self, sql, rows):
        cursor = self.conn.cursor()
        cursor.executemany(self._sql(sql), rows)
        return cursor

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()


def _connect_options():
    # prepare_threshold=None keeps Neon's pooled (PgBouncer) address working.
    return {"row_factory": dict_row, "prepare_threshold": None}


def _pool():
    """This process's connection pool, created on first use.

    Never create it at start-up: gunicorn --preload (Render's default) builds the
    app once and then forks. A pool's background threads do not survive a fork,
    so the workers could never open a new connection.
    """
    with _pool_lock:
        pid, pool = current_app.extensions.get("pg_pool", (None, None))
        if pid != os.getpid():
            # Neon pools on its side too, but opening a connection costs several
            # round trips, so a few are kept open here between requests.
            pool = ConnectionPool(
                current_app.config["DATABASE_URL"],
                min_size=0,
                max_size=5,
                timeout=20,  # a sleeping Neon database takes a moment to wake
                kwargs=_connect_options(),
                check=ConnectionPool.check_connection,
                open=True,
            )
            current_app.extensions["pg_pool"] = (os.getpid(), pool)
        return pool


def get_db():
    if "db" not in g:
        if current_app.config.get("DATABASE_URL"):
            pool = _pool()
            g.db = Database(pool.getconn(), postgres=True, pool=pool)
        else:
            conn = sqlite3.connect(current_app.config["DATABASE_PATH"], timeout=10)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            g.db = Database(conn, postgres=False)
    return g.db


def close_db(_error=None):
    db = g.pop("db", None)
    if db is None:
        return
    if db.pool is None:
        db.conn.close()
        return
    try:
        db.rollback()  # end the read transaction before reuse
    except psycopg.Error:
        pass  # a dead connection; the pool discards it
    db.pool.putconn(db.conn)


@contextmanager
def startup_db():
    """Give start-up work its own connection and close it again, so that nothing
    is left open for forked workers to share."""
    url = current_app.config.get("DATABASE_URL")
    if url:
        conn = psycopg.connect(url, **_connect_options())
        g.db = Database(conn, postgres=True)
    try:
        yield
    finally:
        close_db()


def _schema(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


def init_db():
    db = get_db()
    if db.postgres:
        # Server workers start together: let one create the tables at a time.
        db.execute("SELECT pg_advisory_xact_lock(727274)")
        db.conn.execute(_schema("schema_postgres.sql"))
    else:
        db.execute("PRAGMA journal_mode = WAL")
        db.conn.executescript(_schema("schema.sql"))
        _migrate(db)
    db.commit()


def _migrate(db):
    """Bring a SQLite database created by an earlier version up to date."""
    columns = {row["name"] for row in db.execute("PRAGMA table_info(items)")}
    if "position" not in columns:
        try:
            # Existing items all get 0, so they keep their order (ties break on id).
            db.execute("ALTER TABLE items ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError as error:
            # Another server worker added it first.
            if "duplicate column" not in str(error):
                raise


def init_app(app):
    app.teardown_appcontext(close_db)
    if app.config.get("DATABASE_URL") and psycopg is None:
        raise RuntimeError("DATABASE_URL is set: install it with pip install -r requirements.txt")
