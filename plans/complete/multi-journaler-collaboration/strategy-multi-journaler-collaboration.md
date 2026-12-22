# Strategy: Shared questions — one question, several tellings

**Verify:** `just check-fast`
**Queue:** fit

## Overview

Grandma and Grandpa each write their own journal, so today the same memory told twice exists
only as two unrelated entries. This feature lets one person ask **several Journalers the same
question at once** — a Viewer from `/ask`, the Steward from the admin prompt composer. Each
recipient gets an ordinary question in their own pile, answers it in their own journal with
their own audience, and once their answer is published, every reader who may see more than
one answer sees them linked as **tellings** of the same memory ("Grandpa told this too").

Single-writer journals, `visible_entry_filter`, and per-entry audiences are untouched: the
link is one opaque `telling_group_id` column on `prompt` and `entry`, and a linked telling is
only ever found among entries the reader's mirror already holds, so it can never show a reader
something they could not already open. Phased because it adds persisted schema, a new
security guard on a client-supplied value, a Dexie schema version, and UI in three shells.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Link model | Bare `telling_group_id` (String 36, indexed, nullable) on `prompt` and `entry`; no group table | A group has no attributes of its own. Set once at creation, never edited, so no rev bumps on anybody else's rows. |
| Entry's group | Copied server-side from `answered_prompt.telling_group_id` in `create_entry`; never accepted from a client | `answered_prompt_id` is already create-only (`journals/service.py::_PATCHABLE_FIELDS` excludes it), so the copy can never drift. |
| Rejected: mutating an existing entry to join a group | — | Bumping another person's entry `rev` makes their offline edit push against a stale base rev and spawns a spurious conflict copy. This is the reason the "I remember this too" half is deferred (see below). |
| Viewer path group id | Client mints a UUIDv7 (`sync/ids.ts::uuidv7`) and sends one outbox `create` op per recipient, all carrying it | Keeps the ask offline-capable, one op per prompt, exactly like a single ask today. |
| Group guard | `prompts/tellings.py::require_joinable_group`: a group id may be reused only by the person who authored every prompt already in it, and at most once per journal | Stops a Viewer who sees a public prompt's group id from attaching their own question to somebody else's group. Foreign group → the same NotFound as any unreadable id. |
| Steward path group id | Server mints it (`models/base.py::new_id`) in one transaction | Admin screens are online-only already; one commit makes the N prompts atomic. |
| "Also asked" names | `PromptOut.also_asked_names: list[str] \| None`, **writer-only**, filled by one batched query in `api/prompt_out.py::prompts_out` | Same fail-closed shape as `EntryOut.audience_ids` (`api/entry_out.py`). Anything that calls `model_validate` directly gets `None`. |
| Finding tellings | Mirror query (Dexie index on `entries.telling_group_id`), no new endpoint | The pull already delivers exactly the entries the reader may see, so the link inherits `visible_entry_filter` for free and works offline. |
| Anchoring | A Journaler's own entry page shows linked tellings only once that entry is **published**; the question card names who else was asked, never links their answer | Keeps tellings independent (decision made at planning). |

## Architecture Overview

```
backend/
  alembic/versions/c2e7a4d91f30_add_telling_group_id.py     (phase 1, new)
  src/evertold/models/prompt.py, models/entry.py             (phase 1, +column)
  src/evertold/journals/service.py                           (phase 1, create_entry/conflict copy)
  src/evertold/prompts/tellings.py                           (phase 1 new: also_asked_names;
                                                              phase 2: require_joinable_group)
  src/evertold/api/prompt_out.py                             (phase 1, new: prompts_out)
  src/evertold/api/schemas/entries.py, schemas/prompts.py    (phases 1–2)
  src/evertold/api/sync.py, api/prompts.py, api/viewer.py    (phase 1, use prompts_out)
  src/evertold/export/canonical.py, importer/apply.py        (phase 1)
  src/evertold/prompts/composition.py, prompts/service.py    (phase 2)
  src/evertold/sync/push.py                                  (phase 2)
  src/evertold/api/admin/prompts.py                          (phase 2, POST /admin/shared-questions)
frontend/src/lib/
  api/entries.ts, api/prompts.ts, api/adminPrompts.ts        (phase 3)
  sync/db.ts (version 12), sync/prompts.ts, sync/mirror.ts   (phase 3)
  tellings.ts                                                (phase 3, new: pure helpers)
  journaler/promptDisplay.ts, admin/prompts.ts, strings.ts   (phase 3)
  components/AlsoAskChoice.svelte                            (phase 4, new)
  components/OtherTellings.svelte                            (phase 5, new)
frontend/src/routes/
  (viewer)/ask/+page.svelte, admin/journals/[id]/prompts/+page.svelte        (phase 4)
  (journaler)/questions/+page.svelte, lib/components/TodaysQuestion.svelte   (phase 5)
  (viewer)/read/[id]/+page.svelte, (journaler)/entries/[id]/+page.svelte     (phase 5)
docs/ARCHITECTURE.md, GLOSSARY.md, README.md                 (phase 5)
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `api/entry_out.py::entries_out` | Batched, writer-only serialisation pattern for `prompts_out` |
| `prompts/composition.py::compose_custom` / `compose_viewer_prompt` | Render, position, provenance; extract a no-commit builder rather than copy it |
| `prompts/guards.py::_require_reader`, `journals/service.py::_require_journaler` | Existing guards — the group guard is additive, never a replacement |
| `sync/push.py::_apply_prompt_op` | Payload parsing and `OpPayloadError` for the new optional key |
| `sync/ids.ts::uuidv7` | Client-minted group id |
| `components/AskVisibilityChoice.svelte` | Fieldset/label/touch-target markup for `AlsoAskChoice` |
| `viewer/selection.ts::readableJournals` | Candidate journals on `/ask` |
| `api/admin.ts::listPeople` (`AdminPerson.journals`) | Candidate journals on the Steward composer |
| `tests/factories.py` | `make_person`, `make_journal`, `make_grant`, `make_prompt`, `make_entry` |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `multi-journaler-collaboration-phase-01.md` | Schema and serialisation | Columns + migration; entry inherits its question's group; `telling_group_id` on EntryOut/PromptOut; writer-only `also_asked_names`; export/import round-trip | — |
| 2 | `multi-journaler-collaboration-phase-02.md` | Composing shared questions (backend) | Group guard; Viewer asks (REST + outbox) accept a group id; Steward `POST /admin/shared-questions` | 1 |
| 3 | `multi-journaler-collaboration-phase-03.md` | Frontend data layer | Types, Dexie v12 index, `askQuestion` group param, `tellingsFor`, pure helpers, strings, admin API client | 2 |
| 4 | `multi-journaler-collaboration-phase-04.md` | Asking surfaces | `AlsoAskChoice` on `/ask` and the Steward composer | 3 |
| 5 | `multi-journaler-collaboration-phase-05.md` | Answering and reading surfaces + docs | "Also asked" note on question cards; `OtherTellings` on read/entry pages; ARCHITECTURE/GLOSSARY/README | 4 |

## Deferred / Out of Scope for v1

- **"I remember this too"** — a Journaler adding their own telling to an entry that already
  exists. Needs the existing entry to join a group without its `rev` moving (a membership row
  or a group keyed by the root entry's id); noted as possible future work.
- A notification when another telling of your memory is published.
- Showing linked tellings in the feed, search results, or the Markdown export (the JSON
  archive carries `telling_group_id`, so a future combined export can relink them).
- Steward's prompt list showing "also asked …" (admin responses keep `also_asked_names = null`).
- Fan-out (`{each sibling}`) in a shared question — refused; each journal's facts differ.
- A Viewer writing a telling without a journal of their own (the Steward gives them one first).
- `frontend/src/lib/strings.ts` is already past ~1000 lines; splitting it is a separate cleanup.

## End-to-End Verification

After phase 5, by a human (not part of any queue leg):

1. `just check-full` — the pre-push gate.
2. Dev stack with demo seed: as a Viewer holding grants on two journals, open `/ask`, type a
   question, tick "Also ask {second Journaler}", send. Each Journaler's Questions screen shows
   the question with "{other} was asked this too." Answer and publish in both journals.
3. As the Viewer, open either answer at `/read/{id}`: an "Also told by" section links to the
   other. Make one answer private: the link disappears after the next pull.
4. As the first Journaler, open the answer while it is still a draft: no tellings section;
   publish it: the section appears only if they hold a grant on the other journal.
5. As the Steward, compose on `/admin/journals/{id}/prompts` with one extra journal ticked: both
   piles gain the question; a `{each sibling}` template with a box ticked shows the refusal copy.
6. `just test-matrix-fast` for the new fieldset at 200% font scale; check 48px targets by eye.
