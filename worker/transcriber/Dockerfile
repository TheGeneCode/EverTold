# Transcriber worker image (opt-in: compose profile `transcribe`, see docs/ops/TRANSCRIPTION.md).
# Same pinned base as the app's Dockerfile.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim@sha256:531f855bda2c73cd6ef67d56b733b357cea384185b3022bd09f05e002cd144ca
WORKDIR /app

ARG WHISPER_MODEL=small

RUN groupadd --system --gid 10001 evertold \
    && useradd --system --uid 10001 --gid 10001 --home-dir /nonexistent --no-create-home \
       --shell /usr/sbin/nologin evertold \
    && mkdir /models \
    && chown evertold:evertold /models

COPY pyproject.toml uv.lock ./
COPY src ./src
RUN uv sync --frozen --no-dev --extra engine

# Bake the model in at build time: the running sidecar then makes no outbound call except to
# the app (WHISPER_MODEL_DIR set => the engine loads with local_files_only=True).
RUN uv run --no-sync python -c "from faster_whisper import WhisperModel; WhisperModel('${WHISPER_MODEL}', device='cpu', compute_type='int8', download_root='/models')" \
    && chown -R evertold:evertold /models

ENV WHISPER_MODEL_DIR=/models \
    WHISPER_MODEL=${WHISPER_MODEL}

USER evertold
CMD ["uv", "run", "--no-sync", "evertold-transcriber"]
