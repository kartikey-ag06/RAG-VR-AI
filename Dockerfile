# syntax=docker/dockerfile:1.7
#
# RAG-VR-AI - one image: FastAPI backend + the built VR glasses app (glasses_app/dist).
#
# The backend serves the VR app at "/" itself (backend/app.py mounts glasses_app/dist last, so /api/* wins),
# so the UI and API share one origin and no CORS / VITE_API_URL is needed.
#
# Layout inside the image mirrors the repo, because backend/core/kernel/settings.py derives every path from
# the repo root (= /app):
#   /app/backend            backend code, packs, static pages, stop-word config
#   /app/docs               seed PDFs, imported into the store on the very first start
#   /app/glasses_app/dist   built VR app
#   /data                   VR_RAG_DATA_DIR - uploads, page images, embeddings (a Docker volume)

############################################################ 1) VR app build (Node, thrown away after)
FROM node:22.12.0-bookworm-slim AS ui
WORKDIR /ui

# manifest first, so the npm layer is cached until package-lock.json changes.
# .npmrc carries onnxruntime-node-install-cuda=skip (otherwise npm downloads the CUDA build, ~500 MB).
COPY glasses_app/package.json glasses_app/package-lock.json glasses_app/.npmrc ./
RUN npm ci --no-audit --no-fund

COPY glasses_app/ ./
# NODE_ENV only for the build step: during `npm ci` it would skip devDependencies, and vite IS a devDependency.
# vite.config.js turns source maps off when NODE_ENV=production.
RUN NODE_ENV=production npm run build


############################################################ 2) Python dependencies (+ embedding model)
FROM python:3.11-slim-bookworm AS pydeps
ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FASTEMBED_CACHE_PATH=/opt/fastembed

RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

# Bake the embedding model (~70 MB) into the image. Without this every new container downloads it from
# Hugging Face at start-up, and search silently runs keyword-only (TF-IDF) until the download finishes.
ARG EMBED_MODEL=BAAI/bge-small-en-v1.5
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('${EMBED_MODEL}')"


############################################################ 3) runtime
FROM python:3.11-slim-bookworm AS runtime

# tini: PID 1 that forwards SIGTERM to uvicorn and reaps zombies -> clean, fast `docker compose down`.
# fonts-dejavu-core: indexer.py draws Word/TXT uploads as A4 page images and looks for DejaVuSans.ttf;
#                    without it Pillow falls back to its tiny bitmap default font.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tini fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*

# non-root user. The fixed uid lets the host chown a bind mount to it if you ever swap the volume for one.
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend \
    FASTEMBED_CACHE_PATH=/opt/fastembed \
    VR_RAG_DATA_DIR=/data \
    PORT=8765

COPY --from=pydeps /opt/venv /opt/venv
COPY --from=pydeps --chown=app:app /opt/fastembed /opt/fastembed

WORKDIR /app
COPY --chown=app:app backend/ ./backend/
COPY --chown=app:app docs/ ./docs/
COPY --from=ui --chown=app:app /ui/dist/ ./glasses_app/dist/

# /data must exist and belong to the app user BEFORE the volume is first mounted: Docker copies this
# ownership into a new, empty named volume. Get it wrong and the first upload fails with "permission denied".
RUN mkdir -p /data && chown app:app /data
VOLUME ["/data"]

USER app
WORKDIR /app/backend
EXPOSE 8765

# /healthz comes from core/kernel/app_factory.py: no disk, no DB, no AI - pure liveness.
# python instead of curl, because the slim image has no curl.
# start-period is long on purpose: the FIRST start imports and renders the seed PDFs in docs/ before
# uvicorn starts listening (and copies them into Neon when DATABASE_URL is set).
HEALTHCHECK --interval=15s --timeout=5s --start-period=180s --retries=4 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=4).status == 200 else 1)"]

ENTRYPOINT ["/usr/bin/tini", "--"]

# Same flags as render.yaml, plus:
#   --no-proxy-headers  never rewrite the client address from X-Forwarded-For. auth.py treats 127.0.0.1 as
#                       "local = admin when no ADMIN_TOKEN is set", so the backend must never be talked into
#                       believing a remote caller is localhost. The real client IP for rate limits comes from
#                       limits.py (PROXY_HOPS=1 reads the X-Forwarded-For entry that nginx sets).
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8765", \
     "--limit-concurrency", "100", "--timeout-keep-alive", "15", \
     "--no-proxy-headers", "--log-level", "warning"]
