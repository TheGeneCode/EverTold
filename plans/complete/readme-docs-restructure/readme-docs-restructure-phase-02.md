## Phase Context
Phase 2 of 5. Phase 1 added `scripts/check_links.py`, `backend/tests/test_check_links.py`
(`test_repository_markdown_has_no_broken_links` runs in `check-fast`) and `just lint-docs`.
This phase moves the README's configuration and REST reference into `docs/CONFIGURATION.md` and
`docs/API.md`, documents every variable the code reads, and adds a test that keeps it that way.
The section → destination map is in
`plans/readme-docs-restructure/strategy-readme-docs-restructure.md`.
Run after `readme-docs-restructure-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

# Plan: `docs/CONFIGURATION.md` + `docs/API.md`

## Context
The README's config table misses many settings `config.py` reads (e.g. `EVERTOLD_HSTS_MAX_AGE_SECONDS`,
`EVERTOLD_MAX_REQUEST_BYTES`, the digest and backup-staleness knobs, every worker variable), and
the deploy variables sit in a second table under §Deploy. The REST reference is ~40 KB of the
README. A Steward needs one config page; a developer needs one API page.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Every app setting: name, type, default, bounds, the comment above it | `backend/src/evertold/config.py:53-263` (`class Settings`, `env_prefix="EVERTOLD_"`); `from evertold.config import Settings` → `Settings.model_fields` |
| Worker variables | `worker/transcriber/src/evertold_transcriber/config.py:60-112` (`env.get("EVERTOLD_TRANSCRIBER_URL")`, `WHISPER_*`, `TRANSCRIBER_IDLE_SECONDS`) |
| Compose / deploy variables | `.env.example` (non-`EVERTOLD_` keys: `COMPOSE_PROFILES`, `WHISPER_MODEL`, `WHISPER_CPU_THREADS`, `CLOUDFLARE_TUNNEL_TOKEN`, `LITESTREAM_REPLICA_PATH`, `RESTIC_REPOSITORY`, `RESTIC_REPOSITORY_LABEL`, `RESTIC_PASSWORD_FILE`, `UPTIME_PING_URL`); `${NAME` references in `docker-compose.yml`, `docker-compose.prod.yml` |
| `.env.example` parsing | `backend/tests/test_env_example.py:10-15` (`_KEY_LINE`, `_assignments`) |
| OpenAPI status | `backend/src/evertold/main.py:324-334` — `docs_url`, `redoc_url`, `openapi_url` are `None` in every mode (CDN assets break the self-contained rule); `create_app().openapi()` still works (`main.py:317`) |
| Link guard | `scripts/check_links.py` / `just lint-docs` (phase 1) |

## Approach
Move, don't retype: a scratch script slices the README by heading into the two new files, then
targeted edits restructure them. CONFIGURATION.md becomes grouped tables with one column format
(Name | Required | Default | Meaning), so the reader finds things by heading. A two-way coverage
test fails when a setting is added without docs, or when docs name a variable nothing reads.
Health check goes to API.md (it is an endpoint; strategy § Stack Decisions records this deviation
from the prompt).

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — Slice the README into the two new files (scratch script)
**Model:** sonnet — mechanical, but must be exact.

Write a scratch Python script (session scratchpad, **not** committed) that reads
`README.md`, finds sections by their heading text (not line
numbers): a section runs from its heading to the next heading of the same or higher level,
ignoring `#` lines inside fenced code. Then it:
- writes `docs/CONFIGURATION.md` from `### Configuration` and `### Email`, plus the env table
  under `## Deploy` (the `| Variable | Required | Default | Description |` table that starts
  with `CLOUDFLARE_TUNNEL_TOKEN`);
- writes `docs/API.md` from, in order: `### Health check`, `### Accounts and sessions`,
  `### Claim links`, `### Steward admin API`, `### Journals and entries API`,
  `### Attachments API`, `### Sync API`, `### Sync on the client`, `### Search API`,
  `### Export API`, `### Import API`;
- in `README.md`, replaces the Configuration + Email block with one paragraph: "Every setting
  is documented in [docs/CONFIGURATION.md](docs/CONFIGURATION.md).", and replaces the whole
  run of API sections with: "The REST API is documented in [docs/API.md](docs/API.md)." It
  also deletes the Deploy env table and puts a link to `docs/CONFIGURATION.md#deploy-and-compose`
  where it was;
- asserts the byte count of removed text ≈ the byte count written (± heading changes) and
  prints both.
Do not touch any other README section (phase 3 and 5 move them).

### Step 2 — Restructure `docs/CONFIGURATION.md`
**Model:** sonnet — needs care with defaults; the coverage test catches only presence.

File `docs/CONFIGURATION.md`. Final shape:
1. `# Configuration` + 3 sentences: settings come from environment variables; with Docker
   Compose you put them in `.env` (copy `.env.example`); the app reads `EVERTOLD_*`, the
   optional transcriber reads its own, compose reads the deploy ones. One sentence on booleans
   (`1`/`0`, also `true`/`false`) and that an out-of-range value is refused at boot.
2. `## The settings most installs change` — a short list linking down: `EVERTOLD_PUBLIC_BASE_URL`,
   `EVERTOLD_COOKIE_SECURE`, `EVERTOLD_INSTANCE_TIMEZONE`, `EVERTOLD_SMTP_*` + `EVERTOLD_MAIL_FROM`,
   `CLOUDFLARE_TUNNEL_TOKEN`, the backup trio, and `EVERTOLD_SOURCE_URL` ("set it to your fork if
   you run a modified copy — AGPL-3.0 §13").
3. Grouped `##` sections, each one table `| Variable | Required | Default | Meaning |`, rows taken
   from the moved tables (keep their wording, edit only for the clarity rules below) plus a new
   row for every variable that has none today:
   `## Core and storage` (DATA_DIR, STATIC_DIR, ATTACHMENTS_DIR, CHECKPOINT_DIR, PUBLIC_BASE_URL,
   SOURCE_URL, INSTANCE_TIMEZONE, LOG_LEVEL, SETUP_CODE, PURGE_*, PRE_MIGRATION_*) ·
   `## Sessions and sign-in` (SESSION_*, STEWARD_SESSION_TTL_DAYS, DEVICE_*, LINK_TOKEN_TTL_DAYS,
   COOKIE_SECURE, *_COOKIE_NAME) · `## Rate limits` (every `*_ATTEMPTS_PER_*`,
   `LOGIN_FAILURES_PER_ACCOUNT_PER_HOUR`, `ATTACHMENT_UPLOADS_PER_HOUR`) ·
   `## Security and proxies` (TRUSTED_PROXY, TRUSTED_PROXY_HOPS, HSTS_MAX_AGE_SECONDS,
   CSP_REPORT_ONLY, MAX_REQUEST_BYTES, MAX_UPLOAD_BYTES, MAX_ATTACHMENT_BYTES) ·
   `## Scheduled jobs` (CADENCE_*, DB_OPTIMIZE_*, DIGEST_*) · `## Email` (MAIL_*, SMTP_*, EMAIL_*;
   the moved §Email prose sits under the table) · `## Backup status screen`
   (BACKUP_LITESTREAM_STALE_MINUTES, BACKUP_RESTIC_STALE_HOURS) · `## Voice transcription`
   (app: TRANSCRIBER_TOKEN, TRANSCRIPTION_LEASE_MINUTES, TRANSCRIPTION_MAX_ATTEMPTS; worker:
   EVERTOLD_TRANSCRIBER_URL, WHISPER_MODEL, WHISPER_MODEL_DIR, WHISPER_DEVICE,
   WHISPER_COMPUTE_TYPE, WHISPER_CPU_THREADS, WHISPER_LANGUAGE, TRANSCRIBER_IDLE_SECONDS,
   COMPOSE_PROFILES; link `docs/ops/TRANSCRIPTION.md`) · `## Deploy and compose`
   (CLOUDFLARE_TUNNEL_TOKEN, EVERTOLD_DEV_BIND, LITESTREAM_REPLICA_PATH, RESTIC_*,
   UPTIME_PING_URL, plus any other `${NAME` in the compose files) · `## Development only`
   (DEV_SEED, DEV_SESSION_TOKEN, DEV_MAILBOX, DEV_MAILBOX_API, DEV_SEED_API), opening with one
   line: "Never set these on an instance a family uses."
   This list is a guide. The rule is: every `Settings` field, every `.env.example` key and every
   worker `env.get` name appears exactly once as a table row.
4. Defaults: read each from `config.py` (and `.env.example` for compose-only keys). Write
   booleans as `1`/`0`, sizes as bytes with a human gloss (`33554432` (32 MiB)), and give bounds
   from `Field(ge=, le=)` in Meaning ("1–1440"). `Required` is `optional`, `required (prod)` or
   `with X` (copy the convention of the moved tables).
5. Clarity rules (all public docs this strategy touches): short sentences; GLOSSARY terms
   exactly (Steward, Journaler, Viewer, Entry, Prompt); "your server" not "the NAS" when meaning
   any host; no "future-you"; commands copy-pasteable.

### Step 3 — Restructure `docs/API.md`
**Model:** sonnet — edits around moved text.

File `docs/API.md`:
1. `# REST API` + intro: base path `/api`, JSON in and out, who it is for (people writing tools
   or contributing; a family never needs it).
2. `## Conventions`: auth by cookie (session cookie for Stewards, long-lived device session for
   everyone else — condense from the moved §Accounts and sessions, do not duplicate it; link
   down), error body shape, pagination (link `docs/ARCHITECTURE.md#rest-list-pagination`), rate
   limits (link `CONFIGURATION.md#rate-limits`). Take each fact from the moved text or the code
   (`backend/src/evertold/api/`). Do not invent any.
3. `## No OpenAPI endpoint`: no Swagger UI, ReDoc or `/openapi.json` is served, in any mode,
   because those UIs load assets from a CDN and Evertold serves nothing from third parties. To
   get the schema:
   ```sh
   cd backend && uv run python -c "import json; from evertold.main import create_app; print(json.dumps(create_app().openapi(), indent=2))" > openapi.json
   ```
   Run that command once in this session to confirm it works as written (it writes a log under
   `backend/data/`; delete `openapi.json` afterwards). Open the file in any OpenAPI viewer.
4. A short table of contents, then the moved sections, with headings normalised to `## Health`,
   `## Accounts and sessions`, `## Claim links`, `## Steward admin`, `## Journals and entries`,
   `## Attachments`, `## Sync` (with `### On the client`), `## Search`, `## Export`, `## Import`.
   Moved `###` subsections drop one level only if needed to keep the hierarchy valid.
5. Leave the `Password reset` paragraph and its `uv run python -c` snippet in
   `## Accounts and sessions` for now. Phase 3 moves the snippet to the User Guide.
6. Update the comment in `backend/src/evertold/config.py:12` ("`.env.example`, README curl") →
   "`.env.example`, docs/API.md curl".

### Step 4 — `backend/tests/test_config_docs.py`
**Model:** sonnet — specified below; layering: pure file reads, no app fixtures.

New file `backend/tests/test_config_docs.py`:

```python
"""docs/CONFIGURATION.md documents every variable something reads, and nothing else."""
from __future__ import annotations
import re
from pathlib import Path
from evertold.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
_DOC = REPO_ROOT / "docs" / "CONFIGURATION.md"
_ROW = re.compile(r"^\|\s*`([A-Z][A-Z0-9_]*)`")          # first cell of a table row
_ROW_PAIR = re.compile(r"`([A-Z][A-Z0-9_]*)`")           # a row may name two: `A` / `B`
_ENV_KEY = re.compile(r"^([A-Z][A-Z0-9_]*)=", re.M)
_WORKER_ENV = re.compile(r'env\.get\(\s*"([A-Z][A-Z0-9_]*)"')
_COMPOSE_REF = re.compile(r"\$\{([A-Z][A-Z0-9_]*)")

def documented() -> set[str]: ...   # names in the FIRST cell of each table row (both names of an `A` / `B` cell)
def settings_names() -> set[str]: return {f"EVERTOLD_{n.upper()}" for n in Settings.model_fields}
def env_example_names() -> set[str]: ...
def worker_names() -> set[str]: ...  # worker/transcriber/src/evertold_transcriber/config.py
def compose_names() -> set[str]: ... # docker-compose.yml + docker-compose.prod.yml
```
Tests are in the Tests table. Read files with `encoding="utf-8"`.

### Step 5 — Pointers and guard run
**Model:** sonnet — small edits plus running the checkers.

- `CONTRIBUTING.md`: no setup change. Add the line "Changing a setting? Update
  `docs/CONFIGURATION.md` — `test_config_docs.py` fails otherwise." under § Before you open a PR.
- Grep the repo (excluding `plans/complete/`, `node_modules`, `.venv`) for `README.md#configuration`,
  `#email`, `#health-check`, `#sync-api` and the other moved anchors, plus prose such as "see the
  README's config table". Re-point each to the new file.
- Run `just lint-docs` → `0 broken links`.

## Tests
Shared fixture file: none (pure file reads). New file: `backend/tests/test_config_docs.py`.

| Test | Setup | Expected |
|---|---|---|
| `test_every_setting_is_documented` | `settings_names() - documented()` | `set()` (message lists the missing names) |
| `test_every_env_example_key_is_documented` | `env_example_names() - documented()` | `set()` |
| `test_every_worker_variable_is_documented` | `worker_names() - documented()` | `set()`; also assert `worker_names()` ⊇ `{"EVERTOLD_TRANSCRIBER_URL","WHISPER_MODEL"}` so a regex that stops matching cannot pass vacuously |
| `test_every_compose_variable_is_documented` | `compose_names() - documented()` | `set()` |
| `test_no_documented_variable_is_unknown` | `documented() - (settings ∪ env_example ∪ worker ∪ compose)` | `set()` (catches docs for a removed setting) |
| `test_each_variable_documented_once` | `Counter` over first-cell names | no count > 1 |
| `test_paired_cell_counts_both_names` | `documented()` on the real doc | contains both `EVERTOLD_SMTP_USERNAME` and `EVERTOLD_SMTP_PASSWORD` |
| (existing) `test_repository_markdown_has_no_broken_links` | phase 1 | still `[]` |

## Verification
- `cd backend && uv run pytest tests/test_config_docs.py tests/test_check_links.py -q` while
  iterating.
- `just lint-docs` → `0 broken links`.
- `just check-fast` once at the end.
- Smoke: comment out the `EVERTOLD_HSTS_MAX_AGE_SECONDS` row; `test_every_setting_is_documented`
  fails naming it. Restore. Add a fake `` `EVERTOLD_NOT_A_THING` `` row;
  `test_no_documented_variable_is_unknown` fails. Remove it.
- Read-through: open `docs/CONFIGURATION.md` and confirm a stranger can answer "what must I set
  for production?" from § The settings most installs change alone.
