# Plan: Life facts & personalization — Phase 4: Life-fact offline sync

## Notes for future plans (from phase 3)

- **The singleton is "one live *confirmed* holder per role", and it is enforced in the service,
  not the schema.** `_resolve_upsert_target` and `_confirmed_role_holder` both filter
  `status == confirmed`, so a Viewer's `suggested` role fact never occupies the slot (it can't
  block or be silently overwritten by a Journaler upsert). **Phase 4's `_apply_fact_op` must
  route through `facts.service.upsert_fact` / `suggest_fact` / `confirm_fact`** — never write a
  `LifeFact` row directly — or the singleton, name/year, and authority guards are all skipped.
- **`update_fact` and `confirm_fact` now raise `ConflictStateError` when a role is already
  held** (QA-found: both previously bypassed the dedup that lived only in `upsert_fact`). A sync
  op that would create a second `self`/`hometown` therefore surfaces as a **conflict/rejected**
  op, not a silent duplicate. Map it like every other `ConflictStateError` in the push loop.
- **`fact_id` passthrough exists on `upsert_fact` and `suggest_fact`** (client-minted UUIDv7,
  mirroring `compose_custom`'s `prompt_id`) so an offline row keeps one identity. **Known gap,
  documented by a test, deferred to this phase's design:** `_resolve_upsert_target`'s `fact_id`
  branch has **no `deleted_at` filter**, so an upsert naming a *trashed* fact's id updates its
  content but leaves `deleted_at` set — the write "succeeds" yet the fact stays invisible. Decide
  deliberately whether a sync upsert on a tombstoned id restores, rejects, or forks; do not
  assume `fact_id` upserts land on a live-or-fresh row. See
  `test_upsert_with_fact_id_of_trashed_row_revives_content_without_clearing_tombstone`.
- **Suggestions sync but never personalize.** `LifeFactStatus` is `confirmed | suggested`;
  `build_context` (phase 1) excludes `suggested`, and `confirmed_facts()` is the only input the
  engine should ever get. A pulled `suggested` fact belongs in the client mirror (the Steward's
  inbox reads it) but must not feed a preview.
- **A grant-holding Viewer gets 403, not 404, on the journaler-only direct create/patch/confirm
  routes** — the plan-3 table pencilled 404, corrected to match the project's `_require_journaler`
  oracle (can-see-but-cannot-write → 403; a stranger with no grant → 404). The Viewer's only write
  door is `POST /journals/{id}/facts/suggest`, guarded by `_require_reader` (grant → 404 for none).
  Phase 4's push path is journaler-scoped like the prompt path, so a Viewer suggestion must not be
  routed through the outbox as the journaler.
- **Migration head is now `d7e2a9c4b1f0`** (`down_revision = 819bec268b5c`). Phase 5's
  `PromptState.template` / provenance migration chains from it.

## Phase Context

Phase 4 of 8. Phase 3 landed the `life_fact` columns, `facts/service.py`, and the REST surface.
Facts currently reach a client only through online REST calls.

This phase makes them sync: a third entity (`fact`) in the pull page and the push verb set on
the server, and a Dexie v3 `facts` store plus a mirror-and-outbox facade on the client — so the
guided form in phase 8 works with no signal, and phase 7's live preview has real facts to
render against offline.

Run this after `life-facts-personalization-phase-03.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

"Syncs offline like everything else" is a requirement, not a nicety: the guided form asks an
elder "When were you born?" and an answer typed on a phone with no bars must never be lost
(CLAUDE.md: *a local unsynced draft must never be silently lost*). The sync machinery already
handles two entities through one cursor and one idempotency ledger; facts slot in as a third
without inventing a new mechanism.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Merged rev-ordered pull across tables, `PullPage`, `Tombstone` | `backend/src/evertold/sync/service.py:40-140` |
| Per-op ledger loop, `OpOutcome`, `OpPayloadError`, `_coerce` | `backend/src/evertold/sync/service.py:182-464` |
| Prompt-op dispatch to imitate exactly | `backend/src/evertold/sync/service.py::_apply_prompt_op` |
| Entity/action Literals and the pull/push envelopes | `backend/src/evertold/api/schemas.py:408-505` |
| Fact domain rules (guards live here, not in the router) | `backend/src/evertold/facts/service.py` (phase 3) |
| Dexie schema versioning (additive store, no upgrade fn) | `frontend/src/lib/sync/db.ts:81-92` |
| Atomic pull application + wipe | `frontend/src/lib/sync/mirror.ts::applyPull`, `wipeMirror` |
| Outbox enqueue/coalesce (`entity` widens) | `frontend/src/lib/sync/outbox.ts:4-93` |
| Facade shape to copy | `frontend/src/lib/sync/prompts.ts` |
| Push-ack handling | `frontend/src/lib/sync/engine.ts:105-115` |
| Client test harness (fake-indexeddb, named db instance) | `frontend/src/lib/sync/test-helpers.ts`, `test-setup.ts` |

## Approach

Facts pull **Journaler-only**, identically to prompts and for the same reason: the sync push
path is journaler-only, and a Viewer's read path for facts is the phase-8 suggest screen's own
REST call. That keeps `pull`'s three-way merge a straight extension of the existing two-way
one — same `limit + 1` fetch, same merge-then-trim, same single cursor.

Unconfirmed suggestions **are** sent to the Journaler (they need reviewing) rather than
tombstoned. The client's own `buildContext` (phase 7) filters on `status === 'confirmed'` just
as the server's does, and a conformance case pins that agreement.

Push verbs are `create`, `update`, `trash`, `restore`, `confirm`. `suggest` is deliberately
absent: only Viewers suggest, only Journalers push, so a `suggest` op could never be legal.

## Implementation Steps

### Step 1 — Extend the sync service with the `fact` entity
**Model:** opus — the three-way merge and the cursor-honesty rule are the sync design's most load-bearing invariant; a mistake here silently loses rows forever.

`backend/src/evertold/sync/service.py`:

1. Import `LifeFact` and the fact service:
   ```python
   from evertold.facts import service as facts_service
   from evertold.models import Entry, Grant, Journal, LifeFact, OccurredPrecision, Prompt, SyncOp, Visibility
   ```
2. Add to `PullPage`: `facts: list[LifeFact]` and `fact_tombstones: list[Tombstone]`.
   **Every existing construction site must be updated**, including the two early returns.
3. In `pull`, add a third query mirroring the prompt one exactly:
   ```python
   fact_rows = list(
       session.execute(
           sa.select(LifeFact)
           .join(Journal, Journal.id == LifeFact.journal_id)
           .where(LifeFact.rev > cursor, Journal.journaler_person_id == person_id)
           .order_by(LifeFact.rev)
           .limit(limit + 1)
       ).scalars()
   )
   ```
   Tag it `("fact", row)` into `tagged`, merge by rev as before, and split the page. Live vs
   tombstone is `deleted_at is None`, same as prompts. Extend the `pull` docstring to say
   facts follow the prompt rule (Journaler-only, retirement is the only partition), and that
   unconfirmed suggestions are sent live so the Journaler can review them.
4. Add `_FACT_ACTIONS = frozenset({"create", "update", "trash", "restore", "confirm"})`.
5. Add `_visible_fact_or_none(session, person_id, fact_id)` — the fact twin of
   `_visible_prompt_or_none`.
6. Add `_apply_fact_op(session, person_id, op)`, structured exactly like `_apply_prompt_op`:
   - `create`: existing-row check → `duplicate`/`rejected`; then read `journal_id`, `kind`,
     `name` from the payload with `isinstance` guards, and call
     `facts_service.upsert_fact(..., fact_id=op.entity_id)`. Coerce `kind`/`relation` through
     a `_FACT_ENUM_FIELDS` map and the year fields through an int guard that rejects `bool`
     (`isinstance(value, bool)` is the trap — `True` is an `int` in Python).
   - `update`: load the row for its `journal_id`, then `facts_service.update_fact` with a
     `_coerce(op.payload, _FACT_PATCH_FIELDS)` result.
   - `trash` / `restore` / `confirm`: the corresponding service call.
7. In `_apply_one`, add the `fact` branch **before** the entry fallback, matching the prompt
   branch's shape:
   ```python
   if op.entity == "fact":
       if op.action not in _FACT_ACTIONS:
           return OpOutcome("rejected", detail="That isn't something we can do to a detail.")
       return _apply_fact_op(session, person_id, op)
   ```
8. Add `fact: LifeFact | None = None` to `OpOutcome` and extend its docstring ("exactly one of
   `entry`/`prompt`/`fact`").
9. In `push`, extend the replay branch to handle `op.entity == "fact"` via
   `_visible_fact_or_none`.

### Step 2 — Extend the sync schemas
**Model:** sonnet — mechanical additions to existing Pydantic models, each covered by a named API test.

`backend/src/evertold/api/schemas.py`:
- `SyncAction` Literal gains `"confirm"` (the other four verbs already exist).
- `SyncOpIn.entity` becomes `Literal["entry", "prompt", "fact"]`.
- `SyncPullOut` gains `facts: list[LifeFactOut]` and `fact_tombstones: list[TombstoneOut]`.
- `SyncOpResult` gains `fact: LifeFactOut | None = None`.
- Update the verb comment block above `SyncAction` to list `fact: create, update, trash,
  restore, confirm`.

`backend/src/evertold/api/sync.py`: serialize `facts`, `fact_tombstones`, and the per-op
`fact` field, mirroring the existing prompt lines.

### Step 3 — Dexie v3: the `facts` store
**Model:** sonnet — a well-specified additive schema version modelled on the v2 `prompts` store immediately above it.

`frontend/src/lib/sync/db.ts`:

```ts
/** A mirrored life fact: the wire shape plus the indexable `is_deleted` twin. */
export interface MirrorFact extends LifeFact {
	is_deleted: 0 | 1;
}
```

- `OutboxAction` union gains `'confirm'`.
- `OutboxOp.entity` becomes `'entry' | 'prompt' | 'fact'`.
- `EvertoldDb` gains `facts!: Table<MirrorFact, string>;` and:
  ```ts
  // Additive store, same reasoning as version(2): no upgrade function, earlier versions
  // left untouched.
  this.version(3).stores({
      facts: 'id, journal_id, role, relation, status, is_deleted'
  });
  ```
- `toMirrorFact(fact: LifeFact): MirrorFact`.
- Also add `'template'` to the prompt `state` union now (phase 5 introduces the server-side
  value; adding it here first means the client never sees an unmodelled state).

New `frontend/src/lib/api/facts.ts` exporting the `LifeFact` wire interface (mirroring
`api/prompts.ts`'s `Prompt`) plus the Steward's online REST helpers
(`listJournalFacts`, `saveJournalFact`, `confirmFact`, `trashFact`), routed to
`/admin/journals/{id}/facts` and `/admin/facts/{id}/…` via `request` from `$lib/api/client`.

### Step 4 — Mirror + facade
**Model:** opus — `applyPull`'s transaction must gain a store atomically; a partial transaction here is the "silently missing memory" failure the module exists to prevent.

`frontend/src/lib/sync/mirror.ts`:
- `PullResponse` gains `facts: LifeFact[]` and `fact_tombstones: { id: string; rev: number }[]`.
- `applyPull`'s `db.transaction('rw', …)` list gains `db.facts`; add the bulkPut/bulkDelete
  pair inside the *same* transaction (before the cursor write).
- `wipeMirror` gains `await db.facts.clear()` inside its existing transaction.
- Add `putFact(db, fact)`, `listMirrorFacts(db, journalId)` (live only, ordered role → relation
  → name), and `confirmedFacts(db, journalId)` (adds `status === 'confirmed'`) — the last is
  what phase 7's preview builds its context from.

New `frontend/src/lib/sync/facts.ts`, modelled line-for-line on `sync/prompts.ts`:
`listFacts`, `getFact`, `saveFact(journalId, input)` (mints a `uuidv7` for a new fact,
optimistic mirror write, `enqueue({ entity: 'fact', action: 'create' | 'update' })`),
`trashFact`, `restoreFact`, `confirmFact` — each followed by `void engine.syncNow()`.

`saveFact` must reuse the `db.transaction('rw', db.facts, …)` pattern `composePrompt` uses so
two rapid saves of the same role cannot both mint a row.

`frontend/src/lib/sync/engine.ts`: after the `result.prompt` line, add
`if (result.fact !== null) await putFact(db, result.fact);`.

### Step 5 — Backend tests
**Model:** haiku — extends two existing test files with cases fully enumerated in the Tests table.

Extend `backend/tests/test_sync_api.py` and add `backend/tests/test_sync_facts.py` (modelled on
the existing `test_sync_prompts.py`).

### Step 6 — Frontend tests
**Model:** haiku — extends existing Vitest suites with cases fully enumerated in the Tests table; `fake-indexeddb` harness already wired.

Extend `frontend/src/lib/sync/mirror.test.ts` and add
`frontend/src/lib/sync/facts.test.ts`, using the named-db helper from
`frontend/src/lib/sync/test-helpers.ts`.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_pull_includes_facts` | journaler with one fact, `cursor=0` | `facts` has one row; `new_cursor` equals its rev |
| `test_pull_merges_three_entities_by_rev` | entry, prompt, fact written in that order, `limit=2` | page holds the two lowest revs across all three, `has_more=True`, cursor pinned to the last returned row |
| `test_pull_never_advances_past_a_cut_row` | 5 facts, `limit=3` | second pull with the returned cursor yields the remaining 2 — nothing skipped |
| `test_pull_tombstones_trashed_facts` | trash a fact | id appears in `fact_tombstones`, not in `facts` |
| `test_pull_sends_suggestions_live` | a `suggested` fact | present in `facts` (not a tombstone) |
| `test_pull_excludes_other_journals_facts` | a second journal's fact | absent |
| `test_push_create_fact_applies` | op `entity=fact, action=create` | 200, `applied`, row exists with the client's `entity_id` |
| `test_push_create_fact_replay_is_duplicate` | same `op_id` twice | second is `duplicate`, one row |
| `test_push_create_fact_with_existing_id_is_duplicate` | new `op_id`, id already taken by the caller's own fact | `duplicate`, echoes the row |
| `test_push_create_fact_with_foreign_id_is_rejected` | id taken by another journal's fact | `rejected`, no leak |
| `test_push_update_fact_applies` | `action=update`, `{name: "Ruth Ann"}` | `applied`, name changed, rev bumped |
| `test_push_trash_then_restore_fact` | two ops | `deleted_at` set then cleared |
| `test_push_confirm_fact` | a suggested fact | `status == "confirmed"` |
| `test_push_illegal_fact_action_is_rejected` | `action=publish`, `entity=fact` | `rejected`, the rest of the batch still applies |
| `test_push_fact_rejects_boolean_year` | `birth_year: true` | `rejected`, not a stored `1` |
| `test_push_fact_by_non_journaler_is_rejected` | viewer pushes a fact create | `rejected` |
| `test_push_mixed_batch_isolates_failures` | good entry op, bad fact op, good prompt op | 3 results: applied, rejected, applied |
| `applyPull writes facts and advances the cursor` (vitest) | page with 1 fact | `db.facts` has it, cursor advanced |
| `applyPull deletes tombstoned facts` (vitest) | fact present, then a tombstone page | row gone |
| `applyPull drops a stale page without touching facts` (vitest) | page whose `new_cursor` is behind stored | no fact writes, cursor unchanged |
| `wipeMirror clears facts` (vitest) | facts present | store empty, outbox untouched |
| `saveFact writes the mirror and enqueues one op` (vitest) | new fact | 1 row in `facts`, 1 op with `entity: 'fact'` |
| `saveFact coalesces repeat edits of one fact` (vitest) | two `update` saves of the same id | 1 outbox op with the newest payload |
| `fact ops never coalesce with prompt ops` (vitest) | same `entity_id` string, `entity: 'prompt'` and `'fact'` | 2 distinct outbox rows |
| `confirmedFacts excludes suggestions and tombstones` (vitest) | 1 confirmed, 1 suggested, 1 deleted | only the confirmed one |

Shared fixture paths: `backend/tests/conftest.py`; `frontend/src/lib/sync/test-helpers.ts` and
`test-setup.ts` (the `idb` Vitest project already targets `src/lib/sync/**`).

## Verification

```powershell
cd backend
uv run pytest tests/test_sync_facts.py tests/test_sync_api.py tests/test_sync_prompts.py -x -q
uv run ruff check src/evertold tests
uv run pytest -q
```

```powershell
cd frontend
npm run test:unit -- --run src/lib/sync
npm run check
npm run lint
```
