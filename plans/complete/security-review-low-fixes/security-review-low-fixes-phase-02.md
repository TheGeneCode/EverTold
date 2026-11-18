## Notes for future plans
- `invalidate_unused_links(session, person_id=, purposes=)` in `auth/links.py` is the public link-burning helper; never re-add a private copy.
- A Steward changing their email via `PATCH /api/auth/me` must send `current_password` (403 otherwise); tests that patch a Steward email need it. Admin contact patch 409s Steward email changes.

## Phase Context
Phase 2 of 6. Phase 1 closed BACKLOG #33/#34 (auth links, Steward email). This phase closes
#35 (a Viewer's question rendered against Journaler-only life facts and returned to Viewers)
and #36 (an asker can undo the Journaler's or Steward's retirement of their question). It adds
one migration. Index: `plans/security-review-low-fixes/strategy-security-review-low-fixes.md`.
Run after `security-review-low-fixes-phase-01.md` is complete and green (the two phases share
no files, so order is only bookkeeping). Sized for one `/implement-plan` session; if
interrupted, re-run `/implement-plan <this file>` — it resumes from its checkpoint.

# Plan: Prompt privacy (BACKLOG #35, #36)

## Context
A Viewer's question renders against the journal's confirmed facts
(`prompts/composition.py::render_asked_text`), and the rendered text plus its
`render_context` come back to the asker and to every other Viewer who syncs a public
question. A Viewer can type `{name}`, a birth year or a hometown token and read the
Journaler's facts out of the 201. Separately, `set_own_question_withdrawn` restores any trashed
question the caller asked, whoever trashed it, so a question the Journaler removed comes back
whenever the asker wants. After this phase no non-Journaler ever receives fact-rendered text,
and only the person who trashed a question can untrash it.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Prompt serializer | `backend/src/evertold/api/schemas/prompts.py::PromptOut` (line ~19), `AskOut.from_ask` (~line 113) |
| Viewer ask route | `backend/src/evertold/api/viewer.py::ask_question` (returns `PromptOut.model_validate(prompt)`, line 49) |
| Sync pull/push serialisation | `backend/src/evertold/api/sync.py::pull` (line ~57 `prompts=[...]`), `push` (line ~84 `prompt=...`) |
| Journaler-only routes (unchanged) | `backend/src/evertold/api/prompts.py` (`_require_journaler` guarded), `api/admin/prompts.py` (Steward) |
| Visibility module (new helper goes here) | `backend/src/evertold/journals/visibility.py` (`visible_entry_filter`) |
| Reachable-journals subquery shape | `backend/src/evertold/sync/service.py::_reachable_journal_ids` |
| Withdraw/restore | `backend/src/evertold/prompts/authoring.py::set_own_question_withdrawn` (~line 133) |
| Retire | `backend/src/evertold/prompts/actions.py::retire_prompt` (~line 83); called by `api/admin/prompts.py:141` (passes the journal's Journaler id), `sync/service.py:648`, `demo_seed/prompts.py:119` |
| Soft delete / restore | `backend/src/evertold/sync/revision.py::soft_delete`, `restore` |
| Prompt model | `backend/src/evertold/models/prompt.py::Prompt` (line 54) |
| Migration analogue (FK column on `prompt`) | `backend/alembic/versions/f3a9c1d84b27_add_prompt_fanout_provenance.py`; current head `b4e8d2a61c95` (`b4e8d2a61c95_scrub_link_job_urls.py`) |
| Existing suites | `backend/tests/test_viewer_asks.py`, `test_sync_public_prompts.py`, `test_sync_viewer_prompts.py`, `test_prompt_authoring.py` |

## Approach
**#35, redact at the edge.** The stored `rendered_text` is unchanged, because the Journaler's
pile reads it. A new `PromptOut.for_reader(prompt, *, sees_facts)` returns a copy where a
non-Journaler gets `rendered_text = template_text` and `render_context = {}`. `sees_facts` is
true only when the caller writes that prompt's journal, resolved through a new
`journals/visibility.py::journals_written_by`. Every route that can reach a non-Journaler (viewer ask,
sync pull, sync push results) uses it, and `AskOut` (always the caller's own question) shows
`template_text`. Journaler-only and Steward routes keep `model_validate`. Rejected: storing a
Viewer's text unrendered, because the elder would read a literal `{name}`.
**#36.** Add a nullable `prompt.deleted_by_person_id`. Withdraw stamps the asker, `retire_prompt` stamps
its `person_id`, and the asker can restore only a row whose stamp is their own. Rows trashed
before the migration have NULL, so their asker cannot restore them (fail closed). The column
is server-only: it goes in no API schema and no export.

## Implementation Steps
**Model profile:** 1 opus · 5 sonnet · 0 haiku

### Step 1 — `journals_written_by` and `PromptOut.for_reader`
**Model:** opus — security boundary; a missed serializer silently leaks facts
1. `c:\Users\localuser\dev\evertold\backend\src\evertold\journals\visibility.py` (next to
   `visible_entry_filter`, already imports `sqlalchemy as sa` and `evertold.models`): add
   ```python
   def journals_written_by(session: Session, person_id: str) -> frozenset[str]:
       """Ids of the journals this person writes. Only there may they see life facts rendered
       into question text (BACKLOG #35), or receive sync tombstones for unpublished
       entries (BACKLOG #37, phase 3)."""
       return frozenset(
           session.execute(
               sa.select(Journal.id).where(Journal.journaler_person_id == person_id)
           ).scalars()
       )
   ```
   Add `from sqlalchemy.orm import Session`, and add `Journal` to the `evertold.models` import if it is
   missing. It lives in `journals/` rather than `prompts/guards.py` because phase 3's sync tombstone
   rule needs it too, and `sync` already imports `journals.visibility`.
2. `c:\Users\localuser\dev\evertold\backend\src\evertold\api\schemas\prompts.py`: on `PromptOut` add
   ```python
   @classmethod
   def for_reader(cls, prompt: "Prompt", *, sees_facts: bool) -> "PromptOut":
       """Serialise for a caller who may not be the Journaler.

       `rendered_text`/`render_context` are rendered from the Journaler's confirmed life facts,
       which are Journaler-only (`api/facts.py`). Anyone else gets the words as typed
       (`template_text`) and no provenance — a Viewer typing `{name}` must not read facts
       back out of the response (BACKLOG #35).
       """
       out = cls.model_validate(prompt)
       if sees_facts:
           return out
       return out.model_copy(update={"rendered_text": out.template_text, "render_context": {}})
   ```
   Import `Prompt` under `TYPE_CHECKING` if it is not already imported.
3. `AskOut.from_ask`: change `rendered_text=ask.prompt.rendered_text` to
   `rendered_text=ask.prompt.template_text`, with the comment "the asker's own words, never a
   fact-rendered version (BACKLOG #35)". Keep the field name: the frontend reads `rendered_text`.
Invariant: `PromptOut.model_validate` stays correct for Journaler-only routes. Do not change the
field set, since the frontend mirror types depend on it.

### Step 2 — Use the reader-aware serializer on every non-Journaler path
**Model:** sonnet — mechanical wiring, against the list below
- `c:\Users\localuser\dev\evertold\backend\src\evertold\api\viewer.py::ask_question`:
  `return PromptOut.for_reader(prompt, sees_facts=journal_id in journals_written_by(db, current.person.id))`.
- `c:\Users\localuser\dev\evertold\backend\src\evertold\api\sync.py::pull`: compute
  `own = journals_written_by(db, current.person.id)` once, then
  `prompts=[PromptOut.for_reader(p, sees_facts=p.journal_id in own) for p in page.prompts]`.
- `api/sync.py::push`: compute `own` once before building results, and serialise
  `outcome.prompt` with `for_reader(..., sees_facts=outcome.prompt.journal_id in own)`.
- Audit: `grep -rn "PromptOut.model_validate\|PromptOut(" backend/src/evertold/api`. Every remaining
  hit must be behind `_require_journaler` or `StewardDep`. List each hit and its guard in your
  step summary. Any other hit switches to `for_reader`.

### Step 3 — `deleted_by_person_id` column and migration
**Model:** sonnet — modelled on a named analogue
- `c:\Users\localuser\dev\evertold\backend\src\evertold\models\prompt.py::Prompt`: add after
  `author_person_id`:
  ```python
  # Who moved this prompt to the trash: the asker (withdraw) or the journal's writer (retire,
  # including a Steward's retire on their behalf). Decides who may bring it back — BACKLOG #36.
  # Null while live, and on rows trashed before this column existed (nobody may restore those
  # through the asker's withdraw toggle).
  deleted_by_person_id: Mapped[str | None] = mapped_column(ForeignKey("person.id"))
  ```
- Generate with `just revision "add prompt deleted_by"` (check `just --show revision` for the
  argument form), then edit the file to mirror `f3a9c1d84b27_add_prompt_fanout_provenance.py`:
  `batch_alter_table("prompt")` → `add_column(sa.Column("deleted_by_person_id", sa.String(36), nullable=True))`
  plus `create_foreign_key` with the same naming pattern that file uses. `downgrade` drops the FK
  then the column. `down_revision = "b4e8d2a61c95"` (confirm with `just migrate`/alembic heads that it is still head).
- No backfill. Do not add the column to `export/canonical.py::prompt_record`, `importer/apply.py`,
  or any API schema. Add one line to `docs/ARCHITECTURE.md`'s export section: "`prompt.deleted_by_person_id` is trash metadata and is not exported."

### Step 4 — Stamp on trash, check on restore
**Model:** sonnet — small logic change with named tests
- `c:\Users\localuser\dev\evertold\backend\src\evertold\prompts\actions.py::retire_prompt`: inside
  `if prompt.deleted_at is None:`, set `prompt.deleted_by_person_id = person_id` alongside
  `soft_delete(prompt)`. Leave the already-trashed case a no-op, as today. Document in the docstring
  that the admin path passes the Journaler's id, so a Steward's retire counts as the writer's.
- `c:\Users\localuser\dev\evertold\backend\src\evertold\prompts\authoring.py::set_own_question_withdrawn`:
  - withdraw branch: `prompt.deleted_by_person_id = person_id` next to `soft_delete(prompt)`.
  - restore branch: before `restore(prompt)`,
    `if prompt.deleted_by_person_id != person_id: raise ConflictStateError(_REMOVED_BY_WRITER)`,
    with `_REMOVED_BY_WRITER = "This question was set aside in the journal, so it can't be brought back."`
    as a module constant. After `restore(prompt)`, set `prompt.deleted_by_person_id = None`.
  - Keep the "already in desired state" early return first. A replayed `withdrawn=True` on a
    retired row is still a harmless no-op.
  - Update the docstring with the ownership rule.
- Check how `sync/service.py` maps `ConflictStateError` for the `prompt/withdraw` op (the
  existing locked-question path raises the same type), so a refused restore comes back as the op's
  rejected status with `detail`, not a 500.

### Step 5 — Tests
**Model:** sonnet — from the Tests table
Write the Tests-table cases into the named existing files. Build the Viewer and Journaler with the
factories those files already use. Keep one endpoint test per branch (CLAUDE.md test layering).

### Step 6 — Backlog bookkeeping
**Model:** sonnet — doc edit
`c:\Users\localuser\dev\evertold\docs\BACKLOG.md`: remove items 35 and 36 from `## Open`, adjust
the intro's remaining-range sentence, and add one closing paragraph each to `## Closed`. #35: redaction
at `PromptOut.for_reader`, `AskOut` showing typed text, the files. #36: the column, migration id,
fail-closed NULL, not exported.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `test_viewer_ask_response_does_not_render_facts` (`test_viewer_asks.py`) | Journal with confirmed fact (hometown / birth year, using a scalar token the fact-template test cases already cover); Viewer POSTs `/api/journals/{id}/asks` text `"Tell me about {name}"` | 201; `rendered_text == template_text`; `render_context == {}`; DB row's `rendered_text` is the rendered form |
| `test_sync_pull_redacts_public_viewer_question_for_other_viewer` (`test_sync_public_prompts.py`) | Viewer A asks public `{name}` question; Viewer B pulls | B's prompt `rendered_text` is the raw template; `render_context == {}` |
| `test_sync_pull_journaler_sees_rendered_viewer_question` (same file) | Journaler pulls the same prompt | `rendered_text` contains the fact value |
| `test_sync_push_withdraw_result_is_redacted` (`test_sync_viewer_prompts.py`) | Viewer pushes `prompt/withdraw` on own `{name}` question | result `prompt.rendered_text == template_text` |
| `test_list_asks_shows_typed_text` (`test_viewer_asks.py`) | Viewer asks `{name}` question, GET `/api/asks` | item `rendered_text` is the typed text |
| `test_asker_cannot_restore_journaler_retired_question` (`test_prompt_authoring.py`) | Viewer asks; Journaler `retire_prompt`; Viewer `set_own_question_withdrawn(withdrawn=False)` | `ConflictStateError`; `deleted_at` still set |
| `test_asker_can_undo_own_withdrawal` (same) | Viewer withdraws then restores | live again; `deleted_by_person_id is None` |
| `test_asker_cannot_restore_pre_migration_trashed_row` (same) | asked prompt with `deleted_at` set and `deleted_by_person_id = None` | `ConflictStateError` |
| `test_sync_withdraw_restore_of_retired_question_is_rejected` (`test_sync_viewer_prompts.py`) | as above via `/api/sync/push` | op result is rejected/conflict with the plain-language detail, HTTP 200 |
| migration round-trip | existing migration up/down test (`grep -ln "downgrade" backend/tests`) | passes with the new head |

## Verification
- `just check-fast`
- `just check-e2e-smoke e2e/public-private-questions.spec.ts e2e/journaler-prompts.spec.ts e2e/question-waiting.spec.ts`
- Smoke (intent): `just demo`. As a Viewer, ask "What was {name}'s first job?" The Ask list shows
  the words as typed. The Journaler's pile shows the name filled in. Withdraw, then Undo as the Viewer:
  it comes back. Have the Journaler retire it, then try Undo as the Viewer: the kind refusal shows.
