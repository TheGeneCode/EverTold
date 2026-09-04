# Plan: Data model & API core — Phase 2: Sync conventions (rev, tombstones)

## Phase Context

Phase 2 of 6. Phase 1 declared the model package with `SyncMixin` columns but nothing
stamps them yet. This phase adds the per-instance `rev` sequence, the `before_flush`
listener that stamps `rev`/`updated_at` on every write, and the soft-delete/restore
helpers — the "tiny shared helper, no table hand-rolls its own" requirement.
Run after `data-model-api-core-phase-01.md` is complete and green.
Sized for one `/implement-plan` session; re-run `/implement-plan` to resume if interrupted.

## Context

Every later phase (entries CRUD here, sync push in MVP phase 5) must produce rows with
monotonic `rev` and honest tombstones without thinking about it. A session event makes the
stamping unforgettable; a hand-called helper would eventually be forgotten by exactly the
code path (sync push) where it matters most.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Session factory to hook | `backend/src/evertold/db.py` (`get_engine()` creates `_session_factory`) |
| Mixin + counter models | `from evertold.models import RevCounter, SyncMixin, utcnow` |
| Fixture pattern (env + cache clearing) | `backend/tests/conftest.py` (`_app_client`, plan-notes rule on `cache_clear`/`reset_engine`) |
| genekit candidate ledger | `C:\Users\localuser\dev\genekit\ledger\CANDIDATES.md` |

## Approach

`sync/revision.py` owns three things. (1) `next_rev(session)` increments the singleton
`rev_counter` row with `UPDATE ... RETURNING` — atomic inside the caller's transaction,
race-free under SQLite WAL's single-writer model. (2) A `before_flush` listener stamps
every new/modified `SyncMixin` instance; it is registered on the session factory inside
`db.py:get_engine()`, so every app session (and the future sync push path) gets it with no
opt-in. (3) `soft_delete()`/`restore()` set/clear `deleted_at`; the listener does the rest.
Rejected alternative: a service-layer `touch()` call per write — forgettable, and the
phase-02 prompt explicitly asks for a shared helper applied on every write.

## Implementation Steps

### Step 1 — `sync/revision.py`
**Model:** opus — flush-order/concurrency logic; mistakes here fail silently.

Create `backend/src/evertold/sync/__init__.py` (empty) and
`backend/src/evertold/sync/revision.py`:

```python
def next_rev(session: Session) -> int:
    """Atomically increment and return the per-instance rev sequence.

    Runs inside the caller's transaction: the rev a row receives commits or
    rolls back together with the row itself.
    """
    value = session.execute(
        text("UPDATE rev_counter SET value = value + 1 WHERE id = 1 RETURNING value")
    ).scalar_one()
    return value
```

`scalar_one()` (not `scalar_one_or_none`) so a missing counter row — a migration bug —
fails loudly, not with rev=None.

```python
def stamp_sync_columns(session: Session, flush_context: object, instances: object) -> None:
    """before_flush listener: stamp rev + updated_at on every syncable write."""
    now = utcnow()
    for obj in itertools.chain(session.new, session.dirty):
        if not isinstance(obj, SyncMixin):
            continue
        if obj in session.dirty and not session.is_modified(obj, include_collections=False):
            continue  # no net change; don't burn a rev
        obj.updated_at = now
        obj.rev = next_rev(session)
```

Notes to encode as comments: `session.dirty` membership alone is not "actually changed" —
`is_modified` guards phantom bumps; each object gets its **own** rev (per-row sequence per
ARCHITECTURE), so a 3-object flush consumes 3 revs; `session.deleted` is intentionally
ignored (hard deletes only happen in the purge job, which operates below the sync layer).

```python
def soft_delete(obj: SyncMixin) -> None:
    """Tombstone a syncable row (trash). Rev/updated_at stamped by the flush listener."""
    obj.deleted_at = utcnow()

def restore(obj: SyncMixin) -> None:
    """Clear a tombstone (restore from trash)."""
    obj.deleted_at = None
```

### Step 2 — Register the listener in `db.py`
**Model:** opus — touches the guarded engine bootstrap (plan-notes: do not restructure it).

Edit `backend/src/evertold/db.py`: inside `get_engine()`'s locked block, immediately after
`_session_factory = sessionmaker(...)`, add:

```python
from evertold.sync.revision import stamp_sync_columns  # module-top import
...
event.listen(_session_factory, "before_flush", stamp_sync_columns)
```

`event.listen` on a `sessionmaker` propagates to every session it creates. The factory is
rebuilt after each `reset_engine()`, so tests re-register cleanly (no duplicate-listener
leak across resets — new factory object each time). Do not alter the double-checked lock,
pragma listener, or warm-up connection.

Import direction check: `sync/revision.py` must NOT import from `evertold.db` (it receives
sessions as arguments), so `db.py → sync.revision` stays acyclic.

### Step 3 — `tests/conftest.py`: model-level session fixture
**Model:** sonnet — follows the existing fixture pattern exactly.

Extend `backend/tests/conftest.py` (do not re-roll existing fixtures):

```python
@pytest.fixture
def db_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    """A real app session (WAL engine + flush listener) on a temp database."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    engine = db.get_engine()
    Base.metadata.create_all(engine)          # migration lands in phase 3; create_all + manual counter row until then
    with next_session() ...
```

Concretely: after `create_all`, insert the `RevCounter(id=1, value=0)` row (the migration
will own this in phase 3; a `_seed_rev_counter(engine)` helper in conftest keeps it in one
place), then yield a session from `db.get_session()`'s generator (use
`contextlib.contextmanager`-style consumption or instantiate via the session factory the
same way `get_session` does: call `db.get_engine()` then use `db._session_factory()` —
prefer adding a small public `db.session_scope()` context manager if `_session_factory`
access feels private; keep it minimal). Teardown: `db.reset_engine()` +
`get_settings.cache_clear()` (plan-notes rule).

### Step 4 — `tests/test_sync_conventions.py`
**Model:** sonnet — behavior fully specified below; listener bugs surface here.

All tests use `db_session`. Use a helper `def _make_entry(session) -> Entry` that inserts
the minimal Person→Journal→Entry chain (aware-UTC datetimes only).

| Test | Setup | Expected |
|---|---|---|
| `test_insert_stamps_rev_and_updated_at` | create entry, commit | `entry.rev == 1`; `updated_at`/`created_at` aware UTC |
| `test_each_write_increments_rev` | commit entry; edit body; commit | rev goes 1 → 2; `updated_at` increased |
| `test_multi_object_flush_gets_distinct_revs` | one commit inserting entry + prompt + life_fact | revs are `{1, 2, 3}` (order irrelevant, all distinct) |
| `test_noop_flush_burns_no_rev` | commit entry; re-assign same body; commit | rev unchanged |
| `test_rev_sequence_is_global_across_tables` | commit entry (rev 1); commit life_fact | life_fact rev == 2 (one per-instance sequence, not per-table) |
| `test_non_sync_tables_untouched` | commit a Person | Person has no rev attr; `rev_counter.value` still 0 |
| `test_soft_delete_sets_tombstone_and_bumps_rev` | commit entry; `soft_delete(entry)`; commit | `deleted_at` aware-UTC set; rev bumped |
| `test_restore_clears_tombstone_and_bumps_rev` | trashed entry; `restore(entry)`; commit | `deleted_at is None`; rev bumped again |
| `test_rev_rolls_back_with_transaction` | commit entry (rev 1); start write, `session.rollback()` before commit; new write | counter not consumed by the rolled-back flush: next committed rev is 2 — **if SQLite/session semantics make the flushed-but-rolled-back rev vanish with the transaction, assert exactly that; a gap would violate "monotonic" only if revs went backwards, so assert `new rev > 1` and document** |

That last test pins the transactional story: the assertion that matters is *committed revs
strictly increase*; write the test to assert monotonicity across a rollback, not a
specific gap-free value.

### Step 5 — genekit ledger sightings
**Model:** haiku — mechanical ledger edit.

Per the user-global genekit rule: in `C:\Users\localuser\dev\genekit\ledger\CANDIDATES.md`,
add or update sighting lines (format: `repo/path:lines — 2026-07-19 — note`) for:
- `utc-datetime-sqlalchemy` — the `UTCDateTime` TypeDecorator (`evertold/models/base.py`).
- `uuid7-string-ids` — `new_id()` wrapper, if an entry exists; create otherwise.
Follow the file's existing entry format; do not add code to the genekit repo itself.

## Tests

Table in Step 4 (`backend/tests/test_sync_conventions.py`, 9 tests) plus phase-1 suite
staying green. Shared fixture: new `db_session` in `backend/tests/conftest.py`.

## Verification

```powershell
cd backend; uv run pytest -q          # all green, 0 warnings
cd backend; uv run ruff check src tests
cd backend; uv run ruff format --check src tests
```
