"""Small DB-API compatibility layer for SQLite (local dev) and PostgreSQL (SaaS)."""
import os
import sqlite3

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
USE_POSTGRES = DATABASE_URL.startswith(("postgres://", "postgresql://"))

if USE_POSTGRES:
    import psycopg2
    from psycopg2.extras import DictCursor
    from psycopg2.pool import ThreadedConnectionPool
    _pool = None
    IntegrityError = psycopg2.IntegrityError
else:
    IntegrityError = sqlite3.IntegrityError


class CursorProxy:
    def __init__(self, cursor, pending=None):
        self._cursor = cursor
        self._pending = pending
        self.rowcount = cursor.rowcount

    @property
    def lastrowid(self):
        row = self.fetchone()
        return row[0] if row else None

    def fetchone(self):
        if self._pending is not None:
            row, self._pending = self._pending, None
            return row
        return self._cursor.fetchone()

    def fetchall(self):
        rows = []
        if self._pending is not None:
            rows.append(self._pending)
            self._pending = None
        rows.extend(self._cursor.fetchall())
        return rows


class SQLiteConnection:
    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql, params=()):
        return self.raw.execute(sql, params)

    def executescript(self, sql):
        return self.raw.executescript(sql)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.raw.commit()
            else:
                self.raw.rollback()
        finally:
            self.raw.close()
        return False


class PostgresConnection:
    def __init__(self, raw, pool):
        self.raw = raw
        self.pool = pool

    def execute(self, sql, params=()):
        # Existing application SQL uses SQLite's qmark placeholders.
        statement = sql.replace("?", "%s")
        is_insert = statement.lstrip().upper().startswith("INSERT INTO") and " RETURNING " not in statement.upper()
        if is_insert:
            statement = statement.rstrip().rstrip(";") + " RETURNING id"
        cur = self.raw.cursor(cursor_factory=DictCursor)
        cur.execute(statement, params)
        pending = cur.fetchone() if is_insert else None
        return CursorProxy(cur, pending)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.raw.commit()
            else:
                self.raw.rollback()
        finally:
            if self.pool is not None:
                self.pool.putconn(self.raw)
            else:
                self.raw.close()
        return False


def connect(path=None):
    if USE_POSTGRES:
        global _pool
        if _pool is None:
            _pool = ThreadedConnectionPool(1, int(os.environ.get("DB_POOL_MAX", "20")), DATABASE_URL, connect_timeout=10, sslmode=os.environ.get("PGSSLMODE", "require" if os.environ.get("APP_ENV") == "production" else "prefer"))
        raw = _pool.getconn()
        raw.autocommit = False
        return PostgresConnection(raw, _pool)
    con = sqlite3.connect(path or os.path.join(os.path.dirname(__file__), "business.db"), timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=15000")
    return SQLiteConnection(con)
