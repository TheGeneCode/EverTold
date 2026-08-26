## Notes for future plans (from Phase 1)

- `_set_sqlite_pragmas` in `backend/src/evertold/db.py` now ends with
  `cursor.execute("PRAGMA temp_store=MEMORY")` immediately before `cursor.close()` — insert
  the new `PRAGMA optimize=0x10002` connect-time call after that line, in the same function.
- The full-suite `uv run pytest -n auto` wall-clock did not measurably drop after Phase 1
  (ranged ~1m59–2m17 across 7 runs vs the ~2m08 baseline) — parallel-worker scheduling noise
  dominates at that test count, so don't expect `PRAGMA optimize` to move it either; validate
  this phase's win with a targeted test instead, the way Phase 1's bulk-outbox-flush test did.
- `backend/tests/test_viewer_asks.py::test_concurrent_viewer_asks_can_collide_on_position` is
  a pre-existing, deliberately-racy thread+barrier test (documents a known unfixed TOCTOU gap)
  that failed intermittently (2/7 full `-n auto` runs) after Phase 1's `synchronous=NORMAL`
  landed, 0/3 with it reverted. Left unfixed as out-of-scope for Phase 1. If Phase 2 touches
  connection timing again, re-run the full suite a few times and watch for the same flake
  rather than assuming a single green run means it's gone.

---

# Plan: SQLite Connection Pragma Tuning — Phase 2: Scheduled `PRAGMA optimize`

## Phase Context

Phase 2 of 2. Phase 1 (`sqlite-pragma-tuning-phase-01.md`) set the WAL performance pragmas
— `synchronous=NORMAL`, `cache_size=-16384`, `temp_store=MEMORY` — in
`backend/src/evertold/db.py::_set_sqlite_pragmas` and proved the sync push path got faster.

This phase adds the query-planner maintenance SQLite documents for long-lived pooled
connections: `PRAGMA optimize=0x10002` when a connection is first opened, plus a daily
`PRAGMA optimize` tick on the existing shared `BackgroundScheduler`.

Run this after `sqlite-pragma-tuning-phase-01.md` is complete and all its tests pass.

Strategy index (stack decisions, Litestream confirmation, architecture tree):
`plans/20 - sqlite-pragma-tuning/strategy-sqlite-pragma-tuning.md`.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

SQLite's query planner uses `sqlite_stat1` statistics that only exist if something runs
`ANALYZE`. Nothing in this codebase ever has, so every query on `entry`, `grant`, `prompt`
and `sync_op` is planned from guesses. `PRAGMA optimize` is SQLite's own bounded, safe way
to keep those statistics current: it runs `ANALYZE` only on tables that would benefit, with
a built-in analysis limit so it cannot run long. The cost of skipping it grows silently as a
family's journal does.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Pragma block to extend | `backend/src/evertold/db.py::_set_sqlite_pragmas` |
| Settings model + `Field(...)` bounds convention | `backend/src/evertold/config.py` (see `cadence_tick_minutes`, L80-82) |
| `Session` + `sa.text(...)` + `commit()` maintenance shape | `backend/src/evertold/search/maintenance.py::rebuild_index` |
| `run_*_tick(session)` docstring + idempotence convention | `backend/src/evertold/jobs/digest.py::run_digest_tick` |
| Crash-proof job wrapper | `backend/src/evertold/main.py::_cadence_job` (L92-103) |
| Scheduler registration pattern | `backend/src/evertold/main.py::_lifespan` (L147-200) |
| Autouse fixture keeping scheduler threads out of tests | `backend/tests/conftest.py::_disable_cadence_scheduler` (L27-35) |
| Real migrated session fixture | `backend/tests/conftest.py::db_session` |
| `.env.example` comment style (comment **above** the key, never inline) | `.env.example` L94-100 |

## Approach

SQLite documents two usage patterns for `PRAGMA optimize`, and this app is squarely the
second: *"Applications that use long-lived database connections should run `PRAGMA
optimize=0x10002` when the connection is first opened, and then also run `PRAGMA optimize`
periodically, perhaps once per day or once per hour."* A pooled SQLAlchemy connection is
long-lived. The short-lived-connection pattern (optimize just before closing) is both wrong
here **and** actively harmful: `reset_engine()` is called by every conftest fixture, so a
dispose-time optimize would fire an extra write on every one of ~2,900 test teardowns.

`0x10002` = `0x00002` (ANALYZE tables that might benefit) + `0x00010` (temporary analysis
limit, on by default) + `0x10000` (check all table sizes, not just recently-used) — the
documented first-connection form. It goes at the **end** of `_set_sqlite_pragmas`, after
`busy_timeout` is in place, because it can write and therefore can contend for a write lock
during the concurrent cold-start path that `test_concurrent_cold_start_first_connection_race`
guards.

The periodic tick reuses the existing shared `BackgroundScheduler` in `main.py::_lifespan`
rather than introducing a second one, following the `scheduler = scheduler or
BackgroundScheduler(...)` pattern already there. **Critically**, the scheduler today only
starts if cadence or mail is enabled, and `conftest.py` disables both precisely so no real
thread spins inside a `TestClient` lifespan. A new default-on job would restart that thread
for every app-backed test — so the matching autouse fixture is mandatory, not optional, and
is part of the same step as the registration.

## Implementation Steps

**Model profile:** 1 opus · 5 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

---

### Step 1 — Add the maintenance settings
**Model:** sonnet — two fields with exact types, defaults and bounds given.

Edit `backend/src/evertold/config.py`. Add a new section after the cadence settings block
(which ends at `cadence_tick_minutes`, L82) and before `# --- Email ---`:

```python
    # --- Database maintenance -------------------------------------------------
    # SQLite's query planner reads statistics that only exist once something runs ANALYZE.
    # `PRAGMA optimize` is SQLite's own bounded form of that: it analyses only the tables
    # that would benefit, under a built-in analysis limit, so it cannot run long. Off in
    # the test suite (conftest) so no real background thread spins during a TestClient
    # lifespan; the tick is exercised by calling run_optimize_tick directly.
    db_optimize_enabled: bool = True
    # How often that tick runs, in hours (1 .. 168). SQLite suggests "once per day or once
    # per hour" for a long-lived connection; a single family's write volume makes daily
    # ample, and the pragma is idempotent so a tighter interval only costs a cheap no-op.
    db_optimize_tick_hours: int = Field(default=24, ge=1, le=168)
```

The env prefix is `EVERTOLD_`, so these read from `EVERTOLD_DB_OPTIMIZE_ENABLED` and
`EVERTOLD_DB_OPTIMIZE_TICK_HOURS`.

---

### Step 2 — Add `PRAGMA optimize=0x10002` on connect
**Model:** sonnet — one statement plus a comment; placement is specified exactly and the Step 5 tests cover it.

Edit `backend/src/evertold/db.py::_set_sqlite_pragmas`. Add as the **last** statement before
`cursor.close()`, after the `temp_store=MEMORY` line added in Phase 1:

```python
    # The first half of SQLite's documented recipe for long-lived connections: run
    # `PRAGMA optimize=0x10002` when a connection is first opened, then `PRAGMA optimize`
    # periodically (jobs/maintenance.py). The mask is 0x00002 (analyse tables that would
    # benefit) + 0x00010 (bound the work with a temporary analysis limit; on by default)
    # + 0x10000 (consider every table, not only recently-used ones) -- the last bit is
    # what makes this the *first-connection* form rather than the periodic one.
    # Deliberately last, and specifically after busy_timeout: this pragma can write, so on
    # a cold database several pool connections opening at once can contend for the write
    # lock, and without a busy handler already installed that contention raises "database
    # is locked" instead of waiting (see test_concurrent_cold_start_first_connection_race).
    cursor.execute("PRAGMA optimize=0x10002")
```

---

### Step 3 — New `jobs/maintenance.py`
**Model:** sonnet — a small new module modelled on two named existing files.

Create `backend/src/evertold/jobs/maintenance.py`, following the shape of
`backend/src/evertold/search/maintenance.py` (module docstring explaining who calls it,
`Session` + `sa.text(...)` + `session.commit()`) and the tick convention of
`backend/src/evertold/jobs/digest.py`:

```python
"""Keeping SQLite's query planner honest as a family's journal grows.

SQLite plans every query from `sqlite_stat1` statistics that only exist once something has
run ANALYZE. `PRAGMA optimize` is SQLite's own bounded form of that -- it analyses only the
tables whose statistics have gone stale, under a built-in analysis limit, so it cannot run
long and cannot be made to run long by a large journal.

Paired with the `PRAGMA optimize=0x10002` that `db.py::_set_sqlite_pragmas` runs when each
pooled connection is opened: that is SQLite's documented recipe for long-lived connections
(first-open form once, periodic form on a timer). `main.py::_lifespan` schedules this half
on the shared BackgroundScheduler; `run_optimize_tick` is called directly by the tests.

Unlike `search/maintenance.py::rebuild_index`, nothing here can lose or rewrite journal
content: `PRAGMA optimize` only ever writes `sqlite_stat1`.
"""

import logging

import sqlalchemy as sa
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def run_optimize_tick(session: Session) -> None:
    """One maintenance pass. Idempotent, and safe to run twice or six hours late.

    `PRAGMA optimize` is a no-op on tables whose statistics are already current, so a
    catch-up tick after a NAS restart costs a lookup rather than a full re-ANALYZE. Commits,
    matching every other service in this codebase: the pragma writes `sqlite_stat1`, and an
    uncommitted analysis would be discarded when the session closes.
    """
    session.execute(sa.text("PRAGMA optimize"))
    session.commit()
    logger.info("PRAGMA optimize complete")
```

Do not add a `main()` CLI entry point — unlike `search/maintenance.py` this is scheduled,
not operator-invoked.

---

### Step 4 — Register the job and isolate it from the test suite
**Model:** opus — a default-on scheduler job silently restarts a real background thread inside every `TestClient` lifespan that `conftest.py` exists to keep thread-free; the two edits are one invariant and must land together.

**Everything needed, stated explicitly** (the executing agent has not seen the planning
conversation):

**4a.** Edit `backend/src/evertold/main.py`. Add the import
`from evertold.jobs.maintenance import run_optimize_tick` alongside the existing
`from evertold.jobs.cadence import run_cadence_tick` and
`from evertold.jobs.digest import run_digest_tick` (L19-20).

Add a module-level job wrapper next to `_cadence_job` / `_email_job` / `_digest_job`
(L92-127), matching their shape exactly — a module-level function so APScheduler can hold a
stable reference, its own session per run, and no exception ever allowed to escape and kill
the background thread:

```python
def _optimize_job() -> None:
    """The database-maintenance entry point, same shape as `_cadence_job`: its own session
    per run, and no exception is ever allowed to escape and kill the background thread."""
    try:
        with db.session_scope() as session:
            run_optimize_tick(session)
    except Exception:
        logger.exception("Optimize job crashed; the scheduler thread survives for the next tick")
```

Register it inside `_lifespan`, after the digest block (which ends around L194) and before
`if scheduler is not None:`:

```python
    if settings.db_optimize_enabled:
        # No `next_run_time`: `_set_sqlite_pragmas` already runs the first-connection form
        # (`PRAGMA optimize=0x10002`) on every boot, so firing the periodic form at startup
        # too would only make a restart loop re-ANALYZE. Shares the scheduler object rather
        # than starting a second one, like the email and digest jobs.
        scheduler = scheduler or BackgroundScheduler(timezone="UTC")
        scheduler.add_job(
            _optimize_job,
            "interval",
            hours=settings.db_optimize_tick_hours,
            id="db_optimize",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        logger.info("Database optimize job scheduled (every %d h)", settings.db_optimize_tick_hours)
```

**4b — the part that must not be forgotten.** Edit `backend/tests/conftest.py`. Today the
shared `BackgroundScheduler` only starts when cadence or mail is enabled, and two autouse
fixtures (`_disable_cadence_scheduler` L27-35 and `_disable_email_worker` L37-41) turn both
off for the whole suite so no real thread ever spins inside a `TestClient` lifespan. A
default-on `db_optimize_enabled` re-starts that thread for every app-backed test. Add a
third autouse fixture immediately after `_disable_email_worker`:

```python
@pytest.fixture(autouse=True)
def _disable_db_optimize_job(monkeypatch: pytest.MonkeyPatch) -> None:
    """Same reason as the cadence scheduler and the email worker: no real background thread
    inside a TestClient lifespan. Without this the maintenance job would be the one enabled
    job left, so `main.py::_lifespan` would start a scheduler for every app-backed test even
    though the other two are off. `run_optimize_tick` is called directly
    (test_db_optimize.py)."""
    monkeypatch.setenv("EVERTOLD_DB_OPTIMIZE_ENABLED", "false")
```

Note the failure mode this prevents is *silent*: the tests still pass, they just leak a
thread per test and can fire a real tick mid-assertion.

Also update the `_disable_cadence_scheduler` and `mailbox` docstrings only if they claim the
suite-wide default leaves the scheduler entirely unstarted — the `mailbox` docstring (L57-61)
explains that `EVERTOLD_MAIL_ENABLED=false` gates both mail and digest, which stays true;
leave it alone unless it overstates the case.

---

### Step 5 — Tests for the tick and its wiring
**Model:** sonnet — tests are enumerated in the Tests table with exact setup and expectations.

Create `backend/tests/test_db_optimize.py`:

- `test_run_optimize_tick_completes_on_a_migrated_database` — `db_session` fixture; call
  `run_optimize_tick(session)`; assert it returns `None` and does not raise.
- `test_run_optimize_tick_is_idempotent` — call it three times in a row on the same session;
  no raise. Guards the "safe to run twice" claim in the docstring.
- `test_run_optimize_tick_populates_planner_statistics` — `db_session`; use
  `backend/tests/factories.py::make_person` and `::make_journal` plus `::make_entry` to
  insert ~30 entries and commit; call `run_optimize_tick(session)`; assert
  `sqlite_stat1` exists and is non-empty via
  `session.execute(sa.text("SELECT count(*) FROM sqlite_stat1")).scalar_one() > 0`.
  This is the test that proves the pragma actually did something rather than silently
  no-op'ing.
- `test_optimize_job_swallows_a_crashing_tick` — `monkeypatch` `evertold.main.run_optimize_tick`
  to raise `RuntimeError("boom")`, call `evertold.main._optimize_job()`, assert it returns
  normally (no exception escapes). Mirrors the equivalent guard the other job wrappers rely on.
- `test_pragma_optimize_first_connection_form_runs_on_connect` — in `backend/tests/test_db.py`,
  using `isolated_env`: assert `engine.connect()` succeeds and
  `test_concurrent_cold_start_first_connection_race` still passes. The connect-time pragma
  has no readable return value, so the property under test is that it does not break cold
  start or pool recycle, not that it can be observed.

---

### Step 6 — `.env.example` and docs
**Model:** sonnet — two env keys and short doc edits; too small to batch into a subagent.

Edit `.env.example`. Add after the cadence keys (L94-100), matching the surrounding style —
**comment on the line above the key, never inline** (a dotenv parser treats everything after
`=` as the value):

```
# Keeps SQLite's query planner statistics current with `PRAGMA optimize`. 0 turns the
# maintenance tick off entirely; every screen and flow still works, queries just get
# planned from guesses as the journal grows.
EVERTOLD_DB_OPTIMIZE_ENABLED=1

# How often that tick runs, in hours (1-168). SQLite suggests once per day or once per
# hour for a long-lived connection; the pragma is idempotent, so a tighter interval only
# costs a cheap no-op.
EVERTOLD_DB_OPTIMIZE_TICK_HOURS=24
```

Then:
- `README.md` — add both keys to the configuration reference table wherever
  `EVERTOLD_CADENCE_TICK_MINUTES` is documented, with the same one-line style.
- `docs/ARCHITECTURE.md` — one sentence in the background-jobs section (alongside cadence,
  email and digest) naming the `db_optimize` job and what it does.
- `docs/ENGINEERING-IMPROVEMENTS.md` §1 — mark the `PRAGMA optimize` half done.

---

## Tests

Shared fixtures in `backend/tests/conftest.py` (`db_session`; `isolated_env` is local to
`test_db.py`). Factories in `backend/tests/factories.py`.

| Test | Setup | Expected result |
|---|---|---|
| `test_run_optimize_tick_completes_on_a_migrated_database` | `db_session` | Returns `None`, no exception |
| `test_run_optimize_tick_is_idempotent` | `db_session`; call three times | No exception on any call |
| `test_run_optimize_tick_populates_planner_statistics` | `db_session`; person + journal + ~30 entries committed; then tick | `SELECT count(*) FROM sqlite_stat1` > 0 |
| `test_optimize_job_swallows_a_crashing_tick` | `monkeypatch` `evertold.main.run_optimize_tick` to raise `RuntimeError` | `_optimize_job()` returns normally; nothing propagates |
| `test_concurrent_cold_start_first_connection_race` (existing, unchanged) | 16 threads × 32 sessions on a cold DB | All 32 return `1` — proves the connect-time `optimize` did not reintroduce a lock race |
| `test_pragmas_applied_to_every_new_connection` (existing, unchanged) | Two successive connections | All Phase 1 pragma values still correct |
| Whole-suite thread isolation | `uv run pytest -n auto` | No new warnings about lingering threads; runtime does not regress vs the Phase 1 figure |

Edge cases covered: repeated ticks (idempotence), a raising tick (scheduler thread
survival), concurrent cold start with a writing pragma in the connect handler, and the
suite-wide scheduler-thread invariant.

## Verification

```bash
cd backend
uv run pytest tests/test_db_optimize.py tests/test_db.py -x -q
uv run pytest -n auto
uv run ruff check src tests
uv run ruff format --check src tests
```

Confirm the job registers when enabled and stays off when disabled:

```bash
cd backend
EVERTOLD_DB_OPTIMIZE_ENABLED=1 uv run uvicorn evertold.main:create_app --factory --port 8099
# expect a log line: "Database optimize job scheduled (every 24 h)"
```

Confirm statistics actually land on the dev database:

```bash
cd backend
uv run python -c "
import sqlalchemy as sa
from evertold.db import session_scope
from evertold.jobs.maintenance import run_optimize_tick
with session_scope() as s:
    run_optimize_tick(s)
    print('sqlite_stat1 rows:', s.execute(sa.text('SELECT count(*) FROM sqlite_stat1')).scalar_one())
"
```

Expected: a non-zero row count.

Per CLAUDE.md, hand the finished changes to the `qa-boundary-tester` agent before commit.
