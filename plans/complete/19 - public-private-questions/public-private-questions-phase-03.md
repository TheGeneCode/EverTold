## Notes for future plans

- **Dexie `.stores()` replaces a table's whole index list per version — it is not additive.**
  Phase 2's own plan text for the `prompts` version(7) schema accidentally dropped the
  pre-existing `author_person_id` index (added in version(4), still read by `mirror.ts::myAsks`)
  while adding the new `visibility` indexes. This did not surface in `svelte-check` or in most
  tests — only a real end-to-end test that exercised `myAsks` through a mounted page caught it,
  as a `DexieError SchemaError: KeyPath author_person_id ... is not indexed` at runtime. Any
  future `frontend/src/lib/sync/db.ts` version bump on a table that already carries indexes must
  copy forward every existing index string it still needs, not just list the new ones.
- Adding a required field to a wire type (`Prompt`/`MirrorPrompt`) breaks every existing call
  site in the frontend that builds one as an object literal — `npm run check` finds them all,
  but expect to touch call sites the plan itself didn't mention (phase 2 had to add
  `visibility: 'private'` to `composePrompt`'s optimistic row, which wasn't in that plan's
  steps).

# Plan: Public and Private Questions — Phase 3: The answer's audience

## Phase Context

Phase 3 of 5. Phase 1 gave `Prompt` a `visibility` column; phase 2 put the choice in the asker's
hands on both Viewer composers. A question can now be marked private — but answering one still
publishes into the journal's usual share, with nothing on screen saying so.

This phase is the safety half of the feature, and it must land before phase 4 opens the
visibility loop. Answering a private question defaults the entry to that one asker, the composer
says so in plain words as the Journaler writes, and the existing `VisibilityOverride` control sits
right beside it as the one obvious way to widen — because the elder who wrote the memory is the
one person entitled to decide who keeps it.

Run this after `public-private-questions-phase-02.md` is complete and all its tests pass. Read
`plans/public-private-questions/strategy-public-private-questions.md` for the decisions this
phase implements. Sized for one `/implement-plan` session; if a limit interrupts the run, just
re-run `/implement-plan` — it resumes from its checkpoint file.

## Context

`journals/service.py::create_entry` takes `visibility: Visibility = Visibility.standing` and
writes no `EntryShare` rows. The Journaler reaches it from `/write?prompt={id}` via
`EntryEditor.svelte`, which calls `createEntry(journalId, { body, answered_prompt_id })` — the
client mints the row offline and pushes `payload: {journal_id, ...draft}`, so when the writer has
not touched the visibility control, `visibility` is simply absent from that payload. That absence
is the hook this phase uses.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The entry create the derivation hangs off | `backend/src/evertold/journals/service.py::create_entry` (line ~190) |
| How `EntryShare` rows are written | `backend/src/evertold/journals/service.py::set_visibility` (line ~338) |
| REST create schema | `backend/src/evertold/api/schemas.py::EntryCreate` (line ~490) |
| Sync create payload mapping | `backend/src/evertold/sync/service.py` `_CREATE_FIELDS` / `_ENUM_FIELDS` (line ~236) |
| The client's optimistic create | `frontend/src/lib/sync/entries.ts::createEntry` (line ~44) |
| Editor that calls it | `frontend/src/lib/components/EntryEditor.svelte` (line ~71) |
| The save screen and the widen control | `frontend/src/lib/components/SaveBar.svelte`, `frontend/src/lib/components/VisibilityOverride.svelte` |
| Pure "which sentence applies" precedent | `frontend/src/lib/journaler/entryDisplay.ts::confirmationFor` |
| Journaler pile display helpers | `frontend/src/lib/journaler/promptDisplay.ts` |

## Approach

`create_entry` gains a `visibility: Visibility | None = None` sentinel. When it is `None` **and**
`answered_prompt_id` names a private prompt authored by somebody other than this journal's
Journaler, the entry is created `custom` with a single `EntryShare(person_id=<the asker>)`; in
every other case it falls back to `Visibility.standing`, exactly as today. Deriving on the server
means the REST path, the sync push path and a replayed outbox op all get the rule from one
implementation.

The rule itself lives in a new `journals/answer_audience.py` so it can be read and tested as one
sentence rather than as a branch buried inside a 60-line constructor. The client derives the same
answer *for display only* from the mirrored prompt, so the composer's sentence is right from the
first keystroke and right offline; the server remains the authority on what is actually written.

## Implementation Steps

**Model profile:** 2 opus · 4 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

### Step 1 — The rule, as its own module

**Model:** sonnet — a new single-purpose module with a fully specified signature.

Create `backend/src/evertold/journals/answer_audience.py`:

```python
"""What a question implies about the audience of the entry that answers it."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from evertold.models import Journal, Prompt, PromptVisibility, Visibility


@dataclass(frozen=True)
class AnswerAudience:
    """The visibility an answering entry starts at, and who it is shared with."""

    visibility: Visibility
    share_person_ids: tuple[str, ...]


#: What an entry that answers nothing in particular starts at: the journal's usual share.
STANDING = AnswerAudience(visibility=Visibility.standing, share_person_ids=())


def audience_for_answer(session: Session, answered_prompt_id: str | None) -> AnswerAudience:
    """The starting audience for an entry answering `answered_prompt_id`.

    A **private** question asked by somebody other than this journal's own Journaler narrows the
    answer to that one asker: `custom`, shared with them alone. Everything else — a public
    question, a reservoir draw, a question the Journaler wrote themselves, a Steward's
    `compose_custom`, or no question at all — starts `standing`, which is exactly today's
    behaviour.

    This is a *starting* audience, never a locked one. `SaveBar.svelte` states it in plain words
    on the composer and mounts `VisibilityOverride.svelte` beside it, because the elder who wrote
    the memory is the one person entitled to decide who keeps it (UX-PRINCIPLES 3, 13).

    The asker-is-the-journaler check is not defensive noise: `give_journal` means one person can
    hold both roles, and narrowing an entry to its own writer would produce a memory nobody can
    read — a share row pointing at the person the `is_journaler` branch already covers.
    """
    if answered_prompt_id is None:
        return STANDING
    prompt = session.get(Prompt, answered_prompt_id)
    if prompt is None or prompt.visibility is not PromptVisibility.private:
        return STANDING
    author_id = prompt.author_person_id
    if author_id is None:
        return STANDING
    journal = session.get(Journal, prompt.journal_id)
    if journal is None or journal.journaler_person_id == author_id:
        return STANDING
    return AnswerAudience(visibility=Visibility.custom, share_person_ids=(author_id,))
```

### Step 2 — `create_entry` applies it

**Model:** opus — this is the entry write path and a visibility decision; getting the sentinel or
the flush order wrong silently publishes a private answer to the whole family.

This step is self-contained; everything it needs is named here.

File: `backend/src/evertold/journals/service.py`, function `create_entry` (line ~190).

Change the signature's visibility parameter from
`visibility: Visibility = Visibility.standing` to `visibility: Visibility | None = None`.

Immediately after the existing `answered_prompt` resolution block (the one that raises
`InvalidShareTargetError` for a cross-journal prompt and `ConflictStateError` for a trashed one)
and **before** the `entry = Entry(...)` construction, insert:

```python
    # `None` means "the writer did not choose", which is the common case: the client omits the
    # key entirely when the visibility control was never touched. An *explicit* value always
    # wins — a writer who picked private before the first save must not be widened by a
    # question they happen to be answering.
    audience = (
        answer_audience.audience_for_answer(session, answered_prompt_id)
        if visibility is None
        else answer_audience.AnswerAudience(visibility=visibility, share_person_ids=())
    )
```

with `from evertold.journals import answer_audience` added to the module's imports.

Pass `visibility=audience.visibility` into the `Entry(...)` construction in place of the current
`visibility=visibility`.

After `session.add(entry)` and **before** the existing `if answered_prompt is not None:` block,
insert:

```python
    if audience.share_person_ids:
        # `session.flush()` first: `EntryShare.entry_id` is a real FK, and a client-minted id is
        # not yet a row until the entry is flushed. Same flush-before-dependent-write ordering
        # `create_journal_with_starter_audience` uses.
        session.flush()
        session.add_all(
            [
                EntryShare(entry_id=entry.id, person_id=person)
                for person in audience.share_person_ids
            ]
        )
```

`EntryShare` is already imported in this module by `set_visibility`; confirm rather than
re-import.

Extend the docstring with a fourth paragraph:

> `visibility=None` means the writer did not choose, and the audience is then derived from the
> question being answered (`journals/answer_audience.py`): an answer to a **private** question
> from a family member starts shared with that one person, not with the journal's usual share.
> An explicit `visibility` always wins. The narrowing is a starting point the writer can widen
> from the composer — `SaveBar.svelte` says so in plain words and mounts `VisibilityOverride`
> beside it.

Do **not** touch `set_visibility`: once the writer uses the control, their choice is the whole
answer and nothing re-derives.

Do **not** move `notifications.record_answer` into `create_entry`. The existing comment at the
end of the function explains why (an entry is born a draft only its writer can read); a narrowed
draft is no different.

### Step 3 — The wire accepts "not chosen"

**Model:** opus — the sync payload is a free-form dict, and this is exactly the surface where an
explicit `null` reaching flush becomes a 500 rather than a validation error.

This step is self-contained.

**File `backend/src/evertold/api/schemas.py`**, `class EntryCreate` (line ~490): change

```python
    visibility: Visibility = Visibility.standing
```

to

```python
    # `None` means "the writer did not choose", not "no visibility". `create_entry` then derives
    # the audience from the question being answered; see journals/answer_audience.py. Kept
    # optional rather than defaulted so an old client that never sends the key behaves the same
    # as a new one that omits it.
    visibility: Visibility | None = None
```

**File `backend/src/evertold/api/entries.py`**, `create_entry` route (line ~21): no change —
`visibility=payload.visibility` now forwards `None` correctly.

**File `backend/src/evertold/sync/service.py`**: `visibility` is already in `_CREATE_FIELDS` and
in `_ENUM_FIELDS`. Verify the coercion helper that walks `_ENUM_FIELDS` treats an **absent** key
as absent (so `create_entry` receives its `None` default) and treats an **explicit `null`** as
absent too rather than passing `None` through as a value — the two must behave identically,
because a client that sends `"visibility": null` means the same thing as one that omits it. If
the current helper would pass an explicit `null` into the enum coercion and raise, add
`visibility` handling that drops a null key before coercion, and add the reasoning as a comment
next to `_NON_NULLABLE` (which exists for the mirror-image problem on genuinely NOT NULL columns).

Confirm by reading the coercion code rather than assuming; the fix, if needed, is one line.

### Step 4 — The client derives the same sentence

**Model:** sonnet — a new pure module following `entryDisplay.ts`, with a named unit test.

Create `frontend/src/lib/journaler/answerAudience.ts`:

```ts
import type { Visibility } from '$lib/api/entries';
import type { Prompt } from '$lib/api/prompts';
import { strings } from '$lib/strings';

/**
 * What the composer should say about who will read this answer, and what it should start at.
 *
 * The *server* is the authority — `journals/answer_audience.py` derives the real audience on
 * create, and this module never decides anything the server does not. It exists so the sentence
 * on screen is right from the first keystroke and right with no signal, which is the only way an
 * elder can be told before they write rather than after they save.
 */

export interface AnswerAudience {
	/** What `createEntry` should seed, or null to leave the choice to the server's default. */
	visibility: Visibility | null;
	/** The plain sentence above the save button, or null when there is nothing unusual to say. */
	notice: string | null;
}

export const OPEN: AnswerAudience = { visibility: null, notice: null };

/**
 * `prompt` is the mirrored question being answered, or null when this entry answers nothing.
 * `journalerPersonId` is who owns this journal — a question somebody asked of *themselves*
 * narrows nothing, because the writer is already the audience.
 */
export function answerAudienceFor(
	prompt: Prompt | null,
	journalerPersonId: string | null
): AnswerAudience {
	if (prompt === null || prompt.visibility !== 'private') return OPEN;
	if (prompt.author_person_id === null) return OPEN;
	if (prompt.author_person_id === journalerPersonId) return OPEN;
	return {
		visibility: 'custom',
		notice: strings.publish.answerPrivateNotice(
			prompt.author_display_name ?? strings.publish.answerPrivateSomebody
		)
	};
}
```

Add to `strings.ts`'s `publish:` block:

```ts
		// Said on the composer *before* the writer saves, never after. It names the asker and it
		// names the consequence; the widen control is directly underneath it, which is the one
		// obvious way to change the answer (UX-PRINCIPLES 3, 13 — never a modal, never Settings).
		answerPrivateNotice: (name: string) =>
			`${name} asked this just between the two of you, so your answer will go to ${name} alone. You can share it with everyone below.`,
		answerPrivateSomebody: 'the person who asked',
```

### Step 5 — The editor seeds it and the save screen says it

**Model:** sonnet — two component edits with the derived value threaded through existing props.

In `frontend/src/lib/components/EntryEditor.svelte`:

- It already resolves `answeredPromptId` and `promptText` (passed in from
  `(journaler)/write/+page.svelte`). Add a `promptVisibility` and `promptAuthor` path: the write
  page already calls `getPrompt(id)` to read `rendered_text`, so widen that call's result into a
  `answeredPrompt = $state<MirrorPrompt | null>(null)` passed down as a prop instead of just the
  text. Keep `promptText` as a derived `answeredPrompt?.rendered_text ?? null` so no existing
  consumer of that prop changes.
- Compute `const audience = $derived(answerAudienceFor(answeredPrompt, journalerPersonId))`, where
  `journalerPersonId` comes from `readAuth(db)` (the editor already has a session read available
  through `$lib/sync/session`; if not, add one alongside the existing `ownJournalId()` call in the
  write page and pass it as a prop).
- At line ~71, seed the create:
  `creating = createEntry(journalId, { body: value.body, answered_prompt_id: answeredPromptId,
  ...(audience.visibility !== null ? { visibility: audience.visibility } : {}) })`.
  The spread is deliberate: when the answer is open, the key must be **absent** from the payload,
  not `null`, so the server's own derivation runs.
- Pass `notice={audience.notice}` down to `<SaveBar />`.

In `frontend/src/lib/components/SaveBar.svelte`:

- Add `notice: string | null` to the props (defaulting `null`).
- Render it immediately **above** the `{#if overridable}` `<VisibilityOverride />` block:

```svelte
	{#if notice}
		<!-- Above the widen control, not below it: the sentence explains what the control is
			 there to change. Plain text, no dialog (UX-PRINCIPLES 13). -->
		<p class="mt-6 text-lg leading-relaxed text-neutral-800" data-testid="answer-audience-notice">
			{notice}
		</p>
	{/if}
```

The one thing this must not do is gate the primary Save button on acknowledging the notice: §7
allows one primary action per screen and it is still Save.

Note: when the entry is created `custom` server-side, the *local* mirror row also says `custom`
(the seed above), so `confirmationFor` renders `strings.publish.confirmCustom(...)` after the
save — the generic "only the people I pick" phrasing, which is already correct here.

### Step 6 — The pile says which questions are private

**Model:** sonnet — a small pure helper plus one page edit, following `promptStatusNote`.

In `frontend/src/lib/journaler/promptDisplay.ts`, add:

```ts
/**
 * A note under a waiting question saying it was asked in confidence, or none.
 *
 * Only for a question somebody else asked privately — a reservoir draw and the writer's own
 * question have no second party to be private from. This is what stops "just between you and
 * Ruth" being a surprise the writer only meets on the composer.
 */
export function promptPrivacyNote(prompt: Prompt): string | null {
	if (prompt.visibility !== 'private') return null;
	if (prompt.author_display_name === null) return null;
	return strings.prompts.askedPrivately(prompt.author_display_name);
}
```

with `strings.prompts.askedPrivately: (name: string) => \`Just between you and ${name}\`` added
to the `prompts:` block.

In `frontend/src/routes/(journaler)/questions/+page.svelte`, render it inside each `{#each
questions as question}` item, in the same place `promptStatusNote(question)` is rendered, with
`data-testid="question-privacy-note"`.

### Step 7 — Tests

**Model:** haiku — bodies transcribed from the Tests table, verified by pytest / Vitest.

Create `backend/tests/test_answer_audience.py` and
`frontend/src/lib/journaler/answerAudience.test.ts`; extend
`frontend/src/lib/journaler/promptDisplay` coverage and the existing SaveBar/EntryEditor component
tests per the Tests table.

## Tests

Shared fixtures: `backend/tests/conftest.py` (`client`, `app_db`, `db_session`);
`frontend/src/lib/components/test-setup.ts`; `frontend/src/lib/sync/test-helpers.ts`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_answer_to_private_question_is_shared_with_asker` | Viewer asks privately; Journaler POSTs an entry with that `answered_prompt_id` and no `visibility` | Entry is `custom`; exactly one `EntryShare` row, `person_id` = the asker, `audience_id` null |
| `test_answer_to_public_question_is_standing` | Same but the ask was public | Entry is `standing`; no `EntryShare` rows |
| `test_answer_to_reservoir_draw_is_standing` | Journaler answers a drawn question | `standing`; no shares |
| `test_answer_to_own_question_is_standing` | Journaler composes a question themselves (author = journaler), marks it private via a direct row write, then answers it | `standing`; no shares — narrowing to the writer would produce a memory nobody can read |
| `test_explicit_visibility_wins_over_derivation` | Viewer asks privately; Journaler creates the answer with an explicit `"visibility": "private"` | Entry is `private`; no `EntryShare` rows; the derivation did not run |
| `test_explicit_standing_wins_over_derivation` | Same, with explicit `"standing"` | Entry is `standing`; no shares |
| `test_sync_create_without_visibility_derives` | Journaler pushes an entry `create` op whose payload omits `visibility`, answering a private ask | Applied; entry is `custom` shared with the asker |
| `test_sync_create_with_explicit_null_derives` | Same, payload `{"visibility": null}` | Applied, identical to the omitted case — no 500, no IntegrityError |
| `test_asker_can_read_the_narrowed_answer` | The narrowed answer is published; asker GETs it | 200 — `visible_entry_filter`'s `shared_directly` leg admits them |
| `test_other_viewer_cannot_read_the_narrowed_answer` | A second Viewer with a grant and default-audience membership GETs it | 404 |
| `answerAudienceFor narrows for a private question from somebody else` | `answerAudienceFor(makePrompt({ visibility: 'private', author_person_id: 'p2', author_display_name: 'Ruth' }), 'p1')` | `visibility === 'custom'`; `notice` contains `'Ruth'` |
| `answerAudienceFor is open for a public question` | Same with `visibility: 'public'` | `OPEN` — `visibility` null, `notice` null |
| `answerAudienceFor is open when the asker is the journaler` | `author_person_id === journalerPersonId` | `OPEN` |
| `answerAudienceFor is open when no prompt is being answered` | `answerAudienceFor(null, 'p1')` | `OPEN` |
| `answerAudienceFor falls back when no name reached us` | private prompt, `author_display_name: null` | `notice` contains `strings.publish.answerPrivateSomebody`, not `'null'` |
| `the composer shows the notice above the widen control` | Mount `EntryEditor` with a private answered prompt | `[data-testid="answer-audience-notice"]` precedes `[data-testid="visibility-toggle"]` in the DOM |
| `the composer shows no notice for a public question` | Same with a public prompt | No `answer-audience-notice` node |
| `createEntry omits visibility when the answer is open` | Mount with a public answered prompt, type, let autosave fire | `createEntry` called with a draft object having no `visibility` key at all |
| `the pile marks a privately-asked question` | Mount `/questions` with one private and one public mirrored prompt | Exactly one `[data-testid="question-privacy-note"]`, naming the asker |

## Verification

```powershell
cd backend; uv run pytest tests/test_answer_audience.py tests/test_entry_api.py tests/test_sync_api.py -x -q
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
cd frontend; npm run test:unit
cd frontend; npm run check; npm run lint
```

Manual smoke test: as a Viewer ask a private question; as the Journaler open Questions (the note
reads "Just between you and …"), tap through to write, and confirm the composer's sentence names
the asker and sits directly above the visibility control. Save without touching the control, then
confirm from a second Viewer's session that the answer is not in their feed.
