# Voice transcription (optional)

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
the app. Using any other engine (a cloud API, another machine) is a deliberate family decision —
name it here when it is made.

## Turning it on (NAS)

1. Generate a token (>= 32 characters):
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`
2. In `.env` set `EVERTOLD_TRANSCRIBER_TOKEN=<token>` and `COMPOSE_PROFILES=transcribe`
   (optionally `WHISPER_MODEL`, `WHISPER_CPU_THREADS`).
3. `docker compose up -d --build transcriber` (on the NAS add
   `-f docker-compose.yml -f docker-compose.prod.yml`). Recreate `app` too so it sees the token.

The service has no ports and no volume onto `./data`. In prod it gets `cpu_shares: 256` (the
family's reading wins) and a 1536 MB memory limit (`small`/int8 peaks near 1 GB).

Expected speed on NAS CPU: roughly real time or slower with `small`. Measure and record it here.

## Desktop GPU run (batch a backlog)

```powershell
cd worker/transcriber
uv sync --extra engine
uv pip install nvidia-cublas-cu12 nvidia-cudnn-cu12   # CUDA 12 runtime libs for CTranslate2 -- verify on first run
$env:EVERTOLD_TRANSCRIBER_TOKEN = "<token>"
uv run evertold-transcriber --url https://<family-host> --device cuda --compute-type float16 --model large-v3 --once
```

`--once` drains the queue and exits. The token is env-only, never a flag.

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
  worker is on the 404 idle loop).
