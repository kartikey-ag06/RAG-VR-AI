# syntax=docker/dockerfile:1
#
# VR_RAG - ONE image for the whole app: the FastAPI backend (backend/) also serves the built WebXR UI
# (glasses_app/dist) at "/". Build:  docker build -t vr-rag .
#
# Versions come from the repo: Node 22.12.0 = glasses_app/.nvmrc (package.json engines: >=20.19 <25);
# Python 3.11 = the minimum in SETUP.md / CONTRIBUTING.md / SETUP_DEV.bat (no pyproject for the backend).

# ---------------------------------------------------------------- stage 1: build the UI (vite)
FROM node:22.12.0-bookworm-slim AS ui
WORKDIR /src/glasses_app
# manifests first: this layer is reused until package*.json change. devDependencies are needed (vite, iwsdk
# plugin); .npmrc skips the CUDA download of onnxruntime-node.
COPY glasses_app/package.json glasses_app/package-lock.json glasses_app/.npmrc ./
RUN npm ci --no-audit --no-fund
COPY glasses_app/ ./
# NODE_ENV=production only for the build: vite.config.js then turns source maps off
RUN NODE_ENV=production npm run build

# ---------------------------------------------------------------- stage 2: backend dependencies
FROM python:3.11-slim-bookworm AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
# requirements.txt = runtime only (requirements-dev.txt adds pytest/pyflakes and is not installed here).
# Every package has manylinux wheels (pymupdf, psycopg[binary], onnxruntime, zxing-cpp): no compiler needed.
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt
# Bake the embedding model into the image: otherwise every new container downloads ~70 MB from Hugging Face
# before semantic search works. Must match VR_RAG_EMBED_MODEL (default in backend/core/kernel/settings.py).
# Build with --build-arg EMBED_MODEL= to skip (search then downloads it at runtime, keyword search meanwhile).
ARG EMBED_MODEL=BAAI/bge-small-en-v1.5
ENV FASTEMBED_CACHE_PATH=/opt/fastembed
RUN mkdir -p /opt/fastembed && if [ -n "$EMBED_MODEL" ]; then \
      python -c "import sys; from fastembed import TextEmbedding; TextEmbedding(sys.argv[1])" "$EMBED_MODEL"; fi

# ---------------------------------------------------------------- stage 3: slim runtime
FROM python:3.11-slim-bookworm AS runtime
# tini = PID 1: forwards SIGTERM to uvicorn (clean shutdown on `docker compose down`) and reaps zombies.
# fonts-dejavu-core: backend/indexer.py draws Word/TXT uploads as page images with DejaVuSans.ttf; without it
# Pillow falls back to a tiny bitmap font.
# Not version-pinned on purpose: Debian stable only ships security fixes for it, and a pin breaks the build
# as soon as the archive moves on.
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends tini fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid 10001 --home-dir /home/app --create-home --shell /usr/sbin/nologin app

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    FASTEMBED_CACHE_PATH=/opt/fastembed \
    HOME=/home/app \
    # $PORT = "server mode" in the app (backend/app.py, settings.py); 8765 is the app's own default port
    PORT=8765 \
    # documents, page images, local blobs: on the named volume, not in the image (see docker-compose.yml)
    VR_RAG_DATA_DIR=/data \
    # the app never reads a .env file inside the container: compose passes the VM's .env as real variables
    VR_RAG_NO_ENVFILE=1

COPY --from=deps /opt/venv /opt/venv
COPY --from=deps --chown=10001:10001 /opt/fastembed /opt/fastembed

# Layout must stay <root>/backend, <root>/docs, <root>/glasses_app/dist: settings.py derives every path from the
# repo root (= parent of backend/). docs/ = the seed documents imported on the very first start.
WORKDIR /app
COPY --chown=root:root backend/ backend/
COPY --chown=root:root docs/ docs/
COPY --from=ui --chown=root:root /src/glasses_app/dist glasses_app/dist
RUN mkdir -p /data && chown 10001:10001 /data

USER 10001:10001
WORKDIR /app/backend
EXPOSE 8765

# /healthz already exists (backend/core/kernel/app_factory.py): no disk, no DB, no AI. Python, because the slim
# image has no curl. start-period: without a database /healthz answered ~12 s after start (measured); WITH Neon
# the document store syncs with the database before uvicorn listens (indexer.Store.__init__), and the very first
# start also copies the seed documents into it - so allow 2 minutes.
HEALTHCHECK --interval=15s --timeout=5s --start-period=120s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=4).status == 200 else 1)"]

ENTRYPOINT ["/usr/bin/tini", "--"]
# Same command as render.yaml, plus --no-proxy-headers: uvicorn must never replace the client address with one
# from X-Forwarded-For (auth.py treats 127.0.0.1 as "this computer"); limits.py reads that header itself
# (PROXY_HOPS=1). Binds 0.0.0.0 INSIDE the container; the host publishes it on 127.0.0.1 only.
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port \"$PORT\" --limit-concurrency 100 --timeout-keep-alive 15 --no-proxy-headers"]
