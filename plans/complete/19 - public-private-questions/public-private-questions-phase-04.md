## Notes for future plans

- **`Prompt` gained a wire field: `author_is_steward: bool`** (backend `Prompt.author_is_steward`
  property + `PromptOut` field; frontend `Prompt.author_is_steward`). It is a plain, non-indexed
  data field — no Dexie `.stores()` version bump was needed, unlike the `visibility` column phase
  2 added. Any query this phase adds that selects/returns prompt rows should carry it through
  the same way `author_display_name` already does; nothing needs to *index* on it.
- **A Steward's `compose_custom` question is always `private`** (the column default;
  `compose_custom` never overrides it) and is now exempted from the answer-narrowing rule in
  `journals/answer_audience.py` / `answerAudience.ts` via `author_is_steward`. It should almost
  certainly stay `private` here too — a Steward composing a question for the Journaler is
  administrative, not something meant to widen into the family's shared feed the way a Viewer's
  own `public` ask does.
- **The client always sends an explicit `visibility` whenever its own prediction
  (`answerAudienceFor`) says the answer narrows** — it only omits the key for the open case. That
  asymmetry is *why* phase 3 shipped a real bug (QA-caught): the server-side derivation
  (`audience_for_answer`) was fixed in isolation first, but the client's explicit override still
  won and silently defeated it until the client's own prediction was fixed to match. Any future
  change to the narrowing rule on one side must land on both sides in the same change, verified
  end-to-end (not just via the pure-function unit tests, which only exercise the pieces in
  isolation) — a real "answer this prompt" flow through `EntryEditor`, not just `create_entry`
  called directly.

# Plan: Public and Private Questions — Phase 4: A public question reaches the family

## Phase Context

Phase 4 of 5. Phases 1–3 established the column, the asker's choice on both Viewer composers, and
the narrowed default for the answering entry. Everything so far is safe but invisible: a question
marked `public` still reaches nobody but its author and the Journaler, because `sync/service.py`'s
prompt arm has not changed.

This phase widens that arm — the one change in the feature that moves somebody else's words onto
a third person's device — and gives prompts the same visibility-partition-and-tombstone treatment
the reaction arm already has, so a question withdraws from a mirror the moment it stops being
readable.

Run this after `public-private-questions-phase-03.md` is complete and all its tests pass. Read
`plans/public-private-questions/strategy-public-private-questions.md` for the decisions this
phase implements — in particular why a question's visibility is immutable, which is what makes
the narrow arm below correct. Sized for one `/implement-plan` session; if a limit interrupts the
run, just re-run `/implement-plan` — it resumes from its checkpoint file.

## Context

Today's arm is `Journal.journaler_person_id == person_id OR Prompt.author_person_id == person_id`,
and prompts are partitioned only on `deleted_at`. Entries and reactions are already partitioned by
`visible_entry_filter` with a tombstone for the losing side; prompts are the one synced table that
never was, because until now no prompt could ever stop being visible to somebody who had it.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The pull sweep, arm by arm | `backend/src/evertold/sync/service.py::pull` (query block ~line 115, partition block ~line 175) |
| Journals the caller writes or holds a grant on | `backend/src/evertold/sync/service.py::_reachable_journal_ids` (line 40) |
| The one visibility predicate | `backend/src/evertold/journals/visibility.py::visible_entry_filter` |
| Tombstone shape | `backend/src/evertold/sync/service.py::Tombstone` (line ~54) |
| The precedent to copy exactly | The reaction arm — `reaction_rows` query and `live_reactions` / `reaction_tombstones` partition |
| Prompt echo guard on push | `backend/src/evertold/sync/service.py::_visible_prompt_or_none` (line ~440) |
| Existing coverage to extend | `backend/tests/test_sync_prompts.py`, `backend/tests/test_sync_viewer_prompts.py`, `backend/tests/test_sync_reactions.py` |

## Approach

Add a third leg to the prompt arm's `OR`: the prompt is `public` **and** it lives in a journal
this person can reach. The narrower "and they can actually see the entry it hangs off" test is
deliberately *not* in the query — it goes in the partition, exactly as the reaction arm does, so a
prompt that stops being visible is fetched and tombstoned rather than silently vanishing from the
sweep and lingering forever in the mirror.

That split is only sufficient because visibility is immutable: a prompt that was public stays
public, so the query keeps fetching it, so the partition keeps getting the chance to withdraw it.
If a later phase ever makes visibility editable, this query must widen to `_reachable_journal_ids`
alone — that consequence is written into the code as a comment, not left in a plan file.

`_visible_prompt_or_none` is deliberately left alone. It answers "may this caller's push op echo
this row back", and a public reader must not be able to claim somebody else's question id.

## Implementation Steps

**Model profile:** 2 opus · 2 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

### Step 1 — The visible-prompt predicate

**Model:** opus — a new security predicate composed from `visible_entry_filter`; a wrong
correlation here sends one family's questions to another.

This step is self-contained; everything it needs is named here.

Create the predicate as a module-level function in
`backend/src/evertold/sync/service.py`, directly beneath `_reachable_journal_ids` (line 40):

```python
def _prompt_visible_to(person_id: str) -> sa.ColumnElement[bool]:
    """Whether `person_id` may read a prompt — the prompt half of `visible_entry_filter`.

    Three ways in, and only three:

    * they write the journal it belongs to;
    * they asked it themselves;
    * it is `public`, they hold a grant on the journal, and — when it hangs off an entry — that
      entry is one they may currently read.

    The entry leg composes `journals/visibility.py::visible_entry_filter` rather than restating
    it. A public follow-up names an entry by id, so sending one to somebody who cannot read that
    entry would leak that the entry exists and roughly what it is about. A free-standing public
    question (`about_entry_id IS NULL`) hangs off nothing, so the grant is the whole test.

    Correlated against `Prompt` and used in both the `pull` sweep's WHERE and its partition, so
    the same sentence decides what is sent and what is withdrawn.
    """
    is_journaler = (
        sa.select(Journal.id)
        .where(Journal.id == Prompt.journal_id, Journal.journaler_person_id == person_id)
        .exists()
    )
    is_author = Prompt.author_person_id == person_id
    has_grant = (
        sa.select(Grant.journal_id)
        .where(Grant.journal_id == Prompt.journal_id, Grant.person_id == person_id)
        .exists()
    )
    about_entry_readable = sa.or_(
        Prompt.about_entry_id.is_(None),
        sa.select(Entry.id)
        .where(Entry.id == Prompt.about_entry_id, visible_entry_filter(person_id))
        .exists(),
    )
    is_public_and_readable = sa.and_(
        Prompt.visibility == PromptVisibility.public,
        has_grant,
        about_entry_readable,
    )
    return sa.or_(is_journaler, is_author, is_public_and_readable)
```

Imports to confirm present at the top of `sync/service.py`: `Grant`, `Entry`, `Journal`,
`Prompt`, `PromptVisibility` from `evertold.models`, and `visible_entry_filter` from
`evertold.journals.visibility` (the entry arm already imports the latter).

`Prompt.about_entry_id` is a real FK to `entry.id`, so the correlated EXISTS needs no
journal-scoping leg of its own — unlike `answered_prompt_id`, which has none and is why
`models/entry.py`'s `answered_prompt` relationship spells its journal scope out.

### Step 2 — The pull sweep: query and partition

**Model:** opus — the sync mirror's read path, and the exact place where a missing tombstone
leaves somebody else's question on a device forever.

This step is self-contained.

File: `backend/src/evertold/sync/service.py`, function `pull`.

**(a) The query** (currently ~line 123). Replace the `prompt_rows` select's `where` clause:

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
                    # The public leg is scoped by journal here and partitioned by
                    # `_prompt_visible_to` below, exactly as the reaction arm is: a row that
                    # stops being readable has to still be *fetched* or it can never be
                    # tombstoned out of a mirror that already holds it.
                    #
                    # This works only because `Prompt.visibility` is write-once. A public prompt
                    # stays public, so it keeps being swept and keeps getting the chance to be
                    # withdrawn; the withdrawal causes that remain are the prompt being trashed
                    # and the entry it hangs off becoming invisible, both of which this leg still
                    # catches. If visibility is ever made editable, this leg MUST widen to
                    # `Prompt.journal_id.in_(_reachable_journal_ids(person_id))` alone, or a
                    # question narrowed to private will sit in other people's mirrors forever.
                    sa.and_(
                        Prompt.visibility == PromptVisibility.public,
                        Prompt.journal_id.in_(_reachable_journal_ids(person_id)),
                    ),
                ),
            )
            .order_by(Prompt.rev)
            .limit(limit + 1)
        ).scalars()
    )
```

**(b) The partition** (currently ~line 200, `live_prompts` / `prompt_tombstones`). Replace with:

```python
    # A prompt is live only if it is not itself tombstoned AND this person may still read it.
    # The second half is new in this phase and is the same shape as the reaction arm's: a
    # revoked grant, or an entry whose visibility narrows, withdraws the public questions
    # hanging off it by the same mechanism and with no second rule to keep in step.
    #
    # Re-resolved with one query over the page's own ids rather than trusting the sweep's WHERE,
    # because the WHERE is deliberately wider than the truth (see the public leg above).
    readable_prompt_ids = set(
        session.execute(
            sa.select(Prompt.id).where(
                Prompt.id.in_({row.id for row in page_prompts}),
                _prompt_visible_to(person_id),
            )
        ).scalars()
    )
    live_prompts = [
        row for row in page_prompts if row.deleted_at is None and row.id in readable_prompt_ids
    ]
    prompt_tombstones = [
        Tombstone(row.id, row.rev)
        for row in page_prompts
        if row.deleted_at is not None or row.id not in readable_prompt_ids
    ]
```

Guard the extra query the way the entry arm's is guarded: if `page_prompts` is empty, skip it
(`sa.select(...).where(Prompt.id.in_(set()))` is legal but pointless). Follow whatever the entry
arm does for `checked_entry_ids` — if it does not guard, do not add a guard here either, for
consistency.

**(c) The docstring.** Replace the "Prompts pull **Journaler-or-author**" paragraph with:

> Prompts pull **Journaler, author, or public**: a Journaler mirrors every prompt in journals
> they write; anybody mirrors the questions they themselves asked, wherever they are; and
> anybody with a grant mirrors the journal's `public` questions — but only those whose
> `about_entry_id` names an entry they may currently read, so a follow-up never leaks the
> existence of an entry its reader cannot open. A `private` question a Viewer did not ask is
> never sent to them at all.
>
> The pile's ordering and what was skipped are still Journaler-only facts: a Viewer receives
> individual public rows, not the pile.
>
> The author arm deliberately does *not* consult `_reachable_journal_ids`: a person whose grant
> is revoked keeps mirroring the questions they themselves asked, which is their own text and
> tells them nothing new about the journal. The **public** arm does consult it, and is
> partitioned again below by `_prompt_visible_to`, so a revoked grant withdraws other people's
> questions on the next pull that touches them.

### Step 3 — The push echo stays narrow

**Model:** sonnet — a documentation-and-test step; the code deliberately does not change.

In `backend/src/evertold/sync/service.py::_visible_prompt_or_none`, extend the docstring:

> Deliberately **not** widened to public readers by phase 4. "Visible" here means something
> narrower than it does in `pull`: this function decides whether a `create` op may echo an
> existing row back to its pusher as a `duplicate`. A reader of a public question has no create
> op to replay, and letting them name somebody else's prompt id and receive the row would turn
> this into an id oracle. Reading a public question is a `pull` concern; every write remains
> journaler-or-author.

No code change. The mutating verbs (`skip`, `snooze`, `reorder`, `retire`, `restore`) all route
through `prompts_service`, which guards with `_require_journaler` — confirm that by reading
`_apply_prompt_op`'s non-create branches rather than assuming, and if any verb reaches a service
function without a journaler guard, that is a bug this phase must fix and cover with a test.

### Step 4 — Tests

**Model:** haiku — bodies transcribed from the Tests table; every case is verified by pytest.

Create `backend/tests/test_sync_public_prompts.py`, modelled on
`backend/tests/test_sync_reactions.py` (which already builds the two-Viewer, one-journal fixture
this needs) and `backend/tests/test_sync_viewer_prompts.py`.

### Step 5 — Regression sweep on the existing prompt sync tests

**Model:** sonnet — real verification; the widening can only be trusted if the old guarantees
still hold.

Run `backend/tests/test_sync_prompts.py`, `test_sync_viewer_prompts.py`, `test_sync_api.py` and
`test_sync_conventions.py`. Any failure here is a genuine behaviour change, not a test to update:
the pre-existing guarantees ("a Viewer never receives a prompt row they did not author" is now
narrowed to "…did not author and is not public-and-readable", but everything about *private*
prompts and about the pile is unchanged). If a test asserts the old wording of the docstring or
the old count of rows a Viewer receives, update it deliberately and note why in the commit, not
by loosening the assertion.

## Tests

Shared fixtures: `backend/tests/conftest.py` (`client`, `app_db`). The recurring arrangement is
one Journaler, one journal with a default audience, two Viewers (A and B) both granted and both
in that audience, and one published `standing` entry.

| Test name | Setup | Expected result |
|---|---|---|
| `test_public_question_reaches_another_viewer` | A asks a public follow-up on the shared entry; B pulls | B's page contains that prompt row |
| `test_private_question_does_not_reach_another_viewer` | A asks a private follow-up; B pulls | B's page contains neither the row nor a tombstone for it |
| `test_public_question_still_reaches_the_journaler` | A asks publicly; the Journaler pulls | Row present, as before |
| `test_author_still_receives_their_own_private_question` | A asks privately; A pulls | Row present |
| `test_public_free_standing_question_reaches_a_grant_holder` | A asks a public question with no `about_entry_id`; B pulls | Row present — a free-standing public question needs only the grant |
| `test_public_followup_on_an_invisible_entry_is_withheld` | Journaler publishes an entry `custom`-shared with A only; A asks a public follow-up on it; B pulls from cursor 0 | B receives a **tombstone** for the prompt, never the row |
| `test_narrowing_the_entry_withdraws_the_public_question` | B has already mirrored A's public follow-up; the Journaler then re-shares that entry to A alone; B pulls | B's page carries a tombstone for the prompt at the prompt's rev |
| `test_revoking_a_grant_withdraws_public_questions` | B has mirrored A's public follow-up; the Steward revokes B's grant; B pulls | The prompt is no longer sent live (it falls out of `_reachable_journal_ids`), matching the entry arm's behaviour on revocation |
| `test_trashed_public_question_tombstones_for_everyone` | A asks publicly; the Journaler retires the prompt; A, B and the Journaler all pull | All three receive a tombstone |
| `test_viewer_never_receives_a_private_question_from_another_journal` | Two journals; B holds a grant on one only; A asks publicly in the other | B receives neither row nor tombstone |
| `test_public_questions_do_not_leak_the_pile` | Journal has reservoir draws, a skipped question and a snoozed one, all `private` by column default; B pulls | B receives none of them — the pile is still a Journaler-only fact |
| `test_push_echo_still_refuses_a_public_readers_replay` | B pushes a `create` op naming A's public prompt id | `rejected` outcome, not `duplicate` — `_visible_prompt_or_none` is unwidened |
| `test_public_reader_cannot_skip_or_snooze` | B pushes `skip` and `snooze` ops for A's public prompt id | Both refused by the journaler guard; the prompt's `state` is unchanged |
| `test_cursor_advances_past_a_tombstoned_prompt` | B pulls a page whose last row is a tombstoned public prompt | `new_cursor` is that prompt's rev, and a second pull returns nothing — no row is skipped and none repeats |

## Verification

```powershell
cd backend; uv run pytest tests/test_sync_public_prompts.py -x -q
cd backend; uv run pytest tests/test_sync_prompts.py tests/test_sync_viewer_prompts.py tests/test_sync_api.py tests/test_sync_conventions.py tests/test_sync_reactions.py -x -q
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
```

Manual smoke test: with the dev seed, sign in as two different Viewers of one journal in two
browser profiles. Ask a public question as the first; confirm the second's `GET /api/sync/pull`
response (dev tools, network tab) carries that prompt row. Ask a private one; confirm the second's
next pull carries neither the row nor a tombstone for it.
