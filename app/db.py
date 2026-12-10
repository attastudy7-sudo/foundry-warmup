"""Database access: Postgres when DATABASE_URL is set, otherwise a SQLite file."""
import os
import sqlite3

from flask import current_app, g

try:
    import psycopg
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
except ImportError:  # only needed with DATABASE_URL
    psycopg = None

HERE = os.path.dirname(__file__)

Error = (sqlite3.Error,) + ((psycopg.Error,) if psycopg else ())
IntegrityError = (sqlite3.IntegrityError,) + ((psycopg.IntegrityError,) if psycopg else ())


class Database:
    """The same few calls for both databases. SQL is written with ? placeholders."""

    def __init__(self, conn, postgres):
        self.conn = conn
        self.postgres = postgres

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


def get_db():
    if "db" not in g:
        pool = current_app.extensions.get("pg_pool")
        if pool:
            g.db = Database(pool.getconn(), postgres=True)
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
    if not db.postgres:
        db.conn.close()
        return
    try:
        db.rollback()  # end the read transaction before reuse
    except psycopg.Error:
        pass  # a dead connection; the pool discards it
    current_app.extensions["pg_pool"].putconn(db.conn)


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
    url = app.config.get("DATABASE_URL")
    if not url:
        return
    if psycopg is None:
        raise RuntimeError("DATABASE_URL is set: install it with pip install -r requirements.txt")
    # Neon pools on its side too, but opening a connection costs several round
    # trips, so a few are kept open here and handed back after every request.
    app.extensions["pg_pool"] = ConnectionPool(
        url,
        min_size=0,
        max_size=5,
        timeout=20,  # a sleeping Neon database takes a moment to wake
        # prepare_threshold=None keeps Neon's pooled (PgBouncer) address working.
        kwargs={"row_factory": dict_row, "prepare_threshold": None},
        check=ConnectionPool.check_connection,
        open=True,
    )
