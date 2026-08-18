# Plan: Reactions — Phase 3: Sync, server half

## Notes for future plans

- **HTTP status mapping for `InvalidEmojiError`/`TooManyReactionsError` lives in `main.py`'s
  `_ERROR_MAP`, not in `api/reactions.py`.** Every router in this codebase (confirmed via
  `entries.py`, `viewer.py`, `main.py`) calls its service directly with no per-route
  `try`/`except` — a single global exception-handler table maps domain exceptions to status
  codes once, at app startup. Phase 2 added both reaction exceptions there (422 and 409). The
  sync push path is a **separate** mapping (`_REJECTABLE` at `sync/service.py:254`) — do not
  assume `_ERROR_MAP` membership means push already rejects these ops cleanly; check
  `_REJECTABLE` independently and add both exceptions there too if push should reject rather
  than 500 on them.
- **`ReactionOut`'s field set is final and matches the `Reaction` ORM row's own shape**
  (`id`, `entry_id`, `person_id`, `person_display_name`, `emoji`, `label`, `rev`, `created_at`,
  `updated_at`, `deleted_at`) — `person_display_name` and `label` are both `@property` on the
  model (`models/reaction.py`), not columns, so they're safe to reuse verbatim in the sync
  wire schema without recomputation.

## Phase Context

Phase 3 of 7. Phases 1 and 2 gave reactions a table, a service and a REST surface. But every
screen in this app reads its own mirror, not the API — so as things stand a Journaler with no
signal sees no evidence anyone read them, which is precisely the moment the evidence matters
most.

This phase puts reactions on the sync protocol's server half: `pull` carries reaction rows and
their tombstones on the same rev cursor entries, prompts and facts already ride, and `push`
learns a fourth entity with exactly one verb. Phase 4 does the client half; nothing observable
changes until then.

Run after `entry-reactions-phase-02.md`. Strategy index:
`plans/entry-reactions/strategy-entry-reactions.md`. Sized for one `/implement-plan` session;
if a limit interrupts the run, just re-run `/implement-plan` — it resumes from its checkpoint.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The merge-then-trim cursor rule, and why paging tables independently loses rows forever | `backend/src/evertold/sync/service.py:74-104` (`pull` docstring) |
| "Re-run the predicate over just this page" | `backend/src/evertold/sync/service.py:157` |
| Journal reachability subquery | `backend/src/evertold/sync/service.py:38` (`_reachable_journal_ids`) |
| The shape a fourth `_apply_*_op` copies | `backend/src/evertold/sync/service.py:407` (`_apply_prompt_op`) |
| Per-entity legal-verb sets and why they exist | `backend/src/evertold/sync/service.py:220-227` |
| Errors the push path maps to `rejected` | `backend/src/evertold/sync/service.py:254` (`_REJECTABLE`) |
| Payload-level rejection of one op | `backend/src/evertold/sync/service.py:262` (`OpPayloadError`) |
| Wire schemas to extend | `backend/src/evertold/api/schemas.py:1042` (`SyncPullOut`), `:1062` (`SyncAction`), `:1078` (`SyncOpIn`), `:1098` (`SyncOpResult`) |
| Serialization wiring | `backend/src/evertold/api/sync.py:48` (`pull`), `:66` (`push`) |
| The service this dispatches to | `backend/src/evertold/reactions/service.py` (phase 1) |
| Existing coverage to keep green | `backend/tests/test_sync_pull.py`, `test_sync_push.py`, `test_sync_viewer_prompts.py` (check exact names with `ls backend/tests`) |

## Approach

**Pull.** Reactions are fetched like the other three — `rev > cursor`, `limit + 1`, ordered by
rev — joined to `Entry` and scoped to `_reachable_journal_ids`, then merged into the same
tagged list and trimmed with everything else. That ordering discipline is not stylistic: the
docstring at `sync/service.py:74` explains that paging the tables on independent cursors skips
any row between their stopping points forever, and a fourth table paged separately would
reintroduce exactly that.

The partition is where reactions differ. An entry row is live-or-tombstone by
`visible_entry_filter` over *its own id*; a reaction is live-or-tombstone by that predicate over
its **entry's** id, plus its own `deleted_at`. The two id sets overlap only by accident, so
`pull` computes `visible_ids` once over the **union** of the page's entry ids and the page's
reactions' entry ids, in a single query, and both partitions read from it. One query, one
predicate, no second copy of a security decision.

A reaction whose entry stops being visible therefore tombstones out of the mirror on the next
pull that touches it — which is the same behaviour, by the same mechanism, that already
withdraws the entry itself.

**Push.** One entity, `reaction`, and one verb, `set`, whose payload is `{entry_id, emoji, on}`.
The single verb is load-bearing, not tidiness: the client's `enqueue` coalesces on
`[entity+entity_id+action]` and its contract is "the newest payload wins — it is a complete
field set, not a delta". Two verbs would queue two independently-coalescing rows and a
tap-untap-tap would settle in whichever order the two rows happened to sit, which is how a
reaction the family took back reappears. One verb carrying the desired state makes the
coalescer correct by construction.

`op.entity_id` is a *hint*, not an identity. `set_reaction` keys on the triple and returns
whichever row actually holds it, which may be one another device minted. The op is still
`applied`, the authoritative row rides back in the result, and phase 4's ack handler reconciles
a differing id. Do not add a rejection for that case — it is the normal outcome of two devices
belonging to the same person.

Considered and rejected: a `reaction_tombstones`-free design where a cleared reaction pulls as a
live row with `deleted_at` set (every other entity in this protocol tombstones, and one entity
answering differently is how a client's apply pass grows a special case).

## Implementation Steps

### Step 1 — Pull

**Model:** opus — this is the cursor invariant *and* the visibility predicate in one function;
`visible_entry_filter`'s correlated subqueries are documented to break silently when composed
carelessly, and a skipped row here is a memory nobody ever sees again.

Modify `backend/src/evertold/sync/service.py`.

1. Extend the model import with `Reaction`.

2. Extend `PullPage`:

```python
@dataclass(frozen=True)
class PullPage:
    """One rev-ordered page of the merged entry/prompt/fact/reaction stream."""

    entries: list[Entry]
    prompts: list[Prompt]
    facts: list[LifeFact]
    reactions: list[Reaction]
    entry_tombstones: list[Tombstone]
    prompt_tombstones: list[Tombstone]
    fact_tombstones: list[Tombstone]
    reaction_tombstones: list[Tombstone]
    new_cursor: int
    has_more: bool
```

Update the two early-return constructions accordingly (the `PullPage([], [], [], [], [], [], cursor, False)`
on line 147 gains two more empty lists).

3. Add the fourth fetch beside `fact_rows`:

```python
    # Scoped by the entry's journal, exactly as the entry arm is: an id in a journal this
    # person has no relationship with is a (small) leak even as a tombstone. Whether the
    # *entry* is visible is decided below, with the same predicate and in the same query as
    # the entry arm's own partition.
    reaction_rows = list(
        session.execute(
            sa.select(Reaction)
            .join(Entry, Entry.id == Reaction.entry_id)
            .where(
                Reaction.rev > cursor,
                Entry.journal_id.in_(_reachable_journal_ids(person_id)),
            )
            .order_by(Reaction.rev)
            .limit(limit + 1)
        ).scalars()
    )
```

4. Add `[("reaction", row) for row in reaction_rows]` to `tagged`, widen its type annotation to
   `list[tuple[str, Entry | Prompt | LifeFact | Reaction]]`, and add
   `page_reactions = [row for kind, row in page if kind == "reaction"]`.

5. Replace the `visible_ids` query with one computed over the union, and partition reactions
   from it:

```python
    # One predicate, one query, two partitions. The entry arm needs visibility of the page's
    # own entries; the reaction arm needs visibility of the entries its reactions hang off,
    # which is a different id set. Asking twice would be a second copy of the same security
    # decision — and the set is already bounded by `limit`, which is what makes a single
    # `IN (...)` the cheap option.
    checked_entry_ids = {row.id for row in page_entries} | {
        row.entry_id for row in page_reactions
    }
    visible_ids = set(
        session.execute(
            sa.select(Entry.id).where(
                Entry.id.in_(checked_entry_ids), visible_entry_filter(person_id)
            )
        ).scalars()
    )
    ...
    # A reaction is live only if it is not itself tombstoned AND its memory is still readable
    # by this person. A revoked grant therefore withdraws the reactions along with the entry,
    # by the same mechanism and with no second rule to keep in step.
    live_reactions = [
        row
        for row in page_reactions
        if row.deleted_at is None and row.entry_id in visible_ids
    ]
    reaction_tombstones = [
        Tombstone(row.id, row.rev)
        for row in page_reactions
        if row.deleted_at is not None or row.entry_id not in visible_ids
    ]
```

6. Update the `PullPage(...)` return and the `pull` docstring — add a paragraph stating the
   reaction rule ("scoped by the entry's journal, partitioned by the entry's visibility and the
   reaction's own tombstone") in the same voice as the prompt and fact paragraphs.

### Step 2 — Push

**Model:** opus — a new op dispatch on the write path, where the entity/verb guard is what stops
an unmatched action falling through to whichever branch happens to be last (the trap
`_ENTRY_ACTIONS`' comment already names).

Modify `backend/src/evertold/sync/service.py`.

1. Add beside the other action sets:

```python
# One verb, deliberately. The client's outbox coalesces on `[entity+entity_id+action]` and
# replaces the payload wholesale, so a desired-state payload settles a tap-untap-tap correctly
# while a `set`/`clear` pair would queue two rows whose relative order decides the outcome.
_REACTION_ACTIONS = frozenset({"set"})
```

2. Extend `_REJECTABLE` with `reactions_service.InvalidEmojiError` and
   `reactions_service.TooManyReactionsError`, importing
   `from evertold.reactions import service as reactions_service`. Both are permanent conditions
   for a given payload, so `rejected` (drop it) is right — a retry can never succeed and would
   block every write behind it.

3. Extend `OpOutcome` with `reaction: Reaction | None = None` and update its docstring
   ("Exactly one of `entry`/`prompt`/`fact`/`reaction` is ever set").

4. Add the dispatcher:

```python
def _apply_reaction_op(session: Session, person_id: str, op: Any) -> OpOutcome:
    """Dispatch one reaction op onto `reactions.service`. The reaction half of `_apply_one`.

    `op.entity_id` is a *hint*, not an identity. A reaction is keyed by
    `(entry_id, person_id, emoji)` under a UNIQUE index, so the row that ends up holding this
    triple may be one another of this person's devices minted first. That is `applied`, not a
    conflict: the authoritative row rides back in the result and the client reconciles the id
    it guessed. `_visible_or_none`'s "echo the caller's own view back" concern does not arise —
    the row returned is by construction this person's own reaction on an entry the service has
    already checked they may reach.
    """
    entry_id = op.payload.get("entry_id")
    emoji = op.payload.get("emoji")
    on = op.payload.get("on", True)
    if not isinstance(entry_id, str) or not isinstance(emoji, str):
        return OpOutcome("rejected", detail="We couldn't read that reaction.")
    if not isinstance(on, bool):
        raise OpPayloadError("We couldn't read that reaction.")

    if on:
        reaction = reactions_service.set_reaction(
            session, person_id, entry_id, emoji, reaction_id=op.entity_id
        )
        return OpOutcome("applied", reaction=reaction)

    # A clear with nothing to clear is `applied` with no row: the caller's intent is already
    # true on the server, and the client has already removed it locally. Rejecting would put a
    # detail string in a log for something that is not a failure.
    cleared = reactions_service.clear_reaction(session, person_id, entry_id, emoji)
    return OpOutcome("applied", reaction=cleared)
```

`isinstance(on, bool)` before the branch, not after: a JSON `"false"` string is truthy in
Python and would silently *add* the reaction the family just took back.

5. In `_apply_one`, add the `reaction` branch to the entity dispatch and the
   `_REACTION_ACTIONS` membership guard, following exactly how the existing `fact` branch is
   written.

### Step 3 — Wire schemas

**Model:** sonnet — additive fields on four existing models, with the sync tests as the
backstop; the one judgment call (adding `"set"` to the shared `SyncAction` literal) is spelled
out below.

Modify `backend/src/evertold/api/schemas.py`:

1. `SyncPullOut` gains `reactions: list[ReactionOut]` and `reaction_tombstones: list[TombstoneOut]`.

2. `SyncAction` gains `"set"`. Update the comment block above it to list the fourth entity:

```python
#   reaction: set   (payload {entry_id, emoji, on} — one verb carrying the desired state, see
#                    plans/entry-reactions/strategy-entry-reactions.md)
```

3. `SyncOpIn.entity` becomes `Literal["entry", "prompt", "fact", "reaction"]`.

4. `SyncOpResult` gains `reaction: ReactionOut | None = None`, and its comment about "exactly
   one of entry/prompt/fact is set" gains the fourth — with the note that `reaction` is null on
   an applied clear that had nothing to clear.

`ReactionOut` is defined earlier in the file (phase 2) than the sync block, so no reordering is
needed; confirm before writing.

### Step 4 — Serialization

**Model:** haiku — four mechanical additions to two existing constructions, fully specified.

Modify `backend/src/evertold/api/sync.py`:

- import `ReactionOut`;
- `pull` gains `reactions=[ReactionOut.model_validate(r) for r in page.reactions]` and
  `reaction_tombstones=[TombstoneOut(id=row.id, rev=row.rev) for row in page.reaction_tombstones]`;
- `push` gains
  `reaction=(None if outcome.reaction is None else ReactionOut.model_validate(outcome.reaction))`.

### Step 5 — Tests

**Model:** haiku — full transcription from the table below; the fixtures and the push/pull
helpers already exist in the sync test modules.

Create `backend/tests/test_sync_reactions.py`.

## Tests

Fixtures: `backend/tests/conftest.py`; factories from `backend/tests/factories.py`. Reuse the
push/pull request helpers the existing sync test modules define rather than re-rolling them.

| Test name | Setup | Expected result |
|---|---|---|
| `test_pull_carries_a_reaction` | V granted on A reacts to visible entry E | The Journaler's pull returns the row in `reactions` with `label` set |
| `test_pull_carries_the_reactors_own_row` | Same, pulled **as V** | V's own reaction is in their page too |
| `test_cleared_reaction_pulls_as_a_tombstone` | React then clear, pull past the create rev | Id in `reaction_tombstones`, absent from `reactions` |
| `test_reaction_on_an_invisible_entry_is_a_tombstone` | Third party W holds a grant but E is `custom`-shared to V only; V reacts; pull as W | Id appears in `reaction_tombstones`, never in `reactions` |
| `test_revoked_grant_withdraws_reactions` | V reacts, grant revoked, V pulls from 0 | Neither the entry nor the reaction is live |
| `test_reaction_outside_reachable_journals_never_appears` | A journal the caller has no relationship with | Not in either list |
| `test_cursor_never_skips_a_reaction` | 5 entries + 5 reactions interleaved, `limit=3`, page to exhaustion | Every id arrives exactly once; `new_cursor` never passes a trimmed row |
| `test_pull_merges_four_tables_in_rev_order` | One row of each kind written in a known order | `new_cursor` equals the last returned row's rev across all four |
| `test_push_set_applies` | V pushes `{entity: reaction, action: set, payload: {entry_id, emoji, on: true}}` | `applied`; result `reaction` matches; row exists |
| `test_push_set_honours_the_client_id` | `entity_id` is a client uuid | Row has that id |
| `test_push_set_returns_the_existing_row_id` | A row already exists for the triple under a *different* id | `applied`, and `result.reaction.id` is the existing id, not the pushed one |
| `test_push_set_off_clears` | `on: false` after a set | `applied`; row tombstoned |
| `test_push_set_off_with_nothing_is_applied_with_no_row` | `on: false` first | `applied`, `reaction` null |
| `test_push_replay_is_idempotent` | The same `op_id` pushed twice | Second is `duplicate` (the `sync_op` ledger), one row, rev unchanged |
| `test_push_text_emoji_is_rejected` | `emoji: "lovely"` | `rejected`; **the rest of the batch still applies** |
| `test_push_non_bool_on_is_rejected` | `on: "false"` | `rejected`, and no reaction was added |
| `test_push_missing_entry_id_is_rejected` | payload without `entry_id` | `rejected` with a detail |
| `test_push_by_a_stranger_is_rejected` | No grant on the journal | `rejected`; no row |
| `test_push_by_the_journaler_is_rejected` | The writer pushes a reaction on their own entry | `rejected`; no row |
| `test_push_over_the_cap_is_rejected` | 13th distinct emoji | `rejected`; 12 live rows |
| `test_illegal_verb_for_reaction_is_rejected` | `action: "trash"` on a reaction | `rejected` (the `_REACTION_ACTIONS` guard), not a 500 |
| `test_set_is_illegal_for_other_entities` | `action: "set"` on an entry | `rejected` |
| `test_existing_sync_pull_unchanged` (existing modules) | — | `test_sync_pull.py`, `test_sync_push.py`, `test_sync_viewer_prompts.py` all still pass |

## Verification

```powershell
cd backend; uv run pytest tests/test_sync_reactions.py -x -q
cd backend; uv run pytest -k sync -q
cd backend; uv run pytest tests/test_visibility.py tests/test_reactions_api.py tests/test_export_visibility.py -q
cd backend; uv run ruff check src tests
cd frontend; npm run check
```

`npm run check` is in the list because `SyncPullOut` and `SyncOpResult` are mirrored by hand in
`frontend/src/lib/sync/mirror.ts` and `frontend/src/lib/sync/api.ts`; phase 4 updates those, and
this phase should end knowing exactly which type errors it left for it.
