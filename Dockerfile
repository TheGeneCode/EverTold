# --- Stage 1: build the SPA -------------------------------------------------
FROM node:24-slim AS frontend-build
WORKDIR /frontend

# Dependencies first so a source-only change reuses the npm ci layer.
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# --- Stage 2: backend + static bundle --------------------------------------
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim
WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    EVERTOLD_DATA_DIR=/data \
    EVERTOLD_STATIC_DIR=/app/static

# Same trick as above: lockfile-only sync caches the dependency layer.
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/ ./
RUN uv sync --frozen --no-dev

COPY --from=frontend-build /frontend/build /app/static

COPY scripts/entrypoint.sh /app/entrypoint.sh

EXPOSE 8000
CMD ["sh", "/app/entrypoint.sh"]
