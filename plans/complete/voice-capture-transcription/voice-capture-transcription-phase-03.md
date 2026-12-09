## Notes for future plans (from phase 2)
- `require_transcriber` is a router-level dependency: 404 (off) → 429 (bad-token budget, 20/h/IP) → 401 → 429 (2000 calls/h). A worker must treat 404 as "feature off", back off, and keep polling.
- Worker blob responses are `attachment; filename="<id>.<ext>"`, `no-store`, with the mime-derived type (unknown mime → `application/octet-stream`).
- `TranscriptionOffError` and other domain messages are returned verbatim as `detail` (main.py handler prefers `str(exc)`), so keep domain messages plain-language.
- Frontend: `features` store is `lib/features/store.svelte.ts` (pure logic in `cache.ts`); `requestForm` now lives in `api/client.ts`.
- OpenAPI schema count test (`test_schemas_package.py`) is pinned; update it when adding schemas.

## Phase Context
Phase 3 of 7. Phases 1-2 built the transcript lifecycle and its HTTP surface: with
`EVERTOLD_TRANSCRIBER_TOKEN` set, `POST /api/transcriber/claim` (Bearer) returns
`{attachment_id, lease_id, mime, size_bytes, lease_expires_at}` or 204;
`GET /api/transcriber/jobs/{id}/blob?lease_id=` streams the audio;
`POST /api/transcriber/jobs/{id}/result` `{lease_id, transcript, duration_ms, engine}` → 204;
`POST /api/transcriber/jobs/{id}/fail` `{lease_id, reason}` → 204; 409 means the lease is gone
(drop the job); 404 means transcription is off — the Steward switched it off in the admin screen, or the app has no
token. The worker treats that as "idle, check again later", never as a crash, so a Steward can flip
the switch without touching the NAS. This phase adds the **worker program** that speaks
that protocol with faster-whisper, its image, an opt-in compose profile for the NAS, a desktop
(CUDA) run path, and the ops docs. Independent of phases 4-6. Strategy:
`plans/voice-capture-transcription/strategy-voice-capture-transcription.md`.
Run after `voice-capture-transcription-phase-02.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

# Plan: Transcriber worker + deploy

## Context
The app container must never load a Whisper model (1 GB cap on a 4 GB NAS). A separate worker
claims one recording at a time, transcribes it locally, and posts the words back. The same
program runs as an opt-in NAS sidecar (CPU, int8) or by hand on the RTX 3070 desktop (CUDA) to
chew through a backlog fast.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Python/uv image base + uid 10001 pattern | `Dockerfile` (stage 3: `ghcr.io/astral-sh/uv:python3.13-bookworm-slim@sha256:531f…`, `groupadd --gid 10001`) |
| Compose service conventions (no ports, logging caps, cpu_shares not quotas) | `docker-compose.yml` (`app`), `docker-compose.prod.yml` (lines ~15-45 comments) |
| Tunnel-only / compose guard tests | `backend/tests/test_ops_compose.py` (`ops` marker) |
| Ruff config to copy | `backend/pyproject.toml` `[tool.ruff]` (line-length 100, py313, select E,F,W,I,UP,B,SIM,ANN,Q,PTH) |
| Justfile tier wiring | `justfile` `check-fast: lint-api test-api-fast lint-web test-web` (line ~457), `_q` quiet wrapper |
| Retry delay | `genekit.backoff.backoff_seconds(failures: int, *, base: float, cap: float) -> float` (genekit `py-v0.6.0`) |
| faster-whisper API (verified via context7, 2026-12) | `WhisperModel(model_size_or_path, device="cpu"|"cuda", compute_type="int8"|"float16", cpu_threads=0, download_root=None, local_files_only=False)`; `segments, info = model.transcribe(path, language="en", vad_filter=True, beam_size=5)` — `segments` is a lazy generator (iterate it); `info.duration` is seconds |

## Approach
A standalone uv project at `worker/transcriber/` with **no import of `evertold`** — it is a client
of the documented HTTP contract, which is what lets another engine (or the personal-agents
project) replace it. `faster-whisper` sits in an optional extra `engine` so the unit tests run
with a fake engine and no 100 MB wheels. The image downloads the model **at build time** and runs
with `local_files_only=True`, so the running sidecar makes no outbound call except to the app.
The NAS service is behind compose profile `transcribe`, enabled by `COMPOSE_PROFILES=transcribe`
in `.env`. Rejected: an APScheduler job in the app process (memory cap, and a crash takes the app
with it); a shared-SQLite sidecar (a second writer on the DB file, and no desktop path).

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 1 haiku

### Step 1 — Package skeleton + config
**Model:** sonnet — new files from a full spec
`worker/transcriber/pyproject.toml`: name `evertold-transcriber`, `requires-python = ">=3.13"`,
deps `httpx>=0.28` and `genekit` (git source exactly as `backend/pyproject.toml` line ~125 spells
it, but tag **`py-v0.6.0`** — the first release with `genekit.backoff`; the backend's own pin stays
at `py-v0.5.0`, untouched); `[project.optional-dependencies] engine = ["faster-whisper>=1.2"]`;
dev group `pytest`, `ruff`; `[project.scripts] evertold-transcriber = "evertold_transcriber.__main__:main"`;
ruff config copied from `backend/pyproject.toml`; hatchling `src/` layout. Run `uv lock`.
Apply the repo's dependency-cooldown rule if one exists (`grep -rn "exclude-newer\|cooldown" backend/pyproject.toml`) — copy it.
`worker/transcriber/src/evertold_transcriber/config.py`:
```python
@dataclass(frozen=True)
class WorkerConfig:
    base_url: str            # EVERTOLD_TRANSCRIBER_URL, e.g. http://app:8000 or https://family.example
    token: str               # EVERTOLD_TRANSCRIBER_TOKEN (>= 32 chars)
    model: str = "small"     # WHISPER_MODEL
    device: str = "cpu"      # WHISPER_DEVICE: cpu | cuda | auto
    compute_type: str = "int8"   # WHISPER_COMPUTE_TYPE
    cpu_threads: int = 0     # WHISPER_CPU_THREADS (0 = library default)
    model_dir: str | None = None # WHISPER_MODEL_DIR
    language: str | None = "en"  # WHISPER_LANGUAGE; "" -> None (auto-detect)
    idle_seconds: float = 30.0   # TRANSCRIBER_IDLE_SECONDS
    once: bool = False       # --once: drain the queue then exit (desktop batch)

def load_config(argv: Sequence[str], env: Mapping[str, str]) -> WorkerConfig
```
CLI flags (`argparse`) override env: `--url --model --device --compute-type --model-dir --once`.
Token is env-only (never a flag — it would land in shell history). Raise `SystemExit` with a
plain message on a missing URL, a token shorter than 32, or `base_url` not starting `http://`/`https://`;
warn (stderr) when `base_url` is `http://` and the host is not `app`/`localhost`/`127.0.0.1`.

### Step 2 — HTTP client
**Model:** sonnet — thin, spec'd wrapper
`worker/transcriber/src/evertold_transcriber/client.py`:
```python
@dataclass(frozen=True)
class Job: attachment_id: str; lease_id: str; mime: str; size_bytes: int

class LeaseLost(Exception): ...
class TranscriptionOff(Exception): ...

class AppClient:
    def __init__(self, base_url: str, token: str, *, transport: httpx.BaseTransport | None = None) -> None
    def claim(self) -> Job | None                       # 204 -> None; 404 -> TranscriptionOff
    def download(self, job: Job, dest: Path) -> None    # streamed to dest; 409 -> LeaseLost
    def complete(self, job: Job, transcript: str, duration_ms: int | None, engine: str) -> None   # 409 -> LeaseLost
    def fail(self, job: Job, reason: str) -> None       # 409 -> LeaseLost
```
`httpx.Client(base_url=…, headers={"Authorization": f"Bearer {token}", "User-Agent": "evertold-transcriber"}, timeout=httpx.Timeout(30.0, read=300.0))`.
Other non-2xx → `httpx.HTTPStatusError` (raise_for_status). Never log the token or transcript text.

### Step 3 — Engine + loop
**Model:** opus — lease/exception discipline: every path must end in complete, fail, or a deliberate drop, and the temp file must always go
`worker/transcriber/src/evertold_transcriber/engine.py`:
```python
@dataclass(frozen=True)
class Transcription: text: str; duration_ms: int | None

class Engine(Protocol):
    name: str
    def transcribe(self, path: Path) -> Transcription: ...

class WhisperEngine:
    def __init__(self, cfg: WorkerConfig) -> None
        # import faster_whisper lazily here; ImportError -> SystemExit("install with the `engine` extra")
        # WhisperModel(cfg.model, device=cfg.device, compute_type=cfg.compute_type,
        #              cpu_threads=cfg.cpu_threads, download_root=cfg.model_dir,
        #              local_files_only=cfg.model_dir is not None)
        # name = f"faster-whisper/{cfg.model}/{cfg.compute_type}"
    def transcribe(self, path: Path) -> Transcription
        # segments, info = model.transcribe(str(path), language=cfg.language, vad_filter=True, beam_size=5)
        # text = " ".join(s.text.strip() for s in segments if s.text.strip())   # forces the lazy generator
        # duration_ms = round(info.duration * 1000) if info.duration else None
```
`worker/transcriber/src/evertold_transcriber/loop.py`:
```python
def process_one(client: AppClient, engine: Engine, workdir: Path) -> bool   # True if a job was handled
def run(cfg: WorkerConfig, client: AppClient, engine: Engine, *, sleep: Callable[[float], None] = time.sleep, stop: threading.Event | None = None) -> None
```
`process_one`: `claim()`; None → False. Download to `workdir / f"{job.attachment_id}.audio"`
(`tempfile.mkdtemp` workdir created once by `run`). `engine.transcribe` inside `try`:
success → `complete`; any `Exception` → `fail(job, f"{type(e).__name__}: {e}"[:500])`. `LeaseLost`
from download/complete/fail → log at INFO and drop. Always unlink the temp file (`finally`).
`run`: loop until `stop` is set; `process_one` False → if `cfg.once` return, else `sleep(idle_seconds)`.
`TranscriptionOff` → log "transcription is off on the server (switched off by the Steward, or no token configured there)" and sleep 10× idle (or return when `once`).
Network errors (`httpx.TransportError`, 5xx) → `sleep(backoff_seconds(failures, base=5.0, cap=300.0))`
from `genekit.backoff` (zero-based `failures` counter, reset on success) — do not hand-roll the
exponent (CLAUDE.md genekit rule). With `failures` 0 then 1 that is 5s then 10s.
`KeyboardInterrupt`/SIGTERM (`signal.signal(SIGTERM, …)` sets `stop`) → exit 0 after the current
job; a job interrupted mid-transcribe is simply left to its lease (do **not** call `fail` — that
would burn an attempt for an operator restart).
`__main__.py::main()`: `logging.basicConfig(level=INFO, format="%(asctime)s %(levelname)s %(message)s")`,
`load_config(sys.argv[1:], os.environ)`, build client + `WhisperEngine`, `run(...)`.

### Step 4 — Image + compose profile
**Model:** sonnet — follows the app's Dockerfile/compose conventions
`worker/transcriber/Dockerfile`: base pinned to the same `uv:python3.13-bookworm-slim@sha256:531f…`
digest as the app; `ARG WHISPER_MODEL=small`; `uv sync --frozen --no-dev --extra engine`; then
`RUN uv run python -c "from faster_whisper import WhisperModel; WhisperModel('${WHISPER_MODEL}', device='cpu', compute_type='int8', download_root='/models')"`
(model baked in at build); non-root uid 10001 user as in the app Dockerfile; `ENV WHISPER_MODEL_DIR=/models WHISPER_MODEL=${WHISPER_MODEL}`;
`CMD ["uv", "run", "--no-sync", "evertold-transcriber"]`.
`docker-compose.yml` — new service (comment block above it explaining: opt-in via
`COMPOSE_PROFILES=transcribe`; talks to `app` over the compose network; **no `ports:`**; no
volume onto `./data` — it never sees the database or the blob store, only what the API hands it):
```yaml
  transcriber:
    profiles: ["transcribe"]
    build:
      context: ./worker/transcriber
      args:
        WHISPER_MODEL: ${WHISPER_MODEL:-small}
    labels:
      com.centurylinklabs.watchtower.enable: 'false'
    environment:
      - EVERTOLD_TRANSCRIBER_URL=http://app:8000
      - EVERTOLD_TRANSCRIBER_TOKEN=${EVERTOLD_TRANSCRIBER_TOKEN:-}
      - WHISPER_CPU_THREADS=${WHISPER_CPU_THREADS:-2}
    depends_on:
      app:
        condition: service_healthy
    restart: unless-stopped
```
`docker-compose.prod.yml` — `transcriber:` override: `restart: always`, the same `logging` block
as `app`, `cpu_shares: 256` (below app's 1024 — the family's reading always wins),
`deploy.resources.limits.memory: 1536m` with a comment (small/int8 peaks ~1 GB; 4 GB NAS = app 1g
+ backup 512m + this). Do **not** add `cpus:` (DSM rejects NanoCPUs — see the existing comment).
`.env.example`: `COMPOSE_PROFILES=` (comment above: set to `transcribe` to run the NAS worker),
`WHISPER_MODEL=small`, `WHISPER_CPU_THREADS=2` — comments on the line above each.
Run `just compose-check` and `just prod-profile-check`.

### Step 5 — Tests + justfile wiring
**Model:** haiku — table transcription + recipe lines
`worker/transcriber/tests/` with `httpx.MockTransport` and a `FakeEngine` (per the Tests table).
`justfile`: add
```
# The transcriber worker (worker/transcriber/): its own uv project, tested without the heavy
# `engine` extra -- the tests drive a fake engine. Part of check-fast because it is fast (<5s).
test-worker:
    @cd worker/transcriber && {{_q}} uv run pytest -x -q --no-header --tb=short

lint-worker:
    @cd worker/transcriber && {{_q}} uv run ruff check . && {{_q}} uv run ruff format --check .
```
and append `lint-worker test-worker` to `check-fast`'s dependency list (and to `check-full`).
If `backend/tests/test_ci_workflow.py` pins check-fast's composition or the CI workflow's steps,
update the CI workflow (`.github/workflows/`) to run the two recipes and adjust the pin.
`backend/tests/test_ops_compose.py` (`ops` marker) — add:
`test_transcriber_is_profile_gated_and_publishes_no_port` (render `docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile transcribe config` with the token env file fixture; assert `transcriber` present, has no `ports`, has `profiles == ["transcribe"]`; without `--profile` it is absent).

### Step 6 — Ops docs
**Model:** sonnet — prose with exact commands
- New `docs/ops/TRANSCRIPTION.md`: what it is; **it is optional at three levels** — the Steward's
  two switches in the admin screen (voice recording, writing down recordings; both default on),
  the `EVERTOLD_TRANSCRIBER_TOKEN` (no token = this host never transcribes, recording still works),
  and the compose `transcribe` profile (not started = no worker). A host that cannot run Whisper
  keeps the token unset and the profile off, and the admin screen says so plainly. Switching off
  never removes existing recordings or words; pending ones wait. **Privacy stance** (audio never leaves the family's
  machines by default; any other engine is a deliberate family decision — name it here when
  made); turning it on (generate token, set `EVERTOLD_TRANSCRIBER_TOKEN` and
  `COMPOSE_PROFILES=transcribe`, `docker compose up -d --build transcriber`); expected speed on NAS
  CPU (state as "expect roughly real time or slower with `small`; measure and record here");
  **desktop GPU run** (PowerShell):
  ```powershell
  cd worker/transcriber
  uv sync --extra engine
  uv pip install nvidia-cublas-cu12 nvidia-cudnn-cu12   # CUDA 12 runtime libs for CTranslate2
  $env:EVERTOLD_TRANSCRIBER_TOKEN = "<token>"
  uv run evertold-transcriber --url https://<family-host> --device cuda --compute-type float16 --model large-v3 --once
  ```
  (mark the CUDA library line "verify on first run"); **the worker protocol** as a contract table
  (the four calls from the Phase Context, status codes, lease semantics, "never write Entry.body",
  max transcript 200 000 chars) so another engine can implement it; troubleshooting (401 = token
  mismatch; 404 = token unset on the app, or the Steward turned transcription off in the admin screen; recordings stuck `pending` = no worker running).
- `docs/ops/SECURITY.md`: a short section "Transcriber token" — env-held machine credential,
  deviation from DB-hashed tokens and why, rotation = change `.env` on app and worker + restart.
- `docs/ARCHITECTURE.md` §Attachments: a "Transcription" paragraph (pull worker, lease, Journaler
  wins, server never writes the body) linking `docs/ops/TRANSCRIPTION.md`; §Deployment & ops
  bullet adds the optional `transcriber` service.
- `README.md`: one line under features/ops pointing at `docs/ops/TRANSCRIPTION.md`.

## Tests
`worker/transcriber/tests/` (fixtures in `tests/conftest.py`: `FakeEngine(results | exception)`, a
`MockTransport` router keyed on method+path recording calls):
| Test | Setup | Expected |
|---|---|---|
| `test_process_one_happy_path_posts_result_and_removes_temp` | claim → job; blob bytes; engine returns "hello" | `result` called with lease, text, duration; temp file gone |
| `test_process_one_engine_error_reports_fail` | engine raises `RuntimeError("bad audio")` | `fail` called, reason starts `RuntimeError: bad audio` |
| `test_process_one_lease_lost_on_result_is_dropped` | result → 409 | no exception, no `fail` call |
| `test_process_one_returns_false_on_204` | claim → 204 | False, no download |
| `test_run_once_drains_then_exits` | two jobs then 204, `once=True` | 2 results, returns |
| `test_run_backs_off_on_transport_error` | claim raises `ConnectError` twice then 204 with `once` | `sleep` called with 5 then 10 |
| `test_claim_404_raises_transcription_off` | 404 | `TranscriptionOff` |
| `test_run_sleeps_long_when_off_then_resumes` | claim 404 once, then 204 with `once`; fake `sleep` | slept 10× idle, then returned; no `fail`/crash |
| `test_load_config_rejects_short_token_and_bad_url` | token 10 chars; url `ftp://x` | `SystemExit` |
| `test_load_config_flags_override_env` | env model small, `--model large-v3` | `large-v3` |
| `test_bearer_header_sent_and_token_never_logged` | caplog at DEBUG | header present on requests; token absent from log text |

## Verification
- `just check-fast` (now includes `lint-worker test-worker`)
- `just test-api-ops`
- Smoke (needs Docker): `docker compose --profile transcribe build transcriber`, then with the dev
  stack up and the token set, `docker compose --profile transcribe up transcriber` — logs show the
  model loading and an idle claim loop (204s). Upload any short `.ogg`/`.m4a` to a test entry via
  `POST /api/entries/{id}/attachments`; within a minute or two `GET /api/entries/{id}` shows the
  attachment with `transcript_status: "done"` and words.
