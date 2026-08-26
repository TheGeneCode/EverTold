# Plan: SQLite Connection Pragma Tuning — Phase 1: WAL Performance Pragmas

## Phase Context

Phase 1 of 2. Nothing precedes it — `backend/src/evertold/db.py::_set_sqlite_pragmas`
today sets only `busy_timeout`, `journal_mode=WAL` and `foreign_keys=ON`, leaving SQLite's
default `synchronous=FULL` in force.

This phase adds the three WAL performance pragmas (`synchronous=NORMAL`,
`cache_size=-16384`, `temp_store=MEMORY`), documents the durability tradeoff to the same
standard the existing `busy_timeout` comment sets, and proves the sync push path got faster
with a bulk-outbox-flush test.

Phase 2 (`sqlite-pragma-tuning-phase-02.md`) adds scheduled `PRAGMA optimize` and is
independent of this one — Phase 1 is deployable on its own and is where the entire
performance win lives.

Strategy index (stack decisions, Litestream confirmation, architecture tree):
`plans/20 - sqlite-pragma-tuning/strategy-sqlite-pragma-tuning.md`.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`sync/service.py::push` commits once per op by deliberate design, so an elder's
week-offline outbox flush pays one `fsync` per edit on NAS-grade disks. The same cost lands
on every autosave PATCH and on all ~2,900 backend tests. `synchronous=NORMAL` is the
setting Litestream's own documentation recommends for WAL deployments, and WAL+NORMAL can
never corrupt the database — it only risks the last few transactions on a power loss, which
Litestream's ~1s replication window already bounds.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The pragma block to extend (and its comment bar) | `backend/src/evertold/db.py::_set_sqlite_pragmas` (L16-27) |
| Existing pragma assertions to extend | `backend/tests/test_db.py::test_pragmas_applied_to_every_new_connection` |
| Cold-start concurrency regression that must keep passing | `backend/tests/test_db.py::test_concurrent_cold_start_first_connection_race` |
| Real migrated WAL session fixture | `backend/tests/conftest.py::db_session` |
| Person / journal factories | `backend/tests/factories.py::make_person`, `::make_journal` |
| `DeviceSession` construction pattern | `backend/tests/factories.py:297` |
| The op type `push` consumes | `backend/src/evertold/api/schemas.py:1193` — `SyncOpIn` |
| The function under test | `backend/src/evertold/sync/service.py::push` (L865) |
| Client-minted id helper | `backend/src/evertold/models/base.py::new_id` |

## Approach

Three pragmas appended to the existing `_set_sqlite_pragmas` block, after
`foreign_keys=ON`, each carrying a rationale comment matching the depth of the existing
`busy_timeout` comment. Order matters only for `busy_timeout` (which must stay first, for
the reason its comment already gives) — the three new ones are order-independent among
themselves.

`cache_size` is `-16384` (16 MiB per connection), not the 64 MiB the original prompt
floated: the pragma is *per-connection*, SQLAlchemy 2's default `QueuePool` allows up to 15
connections for a file-backed SQLite URL (`pool_size=5` + `max_overflow=10`), and the app
container is capped at `memory: 1g` in `docker-compose.prod.yml`. 16 MiB puts the ceiling
at 240 MiB; 64 MiB would put it at 960 MiB. Pool sizing is deliberately left alone —
capping `max_overflow` to afford a larger cache would change concurrency behaviour under
load, which is not what this work is for.

Verification is a bulk-outbox-flush test that pushes 60 `create` ops through
`sync_service.push` twice on the same session — once with `PRAGMA synchronous=FULL`, once
with `NORMAL` — because `synchronous` is a per-connection setting that can be flipped at
runtime, so no second engine is needed. The correctness assertions carry the weight; the
timing assertion is deliberately directional (`normal <= full * 1.5`) so disk noise under
`-n auto` cannot fail it, with the measured ratio logged for a human to read. A fixed
wall-clock budget was rejected as a flake source; a deselected opt-in benchmark was
rejected because a check nobody runs verifies nothing.

## Implementation Steps

**Model profile:** 1 opus · 3 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

---

### Step 1 — Add the three WAL performance pragmas
**Model:** sonnet — a fully specified edit to one function, backed by the Step 2 assertions.

Edit `backend/src/evertold/db.py`, function `_set_sqlite_pragmas` (starts L16). Leave the
existing `busy_timeout` comment and the first three `cursor.execute` calls **exactly as they
are** — `busy_timeout` must remain the first statement for the reason its comment gives.
Insert the following after `cursor.execute("PRAGMA foreign_keys=ON")` and before
`cursor.close()`:

```python
    # synchronous=NORMAL is the documented setting for a WAL deployment, and specifically
    # the one Litestream recommends (ops/litestream.yml replicates this database). Under
    # WAL the file can never be corrupted by this: NORMAL keeps every write ordered and
    # atomic, it only stops fsync()-ing on each commit, deferring the sync to the point
    # where the WAL is checkpointed back into the main file. The tradeoff it buys and the
    # tradeoff it costs:
    #   costs -- a power loss or kernel panic can roll back the last few committed
    #            transactions. An *application* crash cannot: the OS still owns those
    #            pages and flushes them. The exposure is bounded by Litestream's own
    #            replication interval (~1s) regardless of this setting, and the nightly
    #            restic snapshot owns the off-site story (docs/ops/BACKUPS.md).
    #   buys  -- one fsync per commit disappears. sync/service.py::push commits once per
    #            op on purpose, so a week-offline outbox flush was paying one fsync per
    #            edit on NAS-grade disks; autosave PATCHes and session touches paid it too.
    # This is a per-connection setting (unlike journal_mode, which persists in the file
    # header), so it has to be re-applied on every pooled connection -- i.e. right here.
    cursor.execute("PRAGMA synchronous=NORMAL")
    # A negative cache_size is a size in KiB rather than a count of pages, so this is
    # 16 MiB of page cache. Per-connection, and that is what bounds the number: the
    # default QueuePool for a file-backed SQLite URL allows pool_size=5 + max_overflow=10
    # = 15 connections, against a 1 GiB container limit (docker-compose.prod.yml). 16 MiB
    # holds a 240 MiB ceiling; 64 MiB would hold a 960 MiB one. SQLite allocates the cache
    # lazily, so at family scale the real figure stays far below either.
    cursor.execute("PRAGMA cache_size=-16384")
    # Keep temp b-trees (ORDER BY spills, the export walk's sorts) in memory instead of
    # writing them to the filesystem. Bounded by the same per-connection reasoning as
    # cache_size, and at family scale a temp result never approaches it.
    cursor.execute("PRAGMA temp_store=MEMORY")
```

Do not touch `build_engine`, `get_engine`, or `reset_engine` in this phase.

---

### Step 2 — Extend the pragma assertions in `test_db.py`
**Model:** sonnet — three assertions added to an existing test, values given verbatim.

Edit `backend/tests/test_db.py::test_pragmas_applied_to_every_new_connection`. Inside the
existing `for _ in range(2):` loop, after the `busy_timeout` assertion, add:

```python
            # 1 == NORMAL. Asserted by number because that is what the pragma returns.
            assert conn.exec_driver_sql("PRAGMA synchronous").scalar() == 1
            # Negative == KiB. A positive value here would silently mean "pages" instead.
            assert conn.exec_driver_sql("PRAGMA cache_size").scalar() == -16384
            # 2 == MEMORY.
            assert conn.exec_driver_sql("PRAGMA temp_store").scalar() == 2
```

The loop already runs twice specifically to prove the pragmas land on *every* pooled
connection, not just the first — that is the property that matters for per-connection
pragmas, so keep it.

Add one new test to the same file, after
`test_concurrent_cold_start_first_connection_race`:

```python
def test_new_pragmas_survive_a_pool_recycle(isolated_env: Path) -> None:
    """Returning a connection to the pool and taking it out again must not reset the
    per-connection pragmas. journal_mode persists in the file header and would pass this
    test trivially; synchronous/cache_size/temp_store do not, so a future refactor that
    drops one of them from the connect handler fails here."""
    engine = db.get_engine()

    with engine.connect() as conn:
        conn.exec_driver_sql("SELECT 1")
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA synchronous").scalar() == 1
        assert conn.exec_driver_sql("PRAGMA cache_size").scalar() == -16384
        assert conn.exec_driver_sql("PRAGMA temp_store").scalar() == 2
```

`test_concurrent_cold_start_first_connection_race` must keep passing unchanged — it is the
regression guard for pragma ordering.

---

### Step 3 — Bulk outbox-flush test for the sync push path
**Model:** opus — builds a timing harness around a multi-entity service call; a version that "passes" while measuring nothing is a silent failure that no linter catches.

Create `backend/tests/test_sync_push_bulk.py`.

**Everything needed to write this file, stated explicitly** (the executing agent has not
seen the planning conversation):

- The function under test is `push` in `backend/src/evertold/sync/service.py`, signature
  `push(session: Session, person_id: str, device_session_id: str, ops: list[Any]) -> list[OpOutcome]`.
  It loops over `ops`, calls `_apply_one`, appends a `SyncOp` ledger row, and calls
  `session.commit()` **once per op**. That per-op commit is the thing being measured.
- Each element of `ops` is a `SyncOpIn` from `backend/src/evertold/api/schemas.py:1193`:
  `op_id: str` (1-36 chars), `entity: Literal["entry", "prompt", "fact", "reaction"]`,
  `action: SyncAction`, `entity_id: str` (1-36 chars), `payload: dict[str, Any]`,
  `base_rev: int | None = None`.
- For an entry create the payload is `{"journal_id": <journal.id>, "body": <text>}` — see
  `backend/tests/test_sync_api.py:50` for the canonical op dict shape.
- `OpOutcome` has a `.status` attribute; a successful create has status `"applied"`.
  Import it from `evertold.sync.service` if asserting on it.
- `SyncOp.device_session_id` is a **foreign key to `device_session.id`**
  (`backend/src/evertold/models/misc.py:139`), so a real `DeviceSession` row must exist or
  every commit raises an integrity error. Build one directly following the pattern at
  `backend/tests/factories.py:297`: `DeviceSession(person_id=..., token_hash=..., label=...)`
  — `id`, `created_at` and `last_seen_at` all have defaults. `token_hash` is
  `String(64), unique=True`; any distinct 64-char string is fine.
  Import: `from evertold.models import DeviceSession`.
- The journal's journaler must be the pushing person, or `push` records `"rejected"`
  outcomes instead of applying anything. `make_journal(session, journaler)` from
  `backend/tests/factories.py` sets that relationship.
- Use the `db_session` fixture from `backend/tests/conftest.py` — it is a real migrated
  on-disk WAL engine with the `before_flush` stamping listener, which is what makes the
  timing meaningful. An in-memory database would measure nothing.
- `PRAGMA synchronous` is a **per-connection** setting and can be changed at any time on an
  open connection, so both arms run on the same session: no second engine, no second
  migration. Flip it with `session.execute(sa.text("PRAGMA synchronous=FULL"))`.
- `new_id` is `from evertold.models.base import new_id`.

Write these tests:

```python
"""The bulk outbox flush: what an elder's week offline costs when it finally syncs.

`sync/service.py::push` commits once per op by design, so this path is the single largest
consumer of commit latency in the app. Both tests here drive it at outbox scale.

Cost note: the FULL arm of the timing test performs _OPS real fsyncs and is the only place
the suite pays for the pragma change -- once per run, not per test. Every other test in the
suite gets *faster*, because they all commit against a real on-disk WAL database.
"""
```

1. `test_bulk_outbox_flush_applies_every_op` — 60 entry-create ops through `push` in one
   call. Assert `len(outcomes) == 60`, every `outcome.status == "applied"`, the journal has
   60 entries, and `sync_op` has 60 rows. This is the correctness backstop and must not
   depend on any timing.
2. `test_bulk_outbox_flush_is_not_slower_under_synchronous_normal` — time 60 ops under
   `PRAGMA synchronous=FULL`, then 60 *fresh* ops (new `op_id`s and new `entity_id`s — the
   ledger makes a replayed `op_id` a no-op `"duplicate"`, which would time nothing) under
   `PRAGMA synchronous=NORMAL`. Use `time.perf_counter()`. Log the two timings and the
   ratio with `logging.getLogger(__name__).info(...)`. Assert
   `normal_seconds <= full_seconds * 1.5`.

   The `1.5` slack is deliberate and must not be tightened into a real threshold: the point
   of the assertion is to catch a regression that makes NORMAL *slower* (e.g. a future
   change that re-introduces a per-commit sync), not to assert a speedup figure that a
   loaded CI box or `-n auto` contention can falsify. Say so in a comment on the assert.

   Run the FULL arm first so the second arm cannot benefit from a cold page cache.
   Restore `PRAGMA synchronous=NORMAL` at the end so the fixture teardown matches engine
   defaults.

Factor the op-building and the timed call into one module-level helper (e.g.
`_flush_ops(session, journal_id, person_id, device_session_id, count)` returning
`(elapsed_seconds, outcomes)`) so the two tests share it — zero duplication per CLAUDE.md.
Define `_OPS = 60` as a module constant with a comment saying it is sized to be a realistic
week-offline flush while keeping the FULL arm's fsync burst under a second on SSD.

---

### Step 4 — Document the durability posture
**Model:** sonnet — a short prose edit; too small to be worth a subagent spawn.

Edit `docs/ARCHITECTURE.md`. The stack table at L40 reads
`| Database | SQLite (WAL) + FTS5; UUIDv7 string primary keys (client-generatable offline) |`.

Extend that row to mention the durability posture, and add a short paragraph below the
table stating:

- The engine runs `synchronous=NORMAL`, which is Litestream's documented recommendation for
  WAL deployments.
- WAL + NORMAL is always consistent — the database file cannot be corrupted by it. The
  exposure is that a power loss or kernel panic may roll back the last few committed
  transactions; an application crash cannot.
- That window is already bounded by Litestream's replication interval, and the nightly
  restic snapshot owns off-site recovery (`docs/ops/BACKUPS.md`).
- This does **not** weaken the "memories are sacred" invariant: the invariant is about
  never *destructively overwriting* an entry, which is enforced by soft-delete and conflict
  copies, not by fsync frequency.

Also update `docs/ENGINEERING-IMPROVEMENTS.md` §1: mark the pragma work done, note that
`cache_size` landed at 16 MiB rather than 64 MiB and why (per-connection × up-to-15-connection
pool against a 1 GiB container limit), and record the new `uv run pytest -n auto` wall-clock
against the ~2m08 baseline recorded there for 2026-08-25.

---

## Tests

Shared fixtures live in `backend/tests/conftest.py` (`db_session`, `isolated_env` is local
to `test_db.py`). Factories: `backend/tests/factories.py`.

| Test | Setup | Expected result |
|---|---|---|
| `test_pragmas_applied_to_every_new_connection` (extended) | `isolated_env`; two successive `engine.connect()` | `journal_mode=wal`, `foreign_keys=1`, `busy_timeout=5000`, `synchronous=1`, `cache_size=-16384`, `temp_store=2` on both |
| `test_new_pragmas_survive_a_pool_recycle` (new) | `isolated_env`; open a connection, return it to the pool, open again | `synchronous=1`, `cache_size=-16384`, `temp_store=2` on the recycled connection |
| `test_concurrent_cold_start_first_connection_race` (unchanged) | 16 threads × 32 sessions on a cold DB | All 32 return `1`; no "database is locked" — proves the new pragmas did not disturb the ordering guard |
| `test_build_engine_creates_deeply_nested_missing_data_dir` (unchanged) | Nested `EVERTOLD_DATA_DIR` | Still builds and answers `SELECT 1` |
| `test_bulk_outbox_flush_applies_every_op` (new) | `db_session`; person + owned journal + `DeviceSession`; 60 entry-create `SyncOpIn` | 60 outcomes, all `"applied"`; 60 `Entry` rows; 60 `sync_op` rows |
| `test_bulk_outbox_flush_is_not_slower_under_synchronous_normal` (new) | Same setup; 60 ops under `synchronous=FULL`, then 60 fresh ops under `NORMAL` | `normal_seconds <= full_seconds * 1.5`; both timings and the ratio logged at INFO |

Edge cases covered: pooled-connection recycle (per-connection pragmas silently reverting),
concurrent cold start (pragma ordering regression), and replayed-`op_id` contamination of
the timing arm (fresh ids required, or the second arm measures the duplicate path).

## Verification

```bash
cd backend
uv run pytest tests/test_db.py tests/test_sync_push_bulk.py -x -q
uv run pytest -n auto
uv run ruff check src tests
uv run ruff format --check src tests
```

Then confirm the pragmas on a live engine:

```bash
cd backend
uv run python -c "
from evertold.db import get_engine
with get_engine().connect() as c:
    for p in ('journal_mode','synchronous','cache_size','temp_store','foreign_keys','busy_timeout'):
        print(p, c.exec_driver_sql(f'PRAGMA {p}').scalar())
"
```

Expected: `wal`, `1`, `-16384`, `2`, `1`, `5000`.

Record the `uv run pytest -n auto` wall-clock — it should beat the ~2m08 baseline in
`docs/ENGINEERING-IMPROVEMENTS.md` §1.

Per CLAUDE.md, hand the finished changes to the `qa-boundary-tester` agent before commit.
