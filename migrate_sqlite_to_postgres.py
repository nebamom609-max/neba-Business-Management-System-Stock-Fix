"""Copy an existing V6 SQLite database into the configured PostgreSQL database.

Set DATABASE_URL first. Example:
  DATABASE_URL='postgresql://user:password@localhost:5432/business' python migrate_sqlite_to_postgres.py
Optional source: SQLITE_PATH=/path/to/business.db
Run once against a new/empty PostgreSQL database after taking a SQLite backup.
"""
import os
import sqlite3
import psycopg2
from app import DB, init_db
from db_layer import DATABASE_URL

if not DATABASE_URL.startswith(("postgres://", "postgresql://")):
    raise SystemExit("Set DATABASE_URL to the target PostgreSQL connection string first.")
source = os.environ.get("SQLITE_PATH", DB)
if not os.path.isfile(source):
    raise SystemExit(f"SQLite source database not found: {source}")

# Importing app initializes the PostgreSQL schema. Copy parent tables before child tables.
init_db()
src = sqlite3.connect(source)
src.row_factory = sqlite3.Row
raw = psycopg2.connect(DATABASE_URL)
raw.autocommit = False
try:
    cur = raw.cursor()
    tables = ["organizations", "users", "products", "customers", "sales", "expenses", "purchases", "samples", "losses", "payments"]
    user_org = {}
    for row in src.execute("SELECT id, organization_id FROM users"):
        user_org[row["id"]] = row["organization_id"] if "organization_id" in row.keys() else None
    for table in tables:
        exists = src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if not exists:
            continue
        cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
        rows = src.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
        if not rows:
            continue
        target_cols = set(cols)
        if table in ("products", "customers", "sales", "expenses", "purchases", "samples", "losses") and "organization_id" not in target_cols:
            cols.append("organization_id")
        placeholders = ",".join(["%s"] * len(cols))
        col_sql = ",".join('"' + c + '"' for c in cols)
        for row in rows:
            values = [row[c] for c in cols if c in row.keys()]
            if "organization_id" in cols and "organization_id" not in row.keys():
                values.append(user_org.get(row["user_id"]))
            cur.execute(f'INSERT INTO "{table}" ({col_sql}) VALUES ({placeholders}) ON CONFLICT (id) DO NOTHING', values)
    # Advance PostgreSQL sequences so new records never collide with imported IDs.
    for table in tables:
        cur.execute("SELECT pg_get_serial_sequence(%s, 'id')", (table,))
        seq = cur.fetchone()[0]
        if seq:
            cur.execute(f"SELECT setval(%s::regclass, COALESCE((SELECT MAX(id) FROM {table}), 1), (SELECT MAX(id) IS NOT NULL FROM {table}))", (seq,))
    raw.commit()
    print("Migration completed. Verify row counts and tenant access before switching production traffic.")
except Exception:
    raw.rollback()
    raise
finally:
    src.close()
    raw.close()
