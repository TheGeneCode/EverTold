# Plan: Viewer Experience — Phase 4: Viewer sync

## Phase Context

Phase 4 of 7. Phases 1–3 built the Viewer's server surface: read context, asking, and being
told. All three are online-only REST. This phase brings asking into the **offline** path — a
Viewer composing on a train queues through the same durable outbox a Journaler's writes use,
and the state of everything they have asked lands in their Dexie mirror so "waiting /
answered" reads with no signal.

Run this after `viewer-experience-phase-02.md` is complete and all its tests pass. (Phase 3 is
independent of this one; run order between 3 and 4 does not matter, but both must land before
phase 5.)
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`docs/ARCHITECTURE.md` §Sync's offline capability matrix already promises it: *"Viewer — read
cached entries, compose follow-up questions and custom prompts: queued in outbox."* Two things
stand in the way. `_apply_prompt_op`'s `create` branch routes to `compose_custom`, which is
`_require_journaler`-gated, so a queued Viewer ask is rejected. And `pull()` sends prompts
**Journaler-only**, so a Viewer's own question never comes back — meaning the outbox's
`duplicate` echo has nothing to return and the ask list cannot render offline.

Entries already reach Viewers correctly: `_reachable_journal_ids` includes grants and
`visible_entry_filter` partitions the page. Nothing about entry sync changes here.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The pull query to widen | `backend/src/evertold/sync/service.py::pull` (L74, the `prompt_rows` block at L105) |
| The prompt-echo guard to widen | `backend/src/evertold/sync/service.py::_visible_prompt_or_none` (L370) |
| The create-op dispatch to redirect | `backend/src/evertold/sync/service.py::_apply_prompt_op` (L386) |
| The one compose door (phase 2) | `backend/src/evertold/prompts/service.py::compose_question` |
| Client outbox + engine | `frontend/src/lib/sync/outbox.ts::enqueue`, `frontend/src/lib/sync/engine.ts::engine.syncNow` |
| Client mirror write | `frontend/src/lib/sync/mirror.ts::putPrompt`, `::applyPull` |
| Dexie schema (currently at `version(3)`) | `frontend/src/lib/sync/db.ts:87-105` |
| The compose shape to mirror | `frontend/src/lib/sync/prompts.ts::composePrompt` (L80) |
| Sync test conventions | `backend/tests/test_sync_prompts.py`, `backend/tests/test_sync_conventions.py`, `frontend/src/lib/sync/test-helpers.ts` |

## Approach

**Server:** widen the prompt half of `pull()` from "journals I write" to "journals I write, OR
questions I asked". A Viewer therefore mirrors exactly their own asks and nothing else — not
the pile, not its ordering, not what was skipped or snoozed. `_visible_prompt_or_none` gets the
same widening, so a `duplicate` echo returns the asker's own row rather than silently nothing.
`_apply_prompt_op`'s `create` branch swaps `compose_custom` for phase 2's `compose_question`,
which admits journaler and grant-holder alike and derives `source` from `about_entry_id` — so
the offline path and the REST path cannot drift.

This is a **deliberate change to a documented invariant.** `docs/ARCHITECTURE.md` currently
says "Prompts pull **Journaler-only** (no Viewer ever sees a prompt row)". Phase 7 of this
strategy edits that line; this phase's job is to make the code true, and to add the test that
pins the *new* boundary (a Viewer must still never see a prompt they did not author).

**Client:** Dexie moves to `version(4)`, adding a `journals` store (the feed and the switcher
need journal titles and journaler names offline) and an `author_person_id` index on `prompts`.
Both are additive stores/indexes, so no upgrade function is needed — same reasoning the file's
existing `version(2)`/`version(3)` comments give. `askQuestion` in `sync/prompts.ts` is the
Viewer twin of `composePrompt`: optimistic mirror write, then an outbox `create` op carrying
`about_entry_id`.

## Implementation Steps

### Step 1 — Widen the pull's prompt partition
**Model:** opus — this changes who receives which rows; getting the `or_` wrong is a leak, and getting the join wrong silently sends nothing.

`backend/src/evertold/sync/service.py`, in `pull()`, replace the `prompt_rows` query:

```python
    prompt_rows = list(
        session.execute(
            sa.select(Prompt)
            .join(Journal, Journal.id == Prompt.journal_id)
            .where(
                Prompt.rev > cursor,
                sa.or_(
                    Journal.journaler_person_id == person_id,
                    Prompt.author_person_id == person_id,
                ),
            )
            .order_by(Prompt.rev)
            .limit(limit + 1)
        ).scalars()
    )
```

and update `pull()`'s docstring paragraph about prompts to read:

```
    Prompts pull **Journaler-or-author**: a Journaler mirrors every prompt in journals they
    write, and anybody else mirrors exactly the questions they themselves asked — never the
    pile, its ordering, or what was skipped. That widening (phase 8) is what lets a Viewer see
    "waiting / answered" with no signal; a Viewer still never receives a prompt row they did
    not author. Facts stay Journaler-only. The only partition for either is retirement: a live
    row is `deleted_at is None`, a retired one is a tombstone, even for the Journaler who owns
    it.
```

### Step 2 — Widen the prompt echo guard
**Model:** sonnet — a small, fully specified change with a named test (`test_viewer_replay_echoes_their_own_ask`).

Same file, `_visible_prompt_or_none`:

```python
def _visible_prompt_or_none(session: Session, person_id: str, prompt_id: str) -> Prompt | None:
    """The caller's own view of a prompt, or nothing — the prompt half of `_visible_or_none`.

    "Visible" means what `pull` means by it: this journal's Journaler, **or** the person who
    asked the question. A Viewer replaying their own `create` op must get their row back (that
    is what makes a `duplicate` result useful), while a Viewer replaying somebody else's prompt
    id must still get nothing rather than a leak.
    """
    prompt = session.get(Prompt, prompt_id)
    if prompt is None:
        return None
    if prompt.author_person_id == person_id:
        return prompt
    try:
        service._require_journaler(session, person_id, prompt.journal_id)
    except (service.NotFoundError, service.ForbiddenError):
        return None
    return prompt
```

### Step 3 — Route the create op through the one compose door
**Model:** opus — the payload is free-form JSON; an unvalidated `about_entry_id` reaching the service as a non-string is a 500 that takes the whole push down.

Same file, in `_apply_prompt_op`'s `create` branch, replace the `compose_custom` call:

```python
        journal_id = op.payload.get("journal_id")
        text = op.payload.get("text")
        about_entry_id = op.payload.get("about_entry_id")
        if not isinstance(journal_id, str) or not isinstance(text, str):
            return OpOutcome("rejected", detail="We couldn't read that question.")
        if about_entry_id is not None and not isinstance(about_entry_id, str):
            return OpOutcome("rejected", detail="We couldn't read that question.")
        # One door for every self-composed question, REST and outbox alike (phase 8): the guard
        # admits Journaler and grant-holder, and `source` is derived from `about_entry_id`
        # rather than trusted from the payload. `compose_custom` stays the Steward's path,
        # where the author is somebody other than the caller.
        prompt = prompts_service.compose_question(
            session,
            person_id,
            journal_id,
            text=text,
            about_entry_id=about_entry_id,
            prompt_id=op.entity_id,
        )
        return OpOutcome("applied", prompt=prompt)
```

Leave `_PROMPT_ACTIONS` unchanged: a Viewer may only `create`. `skip`/`snooze`/`reorder`/
`answer`/`retire` all route through `_require_prompt` → `_require_journaler`, which already
rejects a Viewer with `NotFoundError` → `rejected`. Add a one-line comment above
`_PROMPT_ACTIONS` recording that this is why the set does not need a per-role split.

### Step 4 — Dexie version 4
**Model:** sonnet — additive stores need no upgrade function, but the store/index strings must be exact or queries silently fall back to full scans.

`frontend/src/lib/sync/db.ts`:

- Add the mirrored-journal row type next to `MirrorEntry`/`MirrorPrompt`/`MirrorFact`:
  ```ts
  /**
   * A mirrored journal. Unlike the other three this carries no `is_deleted` twin: journals are
   * never soft-deleted in v1, and they do not sync through `pull` — the boot path writes them
   * from `GET /api/journals` so the feed and the journal switcher have titles and names to
   * render with no signal.
   */
  export interface MirrorJournal extends Journal {}
  ```
  importing `Journal` from `$lib/api/journals`.
- Add `journals!: Table<MirrorJournal, string>;` to `EvertoldDb`.
- Add the version:
  ```ts
  		// Additive store plus one additive index, same reasoning as version(2) and version(3):
  		// no upgrade function, earlier versions left untouched. `prompts.author_person_id` is
  		// what makes "questions I asked" an index lookup rather than a full-table scan once a
  		// Viewer's mirror holds their own asks (phase 8 widened `pull`).
  		this.version(4).stores({
  			journals: 'id, journaler_person_id',
  			prompts: 'id, journal_id, state, is_deleted, offered_at, position, author_person_id'
  		});
  ```
- Add `toMirrorJournal(journal: Journal): MirrorJournal` returning `{ ...journal }`, for
  symmetry with the other three converters.

### Step 5 — Mirror helpers
**Model:** sonnet — three small query functions modelled directly on `pilePrompts`/`listMirrorFacts`.

`frontend/src/lib/sync/mirror.ts`:

```ts
/**
 * Cache the journals this person can reach. Not part of `applyPull` — journals carry no `rev`
 * and are not a synced entity — so the boot path refreshes them from `GET /api/journals` and
 * the feed renders from whatever was last seen when there is no signal.
 */
export async function putJournals(db: EvertoldDb, journals: Journal[]): Promise<void> {
	await db.journals.bulkPut(journals.map(toMirrorJournal));
}

export function listMirrorJournals(db: EvertoldDb): Promise<MirrorJournal[]> {
	return db.journals.orderBy('id').toArray();
}

/**
 * Questions this person asked, newest first. Live rows only — a retired question is
 * tombstoned out of the mirror by `applyPull`, so nothing extra to filter but the soft-delete
 * flag and the hidden fan-out parents.
 */
export async function myAsks(db: EvertoldDb, personId: string): Promise<MirrorPrompt[]> {
	const rows = await db.prompts.where('author_person_id').equals(personId).toArray();
	return rows
		.filter((row) => row.is_deleted === 0 && row.state !== 'template')
		.sort((a, b) => b.created_at.localeCompare(a.created_at));
}
```

Note in a comment on `wipeMirror` that `db.journals` is cleared alongside the rest, and add
`await db.journals.clear();` inside its transaction (adding `db.journals` to the transaction's
store list). A stale journal cache surviving a sign-out would name somebody else's journal on
the next person's feed.

### Step 6 — The Viewer ask write
**Model:** opus — an optimistic mirror row whose shape disagrees with what the server later returns is how a duplicate question appears in a list; the field-by-field literal has to match `PromptOut` exactly.

`frontend/src/lib/sync/prompts.ts`, after `composePrompt`:

```ts
/**
 * Ask a question — free-standing, or a follow-up about one entry.
 *
 * The Viewer twin of `composePrompt`, and deliberately a separate function rather than an
 * optional argument on it: `composePrompt` computes a pile position from the *journal's* pile,
 * which a Viewer does not mirror. A Viewer's optimistic row therefore carries `position: 0`
 * and lets the server's authoritative value arrive with the push ack — the position only
 * matters to the Journaler's ordering, and the asker never renders it.
 *
 * `source` is derived here exactly as the server derives it, so the optimistic row and the
 * row that comes back agree about what kind of question this is.
 */
export async function askQuestion(
	journalId: string,
	personId: string,
	text: string,
	aboutEntryId: string | null = null
): Promise<MirrorPrompt> {
	const nowIso = new Date().toISOString();
	const created: MirrorPrompt = {
		id: uuidv7(),
		journal_id: journalId,
		source: aboutEntryId === null ? 'custom' : 'followup',
		template_text: text,
		// No local render: a Viewer cannot read life facts, so the finished sentence is the
		// server's to produce. The push ack overwrites this with the rendered text.
		rendered_text: text,
		category: null,
		state: 'pile',
		snooze_until: null,
		offered_at: null,
		position: 0,
		about_entry_id: aboutEntryId,
		reservoir_prompt_id: null,
		parent_prompt_id: null,
		source_fact_id: null,
		author_person_id: personId,
		author_display_name: null,
		render_context: {},
		created_at: nowIso,
		updated_at: nowIso,
		deleted_at: null,
		rev: 0,
		is_deleted: 0
	};
	await putPrompt(db, created);
	await enqueue(db, {
		entity: 'prompt',
		entity_id: created.id,
		action: 'create',
		payload: { journal_id: journalId, text, about_entry_id: aboutEntryId }
	});
	void engine.syncNow();
	return created;
}
```

## Tests

### Backend — new file `backend/tests/test_sync_viewer_prompts.py`

| Test name | Setup | Expected result |
|---|---|---|
| `test_viewer_create_op_applies` | Ruth pushes `{entity: "prompt", action: "create", entity_id: <uuid>, payload: {journal_id, text}}` | `applied`; a `custom` prompt authored by Ruth lands in Mary's pile |
| `test_viewer_followup_op_applies` | Same with `about_entry_id` = a visible entry | `applied`; `source == "followup"`, `about_entry_id` set |
| `test_viewer_followup_op_on_an_invisible_entry_is_rejected` | `about_entry_id` = a private entry | `rejected` (not a 500, not a conflict); no prompt row |
| `test_non_string_about_entry_id_is_rejected` | `about_entry_id: 42` | `rejected`; the ops after it in the same push still apply |
| `test_stranger_create_op_is_rejected` | Eve, no grant | `rejected`; no row |
| `test_viewer_cannot_skip_or_retire` | Ruth pushes `skip` on a prompt in Mary's journal | `rejected` |
| `test_viewer_pull_returns_only_their_own_asks` | Mary's pile has a reservoir prompt, one of her own custom prompts, and Ruth's ask | Ruth's pull `prompts` contains **exactly** her own ask; Mary's contains all three |
| `test_viewer_pull_excludes_another_viewers_ask` | Eve also holds a grant and asked something | Ruth's pull contains Eve's ask? **No** — assert absent |
| `test_journaler_pull_is_unchanged` | Mary pulls from cursor 0 | Same prompt ids as before the widening (guard against an accidental `or_` that drops rows) |
| `test_viewer_replay_echoes_their_own_ask` | Ruth pushes the same `op_id` twice | second is `duplicate` **with the prompt echoed**, not `duplicate` with `prompt: null` |
| `test_viewer_replay_of_someone_elses_prompt_id_leaks_nothing` | Ruth pushes a `create` whose `entity_id` is an existing prompt id in a journal she cannot write | `rejected` with generic copy; the response carries no prompt |
| `test_retired_viewer_ask_tombstones_to_its_author` | Mary retires Ruth's question | Ruth's next pull carries it in `prompt_tombstones`, not in `prompts` |
| `test_cursor_does_not_skew_across_tables` | Interleaved entry/prompt/fact writes, `limit=2`, paged to exhaustion | Every row is seen exactly once (extend the existing convention test rather than restating it) |

### Frontend — Vitest

New file `frontend/src/lib/sync/viewerAsks.test.ts` (uses `frontend/src/lib/sync/test-helpers.ts`
and the named-instance Dexie pattern from `mirror.test.ts`):

| Test name | Setup | Expected result |
|---|---|---|
| `askQuestion writes an optimistic custom prompt` | `askQuestion('j1', 'p1', 'Why?')` | mirror row with `source: 'custom'`, `about_entry_id: null`, `author_person_id: 'p1'` |
| `askQuestion derives followup from aboutEntryId` | `askQuestion('j1', 'p1', 'Why?', 'e1')` | `source: 'followup'`, `about_entry_id: 'e1'` |
| `askQuestion enqueues one create op carrying about_entry_id` | as above | exactly one outbox row, `action: 'create'`, payload has all three keys |
| `askQuestion does not coalesce two distinct questions` | two calls | two outbox rows with different `entity_id` (the compound index coalesces per entity_id, so this guards the id minting) |
| `myAsks returns only this person's live questions` | mirror holds Ruth's, Eve's, a template parent, and a soft-deleted one | only Ruth's live non-template rows, newest first |
| `myAsks uses the author index after the v4 upgrade` | open a `version(3)`-shaped DB, then the app class | opens without an `UpgradeError`; `myAsks` returns rows |
| `wipeMirror clears cached journals` | `putJournals` then `wipeMirror` | `listMirrorJournals` → `[]` |

## Verification

```bash
cd backend && uv run pytest tests/test_sync_viewer_prompts.py -x -q
cd backend && uv run pytest -n auto          # pull() and _apply_prompt_op are load-bearing everywhere
cd backend && uv run ruff check src tests

cd frontend && npm run test:unit -- --run
cd frontend && npm run check && npm run lint && npm run build
```

Manual smoke: in the browser devtools Application → IndexedDB, confirm the `evertold` database
reports **version 4** with a `journals` object store, and that opening the app with an existing
v3 database does not throw.
