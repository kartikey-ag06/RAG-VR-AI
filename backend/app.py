"""
VR_RAG backend (FastAPI) - replaces server.ps1 and adds EMBEDDINGS + HYBRID SEARCH.

What it does
  1. Serves the VR app (glasses_app/dist) on http://localhost:8765
  2. /api/search  : hybrid search = embeddings (meaning) + TF-IDF (exact words), merged with
                    Reciprocal Rank Fusion (RRF)
  3. /api/grok    : AI answers via Groq (gsk_...) or Grok/xAI (xai-...); the key never reaches the browser
  4. /api/stt     : voice -> text via Groq Whisper
  5. /api/server/stop : stop the server (localhost only)
  6. /upload      : web page to upload PDF / DOCX / TXT; files are stored + indexed in backend/data/
     /api/files   : list (GET), upload (POST), delete (DELETE /api/files/<uid>)
     /rag/index.json, /rag/pages/... : served from the document store, so the VR app always sees the uploads
  7. /procops     : ProcOps dashboard - now the Industrial Field Ops pack (backend/packs/industrial_field_ops)
  8. /api/vision/* : photo + question ("scan, then ask") via a Groq vision model (vision.py)

Embeddings
  Model: BAAI/bge-small-en-v1.5 via fastembed (ONNX, CPU, no PyTorch). Downloaded once (~70 MB).
  The 1,136 PDF chunks are embedded once at startup and cached in backend/cache/.

Run:  START_VR_RAG.bat   (or: python backend/app.py)
"""
import envfile  # noqa: F401  - must be first: loads .env before other modules read their settings
from net import HTTP, JSONB
import limits
from limits import LoadGuard
log = limits.log
from starlette.concurrency import run_in_threadpool
import json
import os
import re
import socket
import sys
import threading
import webbrowser
from contextlib import asynccontextmanager
import gzip
import hashlib
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import requests
import uvicorn
from fastapi import File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from indexer import Store, tokenize
from core.kernel import Container, Settings, create_app, keep_cors_outermost
from core.sdk.context import PolicyDenied  # noqa: E402  (needed by the exception handler below)

# ---------------------------------------------------------------- settings + app shell (core/kernel)
SETTINGS = Settings.from_env(Path(__file__).resolve().parent.parent, sys.argv, os.environ)
ROOT = SETTINGS.root
APP_DIR = SETTINGS.app_dir
EMBED_MODEL = SETTINGS.embed_model
DATA_DIR = SETTINGS.data_dir          # VR_RAG_DATA_DIR moves the document store + app data (tests use a temp folder)

limits.setup_logging()
# Load protection (rate limits, body-size limits, AI budget + concurrency, request ids) sits INSIDE CORS, so a
# 429 / 413 answer still carries CORS headers and the browser can show its message. /healthz comes from the factory.
@asynccontextmanager
async def lifespan(_app):
    """Start-up work (replaces the old, deprecated startup-event hook): load the embedding model in the background."""
    threading.Thread(target=lambda: load_embeddings(), daemon=True).start()
    yield


app = create_app(SETTINGS, middleware=[(LoadGuard, {})], lifespan=lifespan)


@app.exception_handler(PolicyDenied)
async def _policy_denied(_req, e: PolicyDenied):
    """The policy gate said no inside a module (ctx.require, ctx.kv, ...) -> 401 / 403 / 404 / 429 with the reason."""
    return JSONResponse({"error": e.reason}, e.status, headers={"Retry-After": "3600"} if e.status == 429 else None)



# ---------------------------------------------------------------- shared services (built once, in this order)
# optional Postgres (Neon) + pgvector: set DATABASE_URL or put the URL in database_url.txt (git-ignored)
# VR_RAG_NO_DB=1 forces local files even when a database is configured (tests must never touch the real database).
from core.data import DB, LocalJournal, LocalKV, PgJournal, database_url
from core.data.blobs import create_blob_store
from auth import Auth
from core.identity import ApiKeys, Identity, TenantContext, Tenants
from core.config import ConfigStore
from core.modules import ModuleGate, ModuleRegistry, RouteAliases
from core.admin.product_access import register_product_access
from core.observability import AuditLog
from core.plugins import EventBus, Kernel, PackLoader
from core.ai.prompts import PromptRegistry
from core.sdk.events import Event
from core.identity.keys import allow_pack_scopes
from core.data.tenancy import current_tenant, doc_tenant, use_tenant


def _make_db(c):
    url = database_url(ROOT)
    restricted_runtime = os.environ.get("VR_RAG_RESTRICTED_DB_RUNTIME") == "1"
    if SETTINGS.no_db or not url:
        if restricted_runtime:
            raise RuntimeError("Restricted PostgreSQL runtime requires a database connection")
        return None
    try:
        db = DB(url, restricted_runtime=restricted_runtime)
        print("[db] connected: documents, vectors and app data are stored in Postgres (pgvector)", flush=True)
        return db
    except Exception as _e:
        if restricted_runtime:
            raise
        print(f"[db] NOT available, using local files only: {_e}", flush=True)
        return None


SERVICES = Container()
SERVICES.register("db", _make_db)
SERVICES.register("blobs", lambda c: create_blob_store(SETTINGS.data_dir))
SERVICES.register("store", lambda c: Store(SETTINGS.data_dir, seed_dir=SETTINGS.seed_dir, db=c.get("db"), blobs=c.get("blobs")))
SERVICES.register("kv", lambda c: c.get("db") or LocalKV(SETTINGS.data_dir))   # reminders, pins, sessions...
SERVICES.register("journal", lambda c: PgJournal(c.get("db")) if c.get("db") else LocalJournal(SETTINGS.data_dir))
SERVICES.register("auth", lambda c: Auth(c.get("kv")))
SERVICES.register("tenants", lambda c: Tenants(c.get("kv")))
SERVICES.register("keys", lambda c: ApiKeys(c.get("kv"), c.get("tenants")))
SERVICES.register("identity", lambda c: Identity(c.get("keys"), c.get("auth")))
SERVICES.register("config", lambda c: ConfigStore(c.get("kv")))
SERVICES.register("audit", lambda c: AuditLog(c.get("kv")))
SERVICES.register("modules", lambda c: ModuleRegistry(c.get("kv")))
SERVICES.register("ai_ledger", lambda c: AILedger(c.get("db")))
app.state.services = SERVICES

# old global names kept as aliases, so feature modules and tests keep working unchanged
DBX = SERVICES.get("db")
STORE = SERVICES.get("store")        # first run imports the 10 original PDFs from docs/
KV = SERVICES.get("kv")
AUTH = SERVICES.get("auth")
IDENTITY = SERVICES.get("identity")       # who is calling: tenant + scopes (core/identity, Phase 4)
SERVICES.get("tenants").ensure_default()
CONFIG = SERVICES.get("config")           # central settings: global < tenant < tenant+module (core/config)
AUDIT = SERVICES.get("audit")             # who did what (core/observability)
MODULES = SERVICES.get("modules")         # feature modules + on/off per tenant (core/modules)
CONFIG.declare("storage.evidence_enabled", "boolean", True, "Allow this product to store inspection photos")
CONFIG.declare("ai.vision_model", "string", "", "Vision model for reading product labels")
CONFIG.declare("ai.chat_model", "string", "", "Chat model for this scope; empty = choose automatically")
CONFIG.declare("ai.ask_enabled", "boolean", True, "Allow this product to use AI text answers")
CONFIG.declare("ai.vision_enabled", "boolean", True, "Allow this product to use AI image analysis")
CONFIG.declare("ai.speech_enabled", "boolean", True, "Allow this product to use AI speech transcription")
CONFIG.declare("ai.provider", "string", "", "AI provider: '', 'groq', 'grok', 'bedrock', or 'foundry'",
               choices=("", "groq", "grok", "bedrock", "foundry"))
CONFIG.declare("ai.allowed_destinations", "list", [], "Approved AI provider base URLs. Empty inherits unrestricted routing unless an organisation restriction applies.")
CONFIG.declare("ai.region", "string", "", "Cloud region for AI provider (e.g. us-east-1, ap-south-1)")
CONFIG.declare("ai.fallback", "string", "", "Comma-separated fallback providers (e.g. groq,grok)")
CONFIG.declare("ai.daily_cost_usd", "number", 0.0, "Max daily AI cost in USD per tenant; 0 = no limit", min=0.0)
CONFIG.declare("ai.agent_max_steps", "integer", 5, "Max tool-loop steps per agent run (1-10)", min=1, max=10)
CONFIG.declare("search.low_confidence", "number", 0.62, "Best semantic match below this = low confidence",
               min=0.0, max=1.0)
CONFIG.declare("limits.ai_daily", "integer", 0, "AI provider calls per tenant per UTC day; 0 = no limit", min=0)
# capabilities and packs register themselves from their manifest.json (core/plugins) - see the loader below.
ALIASES = {}                                              # old URL prefix -> pack URL (filled by the loader)
BUS = EventBus(enabled=MODULES.enabled, log=log, db=DBX)  # in-process or Postgres SKIP LOCKED (core/plugins)
PROMPTS = PromptRegistry(CONFIG)                          # every system prompt, by id (core/ai/prompts)
from session_state import SCAN_SESSIONS  # noqa: E402
if DBX is not None:
    SCAN_SESSIONS.set_kv(KV)                              # share scan sessions across instances via Postgres


def emit(name, data, tenant_id=None, source="core"):
    """Publish a Core event ("question.asked", "document.deleted", ...). Never raises."""
    try:
        return BUS.publish(Event(name, tenant_id or current_tenant(), dict(data or {}), source=source))
    except Exception as e:
        log.warning("event %s not published: %s", name, e)


# order matters: the LAST middleware added runs FIRST. TenantContext must set the tenant before ModuleGate checks it.
app.add_middleware(RouteAliases, table=ALIASES)         # old URLs of packs keep working (Phase 6)
app.add_middleware(ModuleGate, registry=MODULES)        # 404 for modules switched off for this tenant (Phase 4)
app.add_middleware(TenantContext, identity=IDENTITY)   # sets the request's tenant for the data layer (Phase 4)
keep_cors_outermost(app)                                 # CORS stays the outer layer
# ---------------------------------------------------------------- search -> core/knowledge
from core.knowledge import LOW_CONFIDENCE, SearchEngine, norm_code  # noqa: F401  (old name, still importable)
from core.knowledge.search import RRF_K, W_KEYWORD, W_SEMANTIC  # noqa: F401  (old names, still importable)

SEARCH = SearchEngine(STORE, tokenize=tokenize, can_see=AUTH.can_see_doc, embed_model=EMBED_MODEL, db=DBX,
                      config_get=CONFIG.get, visible_docs=AUTH.visible_doc_positions)
EMB = SEARCH.emb                       # same dict: status pages read EMB["state"]
load_embeddings = SEARCH.load_embeddings


def visible_positions(snap, user):
    return SEARCH.visible_positions(snap, user)


def run_search(query, k=8, machine="", user=None):
    """Hybrid search used by the glasses, MCP, workflows. Respects permissions and the machine filter.
    The Core searches by generic TAG; the old API calls it "machine", so the field names are mapped back here."""
    res = SEARCH.search(query, k, tag=machine, user=user)
    return {("machine" if key == "tag" else "machineMatched" if key == "tagMatched" else key): v for key, v in res.items()}


@app.post("/api/search")
def search(req: Request, _body=JSONB):
    body = (_body if _body is not None else {})
    try:
        k = max(1, min(20, int(body.get("k", 8))))
    except (TypeError, ValueError):
        return JSONResponse({"error": "'k' must be a whole number"}, 400)
    return run_search(str(body.get("query", "")).strip(), k,
                      str(body.get("machine", "") or "")[:80], AUTH.user_of(req))


# ---------------------------------------------------------------- uploads + dynamic index for the VR app
NO_CACHE = {"Cache-Control": "no-store"}


@app.get("/theme/{name}")
def ui_asset(name: str):
    """Shared theme / navigation for the web pages (vr-theme.css, vr-shell.js)."""
    f = ROOT / "backend" / "static" / name
    if not re.fullmatch(r"[\w.-]+\.(css|js|svg)", name) or not f.is_file():
        return JSONResponse({"error": "not found"}, 404)
    mime = "text/css" if name.endswith(".css") else ("application/javascript" if name.endswith(".js") else ("image/svg+xml" if name.endswith(".svg") else None))
    return FileResponse(f, media_type=mime, headers={"Cache-Control": "no-cache"})


@app.get("/upload")
def upload_page():
    return FileResponse(ROOT / "backend" / "static" / "upload.html", headers=NO_CACHE)


@app.get("/api/files")
def files_list(req: Request):
    snap, user = STORE.snapshot, AUTH.user_of(req)
    return {"files": [e for e in STORE.list() if AUTH.can_see_doc(e, user)], "version": snap["version"], "state": STORE.state,
            "chunks": len(snap["index"]["chunks"]), "embeddings": EMB["state"]}


@app.post("/api/files")
async def files_upload(req: Request, files: list[UploadFile] = File(...)):
    if AUTH.admin_required(req) and not AUTH.is_admin(req):
        return JSONResponse({"error": "admin token required to upload"}, 403)
    form = await req.form()
    tags = [t.strip()[:60] for t in str(form.get("tags") or "").split(",") if t.strip()][:30]
    groups = [g.strip()[:40] for g in str(form.get("groups") or "").split(",") if g.strip()][:20]
    added, errors = [], []
    for f in files:
        try:
            data = await f.read()
            added.append(await run_in_threadpool(STORE.add, f.filename or "file", data, tags=tags, groups=groups,
                                                 tenant_id=current_tenant()))
        except ValueError as e:
            errors.append(str(e))
    for a in added:
        AUDIT.record("document.upload", _actor(req), a.get("uid", ""), details={"name": a.get("name")})
        emit("document.added", {"doc_uid": a.get("uid", ""), "name": a.get("name")})
    return JSONResponse({"added": added, "errors": errors}, status_code=200 if added or not errors else 400)


@app.delete("/api/files/{uid}")
def files_delete(uid: str, req: Request):
    if AUTH.admin_required(req) and not AUTH.is_admin(req):
        return JSONResponse({"error": "admin token required"}, 403)
    e = _own_doc(uid)
    if not e or not STORE.delete(uid):
        return JSONResponse({"error": "not found"}, 404)
    AUDIT.record("document.delete", _actor(req), uid, details={"name": e.get("name")})
    emit("document.deleted", {"doc_uid": uid})
    return {"deleted": uid}


@app.patch("/api/files/{uid}")
def files_patch(uid: str, req: Request, _body=JSONB):
    """Set title, tags (machine ids / QR codes / serials) and groups (who may see it)."""
    if AUTH.admin_required(req) and not AUTH.is_admin(req):
        return JSONResponse({"error": "admin token required"}, 403)
    b = (_body if _body is not None else {})
    clean = lambda v, n: None if v is None else [str(x).strip()[:60] for x in (v if isinstance(v, list) else str(v).split(",")) if str(x).strip()][:n]
    e = STORE.update_meta(uid, title=(str(b["title"])[:200] if b.get("title") else None),
                          tags=clean(b.get("tags"), 30), groups=clean(b.get("groups"), 20)) if _own_doc(uid) else None
    if e:
        AUDIT.record("document.update", _actor(req), uid, details={k: b[k] for k in ("title", "tags", "groups") if k in b})
        emit("document.updated", {"doc_uid": uid, "fields": [k for k in ("title", "tags", "groups") if k in b]})
    return e or JSONResponse({"error": "not found"}, 404)


# ---------------------------------------------------------------- Visual-to-RAG: machine ids from QR / barcodes / serials
@app.get("/api/index/version")
def index_version():
    snap = STORE.snapshot
    return {"version": snap["version"], "docs": len(snap["index"]["docs"]),
            "chunks": len(snap["index"]["chunks"]), "state": STORE.state}


_ix_cache = {}
_ix_lock = threading.Lock()


@app.get("/rag/index.json")
def rag_index(req: Request):
    """The search index the glasses load (about 1.5 MB). Built once per (version, visible docs), kept gzip-compressed
    (about 0.4 MB on the wire), and answered with 304 Not Modified when the glasses already have this version."""
    snap = STORE.snapshot
    ok = set(visible_positions(snap, AUTH.user_of(req)))       # tenant + groups (Phase 4): always filtered
    everything = len(ok) == len(snap["index"]["docs"])
    key = (snap["version"], current_tenant(), "all" if everything else tuple(sorted(ok)))
    entry = _ix_cache.get(key)
    if entry is None:
        src = snap["index"]
        ix = dict(src)
        docs, chunks = src["docs"], src["chunks"]
        if not everything:          # same positions for everyone; hidden docs/chunks are emptied, not removed
            docs = [d if d["id"] in ok else {"id": d["id"], "title": "(restricted)", "file": "", "pages": 0,
                                             "type": "", "uid": "", "tags": [], "figs": {}} for d in docs]
            # search results are chunk positions, so the list keeps its length; hidden chunks are blanked
            chunks = [c if c["doc"] in ok else {"doc": c["doc"], "page": 0, "text": "", "terms": [], "weights": []}
                      for c in chunks]
            # the vocabulary lists every word of every document: words used ONLY by hidden documents are blanked
            # too (positions kept - chunks point at words by position), or another tenant's words would leak
            used = {t for c in chunks for t in c["terms"]}
            ix["vocab"] = [w if i in used else "" for i, w in enumerate(src["vocab"])]
            ix["idf"] = [v if i in used else 0 for i, v in enumerate(src["idf"])]
        ix["docs"] = [{k: v for k, v in d.items() if k != "tenant_id"} for d in docs]   # internal field
        ix["chunks"] = chunks
        raw = json.dumps(ix, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        entry = {"raw": raw, "gz": gzip.compress(raw, 6), "etag": '"' + hashlib.sha1(raw).hexdigest()[:20] + '"'}
        with _ix_lock:
            _ix_cache[key] = entry
            while len(_ix_cache) > 8:           # a few permission sets per version; old versions fall out
                _ix_cache.pop(next(iter(_ix_cache)))
    headers = {"ETag": entry["etag"], "Cache-Control": "private, no-cache", "Vary": "Accept-Encoding, Authorization, X-VR-Token"}
    if entry["etag"] in (req.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    if "gzip" in (req.headers.get("accept-encoding") or ""):
        return Response(entry["gz"], media_type="application/json", headers={**headers, "Content-Encoding": "gzip"})
    return Response(entry["raw"], media_type="application/json", headers=headers)


def _doc_visible(pos, req):
    docs = STORE.snapshot["index"]["docs"]
    return 0 <= pos < len(docs) and AUTH.can_see_doc(docs[pos], AUTH.user_of(req))


@app.get("/rag/figures/{pos}/{file}")
def rag_figure(pos: int, file: str, req: Request):
    uids = STORE.snapshot["uids"]
    raw = STORE.read_figure_bytes(uids[pos], file) if 0 <= pos < len(uids) and _doc_visible(pos, req) else None
    if raw is None:
        return JSONResponse({"error": "figure not found"}, 404)
    return Response(raw, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/rag/pages/{name}")
def rag_page(name: str, req: Request):
    m = re.fullmatch(r"d(\d+)_p(\d+)\.jpg", name)
    raw = STORE.read_page_bytes_by_pos(int(m.group(1)), int(m.group(2))) if m and _doc_visible(int(m.group(1)), req) else None
    if raw is None:
        return JSONResponse({"error": "page not found"}, 404)
    return Response(raw, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


# ---------------------------------------------------------------- LLM provider (Groq / Grok) -> core/ai
from core.ai import AIGateway, AILedger, SseReader, clean_messages
from core.sdk.context import BudgetExceeded, PolicyDenied

KEY_FILE = ROOT / "grok_api_key.txt"
MODEL_FILE = ROOT / "grok_model.txt"
# key_file / model_file are read through these lambdas so a test can still swap KEY_FILE / MODEL_FILE on this module
AI = AIGateway(HTTP, os.environ, key_file=lambda: KEY_FILE, model_file=lambda: MODEL_FILE, log=log,
               config=CONFIG, ledger=SERVICES.get("ai_ledger"))

# old names kept as aliases: feature modules (vision, api_v1, procops, ...) and tests use them unchanged
get_key, provider, list_models = AI.get_key, AI.provider, AI.list_models
chat_model, stt_model, fast_model = AI.chat_model, AI.stt_model, AI.fast_model
llm_complete, llm_stream = AI.complete, AI.stream
_cache, _MODELS, _ANSWERS = AI.model_choice, AI.models_cache, AI.answers
_clean_messages = clean_messages


@app.get("/api/grok/status")
def status():
    p = provider()
    return {"configured": bool(p), "provider": p["name"] if p else "", "model": chat_model() if p else "",
            "stt": AI.supports("transcribe"),
            "search": "hybrid" if EMB["state"] == "ready" else ("keyword (embeddings " + EMB["state"] + ")"),
            "docs": sum(1 for d in STORE.snapshot["index"]["docs"] if doc_tenant(d) == current_tenant()),  # this tenant only
            "indexVersion": STORE.snapshot["version"],
            "embedModel": EMBED_MODEL, "backend": "python", "storage": "postgres+pgvector" if DBX else "local files",
            "rbac": AUTH.enabled, "features": ["captions", "translate", "liveai", "reminders", "weather", "workflows",
                                               "pins", "exports", "expert", "mcp", "machines", "figures", "teleprompter", "meetings",
                                               "gestures", "directions", "calendar-sync", "privacy-light", "cloud-connectors"]}


@app.get("/api/grok/models")
def models():
    try:
        return {"data": [{"id": m} for m in list_models()]}
    except RuntimeError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception as e:
        log.warning("model list failed: %s", e)
        return JSONResponse({"error": "could not load the model list from the AI provider"}, status_code=502)


def _admin_only(req):
    """/api/grok sends any prompt to the AI, so only admins (ADMIN_TOKEN, an admin user, or an unprotected
    local server) may use it. Apps ask through /api/v1/ask, which builds the prompt on the server.
    401 = not logged in at all; 403 = logged in, but not an admin."""
    if not AUTH.user_of(req):
        return JSONResponse({"error": "unauthorized", "use": "/api/v1/ask"}, 401)
    return JSONResponse({"error": "admin only - apps must use /api/v1/ask", "use": "/api/v1/ask"}, 403)


def _rate_limited():
    return JSONResponse({"error": "the AI provider is rate limiting us - try again in a minute", "retry_after": 30}, 503,
                        headers={"Retry-After": "30"})


@app.post("/api/grok")
def grok(req: Request, _body=JSONB):
    # Raw AI proxy: forwards any system prompt, so it is ADMIN-ONLY (ADR 0004). Apps use /api/v1/ask.
    if not AUTH.is_admin(req):
        return _admin_only(req)
    p = provider()
    if not p:
        return JSONResponse({"error": "No API key. Put a Groq (gsk_...) or xAI (xai-...) key in grok_api_key.txt"}, 400)
    messages, err = clean_messages(_body)
    if err:
        return JSONResponse({"error": err}, 400)
    key = AI.cache_key(messages)
    if AI.cached(key) is not None:
        return {"choices": [{"message": {"role": "assistant", "content": AI.cached(key)}}], "cached": True}
    with AI.single_flight(key) as leader:
        if not leader:                       # same question was already on its way: use that answer
            if AI.cached(key) is not None:
                return {"choices": [{"message": {"role": "assistant", "content": AI.cached(key)}}], "cached": True, "shared": True}
        try:
            r = AI.post_chat(messages)
        except BudgetExceeded as e:
            return JSONResponse({"error": e.reason}, 429, headers={"Retry-After": "3600"})
        except Exception as e:
            log.warning("AI provider unreachable: %s", e)
            return JSONResponse({"error": f"{p['name']} is unreachable - try again shortly"}, 502)
        if r.status_code == 429:
            return _rate_limited()
        if r.status_code != 200:
            log.warning("AI provider HTTP %s: %s", r.status_code, r.text[:300])
            return JSONResponse({"error": f"{p['name']} API error (HTTP {r.status_code})"}, 502)
        j = r.json()
        try:
            AI.remember(key, j["choices"][0]["message"]["content"] or "")
        except Exception:
            pass
        return j


@app.post("/api/grok/stream")
def grok_stream(req: Request, _body=JSONB):
    """Same as /api/grok but streams the answer as plain text while it is written. ADMIN-ONLY (ADR 0004)."""
    if not AUTH.is_admin(req):
        return _admin_only(req)
    p = provider()
    if not p:
        return JSONResponse({"error": "No API key in grok_api_key.txt"}, 400)
    messages, err = clean_messages(_body)
    if err:
        return JSONResponse({"error": err}, 400)
    key = AI.cache_key(messages)
    if AI.cached(key) is not None:
        return Response(AI.cached(key), media_type="text/plain; charset=utf-8", headers={"X-Cache": "hit"})
    try:
        r = AI.post_chat(messages, stream=True)
    except BudgetExceeded as e:
        return JSONResponse({"error": e.reason}, 429, headers={"Retry-After": "3600"})
    except Exception as e:
        log.warning("AI provider unreachable: %s", e)
        return JSONResponse({"error": f"{p['name']} is unreachable - try again shortly"}, 502)
    if r.status_code != 200:
        txt = r.text[:300]
        r.close()
        if r.status_code == 429:
            return _rate_limited()
        log.warning("AI provider HTTP %s: %s", r.status_code, txt)
        return JSONResponse({"error": f"{p['name']} API error (HTTP {r.status_code})"}, 502)

    def gen():
        out, reader = [], SseReader(r)
        try:
            for piece in reader:
                out.append(piece)
                yield piece
        finally:
            r.close()                   # also runs when the user presses Stop: the provider stops sending at once
            if reader.complete:         # never cache a half answer (stopped by the user)
                AI.remember(key, "".join(out))
    return StreamingResponse(gen(), media_type="text/plain; charset=utf-8",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/stt")
async def stt(req: Request):
    if AUTH.admin_required(req) and not (AUTH.is_admin(req) or AUTH.user_of(req)):
        return JSONResponse({"error": "unauthorized"}, 401)
    if not AI.supports("transcribe"):
        return JSONResponse({"error": "Voice transcription needs a Groq key (gsk_...)"}, 400)
    audio = await req.body()
    if len(audio) < 800:
        return JSONResponse({"error": "Recording too short - hold the button a bit longer"}, 400)
    mime = (req.headers.get("content-type") or "audio/webm").split(";")[0].strip()
    lang = (req.query_params.get("lang") or "").split("-")[0].lower()        # ISO-639-1, e.g. hi, ta, en
    lang = lang if re.fullmatch(r"[a-z]{2}", lang) else ""
    hint = (req.query_params.get("prompt") or "")[:200]          # vocabulary hint: Whisper then spells "Hey Glasses" right
    ext = {"audio/ogg": "ogg", "audio/mp4": "m4a", "audio/wav": "wav", "audio/mpeg": "mp3"}.get(mime, "webm")
    try:
        r = await run_in_threadpool(AI.transcribe, audio, mime, ext, lang, hint)
    except BudgetExceeded as e:
        return JSONResponse({"error": e.reason}, 429, headers={"Retry-After": "3600"})
    except Exception as e:
        log.warning("speech-to-text unreachable: %s", e)
        return JSONResponse({"error": "speech service unreachable - try again shortly"}, 502)
    if r.status_code != 200:
        log.warning("speech-to-text HTTP %s: %s", r.status_code, r.text[:300])
        if r.status_code == 429:
            return JSONResponse({"error": "speech service is busy - try again in a minute"}, 503, headers={"Retry-After": "30"})
        return JSONResponse({"error": f"speech service error (HTTP {r.status_code})"}, 502)
    return r.json()




def _register(name, fn):
    try:
        return fn()
    except Exception as _e:  # one broken module must never stop the main app
        import traceback
        traceback.print_exc()
        print(f"[{name}] disabled: {_e}", flush=True)


import mcp_server

def _import_old_question_log(journal):
    """Local mode only, once: question logs written by the built-in ProcOps before Phase 6
    (<data dir>/procops/events[.<tenant>].jsonl) move into the pack's journal. Postgres rows are renamed by
    migration 2. The old files are kept as *.imported."""
    if not isinstance(journal, LocalJournal):
        return
    for f in sorted((DATA_DIR / "procops").glob("events*.jsonl")):
        parts = f.name.split(".")                         # events.jsonl | events.<tenant>.jsonl
        tenant = parts[1] if len(parts) == 3 else "default"
        try:
            with use_tenant(tenant):
                for line in f.read_text("utf-8").splitlines():
                    try:
                        journal.append("industrial_field_ops.questions", json.loads(line))
                    except ValueError:
                        pass
            f.replace(f.with_name(f.name + ".imported"))
            print(f"[procops] moved {f.name} into the Industrial Field Ops pack", flush=True)
        except Exception as e:
            print(f"[procops] could not move {f.name}: {e}", flush=True)


# ---------------------------------------------------------------- capabilities + packs (Phase 5): manifest + register(ctx)
KERNEL = Kernel(identity=IDENTITY, modules=MODULES, config=CONFIG, prompts=PROMPTS, ai=AI, bus=BUS, kv=KV,
                search=lambda q, k, tag, user: SEARCH.search(q, k, tag=tag, user=user),
                page_url=lambda uid, page: f"/api/v1/documents/{uid}/pages/{page}.jpg",
                store=STORE, can_see=AUTH.can_see_doc, journal=SERVICES.get("journal"), emit=emit, aliases=ALIASES,
                blobs=SERVICES.get("blobs"), keys=SERVICES.get("keys"))


def _report_kinds():
    """Report templates of the modules that are ON for this tenant (used by the Work sessions capability)."""
    return {k: v for k, v in KERNEL.report_kinds.items() if MODULES.enabled(v["module"])}


_import_old_question_log(SERVICES.get("journal"))
_PACK_DIRS = [BACKEND_DIR / "capabilities", BACKEND_DIR / "packs"] + \
    [Path(p) for p in os.environ.get("VR_RAG_PACK_DIRS", "").split(os.pathsep) if p.strip()]
LOADER = PackLoader(app, KERNEL, _PACK_DIRS, allow_scopes=allow_pack_scopes,
                    skip=[x.strip() for x in os.environ.get("VR_RAG_SKIP_MODULES", "").split(",") if x.strip()],
                    legacy_services={
    # old-style dependencies for capabilities not yet moved to the SDK (manifest "legacy": true) - ADR 0006
    "app": app, "kv": KV, "auth": AUTH, "store": STORE, "root": ROOT, "llm_complete": llm_complete,
    "run_search": run_search, "provider": provider, "get_key": get_key, "list_models": list_models,
    "spend": AI.spend, "ai": AI, "report_kinds": _report_kinds, "emit": emit})
LOADER.load_all()


def _actor(req):
    """Who did it, for the audit log: kind + name/id of the caller (never a token)."""
    try:
        p = IDENTITY.resolve(req)[0]
        return f"{p.kind}:{p.name or p.id or 'anonymous'}"
    except Exception:
        return "unknown"


def _own_doc(uid):
    """A document of the CURRENT tenant, or None (another tenant's document looks like it does not exist)."""
    e = STORE.doc_entry(uid) if re.fullmatch(r"[0-9a-f]{12}", uid or "") else None
    return e if e and doc_tenant(e) == current_tenant() else None


@app.get("/qsr-opening")
def qsr_opening_page():
    return FileResponse(BACKEND_DIR / "packs" / "qsr_opening" / "static" / "dashboard.html", headers=NO_CACHE)


QSR_STATIC = (BACKEND_DIR / "packs" / "qsr_opening" / "static").resolve()


@app.get("/qsr-opening/{asset:path}")
def qsr_opening_asset(asset: str):
    """The QSR pages' own scripts and fonts only (.js / .woff2 inside the pack's static folder)."""
    f = (QSR_STATIC / asset).resolve()
    types = {".js": "text/javascript", ".woff2": "font/woff2"}
    if QSR_STATIC not in f.parents or f.suffix not in types or not f.is_file():
        return Response(status_code=404)
    vendored = QSR_STATIC / "vendor" in f.parents
    return FileResponse(f, media_type=types[f.suffix],
                        headers={"Cache-Control": "public, max-age=86400"} if vendored else NO_CACHE)


@app.get("/cold-chain")
@app.get("/cold-chain/capture")
@app.get("/cold-chain/admin")
def cold_chain_page():
    return FileResponse(BACKEND_DIR / "packs" / "cold_chain" / "static" / "dashboard.html", headers=NO_CACHE)


@app.get("/cold-chain/{asset}")
def cold_chain_script(asset: str):
    if asset not in {"app.js", "offline.js", "sw.js", "companion.js"}:
        return JSONResponse({"error": "not found"}, 404)
    return FileResponse(BACKEND_DIR / "packs" / "cold_chain" / "static" / asset,
                        media_type="text/javascript", headers={**NO_CACHE, "Service-Worker-Allowed": "/cold-chain"})


@app.get("/safety-simulator")
def safety_simulator_page():
    return FileResponse(BACKEND_DIR / "packs" / "safety_simulator" / "static" / "dashboard.html", headers=NO_CACHE)


@app.get("/safety-simulator/glasses")
def safety_simulator_glasses():
    """Step mode for Meta Ray-Ban Display glasses (600 x 600, no 3D). Declared before the asset route below."""
    return FileResponse(BACKEND_DIR / "packs" / "safety_simulator" / "static" / "glasses.html", headers=NO_CACHE)


SAFETY_STATIC = (BACKEND_DIR / "packs" / "safety_simulator" / "static").resolve()


@app.get("/safety-simulator/{asset:path}")
def safety_simulator_asset(asset: str):
    """The simulator's own JavaScript (app, room player), its vendored three.js and fonts. Only .js and .woff2 files inside the pack's
    static folder; room 3D models are NOT here - they need a key (/api/v1/packs/safety_simulator/rooms/.../files)."""
    f = (SAFETY_STATIC / asset).resolve()
    types = {".js": "text/javascript", ".woff2": "font/woff2"}     # scripts and the page's own fonts, nothing else
    if SAFETY_STATIC not in f.parents or f.suffix not in types or not f.is_file():
        return Response(status_code=404)
    vendored = SAFETY_STATIC / "vendor" in f.parents   # versioned copy: cache it; our own files: always fresh
    return FileResponse(f, media_type=types[f.suffix],
                        headers={"Cache-Control": "public, max-age=86400"} if vendored else NO_CACHE)


# ---------------------------------------------------------------- admin: users (RBAC) + status
@app.get("/admin")
def admin_page():
    return FileResponse(ROOT / "backend" / "static" / "admin.html", headers=NO_CACHE)


@app.get("/api/admin/status")
def admin_status(req: Request):
    return {"admin": AUTH.is_admin(req), "rbac": AUTH.enabled, "protected": AUTH.admin_required(req),
            "storage": "postgres+pgvector" if DBX else "local files", "embeddings": EMB["state"],
            "mcp": {"url": "/mcp", "token_required": bool(os.environ.get("MCP_TOKEN"))},
            "users": [AUTH.public(u) for u in AUTH.users()] if AUTH.is_admin(req) else [],
            "load": limits.snapshot() if AUTH.is_admin(req) else None}


@app.post("/api/admin/users")
def admin_user_add(req: Request, _body=JSONB):
    if not AUTH.is_admin(req):
        return JSONResponse({"error": "admin only"}, 403)
    b = (_body if _body is not None else {})
    groups = b.get("groups") if isinstance(b.get("groups"), list) else str(b.get("groups", "")).split(",")
    rec, token = AUTH.create_user(str(b.get("name", "user")), groups, str(b.get("role", "user")))
    AUDIT.record("user.create", _actor(req), rec["id"], details={"name": rec["name"], "role": rec["role"],
                                                                 "groups": rec["groups"]})
    return {"user": AUTH.public(rec), "token": token, "note": "Copy the token now - it is not shown again."}


@app.delete("/api/admin/users/{uid}")
def admin_user_delete(uid: str, req: Request):
    if not AUTH.is_admin(req):
        return JSONResponse({"error": "admin only"}, 403)
    AUTH.delete_user(uid)
    AUDIT.record("user.delete", _actor(req), uid)
    return {"deleted": uid}


VISION = LOADER.exports.get("vision")       # photo pipeline, shared with /api/v1/scan
KERNEL.vision_reader = VISION.get("read_image") if VISION else None


from core.agents import AgentRunner, ApprovalStore, ToolRegistry

AGENT_TOOLS = ToolRegistry(STORE, run_search, AUTH, kernel=KERNEL)
AGENT_APPROVALS = ApprovalStore(kv=KV)
AGENTS = AgentRunner(AI, AGENT_TOOLS, AGENT_APPROVALS, AUDIT, CONFIG, MODULES)
SERVICES.register("agents", lambda _c: AGENTS)

# ---------------------------------------------------------------- one API for every glasses client ("many doors")
import api_v1
CORE = _register("api v1", lambda: api_v1.register(app, STORE, run_search, llm_complete, llm_stream, AUTH, provider, VISION,
                                                   identity=IDENTITY, config=CONFIG, prompts=PROMPTS, events=emit,
                                                   ai=AI, agents=AGENTS))
if CORE:
    KERNEL.answer = lambda q, tag, style, lang, user, door: CORE["answer"](q, tag, style, lang, user, door=door)
_register("mcp", lambda: mcp_server.register(app, STORE, run_search, llm_complete, AUTH, CORE, identity=IDENTITY,
                                                   kernel=KERNEL))
from core.admin import register_admin
register_product_access(app, AUTH, IDENTITY, MODULES, LOADER, STORE, SERVICES.get("tenants"), AUDIT)
_register("control plane", lambda: register_admin(app, IDENTITY, SERVICES.get("tenants"), SERVICES.get("keys"),
                                                    config=CONFIG, modules=MODULES, audit=AUDIT, loader=LOADER,
                                                    bus=BUS, emit=emit, ai_ledger=SERVICES.get("ai_ledger")))


@app.post("/api/server/stop")
def stop(req: Request):
    if (req.client.host if req.client else "") not in ("127.0.0.1", "::1", "localhost"):
        return JSONResponse({"error": "only from this computer"}, 403)
    threading.Timer(0.5, lambda: os._exit(0)).start()
    return {"stopping": True}


# static app last, so /api/* wins
if APP_DIR.exists():
    app.mount("/", StaticFiles(directory=str(APP_DIR), html=True), name="app")


def free_port(start=8765):
    for p in range(start, start + 10):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise SystemExit("No free port between 8765 and 8774")


if __name__ == "__main__":
    env_port = os.environ.get("PORT")
    port = int(env_port) if env_port else free_port()
    host = "0.0.0.0" if env_port else "127.0.0.1"
    p = provider()
    print(f"VR_RAG (python backend) running at http://{host}:{port}/  (close this window to stop)")
    print(f"AI: {'ON - ' + p['name'] if p else 'OFF - put a Groq key in grok_api_key.txt'}")
    print(f"Search: hybrid (TF-IDF + {EMBED_MODEL}) - embeddings load in the background")
    print(f"Upload documents at http://{host}:{port}/upload  (stored in {DATA_DIR})")
    print(f"ProcOps dashboard at http://{host}:{port}/procops")
    if "--no-browser" not in sys.argv and not env_port:
        threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{port}/")).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
