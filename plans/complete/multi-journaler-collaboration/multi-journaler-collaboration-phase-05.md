## Phase Context
Phase 5 of 5. Phases 1–4 shipped the backend, the data layer, and both asking surfaces. Shared
questions now land in several piles and answers inherit `telling_group_id`. Available from
phase 3: `promptAlsoAskedNote(prompt)` in `lib/journaler/promptDisplay.ts`;
`otherTellings(entry, candidates, journals, personId): Telling[]` (`Telling = { entryId,
journalerName, own, heading }`) in `lib/tellings.ts`; `entriesInTellingGroup(db, groupId)` in
`lib/sync/mirror.ts`; `strings.tellings.otherTellingsHeading` / `otherTellingLink(name)`. This
phase shows the Journaler who else was asked, shows readers the linked tellings, and documents
the feature.
Strategy: `plans/multi-journaler-collaboration/strategy-multi-journaler-collaboration.md`.
Run after `multi-journaler-collaboration-phase-04.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

# Plan: Shared questions — answering and reading surfaces, docs

## Context
Two decisions from planning drive this phase: the question card **names** who else was asked
but never links their answer (tellings stay independent), and a Journaler's own entry shows its
linked tellings only once it is **published**.

Paths in the steps below that start with `lib/` or `routes/` are relative to `frontend/src/`.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Questions list card | `frontend/src/routes/(journaler)/questions/+page.svelte` (`promptPrivacyNote` usage ~line 120) |
| Today's question card | `frontend/src/lib/components/TodaysQuestion.svelte` (`todays-question-text` ~line 131) |
| Viewer read page | `frontend/src/routes/(viewer)/read/[id]/+page.svelte` (`EntryArticle` children ~lines 114–170, `engine.subscribe` pattern) |
| Journaler entry page | `frontend/src/routes/(journaler)/entries/[id]/+page.svelte` (`EntryArticle` children ~line 49) |
| Auth / journals / engine | `#lib/sync/session.ts::readAuth`, `#lib/sync/journals.ts::cachedJournals`, `#lib/sync/engine.ts::engine`, `#lib/sync/db.ts::db` |
| Routes | `resolve('/(viewer)/read/[id]', { id })`, `resolve('/(journaler)/entries/[id]', { id })` from `$app/paths` |
| Existing tests | `frontend/src/lib/journaler/questionsPage.svelte.test.ts`, `frontend/src/lib/viewer/readPage.svelte.test.ts`, `frontend/src/lib/journaler/entryReadPage.svelte.test.ts` |
| Docs | `docs/ARCHITECTURE.md` (§Data model ~line 76, §Question visibility ~line 165), `GLOSSARY.md` (§Prompts ~line 52), `README.md` |

## Approach
`OtherTellings.svelte` owns its own loading (auth, journals, the group query) so each page mounts
it with one line and the two pages cannot drift; it refreshes on every engine tick, so a telling
made private or trashed disappears after the next pull exactly like the entry itself. It renders
nothing when there is nothing to show — no empty heading. The anchoring rule is the caller's
job: the Journaler page mounts it only for a published entry. Docs record the link model, the
writer-only `also_asked_names`, the group guard, and the deferred "I remember this too" half.

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — "Was asked this too" on question cards
**Model:** sonnet — one derived line in two places.
- `routes/(journaler)/questions/+page.svelte`: import `promptAlsoAskedNote`; add
  `{@const alsoAsked = promptAlsoAskedNote(question)}` beside `privacyNote`, and render
  `{#if alsoAsked}<p class="text-neutral-600" data-testid="question-also-asked">{alsoAsked}</p>{/if}`
  directly after the privacy note.
- `lib/components/TodaysQuestion.svelte`: same note under the question text
  (`data-testid="todays-question-also-asked"`), same classes as the card's other secondary text.
  Text only — no link to another person's answer (anchoring decision).

### Step 2 — `OtherTellings.svelte`
**Model:** sonnet — self-loading list component with a specified contract.
New `frontend/src/lib/components/OtherTellings.svelte`:
- Props: `entry: MirrorEntry`.
- State: `tellings = $state<Telling[]>([])`; a `refreshToken` counter guarding out-of-order
  loads (same reasoning as `ask/+page.svelte::refreshAsked`).
- `async function refresh()`: return `[]`-state when `entry.telling_group_id` is null/undefined;
  else `Promise.all([readAuth(db), cachedJournals(), entriesInTellingGroup(db, group)])`; when
  auth is null show nothing; else `tellings = otherTellings(entry, rows, journals, auth.person_id)`.
  Swallow read failures to an empty list (a missing link is not an error worth telling an elder).
- `$effect` re-running `refresh()` when `entry.id` changes, plus
  `$effect(() => engine.subscribe(() => void refresh()))`.
- Markup, only when `tellings.length > 0`:
  `<section class="no-print mt-8" data-testid="other-tellings">` →
  `<h2 class="text-xl font-semibold">{strings.tellings.otherTellingsHeading}</h2>` →
  `<ul class="mt-3 flex flex-col gap-3">`, each `<li>` an `<a class="flex min-h-touch items-center …">`
  whose `href` is `own ? resolve('/(journaler)/entries/[id]', { id }) : resolve('/(viewer)/read/[id]', { id })`,
  text `strings.tellings.otherTellingLink(t.journalerName)` with `t.heading` as secondary text,
  `data-testid="other-telling-link"`. Match link styling already used for entry links on the
  feed (`routes/(viewer)/feed/+page.svelte` ~line 143).
- Docstring: findings come only from the mirror, so visibility is inherited from the pull and
  never re-decided here; the anchoring rule lives with the caller.

### Step 3 — Mount on both entry pages
**Model:** sonnet — two one-line mounts with one guard.
- `routes/(viewer)/read/[id]/+page.svelte`: mount `<OtherTellings {entry} />` inside the
  `EntryArticle` children, after `ReactionSentences` and before the ask/reaction controls.
- `routes/(journaler)/entries/[id]/+page.svelte`: mount
  `{#if entry.status === 'published'}<OtherTellings {entry} />{/if}` after `ReactionSentences`,
  before the edit link, with a short comment: "Only once published: a Journaler writes their
  telling without reading the others first (shared-questions plan, anchoring decision)."

### Step 4 — Tests and docs
**Model:** sonnet — tests from the table; docs edits to named sections.
Tests: new `frontend/src/lib/components/OtherTellings.svelte.test.ts` (seed the test Dexie via
`lib/sync/test-helpers.ts`), extend `lib/journaler/questionsPage.svelte.test.ts` and
`lib/journaler/entryReadPage.svelte.test.ts`.
Docs (public: generic wording, no internal tracking-doc references):
- `docs/ARCHITECTURE.md` §Data model: add `telling_group_id?` to the `entry` and `prompt`
  lines. Add `### Shared questions` after §Question visibility, 8–15 lines: one question to
  several Journalers = one prompt per journal sharing `telling_group_id`; the answer copies it at
  creation and it is never patched; readers find tellings only in their mirror, so
  `visible_entry_filter` governs them with no new predicate; `also_asked_names` is writer-only
  (`api/prompt_out.py`); `prompts/tellings.py::require_joinable_group` admits a client-minted id
  only for its own asker and once per journal; the Steward path is one transaction; a Journaler
  sees linked tellings only after publishing. One sentence: linking an existing entry to a new
  telling is not supported, because joining a group must never move another person's entry `rev`.
- `GLOSSARY.md` §Prompts: **Shared question** — one question sent to several Journalers at once;
  each answers in their own journal. **Telling** — one Journaler's answer to a shared question;
  the answers are linked as tellings of the same memory.
- `README.md`: one bullet in the feature list (find the existing list of what the app does):
  "Ask Grandma and Grandpa the same question; read their two tellings side by side."

## Tests
| Test name | Setup | Expected |
|---|---|---|
| `questions card names the other recipients` | mirror prompt with `also_asked_names: ['Grandpa']` | `question-also-asked` reads "Grandpa was asked this too." |
| `questions card silent without names` | `also_asked_names` null | no `question-also-asked` |
| `OtherTellings lists a readable telling with the right route` | entry in "g"; second published entry in "g" in a mirrored journal of someone else | one link to `/read/{id}` with that Journaler's name |
| `OtherTellings links own telling to the Journaler page` | reader is the other entry's Journaler | link to `/entries/{id}` |
| `OtherTellings renders nothing alone or without a group` | no siblings; `telling_group_id` null | no `other-tellings` section |
| `OtherTellings drops a telling after a pull trashes it` | sibling marked `is_deleted: 1`, engine tick | section disappears |
| `Journaler draft hides tellings` | own entry `status: 'draft'` with a published sibling | no `other-tellings` |
| `Journaler published shows tellings` | same, `status: 'published'` | section present |

## Verification
- `just check-fast`
- `just test-matrix-fast` (new section on the read page at 200% font scale)
