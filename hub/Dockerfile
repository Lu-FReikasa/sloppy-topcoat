# Hub image (API + built web GUI). Build context is the repository root:
#   docker build -f hub/Dockerfile .
FROM node:22-alpine@sha256:4e5e4d771c83a7427bf92fa7706b43a3bb0e0374ff2583319a4af2e46e05e694 AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
# spatial.test.ts reads the cases it shares with the desktop client (../../../proto/ui from src/desktop);
# the Files › Access page shows the release deny list from proto/files (D139).
COPY proto/ui/ /proto/ui/
COPY proto/files/ /proto/files/
RUN npm run build

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

# tzdata: the hub's TZ setting (deploy/docker-compose.yml) needs the zone files.
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.8@sha256:1d31be550ff927957472b2a491dc3de1ea9b5c2d319a9cea5b6a48021e2990a6 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app/hub
COPY hub/pyproject.toml hub/uv.lock hub/README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY proto/ /app/proto/
COPY hub/ ./
RUN uv sync --frozen --no-dev
COPY --from=web /web/dist /app/web/dist

# the commit this image is built from: shown by GET /api/health (build_info.py)
ARG TOPCOAT_BUILD=unknown
ENV PATH=/app/hub/.venv/bin:$PATH \
    TOPCOAT_PROTO_ROOT=/app/proto \
    TOPCOAT_WEB_DIST=/app/web/dist \
    TOPCOAT_TLS_DIR=/data/tls \
    TOPCOAT_BUILD=${TOPCOAT_BUILD}

RUN useradd --system --uid 10001 topcoat && mkdir -p /data/tls /data/updates && chown -R topcoat /data
USER topcoat
# /data/tls keeps the hub CA (TLS mode "auto", ARCHITECTURE D11): mount a volume there, or
# every new container gets a new CA and all nodes have to pair again.
VOLUME ["/data/tls", "/data/updates"]
EXPOSE 8443
# Runs migrations, prepares TLS (auto | files | off) and serves HTTPS on :8443.
CMD ["python", "-m", "topcoat_hub.serve"]
