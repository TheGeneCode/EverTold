# Transcriber worker image (opt-in: compose profile `transcribe`, see docs/ops/TRANSCRIPTION.md).
# Same pinned base and builder/runtime split as the app's Dockerfile.

# --- Stage 1: venv + model ---------------------------------------------------
# git is needed only here: uv.lock has a git-sourced package (genekit). The uv and Hugging Face
# download caches also stay in this stage, so none of them ship in the runtime image.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca AS build
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# ORT_DISABLE_TELEMETRY: the build-time model load below imports the engine too; the running
# worker forces the same switch in code (engine.disable_vendor_telemetry).
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    ORT_DISABLE_TELEMETRY=1

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra engine --no-install-project

# Bake the model in at build time: the running sidecar then makes no outbound call except to
# the app (WHISPER_MODEL_DIR set => the engine loads with local_files_only=True). Placed before
# `COPY src` so a source-only change reuses both the dependency and the model layers instead of
# re-downloading them.
ARG WHISPER_MODEL=small
RUN uv run --no-sync python -c "from faster_whisper import WhisperModel; WhisperModel('${WHISPER_MODEL}', device='cpu', compute_type='int8', download_root='/models')"

COPY src ./src
RUN uv sync --frozen --no-dev --extra engine

# --- Stage 2: runtime --------------------------------------------------------
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca
WORKDIR /app

ARG WHISPER_MODEL=small

RUN groupadd --system --gid 10001 evertold \
    && useradd --system --uid 10001 --gid 10001 --home-dir /nonexistent --no-create-home \
       --shell /usr/sbin/nologin evertold

COPY --from=build /app /app
COPY --from=build --chown=evertold:evertold /models /models

ENV WHISPER_MODEL_DIR=/models \
    WHISPER_MODEL=${WHISPER_MODEL} \
    PATH="/app/.venv/bin:${PATH}"

USER evertold
# Call the venv directly, not `uv run`: uv needs a writable cache dir, and this user's home is
# /nonexistent, so `uv run` exits before the worker starts.
CMD ["evertold-transcriber"]
