# Plan: Life facts & personalization — Phase 8: Facts UI, e2e & docs

## Notes for future plans (from phase 7)

- **`vite.config.ts` now has three Vitest projects, and a filename routes a spec to one.**
  `server` (node) takes `src/**/*.test.ts` *except* `*.svelte.test.ts` and `src/lib/sync/**`;
  `idb` (node + `fake-indexeddb`) takes `src/lib/sync/**/*.test.ts`; the new `client` (jsdom)
  takes `src/**/*.svelte.test.ts`. Phase 7 added `client` — the plan assumed it already
  existed. It needs `resolve: { conditions: ['browser'] }`, or Vitest's SSR pipeline hands
  back Svelte's *server* build and `mount()` throws `lifecycle_function_unavailable`. New
  devDeps: `@testing-library/svelte`, `@testing-library/jest-dom`,
  `@testing-library/user-event`, `jsdom`; shared setup in
  `frontend/src/lib/components/test-setup.ts`.
- **Naming a component spec `*.test.ts` instead of `*.svelte.test.ts` makes it silently not
  run.** That is exactly what had happened to `src/lib/admin/issued.svelte.test.ts` before
  phase 7 (it matched no project at all). Any new guided-form or facts-panel spec must carry
  the `.svelte.test.ts` suffix.
- **`FactContext` is a plain object, not a class.** `context.collection(rel)` does not exist —
  use the free function `collectionOf(context, relation)` from `$lib/prompts/facts`. A class
  survives neither `$state` proxying nor a structured clone.
- **`buildContext` is the only eligibility gate on the client** (`deleted_at === null &&
  status === 'confirmed'`). Do not re-filter at call sites, and do not hand it suggestions
  expecting them to personalize anything — the facts UI must show suggestions *as suggestions*
  through a different read.
- **The TS engine's `missing` / `usedFactIds` are sorted, deduped `readonly string[]`**, not
  Sets and not Python's `frozenset`. Compare with `toEqual` on a sorted array.
- **Nothing may edit `shared/template-cases.json` on one side only.** It is executed by
  `backend/tests/test_template_conformance.py` *and*
  `frontend/src/lib/prompts/template.conformance.test.ts`. Any grammar change is: edit the
  fixture, then make both suites pass. A missing fixture is a hard failure, never a skip.
- **Engine vocabulary never reaches a screen.** `$lib/prompts/labels.ts`
  (`relationLabel`, `missingLabel`, `joinLabels`) is the single translation from `hometown` /
  `each sibling` / `age_in(1972)` to elder-facing words, backed by
  `strings.prompts.relationLabels` and `strings.prompts.variableNames`. The facts UI should
  reuse `relationLabel` rather than mint a second set of relation nouns.
- **`PromptComposer` gained `onfanout` and `context`, both optional and both defaulting to
  null.** With `context === null` it behaves exactly as it did before: no helper, no preview,
  no fan-out routing. A third caller that has no facts to offer can still mount it bare.
- **The composer's preview is local and undebounced by design** — it never calls
  `/prompts/preview`. That endpoint still exists for the Viewer path and for parity checking.
  Fan-out *queueing* remains online-only; the composer disables submit when `onfanout === null`
  **or** `navigator.onLine === false`.
- **The admin prompts page routes compose and fan-out through `submitQuestion`, which
  re-throws after setting `error`.** The older `run()` helper resolves on failure, which tells
  the composer the words were accepted and blanks the box. Any new admin write that feeds a
  component holding user-typed text must re-throw the same way.
- **Braces that are not a valid token (`{}`, `{name(`) are left verbatim by both engines** —
  only `[[`/`]]` are scrubbed. This was verified against Python, not assumed. Do not "fix" it
  on one side.

## Phase Context

Phase 8 of 8. Phases 1–7 built the engine (both languages), the fact domain and its sync, the
personalized era-aware draw, the fan-out API, and the upgraded composer. Everything works —
but nobody can enter a life fact from a screen yet.

This phase adds the two screens: a gentle guided form for the Journaler ("When were you born?",
"Who are your brothers and sisters?") and the Steward's admin facts panel with a suggestion
inbox. Then it proves the whole feature end to end in Playwright and updates the docs.

Run this after `life-facts-personalization-phase-07.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

This is the phase an elder actually touches, so `docs/UX-PRINCIPLES.md` is binding rather than
advisory: one question per screen, autosave with no unsaved-changes modal, ≥48px targets,
plain-language copy, and every path working offline. The Steward's panel is where the same data
is administered and where a Viewer's suggestion is accepted or declined.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Offline fact facade (mirror + outbox) | `frontend/src/lib/sync/facts.ts` (phase 4) |
| Client context builder | `frontend/src/lib/prompts/facts.ts::buildContext` (phase 7) |
| Steward online fact REST | `frontend/src/lib/api/facts.ts` (phase 4) |
| Journaler shell, tab bar, settings sheet | `frontend/src/routes/(journaler)/+layout.svelte`, `frontend/src/lib/components/SettingsSheet.svelte` |
| Elder-facing screen to imitate (mirror-first load, `engine.subscribe` refresh, testids) | `frontend/src/routes/(journaler)/questions/+page.svelte` |
| Autosave with no modal | `frontend/src/lib/journaler/autosave.ts`, used by `EntryEditor.svelte` |
| Steward admin page shape | `frontend/src/routes/admin/journals/[id]/prompts/+page.svelte` |
| Copy module | `frontend/src/lib/strings.ts` (`titles`, `journaler`, `admin`, and the new `facts` section) |
| Playwright helpers | `frontend/e2e/journaler.ts`, `frontend/e2e/steward.ts`, `frontend/e2e/global-setup.ts` |
| Closest e2e to model | `frontend/e2e/prompt-loop.spec.ts`, `frontend/e2e/journaler-prompts.spec.ts` |
| Accessibility sweep that will pick up the new routes | `frontend/e2e/a11y.spec.ts` |

## Approach

The guided form is a **card sequence, not a form**: one question visible at a time, a large
answer control, and Back/Next. It autosaves each answer on blur through `sync/facts.ts`
(mirror + outbox), so an elder who closes the app mid-way loses nothing and never sees a
"discard changes?" dialog. Sibling and child entry is a repeating "add another" list rather
than a fixed number of rows.

It is reached from the **Settings sheet**, not a fifth bottom tab: the tab bar holds four items
today and UX-PRINCIPLES treats the bar as the elder's whole map of the app. "About you" is
something they visit once, not somewhere they live.

The Steward panel is a plain table plus a **Suggestions** section at the top — the only place a
Viewer's proposal is visible until the phase-8-of-MVP viewer screens exist. Confirm and Decline
are the two actions, and Decline is a soft delete, never a hard one.

## Implementation Steps

### Step 1 — `frontend/src/lib/components/FactForm.svelte`
**Model:** opus — the elder-facing autosave, one-question-per-card flow, and the never-lose-input rule are the phase's real design work.

A self-contained card component driving one slot at a time. Props:
`{ journalId: string; facts: MirrorFact[]; onSaved?: () => void; testId?: string }`.

Slot definitions live in a local `const SLOTS` array so the sequence is data, not markup:

| Slot | Question copy | Control | Writes |
|---|---|---|---|
| `birth` | "When were you born?" | year `<input type="number" inputmode="numeric">`, min 1800 | `role='self'`, `kind=person`, `name` = the Journaler's display name, `birth_year` |
| `hometown` | "Where did you grow up?" | text input | `role='hometown'`, `kind=place`, `name` |
| `spouse` | "Who did you marry?" | text input + optional year | `relation=spouse`, `kind=person` |
| `siblings` | "Who are your brothers and sisters?" | repeating name + optional birth-year rows, "Add another" | one `relation=sibling` fact per row |
| `children` | "Who are your children?" | same repeating shape | one `relation=child` fact per row |

Rules:

- **Every slot is skippable.** A Next with an empty field writes nothing and moves on. Missing
  facts are the designed-for case (the engine degrades gracefully), so the form must never
  block on one.
- **Autosave on blur and on Next**, through `saveFact` from `$lib/sync/facts` — no Save button,
  no unsaved-changes modal (UX-PRINCIPLES §9).
- A save failure shows a quiet `role="status"` line and **keeps the typed value in the field**,
  matching `PromptComposer`'s rule. The outbox already retries, so the copy says so rather than
  asking the elder to do anything.
- Progress reads "Question 2 of 5" in words, not a bar.
- Each control is `min-h-touch-lg`; the year input never uses a spinner-only affordance.
- `data-testid` on every control: `fact-form`, `fact-slot-{slot}`, `fact-input-{slot}`,
  `fact-next`, `fact-back`, `fact-add-another`, `fact-status`.

### Step 2 — `frontend/src/routes/(journaler)/about/+page.svelte`
**Model:** sonnet — a route that composes the Step 1 component using the exact mirror-load pattern from the questions page.

- `<svelte:head><title>{strings.titles.about}</title></svelte:head>` (add the title string).
- Resolve the journal with `ownJournalId()`, load facts with `listFacts(journalId)` from
  `$lib/sync/facts`, render `<FactForm>`, and refresh on `engine.subscribe` — the same three
  `$effect` blocks the questions page uses, for the same reasons (cache-first, and a background
  sync must correct the screen).
- Below the form, a read-back list: "Here's what we know about you" with each fact and a
  "Change" link that jumps the form to that slot. This is what makes the screen useful on a
  second visit rather than an interrogation.
- Loading and offline states reuse `strings.errors.loading` / `strings.errors.offline`.

Add the entry point in `frontend/src/lib/components/SettingsSheet.svelte`, next to the existing
trash link: a `min-h-touch` link to `/about` labelled `strings.journaler.aboutYou`. Do **not**
add a fifth bottom tab.

### Step 3 — `frontend/src/routes/admin/journals/[id]/facts/+page.svelte`
**Model:** sonnet — an online-only admin screen modelled directly on the existing admin prompts page.

- Title `strings.titles.adminFacts`.
- `listJournalFacts(journalId)` from `$lib/api/facts` on mount.
- **Suggestions** section first, rendering only `status === 'suggested'` rows, each with the
  suggester's name, Confirm (`confirmFact`) and Decline (`trashFact`) buttons, and an empty
  state. Decline's copy must say the suggestion is kept in the trash, not deleted.
- **Details** table for confirmed facts, grouped: the two singleton roles first, then each
  relation group. Inline add and edit through `saveJournalFact`; Remove is `trashFact` with a
  confirm step (this writes into someone else's journal, so it gets the extra beat).
- A link to this page from `frontend/src/routes/admin/journals/[id]/+page.svelte` (or the
  journals list, whichever holds the existing per-journal links — check
  `frontend/src/lib/admin/people.ts` and the journals route for the established pattern).

### Step 4 — Copy
**Model:** haiku — additive string entries with no logic; every one is referenced by a named test or component above.

`frontend/src/lib/strings.ts`: add `titles.about`, `titles.adminFacts`,
`journaler.aboutYou`, and a new top-level `facts` section holding every question, label, empty
state, and error line used in Steps 1–3. Follow the file's existing convention: plain functions
for anything interpolated (`facts.progress(step, total)`), plain strings otherwise.

### Step 5 — `frontend/e2e/fanout.spec.ts`
**Model:** opus — the acceptance test for the entire feature; the assertions decide whether the brief was actually met.

One spec, using `steward.ts` and `journaler.ts` helpers and `global-setup.ts`'s existing
bootstrap:

```
test('a steward fills facts, fans out a question, and the elder answers one', …)
```

Steps, each with an explicit assertion:

1. Steward signs in → journal → **Facts** → sets birth year 1942 and hometown "Dayton".
2. Adds four siblings: Alan (1938), Ruth (1944), Peggy (1947), Tom (1950).
3. Goes to **Questions** → types `A memory of {each sibling}?` → the preview reads
   **"This will become 4 questions"** and lists all four names.
4. Submits → the pile shows four new questions, one per sibling, and **no** row shows a raw
   `{` token.
5. Journaler signs in → **My questions** → the four are present.
6. Answers the Ruth one → after publishing, the remaining three are still listed and the Ruth
   one is gone from the pile.
7. Steward renames "Ruth" to "Ruth Ann" → the three queued questions are **unchanged**
   (frozen-text assertion).

Add a second, smaller test in the same file:

```
test('a journaler edits their own facts offline', …)
```

using the offline pattern from `frontend/e2e/offline.spec.ts` (`context.setOffline(true)`):
open `/about` offline, change the hometown, assert the value persists across a reload while
still offline, then go online and assert it reaches the server.

### Step 6 — Docs
**Model:** haiku — documentation edits only, each one a specific stated change.

- `docs/ARCHITECTURE.md`: in the §Data model block, update the `life_fact` line to include
  `role?`, `status`, `suggested_by_person_id?`, and the `prompt` line to include
  `source_fact_id?` and `render_context`. In §Prompts pipeline, replace the
  "variables like `{name}`, `{age_in(1972)}`, `{hometown}`, `{sibling.name}`" sentence with the
  frozen grammar from the strategy doc (including `[[…]]` and `{each …}` — note that
  `{sibling.name}` was never implemented and `{each sibling}` is its real form), and add one
  sentence on where each half runs: the engine exists in Python and TypeScript, pinned by
  `shared/template-cases.json`.
- `GLOSSARY.md`: add **Life fact**, **Fan-out**, **Template prompt**, **Suggestion**, and
  **Enrichment clause**, each one sentence, using the terms exactly as the code does.
- `README.md`: one bullet under the feature list for life facts and personalization.
- `docs/FUTURE-IDEAS.md`: add the four deferred items from the strategy doc's "Deferred" list
  (family-tree visualization, per-instance sub-variables, offline fan-out queueing, automatic
  re-fan-out), each with a sentence on why it was deferred. Create the file if it does not
  exist, matching the style of the other `docs/` files.
- `shared/README.md` (created in phase 2): confirm it explains that both stacks consume the
  fixture and that neither may add a language-specific dependency to `shared/`.

### Step 7 — QA handoff
**Model:** opus — cross-cutting verification of a feature that spans five layers and two languages.

After the suites pass, hand the whole feature to the `qa-boundary-tester` agent per the
user-global workflow, scoped to: the template engine's boundary behaviour in **both**
languages, the fan-out atomicity path, the fact-service year validation, and the offline
fact-editing path. Fix what it finds before reporting the phase complete.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `FactForm autosaves an answer on blur` (vitest) | type a birth year, blur | one `facts` mirror row and one outbox op |
| `FactForm skips an empty slot without writing` (vitest) | Next on an empty field | no mirror row, no outbox op |
| `FactForm keeps the typed value when a save fails` (vitest) | `saveFact` rejects | field still holds the value, quiet status line shown |
| `FactForm adds multiple siblings` (vitest) | three "Add another" rows filled | three `relation=sibling` facts |
| `FactForm shows no unsaved-changes dialog on navigate` (vitest) | dirty field, navigate | no dialog, value persisted |
| `FactForm reports progress in words` (vitest) | second slot | "Question 2 of 5" |
| `about page renders from the mirror with no network` (vitest) | mirror pre-seeded, fetch stubbed to reject | facts listed, no error state |
| `admin facts page lists suggestions separately` (vitest) | 1 suggested, 2 confirmed | suggestion appears only in the Suggestions section |
| `admin facts confirm calls confirmFact` (vitest) | click Confirm | correct endpoint called, row moves to Details |
| `admin facts decline soft-deletes` (vitest) | click Decline | `trashFact` called; copy mentions the trash |
| `fanout.spec.ts` — full flow (playwright) | see Step 5 | all seven assertions pass |
| `fanout.spec.ts` — frozen text (playwright) | rename a sibling after queueing | queued questions unchanged |
| `fanout.spec.ts` — offline fact edit (playwright) | offline `/about` edit, reload, go online | value survives the reload and reaches the server |
| `a11y.spec.ts` covers the new routes | add `/about` and the admin facts route to the existing sweep | zero axe violations |
| `titles.spec.ts` covers the new routes | add both routes | each has a distinct, descriptive `<title>` |

Shared fixture paths: `frontend/e2e/global-setup.ts`, `journaler.ts`, `steward.ts`;
client-project Vitest for `*.svelte.test.ts`.

## Verification

```powershell
cd frontend
npm run test:unit -- --run
npm run check
npm run lint
npx playwright test e2e/fanout.spec.ts e2e/a11y.spec.ts e2e/titles.spec.ts e2e/offline.spec.ts
```

```powershell
cd backend
uv run pytest -n auto
uv run ruff check src tests
uv run ruff format --check src tests
```

Full-feature manual pass — run the seven-step smoke script in
`plans/life-facts-personalization/strategy-life-facts-personalization.md` §End-to-End
Verification against a fresh database:

```powershell
cd backend; uv run alembic upgrade head
just dev   # or the project's documented dev command
```
