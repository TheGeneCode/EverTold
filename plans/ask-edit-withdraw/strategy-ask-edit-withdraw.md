# Strategy: Change or remove your own question until it is answered

## Overview
The person who asked a question (an **Ask**) can reword it or remove it while it is still
waiting. Once the Journaler answers it, it is locked. Both writes go through the existing
offline outbox as two new prompt sync verbs (`update`, `withdraw`), so they work with no
connection, the same way asking does. Removal is a soft delete (30-day trash) with **Undo**
rather than a confirm dialog (UX-PRINCIPLES §12). Phased because it spans two layers (the sync
domain and the Ask screen) across ~15 files: phase 1 is backend-only and fully tested through
the push endpoint; phase 2 is the Ask screen. Each phase fits one `/implement-plan` session.

## Stack Decisions
| Concern | Choice | Why |
|---|---|---|
| Transport | Two new outbox verbs: `update` `{text}` and `withdraw` `{withdrawn: bool}` | Asking is offline-first (`sync/prompts.ts::askQuestion`); editing it must be too. No REST route: one door, like the `create` op. |
| Remove/undo verb shape | One desired-state verb (`withdraw` + bool), not `withdraw`/`restore` | The outbox coalesces on `[entity+entity_id+action]` and keeps the **first** row's queue position (`outbox.ts::enqueue`). A pair would push remove → undo → remove as (withdraw, restore) and end up restored. Same reasoning as the reaction `set` verb (`sync/ops.py`). |
| Lock rule | Locked iff `state == answered` — one predicate, `prompts/authoring.py::is_locked` | Chosen with the user over "lock once offered": cadence often offers a new ask within hours, so an offered-lock would block most typo fixes. Moving the lock point later is a one-line change. |
| Lock under concurrency | Flush-then-verify inside the write lock (`_commit_unless_answered`) | pysqlite's legacy transaction mode reads the guard row *outside* a transaction; an answer committed between that read and the write would otherwise be overwritten. |
| Answer vs. withdraw race | **Answer wins** (user decision): `create_entry` accepts an entry whose `answered_prompt_id` is trashed, keeps the link, marks the prompt answered | Today it rejects, and `engine.ts` drops rejected ops, so an elder's offline answer to a question withdrawn mid-draft would stay on one device forever. Violates "memories are sacred". Also closes the same hole for Steward/Journaler `retire`. |
| Author guard | `author_person_id == caller` + `_require_reader` (grant still live) | Author-owned, not journaler-owned. A revoked grant ends the right to change the elder's pile, as it ends the right to ask. Unknown / not-yours are the same NotFound (no id oracle). |
| Question text rule on the outbox path | `composition.clean_question_text` (raw ≤280, non-empty after strip), called by `compose_viewer_prompt` and `edit_own_question` | Closes a pre-existing gap, approved by the user: the sync `create` op never enforced what `ViewerAskIn` enforces over REST. Lives in `composition` (not `authoring`) because of the one-way import layering. |
| Withdrawing an `offered` question | Put it back to `pile` (`offered_at=None`) as part of the withdraw | Otherwise Undo could restore a second live `offered` prompt next to the one the cadence drew in the meantime, breaking the invariant `_journal_offer_lock` protects. |

## Architecture Overview
```
backend/src/evertold/
  prompts/
    composition.py      + clean_question_text(), render_asked_text()  (shared by compose + edit;
                          compose_viewer_prompt now cleans text: outbox gets the 1–280 rule)
    authoring.py        NEW: is_locked, edit_own_question,
                             set_own_question_withdrawn, _require_own_question,
                             _commit_unless_answered
    service.py          facade: re-export the new public names
  sync/service.py       _PROMPT_ACTIONS += update, withdraw; dispatch
  sync/ops.py           SyncAction += "withdraw"
  journals/service.py   create_entry: answer wins over a trashed prompt
backend/tests/
  test_prompt_authoring.py        NEW (pure + service)
  test_sync_viewer_prompts.py     + push branches
  test_sync_prompts.py            flip the retired-prompt answer test
  test_prompts_facade.py          + authoring in the layering table
  test_schemas_package.py         + "withdraw" in the SyncAction set
frontend/src/
  lib/sync/db.ts                  OutboxAction += 'withdraw'
  lib/sync/prompts.ts             + editAsk, setAskWithdrawn
  lib/viewer/asks.ts              + canChangeAsk
  lib/strings.ts                  + viewer.askChange* / askRemove* copy
  lib/components/PromptComposer.svelte   + initialText, primary props
  lib/components/AskRow.svelte    NEW: one row of "Questions you have asked"
  routes/(viewer)/ask/+page.svelte      rows via AskRow; remove + undo line
GLOSSARY.md                       + Withdrawn question
```

## Infrastructure to Reuse
| Source | What to reuse |
|---|---|
| `prompts/composition.py::compose_viewer_prompt` | Fan-out refusal + render against journal facts → extracted as `render_asked_text` |
| `prompts/guards.py::_require_reader` | Grant-still-live check |
| `prompts/render.py::_provenance` | `render_context` for a re-rendered question |
| `sync/revision.py::soft_delete`, `restore` | Tombstone / un-tombstone; the before_flush listener stamps `rev` |
| `sync/service.py::_parse_snooze_until` / reaction `set` | Precedent for payload parsing and a desired-state verb |
| `sync/prompts.ts::retirePrompt`, `askQuestion` | Optimistic mirror write + `enqueue` + `engine.syncNow()` pattern |
| `PromptComposer.svelte` | Text box, 280 limit, busy/failure handling, "never blank the words on failure" |
| `mail/context.py::_asked_context`, `notifications/service.py::_asked_views` | Already read the live row: an edit updates the Asked notice text, a withdrawal suppresses it. No change needed. |

## Phase Breakdown
| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `ask-edit-withdraw-phase-01.md` | Server rules + sync verbs | `update`/`withdraw` prompt ops applied or rejected per the lock; answer-wins entry create; sync `create` enforces 1–280 text; all backend tests green | — |
| 2 | `ask-edit-withdraw-phase-02.md` | Ask screen | "Change this question" on waiting rows, inline edit, remove + Undo, all offline-capable | Phase 1 |

## Deferred / Out of Scope for v1
- Editing or removing from the Journaler's pile screen or the Steward admin (the server rule is
  author-based, so a Journaler's own questions already obey it; no UI for them yet).
- Changing a question's visibility or `about_entry_id` — both stay write-once.
- A rejected `update` (answered in the meantime) drops the reworded text. The next pull shows
  the answered question. The words were a question edit, not a memory, so there is no conflict
  copy.
- An asker who withdrew a question the elder answered anyway still gets the "answered"
  notification when the answer is published and readable. Deliberate: the elder chose to answer.

## End-to-End Verification
- Phase 1: `just check-fast`.
- Phase 2: `just check-fast`, then
  `just check-e2e-smoke e2e/viewer-family-loop.spec.ts e2e/ux-rules.spec.ts`.
- Manual smoke (`just dev` or the NAS checkpoint): as a Viewer ask a question → Change it →
  Remove it → Undo. As the Journaler answer it. Back as the Viewer the row shows "answered"
  and has no Change button. Airplane-mode the Viewer, reword a waiting question, reconnect:
  the Journaler's Home shows the new wording after the next sync.
