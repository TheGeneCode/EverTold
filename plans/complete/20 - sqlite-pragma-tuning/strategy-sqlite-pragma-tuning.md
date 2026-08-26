# Strategy: SQLite Connection Pragma Tuning

## Overview

The engine in `backend/src/evertold/db.py` runs WAL with SQLite's default
`synchronous=FULL`, so every commit pays a full `fsync`. `sync/service.py::push` commits
**once per op** by deliberate design (an op that can never succeed must not roll back the
ops around it), so an elder's week-offline outbox flush pays one fsync per edit on
NAS-grade disks. The same cost lands on every autosave PATCH, every session touch, and
every one of the 2,933 backend tests.

This work sets the standard WAL production pragmas (`synchronous=NORMAL`,
a bounded negative `cache_size`, `temp_store=MEMORY`) and adds the `PRAGMA optimize`
maintenance that SQLite documents for long-lived pooled connections.

Phased because the two halves have very different shapes and very different value.
**Phase 1 is the entire performance win** — one function, three pragmas, immediately
deployable, no new config and no new moving parts. **Phase 2** is query-planner
maintenance: new settings, a new job module, and scheduler wiring, which touches the
`main.py` lifespan and the conftest thread-isolation invariant. Each phase is sized to
finish in a single `/implement-plan` session, so a token/time-limit kill loses at most one
phase — and Phase 1 shipping alone is a perfectly good outcome.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| `synchronous` level | `NORMAL` (1) | Litestream's own docs recommend it for WAL: "fsync() calls are only called when the WAL becomes full and has to checkpoint". WAL+NORMAL is always *consistent* — the file can never corrupt — it only gives up durability of the last few transactions on a power loss. |
| `cache_size` value | `-16384` (16 MiB/connection) | The app container is capped at `memory: 1g` (docker-compose.prod.yml L33) and `create_engine` passes no pool args, so SQLAlchemy 2's default `QueuePool` allows up to 15 connections (`pool_size=5` + `max_overflow=10`). 16 MiB × 15 = a 240 MiB ceiling. 64 MiB would put the ceiling at 960 MiB against a 1 GiB limit. |
| Pool sizing | **Unchanged** | Capping `max_overflow` to buy a bigger per-connection cache would change concurrency behaviour under load (requests queue instead of opening a sixth connection) — a real behavioural change traded for cache the family-scale DB will never use. |
| `PRAGMA optimize` trigger | `0x10002` on connect + periodic tick | SQLite docs: "Applications that use long-lived database connections should run `PRAGMA optimize=0x10002` when the connection is first opened, and then also run `PRAGMA optimize` periodically". A pooled server connection is long-lived. The short-lived-connection pattern (optimize just before close) is wrong here *and* would fire on every one of the ~2,900 test teardowns that call `reset_engine()`. |
| `wal_autocheckpoint` | **Unchanged** (default 1000 pages) | Litestream documents disabling it *under high write loads*. A single-family journal is not that, and `ops/litestream.yml` pins litestream 0.5.0, which manages checkpointing itself. Changing it is a separate ops decision with its own failure mode (unbounded WAL growth). |
| Perf-test shape | Comparative, directional assertion | See "Test cost" below. |

## Litestream compatibility (confirmed)

`ops/litestream.yml` replicates `/data/evertold.db` continuously to a second NAS volume.
Litestream's documented requirements and recommendations, all already satisfied or set here:

- **WAL mode required** — already set (`PRAGMA journal_mode=WAL`).
- **`busy_timeout` recommended at 5 seconds** — already set (`PRAGMA busy_timeout=5000`),
  because "Litestream requires periodic write locks during checkpointing".
- **`synchronous=NORMAL` recommended** — this is Litestream's own tip, not merely a
  tolerated setting. It relaxes fsync while WAL keeps the file uncorruptable.

Worst case under NORMAL is bounded by Litestream's own replication window anyway:
Litestream reads WAL frames from disk on a ~1s interval, so on a power loss the data at
risk is the same last-second of writes either way.

Sources: [Litestream — Tips & Caveats](https://litestream.io/tips/),
[SQLite — PRAGMA statements](https://sqlite.org/pragma.html).

## Test cost (the concern raised during planning)

The Phase 1 bulk-outbox-flush test is the *only* place the suite pays for this work, and it
pays once, not per test:

- The `FULL` arm does N fsyncs (N = 60). The `NORMAL` arm does ~0. Total added wall-clock
  is roughly one N-fsync burst — well under a second on SSD, a couple of seconds on a slow
  spindle. One test, once per suite run.
- The gain is suite-wide: ~2,900 tests, each committing several times against a real
  on-disk WAL database (`conftest.py` builds every fixture from `EVERTOLD_DATA_DIR` +
  real migrations, not in-memory), all stop fsyncing.

Net is strongly positive. The comparative arm is kept because the alternative — asserting a
fixed wall-clock budget — is a flake source under `-n auto`, and an opt-in benchmark that
nobody runs verifies nothing. The assertion is **directional** (`normal <= full * 1.5`), so
disk noise cannot fail it; the measured ratio is logged for a human to read.

## Architecture Overview

```
backend/src/evertold/
  db.py                     # Phase 1: 3 perf pragmas.  Phase 2: PRAGMA optimize=0x10002 on connect
  config.py                 # Phase 2: db_optimize_enabled, db_optimize_tick_hours
  main.py                   # Phase 2: _optimize_job() + scheduler registration in _lifespan
  jobs/
    cadence.py              # (existing tick — the shape run_optimize_tick copies)
    digest.py               # (existing)
    purge.py                # (existing)
    maintenance.py          # Phase 2: NEW — run_optimize_tick(session)
backend/tests/
  conftest.py               # Phase 2: _disable_db_optimize_job autouse fixture
  test_db.py                # Phase 1: extended pragma assertions
  test_sync_push_bulk.py    # Phase 1: NEW — bulk outbox flush, correctness + comparative timing
  test_db_optimize.py       # Phase 2: NEW — run_optimize_tick + job-wrapper tests
.env.example                # Phase 2: two new keys
docs/ARCHITECTURE.md        # Phase 1: durability posture note
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/db.py::_set_sqlite_pragmas` | The existing pragma block *and its comment style* — `busy_timeout` carries a full rationale comment; every pragma added must match that bar. |
| `backend/src/evertold/search/maintenance.py::rebuild_index` | The exact shape for a `Session` + `sa.text(...)` + `session.commit()` maintenance operation with a module docstring explaining who calls it. |
| `backend/src/evertold/jobs/digest.py::run_digest_tick` | The `run_*_tick(session)` signature and "idempotent, safe to run twice or six hours late" docstring convention. |
| `backend/src/evertold/main.py::_cadence_job` (L92-103) | The module-level job wrapper: own session per run, `except Exception: logger.exception(...)` so a crash never kills the scheduler thread. |
| `backend/src/evertold/main.py::_lifespan` (L147-200) | `scheduler = scheduler or BackgroundScheduler(timezone="UTC")` + `add_job(..., max_instances=1, coalesce=True)` registration pattern. |
| `backend/tests/conftest.py::_disable_cadence_scheduler` (L27-35) | The autouse-fixture pattern that keeps real scheduler threads out of every `TestClient` lifespan. |
| `backend/tests/factories.py` | `make_person`, `make_journal`; `DeviceSession` construction pattern at `factories.py:297`. |
| `backend/src/evertold/api/schemas.py:1193` | `SyncOpIn` — the op type `sync_service.push` consumes. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `sqlite-pragma-tuning-phase-01.md` | WAL performance pragmas | `synchronous=NORMAL`, `cache_size=-16384`, `temp_store=MEMORY` on every connection, documented; bulk-push test proving the sync push path got faster | — |
| 2 | `sqlite-pragma-tuning-phase-02.md` | Scheduled `PRAGMA optimize` | `PRAGMA optimize=0x10002` on connect + a daily APScheduler tick running `PRAGMA optimize`, gated by config and isolated from the test suite | Phase 1 |

Phase 1 is independently deployable and is where all of the performance lives. Phase 2 is
query-planner hygiene that pays off as the journal grows.

## Deferred / Out of Scope

- **Changing `wal_autocheckpoint`** — see Stack Decisions. Separate ops decision.
- **Pool sizing (`pool_size` / `max_overflow`)** — deliberately untouched; changing it
  alters concurrency behaviour, which is not what this work is about.
- **Making pragma values configurable settings** — `busy_timeout=5000` is hardcoded today
  and there is no operator story for tuning these per-deployment. Hardcoded constants match
  existing precedent.
- **Async SQLAlchemy / aiosqlite** — explicitly rejected in
  `docs/ENGINEERING-IMPROVEMENTS.md`.
- **`PRAGMA mmap_size`** — a further win on some filesystems, but it interacts with
  Litestream's WAL reads in ways that need their own verification.

## End-to-End Verification

After both phases:

```bash
cd backend
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -n auto
```

Then confirm the pragmas are live on a real instance:

```bash
uv run python -c "
from evertold.db import get_engine
with get_engine().connect() as c:
    for p in ('journal_mode','synchronous','cache_size','temp_store','foreign_keys','busy_timeout'):
        print(p, c.exec_driver_sql(f'PRAGMA {p}').scalar())
"
```

Expected: `wal`, `1`, `-16384`, `2`, `1`, `5000`.

Finally, record the new `uv run pytest -n auto` wall-clock in
`docs/ENGINEERING-IMPROVEMENTS.md` §1 against the 2026-08-25 baseline of ~2m08.
