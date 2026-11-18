# --- Stage 1: build the SPA -------------------------------------------------
FROM node:24-slim@sha256:dc26ae92c9fb15cf6b1d63e20f0944b2efe0f115b20e00be48fb23fceb061c54 AS frontend-build
WORKDIR /frontend

# Dependencies first so a source-only change reuses the npm ci layer.
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# --- Stage 2: build the backend venv ---------------------------------------
# git is needed only here: uv.lock has git-sourced packages (genekit), which `uv sync`
# fetches by shelling out to git, and the slim uv image ships without it. Keeping it in a
# builder stage keeps git out of the runtime image.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca AS backend-build
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# Same trick as above: lockfile-only sync caches the dependency layer.
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/ ./
RUN uv sync --frozen --no-dev

# --- Stage 3: runtime (backend + static bundle) ----------------------------
# Same base as backend-build so the venv's interpreter symlinks resolve, and `uv` stays
# available for ad-hoc use (the entrypoint itself calls /app/.venv/bin directly).
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca
WORKDIR /app

# The app never runs as root (BACKLOG #43). Fixed ids so ownership on the bind-mounted
# ./data is stable across rebuilds; entrypoint.sh repairs drift (restores and sidecars
# write as root) and then drops to this user before anything else runs.
RUN groupadd --system --gid 10001 evertold  && useradd --system --uid 10001 --gid 10001 --home-dir /nonexistent --no-create-home     --shell /usr/sbin/nologin evertold
ENV PATH="/app/.venv/bin:${PATH}"

ENV EVERTOLD_DATA_DIR=/data \
    EVERTOLD_STATIC_DIR=/app/static

COPY --from=backend-build /app /app

COPY --from=frontend-build /frontend/build /app/static

COPY scripts/entrypoint.sh /app/entrypoint.sh

EXPOSE 8000
CMD ["sh", "/app/entrypoint.sh"]
