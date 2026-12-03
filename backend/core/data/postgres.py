"""
core/data/postgres.py - optional Postgres (Neon) + pgvector storage. (Moved from backend/db.py in Phase 3 step 4,
code unchanged; backend/db.py re-exports it so old imports keep working.)

Why: Render's disk is wiped on every restart/deploy. With DATABASE_URL set, everything that matters lives
in Postgres and the local disk is only a cache:
  docs        original uploaded files (bytea) + metadata (tags, groups = who may see it)
  doc_texts   extracted text of every page (so a restart does not need to re-read PDFs before searching)
  chunks      every search chunk with its embedding  -> semantic search runs in Postgres (pgvector)
  revisions   approved page versions
  events      question log (domain events)
  app_data    small JSON records: reminders, notes, pins, sessions, workflows, connectors, users

Set it with the DATABASE_URL environment variable, or a database_url.txt file in the project folder
(git-ignored). Without it the app keeps working on local files exactly as before.
"""
import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import migrations
from .tenancy import current_tenant, tenant_for_kind

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS docs (
  uid text PRIMARY KEY, meta jsonb NOT NULL, data bytea, updated timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS doc_texts (uid text PRIMARY KEY REFERENCES docs(uid) ON DELETE CASCADE, texts jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS chunks (
  uid text NOT NULL REFERENCES docs(uid) ON DELETE CASCADE, model text NOT NULL, ord int NOT NULL,
  page int NOT NULL, text text NOT NULL, embedding vector(%(dim)s), PRIMARY KEY (uid, model, ord));
CREATE TABLE IF NOT EXISTS revisions (uid text PRIMARY KEY, data jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS events (id bigserial PRIMARY KEY, ts timestamptz DEFAULT now(), data jsonb NOT NULL,
  archived boolean DEFAULT false);
CREATE TABLE IF NOT EXISTS app_data (kind text NOT NULL, id text NOT NULL, data jsonb NOT NULL,
  updated timestamptz DEFAULT now(), PRIMARY KEY (kind, id));
"""


def database_url(root: Path):
    url = os.environ.get("DATABASE_URL", "").strip()
    f = root / "database_url.txt"
    if not url and f.exists():
        lines = [x.strip() for x in f.read_text(encoding="utf-8-sig").splitlines() if x.strip() and not x.startswith("#")]
        url = lines[0] if lines else ""
    return url or None


def vec_literal(v):
    return "[" + ",".join(f"{float(x):.6f}" for x in v) + "]"


class DB:
    def __init__(self, url, dim=384, *, restricted_runtime=False, initialize_schema=True):
        import psycopg                                   # imported only when a database is configured
        self.psycopg = psycopg
        self.url, self.dim = url, dim
        self.lock = threading.RLock()
        self._worker = threading.local()
        self.conn = None
        with self.lock:
            if restricted_runtime:
                try:
                    [(bypasses_rls,)] = self._exec(
                        "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user",
                        fetch=True,
                    )
                    if bypasses_rls:
                        raise RuntimeError("PostgreSQL runtime role must be subject to row-level security")
                    applied = {row[0] for row in self._exec("SELECT version FROM schema_migrations", fetch=True)}
                    if migrations.pending(applied):
                        raise RuntimeError("Apply PostgreSQL migrations before starting the restricted runtime")
                except Exception:
                    if self.conn is not None:
                        self.conn.close()
                    raise
            elif initialize_schema:
                self._exec(SCHEMA.replace("%(dim)s", str(dim)))
                migrations.run(self.conn)

    def background_session(self):
        """Use the same credentials without sharing the foreground connection or running DDL."""
        return type(self)(self.url, self.dim, initialize_schema=False)

    @contextmanager
    def worker_session(self):
        """Keep queue polling and its subscriber queries off the HTTP connection."""
        session = self.background_session()
        self._worker.session = session
        try:
            yield
        finally:
            del self._worker.session
            if session.conn is not None:
                session.conn.close()

    # ---------- connection with one automatic reconnect (Neon suspends idle computes)
    def _connect(self):
        self.conn = self.psycopg.connect(self.url, autocommit=True, connect_timeout=15,
                                         prepare_threshold=None)   # works through Neon's PgBouncer pooler

    def _exec(self, sql, args=None, fetch=False, many=None):
        for attempt in (1, 2):
            try:
                if self.conn is None or self.conn.closed:
                    self._connect()
                with self.conn.cursor() as cur:
                    if many is not None:
                        cur.executemany(sql, many)
                        return None
                    cur.execute(sql, args)
                    return cur.fetchall() if fetch else None
            except (self.psycopg.OperationalError, self.psycopg.InterfaceError):
                self.conn = None
                if attempt == 2:
                    raise
                time.sleep(1)

    def q(self, sql, args=None):
        if session := getattr(self._worker, "session", None):
            return session.q(sql, args)
        with self.lock:
            return self._exec(sql, args, fetch=True)

    def x(self, sql, args=None, many=None):
        if session := getattr(self._worker, "session", None):
            return session.x(sql, args, many)
        with self.lock:
            return self._exec(sql, args, many=many)

    # ---------- documents
    def list_docs(self):
        return [r[0] for r in self.q("SELECT meta FROM docs ORDER BY (meta->>'uploaded'), uid")]

    def put_doc(self, meta, data=None):
        if data is None:
            self.x("INSERT INTO docs(uid, meta) VALUES (%s, %s) ON CONFLICT (uid) DO UPDATE SET meta = EXCLUDED.meta, updated = now()",
                   (meta["uid"], json.dumps(meta)))
        else:
            self.x("INSERT INTO docs(uid, meta, data) VALUES (%s, %s, %s) ON CONFLICT (uid) DO UPDATE SET meta = EXCLUDED.meta, "
                   "data = EXCLUDED.data, updated = now()", (meta["uid"], json.dumps(meta), data))

    def update_doc_fields(self, uid, fields):
        rows = self.q("UPDATE docs SET meta = meta || %s::jsonb WHERE uid = %s RETURNING meta",
                      (json.dumps(fields), uid))
        return rows[0][0] if rows else None

    def requeue_missing_text(self, uid):
        self.x("UPDATE docs SET meta = meta || '{\"status\":\"processing\"}'::jsonb "
               "WHERE uid = %s AND meta->>'status' = 'ready' "
               "AND NOT EXISTS (SELECT 1 FROM doc_texts WHERE uid = docs.uid)", (uid,))

    def embedding_signatures(self, keys):
        tenant = tenant_for_kind("embsig")
        return dict(self._scoped(
            tenant, "SELECT id, data FROM app_data WHERE tenant_id = %s AND kind = 'embsig' AND id = ANY(%s)",
            (tenant, keys),
        ))

    def doc_data(self, uid):
        r = self.q("SELECT data FROM docs WHERE uid = %s", (uid,))
        return bytes(r[0][0]) if r and r[0][0] is not None else None

    def delete_doc(self, uid):
        self.x("DELETE FROM docs WHERE uid = %s", (uid,))
        self.x("DELETE FROM revisions WHERE uid = %s", (uid,))

    def run_index_job(self, process):
        """Use the durable processing document as the job and release the claim on disconnect."""
        failure = None
        with self.lock:
            if self.conn is None or self.conn.closed:
                self._connect()
            with self.conn.transaction(), self.conn.cursor() as cur:
                cur.execute("SET LOCAL idle_in_transaction_session_timeout = '10min'")
                cur.execute(
                    "SELECT uid, meta, data FROM docs WHERE meta->>'status' = 'processing' "
                    "AND updated <= now() ORDER BY updated, uid LIMIT 1 FOR UPDATE SKIP LOCKED"
                )
                job = cur.fetchone()
                if job is None:
                    return False
                uid, meta, data = job
                try:
                    result, texts = process(meta, bytes(data) if data is not None else None)
                except Exception as ex:
                    # A failing storage operation must not continually claim the oldest job.
                    cur.execute("UPDATE docs SET updated = now() + interval '30 seconds' WHERE uid = %s", (uid,))
                    failure = ex
                else:
                    if texts is not None:
                        cur.execute(
                            "INSERT INTO doc_texts(uid, texts) VALUES (%s, %s) "
                            "ON CONFLICT (uid) DO UPDATE SET texts = EXCLUDED.texts",
                            (uid, json.dumps(texts)),
                        )
                    cur.execute("UPDATE docs SET meta = meta || %s::jsonb, updated = now() WHERE uid = %s",
                                (json.dumps(result), uid))
        if failure is not None:
            raise failure
        return True

    def put_texts(self, uid, texts):
        self.x("INSERT INTO doc_texts(uid, texts) VALUES (%s, %s) ON CONFLICT (uid) DO UPDATE SET texts = EXCLUDED.texts",
               (uid, json.dumps(texts)))

    def texts(self, uid):
        r = self.q("SELECT texts FROM doc_texts WHERE uid = %s", (uid,))
        return r[0][0] if r else None

    def texts_for_docs(self, uids):
        if not uids:
            return {}
        return dict(self.q("SELECT uid, texts FROM doc_texts WHERE uid = ANY(%s)", (uids,)))

    # ---------- chunks + embeddings (pgvector)
    def chunk_count(self, uid, model):
        return self.q("SELECT count(*) FROM chunks WHERE uid = %s AND model = %s", (uid, model))[0][0]

    def put_chunks(self, uid, model, chunks, matrix):
        """chunks: [(page, text)], matrix: normalised embeddings, same order."""
        if len(chunks) != len(matrix):
            raise ValueError("chunk and embedding counts differ")
        with self.lock:
            if self.conn is None or self.conn.closed:
                self._connect()
            with self.conn.transaction(), self.conn.cursor() as cur:
                # Lock the parent even when this model has no chunks yet.
                cur.execute("SELECT uid FROM docs WHERE uid = %s FOR UPDATE", (uid,))
                cur.execute("DELETE FROM chunks WHERE uid = %s AND model = %s", (uid, model))
                for start in range(0, len(chunks), 200):
                    rows = [(uid, model, i, *chunks[i], vec_literal(matrix[i]))
                            for i in range(start, min(start + 200, len(chunks)))]
                    cur.executemany("INSERT INTO chunks(uid, model, ord, page, text, embedding) "
                                    "VALUES (%s,%s,%s,%s,%s,%s::vector)", rows)

    def get_matrix(self, uid, model, n):
        rows = self.q("SELECT embedding::text FROM chunks WHERE uid = %s AND model = %s ORDER BY ord", (uid, model))
        if len(rows) != n:
            return None
        import numpy as np
        return np.array([json.loads(r[0]) for r in rows], dtype=np.float32)

    def semantic(self, qvec, model, k, uids):
        """Top-k chunks by cosine similarity, only inside the given documents. -> [(uid, ord, score)]"""
        if not uids:
            return []
        rows = self.q("SELECT uid, ord, 1 - (embedding <=> %s::vector) AS s FROM chunks "
                      "WHERE model = %s AND uid = ANY(%s) ORDER BY embedding <=> %s::vector LIMIT %s",
                      (vec_literal(qvec), model, list(uids), vec_literal(qvec), k))
        return [(r[0], r[1], float(r[2])) for r in rows]

    # ---------- revisions
    def revisions(self):
        return {r[0]: r[1] for r in self.q("SELECT uid, data FROM revisions")}

    def put_revision(self, uid, data):
        self.x("INSERT INTO revisions(uid, data) VALUES (%s, %s) ON CONFLICT (uid) DO UPDATE SET data = EXCLUDED.data",
               (uid, json.dumps(data)))

    def delete_revision(self, uid):
        self.x("DELETE FROM revisions WHERE uid = %s", (uid,))

    def _scoped(self, tenant, sql, args):
        """The policy setting and statement must use the same pooled transaction."""
        if session := getattr(self._worker, "session", None):
            return session._scoped(tenant, sql, args)
        with self.lock:
            if self.conn is None or self.conn.closed:
                self._connect()
            with self.conn.cursor() as cur:
                if self.conn.info.transaction_status == self.psycopg.pq.TransactionStatus.IDLE and self.conn.autocommit:
                    # Queue the complete transaction in one network exchange. The
                    # transaction() context synchronises at its boundaries in pipeline mode.
                    try:
                        with self.conn.pipeline():
                            self.conn.execute("BEGIN")
                            self.conn.execute("SELECT set_config('rag.tenant_id', %s, true)", (tenant,))
                            cur.execute(sql, args)
                            self.conn.execute("COMMIT")
                    except BaseException:
                        if not self.conn.closed:
                            self.conn.rollback()
                        raise
                else:
                    with self.conn.transaction():
                        self.conn.execute("SELECT set_config('rag.tenant_id', %s, true)", (tenant,))
                        cur.execute(sql, args)
                return cur.fetchall() if cur.description else []

    # ---------- events (question log)
    def add_event(self, ev):
        self._scoped(current_tenant(), "INSERT INTO events(tenant_id, data) VALUES (%s, %s)", (current_tenant(), json.dumps(ev)))

    def events(self):
        return [r[0] for r in self._scoped(current_tenant(), "SELECT data FROM events WHERE tenant_id = %s AND NOT archived ORDER BY id",
                                     (current_tenant(),))]

    def archive_events(self):
        self._scoped(current_tenant(), "UPDATE events SET archived = true WHERE tenant_id = %s AND NOT archived", (current_tenant(),))

    # ---------- journal: append-only module logs (core/data/journal.py), stored in `events` with a stream name
    def journal_append(self, stream, data):
        self._scoped(current_tenant(), "INSERT INTO events(tenant_id, stream, data) VALUES (%s, %s, %s)", (current_tenant(), stream, json.dumps(data)))

    def journal_list(self, stream):
        return [r[0] for r in self._scoped(current_tenant(), "SELECT data FROM events WHERE tenant_id = %s AND stream = %s AND NOT archived "
                                     "ORDER BY id", (current_tenant(), stream))]

    def journal_archive(self, stream):
        self._scoped(current_tenant(), "UPDATE events SET archived = true WHERE tenant_id = %s AND stream = %s AND NOT archived",
               (current_tenant(), stream))

    # ---------- small JSON records
    def kv_put(self, kind, id_, data):
        t = tenant_for_kind(kind)
        self._scoped(tenant_for_kind(kind), "INSERT INTO app_data(tenant_id, kind, id, data) VALUES (%s, %s, %s, %s) ON CONFLICT (tenant_id, kind, id) "
               "DO UPDATE SET data = EXCLUDED.data, updated = now()", (t, kind, str(id_), json.dumps(data)))

    def kv_compare_put(self, kind, id_, previous, data):
        key = (tenant_for_kind(kind), kind, str(id_))
        if previous is None:
            return bool(self._scoped(tenant_for_kind(kind),
                "INSERT INTO app_data(tenant_id, kind, id, data) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (tenant_id, kind, id) DO NOTHING RETURNING id",
                (*key, json.dumps(data)),
            ))
        return bool(self._scoped(tenant_for_kind(kind),
            "UPDATE app_data SET data = %s, updated = now() "
            "WHERE tenant_id = %s AND kind = %s AND id = %s AND data = %s::jsonb RETURNING id",
            (json.dumps(data), *key, json.dumps(previous)),
        ))

    def kv_get(self, kind, id_):
        r = self._scoped(tenant_for_kind(kind), "SELECT data FROM app_data WHERE tenant_id = %s AND kind = %s AND id = %s",
                   (tenant_for_kind(kind), kind, str(id_)))
        return r[0][0] if r else None

    def kv_get_many(self, kind, ids):
        if not ids:
            return {}
        tenant = tenant_for_kind(kind)
        return dict(self._scoped(tenant,
            "SELECT id, data FROM app_data WHERE tenant_id = %s AND kind = %s AND id = ANY(%s)",
            (tenant, kind, list(ids))))

    def kv_list(self, kind):
        return [r[0] for r in self._scoped(tenant_for_kind(kind), "SELECT data FROM app_data WHERE tenant_id = %s AND kind = %s ORDER BY updated DESC",
                                     (tenant_for_kind(kind), kind))]

    def kv_delete(self, kind, id_):
        self._scoped(tenant_for_kind(kind), "DELETE FROM app_data WHERE tenant_id = %s AND kind = %s AND id = %s", (tenant_for_kind(kind), kind, str(id_)))
