# Strategy: Public and Private Questions

## Overview

`docs/FUTURE-IDEAS.md` Tier-1 item 6. Today every question a Viewer asks is invisible to every
other Viewer: `sync/service.py::pull`'s prompt arm sends a prompt to the journal's own Journaler
and to *its author*, nobody else. So three grandchildren can ask the same thing in the same week
and none of them ever knows — and there is no way to ask something quietly either, because
"quiet" is the only mode there is.

This gives a question a **visibility**. *Public* — readable by everyone who holds a grant on the
journal and, when it hangs off an entry, can see that entry. *Private* — between the asker and
the Journaler alone. The harder half is the **answer's** visibility: an answer to a private
question defaults to that one Viewer, and the Journaler is told so in plain words on the composer
as they write, with one obvious control to widen it — never a modal, never a Settings preference
(`docs/UX-PRINCIPLES.md` §3, §13).

Five phases, each shippable and each sized for one `/implement-plan` session so a token-limit
kill loses at most one. Phase order is chosen so the **safety** loop closes before the
**visibility** loop opens: phases 1–3 land the column, the asker's choice, and the narrowed
answer default; only then does phase 4 let a public question actually reach another Viewer, and
phase 5 render it. Shipping 4 before 3 would mean a private question could be answered into the
journal's usual share with nothing on screen saying so.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Column default is `private`; **only `compose_viewer_prompt` defaults to `public`** | Model and `server_default` = `private`, and the Viewer-ask service parameter defaults `public` | Two different questions with two different right answers. Existing rows, reservoir draws, Journaler-composed and Steward-composed prompts must stay invisible to Viewers — the column default is what guarantees that with no per-path rule to forget. A *new Viewer ask* defaults public because that is the only default that actually fixes the duplicate problem, and the choice is on screen in plain words while they type. |
| A question's visibility is **immutable after it is asked** | No update op, no PATCH, no admin control | Load-bearing for sync. It is what lets pull's prompt arm stay narrow (`journaler OR author OR public-in-a-reachable-journal`) and still tombstone correctly: the only withdrawal causes left are the prompt being trashed and the entry it hangs off becoming invisible, both of which the arm still fetches and partitions out. Allowing a flip would force the arm to sweep every prompt in every reachable journal — the reaction-arm shape — flooding a Viewer's first sync with tombstones. |
| Public means "grant **and** the entry is visible", not "grant" alone | Composed from `journals/visibility.py::visible_entry_filter` inside a correlated EXISTS | A follow-up points at an entry by id. Sending a public follow-up to somebody who cannot read the entry it hangs off would leak that the entry exists and roughly what it is about. A free-standing public question (`about_entry_id IS NULL`) hangs off nothing, so a grant is the whole test. |
| The answer's default is derived in `create_entry`, not in the client | `visibility: Visibility \| None = None` sentinel on `journals/service.py::create_entry` | The offline client mints the entry locally and pushes `payload: {journal_id, ...draft}`; when the writer never touched the visibility control, `visibility` is simply absent from that payload. Deriving server-side means the rule holds for the REST path, the sync path, and a replayed outbox op with one implementation. The client derives the same answer *for display only*, from the mirrored prompt. |
| The widen control is the existing `VisibilityOverride.svelte`, not a new one | Reuse | A second visibility control on the same screen is two things that can disagree. The new work is one plain sentence above it saying what the default did and why. |
| Public questions surface **mirror-first**, with no new endpoint | New `mirror.ts` readers over the `prompts` table | Phase 4 already puts the rows in the mirror. A REST list would be a second copy of the same visibility decision and would not work offline, which is the state a Viewer on a phone is in most often. |

## Architecture Overview

```
backend/src/evertold/
  models/prompt.py              # + PromptVisibility enum; Prompt.visibility (default private)
  models/__init__.py            # export PromptVisibility
  journals/answer_audience.py   # NEW - the one rule: what a question implies about its answer
  journals/service.py           # create_entry(visibility=None) derives the answer's audience
  prompts/service.py            # compose_viewer_prompt(visibility=public); compose_question passthru
  api/schemas.py                # ViewerAskIn.visibility; PromptOut.visibility; EntryCreate.visibility
  api/viewer.py                 # pass the chosen visibility through
  sync/service.py               # prompt create op accepts visibility; pull's prompt arm + partition
  export/canonical.py           # prompt_record carries visibility
  importer/apply.py             # _prompt_row reads it, defaulting private for older archives
backend/alembic/versions/
  c9a2f61d8e34_add_prompt_visibility.py     # NEW - down_revision e5b1c93a72d4

frontend/src/lib/
  api/prompts.ts                # PromptVisibility type; Prompt.visibility
  sync/db.ts                    # Dexie version(7): prompts index gains visibility + about_entry_id
  sync/prompts.ts               # askQuestion(..., visibility)
  sync/mirror.ts                # publicQuestionsAbout(); publicQuestionsFor()
  viewer/askVisibility.ts       # NEW - pure copy chooser for the asker's control
  viewer/publicQuestions.ts     # NEW - pure: mirror rows -> what the family reads
  journaler/answerAudience.ts   # NEW - pure: the composer's plain sentence
  journaler/promptDisplay.ts    # + promptPrivacyNote()
  components/AskVisibilityChoice.svelte     # NEW - two radios, elder-sized
  components/SaveBar.svelte     # the plain sentence above the save button
  components/EntryEditor.svelte # seeds createEntry with the derived visibility
  strings.ts                    # all new copy
frontend/src/routes/
  (viewer)/ask/+page.svelte           # the choice, and the questions already asked
  (viewer)/read/[id]/+page.svelte     # the choice, and the family's questions on this story
  (journaler)/questions/+page.svelte  # "just between you and Ruth" on a private question
frontend/e2e/
  public-private-questions.spec.ts    # NEW - two Viewers, one journal, both directions
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/journals/visibility.py::visible_entry_filter` | The one visibility predicate. Phase 4 composes it inside a correlated EXISTS — it is never re-implemented. |
| `backend/src/evertold/sync/service.py` reaction arm (`live_reactions` / `reaction_tombstones`) | The exact precedent for "fetch by journal scope, partition by visibility, tombstone the rest". The prompt partition is written in its shape. |
| `backend/src/evertold/sync/service.py::_reachable_journal_ids` | Journals the caller writes or holds a grant on — the scope leg of phase 4's public arm. |
| `backend/src/evertold/models/base.py::enum_type` | TEXT plus a real CHECK constraint. `PromptVisibility` uses it like every other enum column. |
| `backend/alembic/versions/b7e39f53c68e_add_person_notify_asked.py` | The migration shape for "add a NOT NULL column to SQLite with a `server_default`", including the docstring convention that explains the default choice. |
| `backend/src/evertold/journals/service.py::set_visibility` | How `EntryShare` rows are written and replaced wholesale; phase 3's derivation writes one such row. |
| `frontend/src/lib/components/VisibilityOverride.svelte` | The existing widen control. Phase 3 adds a sentence above it and changes nothing inside it. |
| `frontend/src/lib/journaler/entryDisplay.ts::confirmationFor` | The precedent for a pure "which sentence applies" helper in `lib/journaler/`, unit-tested apart from the component. |
| `frontend/src/lib/viewer/asks.ts` (`askStatusLabel`, `mergeAsks`) | The precedent for a pure viewer-side display module over mirrored prompts; phase 5's `publicQuestions.ts` is its sibling. |
| `frontend/src/lib/sync/mirror.ts::myAsks` | The Dexie read shape phase 5's two new readers copy. |
| `frontend/e2e/multi-role.spec.ts`, `frontend/e2e/viewer-promotion.spec.ts`, `frontend/e2e/steward.ts` | Multi-person e2e precedent and the Steward sign-in helper. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `public-private-questions-phase-01.md` | The column | `Prompt.visibility` exists end to end — model, migration, ask API, sync push, archive round-trip. Nothing changes on screen; every existing row is `private`. | — |
| 2 | `public-private-questions-phase-02.md` | The asker chooses | A Viewer picks public or private on both composers, in plain words, and the choice reaches the server online and offline. | Phase 1 |
| 3 | `public-private-questions-phase-03.md` | The answer's audience | Answering a private question defaults the entry to that one asker, said in plain words on the composer with the existing widen control beside it. | Phase 1 (2 for the copy to be reachable) |
| 4 | `public-private-questions-phase-04.md` | A public question reaches the family | Pull's prompt arm sends public questions to every reader who may see them, and withdraws them by tombstone when they may not. | Phases 1, 3 |
| 5 | `public-private-questions-phase-05.md` | The family sees it | Public questions render under the story they hang off and on the Ask tab, so nobody types the same question twice. Docs updated. | Phase 4 |

Each phase is sized to finish in one `/implement-plan` session (≈ ≤8 steps, ≤400 new lines).

## Deferred / Out of Scope

- **Changing a question's visibility after asking.** Immutable in v1 — see Stack Decisions. If it
  is ever revisited, it is a sync change first (the arm must sweep by `_reachable_journal_ids`)
  and a UI change second, and `private -> public` needs a separate answer to "the asker asked
  that in confidence".
- **A public question a Viewer can answer, reply to, or react to.** That is item 5 (comments),
  deliberately not shipped. A public question is a thing the family can *see*, not a thread.
- **Notifying other Viewers that a public question was asked.** `notifications/service.py`
  raises `KIND_ASKED` for the Journaler alone and stays that way. Ringing every Viewer's bell
  for every question the family asks is the noise `plans/complete/16 - question-waiting/` was
  careful to avoid.
- **Public questions in search.** `search/` indexes entries, not prompts. Unchanged.
- **A Steward control to make a question public retroactively.** Same immutability rule; a
  Steward moderating questions is a different feature with a different consent question.
- **Widening `list_asks`.** It answers "questions *you* asked" and keeps doing exactly that.
  Phase 5's family view is a separate, mirror-backed read.

## End-to-End Verification

```powershell
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test
```

Then the manual pass no test covers, on a phone at 200% OS font scale:

1. As Viewer A, open a shared story and ask a follow-up, leaving the choice on its default. The
   control says in plain words that the family will see it.
2. As Viewer B (a different grant on the same journal, in the same audience), open that same
   story: A's question is listed under it with A's name. Open the Ask tab: it is listed there too.
3. As Viewer A again, ask a second question and switch it to private. As Viewer B, confirm it
   appears nowhere — not under the story, not on Ask.
4. As the Journaler, open Questions: the private one carries "just between you and A". Tap it to
   write. The composer says the answer will go to A alone, with one control to widen it. Save
   without touching that control, then confirm as Viewer B that the answer is not in their feed.
5. Widen it with the control. Confirm it now is.
6. As the Steward, revoke Viewer B's grant. Confirm B's next sync drops both the public question
   and the story it hung off.
