"""Versioned database migrations (Phase 4 part 2b) - replaces "CREATE TABLE IF NOT EXISTS for everything".

Pending migrations run in one transaction and are recorded in schema_migrations.
A Postgres advisory lock makes sure two servers starting at the same moment never run one twice.
Rules: never edit a migration that has shipped - add a new one. Prefer additive changes (new columns with
defaults) so the running old version keeps working during a deploy.
"""
MIGRATIONS = [
    (1, "tenant_id on app_data and events", [
        "ALTER TABLE app_data ADD COLUMN IF NOT EXISTS tenant_id text NOT NULL DEFAULT 'default'",
        "ALTER TABLE app_data DROP CONSTRAINT IF EXISTS app_data_pkey",
        "ALTER TABLE app_data ADD PRIMARY KEY (tenant_id, kind, id)",
        "ALTER TABLE events ADD COLUMN IF NOT EXISTS tenant_id text NOT NULL DEFAULT 'default'",
        "CREATE INDEX IF NOT EXISTS events_tenant_id ON events (tenant_id, id)",
    ]),
    # Phase 6: `events` becomes the generic module journal (core/data/journal.py). Every row written before this
    # migration was the question log of the old built-in SOP-feedback feature, now the pack "industrial_field_ops" -
    # so existing rows get that stream name once (data history only; the Core does not use the pack otherwise).
    (2, "journal streams on events", [
        "ALTER TABLE events ADD COLUMN IF NOT EXISTS stream text NOT NULL DEFAULT 'industrial_field_ops.questions'",
        "ALTER TABLE events ALTER COLUMN stream SET DEFAULT ''",
        "CREATE INDEX IF NOT EXISTS events_tenant_stream ON events (tenant_id, stream, id)",
    ]),
    (3, "ai_usage_daily and ai_ledger", [
        "CREATE TABLE IF NOT EXISTS ai_usage_daily ("
        "tenant_id text NOT NULL, "
        "day date NOT NULL, "
        "calls int NOT NULL DEFAULT 0, "
        "prompt_tokens bigint NOT NULL DEFAULT 0, "
        "completion_tokens bigint NOT NULL DEFAULT 0, "
        "cost_usd double precision NOT NULL DEFAULT 0.0, "
        "PRIMARY KEY (tenant_id, day))",
        "CREATE TABLE IF NOT EXISTS ai_ledger ("
        "id bigserial PRIMARY KEY, "
        "ts timestamptz NOT NULL DEFAULT now(), "
        "tenant_id text NOT NULL, "
        "provider text NOT NULL, "
        "model text NOT NULL, "
        "capability text NOT NULL, "
        "prompt_tokens int NOT NULL DEFAULT 0, "
        "completion_tokens int NOT NULL DEFAULT 0, "
        "cost_usd double precision NOT NULL DEFAULT 0.0)",
        "CREATE INDEX IF NOT EXISTS ai_ledger_tenant_ts ON ai_ledger (tenant_id, ts DESC)",
    ]),
    (4, "core_event_queue for multi-instance EventBus", [
        "CREATE TABLE IF NOT EXISTS core_event_queue ("
        "id bigserial PRIMARY KEY, "
        "name text NOT NULL, "
        "tenant_id text NOT NULL, "
        "source text NOT NULL DEFAULT '', "
        "data jsonb NOT NULL DEFAULT '{}'::jsonb, "
        "status text NOT NULL DEFAULT 'pending', "
        "attempts int NOT NULL DEFAULT 0, "
        "claimed_at timestamptz, "
        "created_at timestamptz NOT NULL DEFAULT now())",
        "CREATE INDEX IF NOT EXISTS core_event_queue_pending_idx ON core_event_queue (id) WHERE status = 'pending'",
    ]),
]

TRACKING = ("CREATE TABLE IF NOT EXISTS schema_migrations (version int PRIMARY KEY, name text NOT NULL, "
            "applied timestamptz NOT NULL DEFAULT now())")
LOCK_ID = 727021                    # any constant: the advisory lock "name" for VR_RAG migrations


def pending(applied: set) -> list:
    return [m for m in MIGRATIONS if m[0] not in applied]


def _applied(cursor):
    cursor.execute("SELECT version FROM schema_migrations")
    return {row[0] for row in cursor.fetchall()}


def run(conn, log=print) -> list:
    """Apply pending migrations using a lock that cannot outlive its transaction."""
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('schema_migrations')")
        if cur.fetchone()[0] is not None and not pending(_applied(cur)):
            return []

    done = []
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout = '15s'")
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_ID,))
        cur.execute(TRACKING)
        for version, name, statements in pending(_applied(cur)):
            for statement in statements:
                cur.execute(statement)
            cur.execute("INSERT INTO schema_migrations(version, name) VALUES (%s, %s)", (version, name))
            done.append((version, name))
    for version, name in done:
        log(f"[db] migration {version} applied: {name}")
    return [version for version, _ in done]
