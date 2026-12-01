"""
migrate.py - bring the Postgres (Neon) schema up to date, then exit. Used by the deploy pipeline BEFORE the new
app version starts:

    docker compose run --rm -e DATABASE_URL="$DATABASE_URL_DIRECT" app python migrate.py

What it runs is exactly what the app runs at start-up (core/data/postgres.py): the base tables
(CREATE ... IF NOT EXISTS) and then every pending versioned migration from core/data/migrations.py, under a
Postgres advisory lock. Running it on its own has two benefits:
  - it can use Neon's DIRECT (non-pooled) connection string. The advisory lock is a session lock, and Neon's
    pooler (PgBouncer, transaction mode) may run the lock and the unlock on different server connections;
  - a broken migration stops the deploy while the old version is still serving traffic.

Safe to run again and again: applied migrations are recorded in schema_migrations and skipped.
URL: DATABASE_URL_DIRECT if set, else DATABASE_URL. Neither set = the app runs on local files, nothing to do.
"""
import os
import sys


def main() -> int:
    url = (os.environ.get("DATABASE_URL_DIRECT") or os.environ.get("DATABASE_URL") or "").strip()
    if not url or os.environ.get("VR_RAG_NO_DB") == "1":
        print("[migrate] no database configured - nothing to migrate", flush=True)
        return 0
    from core.data.postgres import DB          # psycopg is imported only when a database is configured
    try:
        db = DB(url)                           # same default vector size (384) the app uses
    except Exception as e:                     # print the reason without the URL (it holds the password)
        print(f"[migrate] FAILED: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        return 1
    try:
        db.conn.close()
    except Exception:
        pass
    print("[migrate] database schema is up to date", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
