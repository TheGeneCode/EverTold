# Voice transcription (optional)

**Who this is for:** families who want voice notes typed out for them.

**You need:** a server with at least 2 CPU cores and about 1 GB RAM free, and optionally a desktop with an NVIDIA GPU for batch runs.

**Time:** about 15 minutes.

Journalers can record an answer by voice. A separate **worker** turns each recording into words
that the Journaler reviews and keeps — the server never writes `Entry.body` itself.

## It is optional at three levels

1. **The Steward's two switches** in the admin screen: *voice recording* and *writing down
   recordings*. Both default on.
2. **`EVERTOLD_TRANSCRIBER_TOKEN`**. No token = this host never transcribes; recording still
   works. The admin screen says so plainly.
3. **The compose `transcribe` profile**. Not started = no worker.

A host that cannot run Whisper keeps the token unset and the profile off. Switching off never
removes existing recordings or words; pending recordings simply wait.

## Privacy stance

Audio never leaves the family's machines by default: the worker runs Whisper locally, the model
is baked into its image at build time, and the running container makes no outbound call except to
the app. One library breaks that by default: onnxruntime (faster-whisper's voice-activity
filter) sends Microsoft telemetry. The worker forces `ORT_DISABLE_TELEMETRY=1` before the
engine loads (`engine.disable_vendor_telemetry`), and a packet capture of the container then
shows no outbound traffic. Re-check with a capture when bumping onnxruntime. Using any other engine (a cloud API, another machine) is a deliberate family decision —
name it here when it is made.

## Turning it on (your server)

1. Generate a token (>= 32 characters):
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`
2. In `.env` set `EVERTOLD_TRANSCRIBER_TOKEN=<token>` and `COMPOSE_PROFILES=transcribe`
   (optionally `WHISPER_MODEL`, `WHISPER_CPU_THREADS`).
3. `docker compose up -d --build transcriber` (on a production server use
   `docker compose $(bash scripts/prod-compose-args.sh) up -d --build transcriber` instead). Recreate `app` too so it sees the token.
   The transcriber is not published, so it always builds on your machine. On an install that
   runs a published app image, build only it and then start it, because `up --build` would also
   rebuild the app from the checkout:
   `docker compose $(bash scripts/prod-compose-args.sh) build transcriber`, then
   `docker compose $(bash scripts/prod-compose-args.sh) up -d`.

The service has no ports and no volume onto `./data`. In prod it gets `cpu_shares: 256` (the
family's reading wins) and a 1536 MB memory limit (`small`/int8 measured 883 MB peak on a
4 min 20 s clip, 2026-12-09). The image is ~1.75 GB (about 0.46 GB of it the baked `small`
model); a source-only rebuild reuses the dependency and model layers, so it downloads nothing.

Expected speed on a small server CPU: roughly real time or slower with `small`. Measure and record it here.

## Desktop GPU run (batch a backlog)

NVIDIA only (CTranslate2 has no AMD, Intel or Apple GPU backend — those run on CPU). Windows:

```powershell
cd worker/transcriber
uv sync --extra engine
# cuBLAS only (~0.9 GB): the Windows CTranslate2 wheel already bundles cudnn64_9.dll, so the
# 1 GB nvidia-cudnn-cu12 package is not needed (tested 2026-12-09). Linux GPU hosts do need it.
uv pip install nvidia-cublas-cu12
# Windows does not search site-packages for DLLs: put cuBLAS on PATH
# (needed in every new shell, unless the CUDA 12 toolkit is already on PATH).
$env:PATH = "$(Resolve-Path .venv/Lib/site-packages/nvidia/cublas/bin);$env:PATH"
$env:EVERTOLD_TRANSCRIBER_TOKEN = "<token>"
uv run --no-sync evertold-transcriber --url https://<family-host> --device cuda --compute-type float16 --model large-v3 --once
```

- `--once` drains the queue and exits. The token is env-only, never a flag.
- `--no-sync` matters: a plain `uv sync` removes the pip-installed NVIDIA packages (they are not
  in the lockfile). Re-run the `uv pip install` line after any sync.
- GPUs without fast float16 (GTX 10xx and older) need `--compute-type int8`.
- First `large-v3` run downloads ~3 GB of model into the Hugging Face cache
  (`%USERPROFILE%\.cache\huggingface\hub`).
- Done with GPU runs? `uv sync --extra engine` removes the NVIDIA packages from the venv, and
  deleting `models--Systran--faster-whisper-<model>` in the cache frees the model.

Measured 2026-12-09 (Ryzen 7 3700X, RTX 3070 8 GB; synthetic speech samples):

| Setup | 19 s clip | 4 min 20 s clip | Names |
|---|---|---|---|
| CPU, `small`, int8 | 4 s | 65 s | one name misspelt throughout |
| GPU, `large-v3`, float16 | 2 s | 58 s | all correct |

The GPU's win is the larger model at the same speed, not raw speed.

## Is a worker running?

The **Voice answers** admin screen shows when a worker last checked in and how many recordings are
waiting. When recordings wait and no worker has called for 36 hours (or none ever has), the screen
says so, the app logs one warning, and the Journaler reads that the words will be added later. The
36 hours leave room for a home PC that is off at night. Nothing is given up: the recordings stay
queued, and the next worker run, `--once` included, picks them up.

## Checking the image

Run `just smoke-worker` (needs Docker) after changing the worker, its Dockerfile or its
lockfile. It builds the image with the `tiny` model and proves that:

- the image builds, and its default command starts and stops only for missing config;
- the real engine transcribes webm/opus (Chrome, Android) and mp4/aac (iPhone) audio with no
  network;
- the worker makes no outbound network attempt, which backs the [Privacy stance](#privacy-stance).
  A second run with the telemetry switch bypassed must show attempts, so the check cannot pass
  just because it stopped being able to see them.

CI runs the same recipe when `worker/transcriber/**` changes
(`.github/workflows/worker-image.yml`).

## The worker protocol

The worker is a client of this contract and imports nothing from `evertold`, so another engine
can replace it. All calls send `Authorization: Bearer <token>`.

| Call | Success | Notes |
|---|---|---|
| `POST /api/transcriber/claim` | 200 `{attachment_id, lease_id, mime, size_bytes, lease_expires_at}` or 204 (nothing waiting) | Takes a lease on one recording |
| `GET /api/transcriber/jobs/{id}/blob?lease_id=` | 200, audio stream | `no-store` |
| `POST /api/transcriber/jobs/{id}/result` `{lease_id, transcript, duration_ms, engine}` | 204 | Transcript max 200 000 characters |
| `POST /api/transcriber/jobs/{id}/fail` `{lease_id, reason}` | 204 | Counts an attempt; after the attempt limit the recording is marked failed |

Status codes: **404** = transcription is off (token unset on the app, or the Steward switched it
off) — idle and check again later, never crash. **401** = bad token. **409** = the lease is gone
(expired or taken over) — drop the job. **429** = back off. A leased job not answered before its
lease expires is offered again. The server never writes `Entry.body`: a transcript is a
suggestion the Journaler accepts.

## Troubleshooting

- **401** — token mismatch between `.env` on the app and the worker.
- **404** — token unset on the app, or the Steward turned transcription off in the admin screen.
- **Recordings stuck `pending`** — no worker is running (`COMPOSE_PROFILES` unset, or the
  worker is on the 404 idle loop). See [Is a worker running?](#is-a-worker-running).
- **`Library cublas64_12.dll is not found or cannot be loaded`** (Windows GPU) — the NVIDIA libs
  are installed but not on PATH; run the `$env:PATH` step in *Desktop GPU run*, or they were
  removed by a `uv sync` (reinstall them).
- **`TypeError: open() got an unexpected keyword argument 'metadata_errors'`** — PyAV 19+ is
  installed; the worker pins `av<19` (see `worker/transcriber/pyproject.toml`), so re-sync.
