# Plan: Life facts & personalization — Phase 7: TypeScript engine & composer upgrades

## Notes for future plans (from phase 6)

- **`preview_fanout` splits on `is_fanout(text)`, not on `expand()`'s return.** A non-fan-out
  template reports the *plain render's* own `resolved`/`missing`/`rendered_text`; `expand()`
  returns `resolved=False` for "there is no `{each …}` here", which would read to the composer
  as a broken template. The TS port must reproduce this split or the offline preview will
  disagree with the server's.
- **`rendered_text` is `""` for a real fan-out**, deliberately: a plain render strips
  `{each sibling}` and emits "A memory of?". The instance list is the preview in that case.
  Do not "fix" the empty string.
- **The fan-out routes are online-only and must stay that way.** A fan-out expands against the
  collection as it stands now and writes N rows in one transaction; an outbox replay would
  queue against a collection nobody previewed. Phase 7 may preview offline (pure function, no
  writes) but must **not** add an offline queue verb for `fanout`.
- **`FanoutComposeOut.from_prompts` identifies the parent by `state is PromptState.template`,**
  not by list position, so the non-fan-out fall-through (`parent: null`) needs no flag. Keep
  that rule if the shape changes.
- **Children freeze `rendered_text` at queue time and there is no re-render path.** That is the
  entire implementation of "collections update later fan-outs, not already-queued ones" — do
  not add re-rendering anywhere.
- **`_next_custom_position` is shared by `compose_custom` and `compose_fanout`.** Both read
  "the bottom of the pile" outside any lock, so two concurrent composes on one journal can
  land on the same `position` — confirmed by
  `test_prompt_fanout.py::test_compose_fanout_concurrent_calls_can_collide_on_position`, which
  **asserts the gap still exists** and must be updated when it is closed. `list_pile` breaks
  the tie deterministically on `created_at`, which is why this was left as-is rather than
  fixed inside phase 6's scope. The fix, if taken, is `_journal_offer_lock`'s pattern applied
  to the write half only — `compose_fanout`'s fall-through calls `compose_custom`, so a naive
  shared `threading.Lock` around both would deadlock.
- **`PromptOut` now carries `parent_prompt_id`, `source_fact_id`, and `render_context`,** and
  the frontend `Prompt` interface has all three as required fields. Any new full `Prompt`
  literal must set them (`sync/prompts.ts` and `sync/test-helpers.ts` are the existing two).

## Phase Context

Phase 7 of 8. Phase 2 froze the grammar into `shared/template-cases.json`; phase 4 put the
journal's facts in the client mirror (`confirmedFacts`); phase 6 shipped the preview and
fan-out endpoints and their API clients.

This phase ports the engine to TypeScript so the composer previews **offline**, proves the two
implementations agree by running the same fixture, and upgrades `PromptComposer` with a
friendly insert-variable helper and a live preview that shows "This will become 4 questions"
before anything is queued.

Run this after `life-facts-personalization-phase-06.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/life-facts-personalization/strategy-life-facts-personalization.md` for why the
engine ships twice.

## Context

The Journaler's composer works with no signal today (`sync/prompts.ts::composePrompt` writes
the mirror and the outbox). A preview that required the network would quietly break that, and
UX-PRINCIPLES forbids an elder-facing screen that only half-works offline. So the engine is
ported — and the port is made safe by a single golden fixture both stacks execute.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The contract both engines satisfy | `shared/template-cases.json` (phase 2) |
| Python reference implementation to translate | `backend/src/evertold/prompts/{agemath,facts,template}.py` |
| Client fact reads (live, confirmed-only) | `frontend/src/lib/sync/mirror.ts::confirmedFacts` (phase 4) |
| Wire fact shape | `frontend/src/lib/api/facts.ts::LifeFact` (phase 4) |
| Online preview/fan-out clients | `frontend/src/lib/api/prompts.ts`, `adminPrompts.ts` (phase 6) |
| Offline compose path | `frontend/src/lib/sync/prompts.ts::composePrompt` |
| Component to upgrade (already caller-agnostic) | `frontend/src/lib/components/PromptComposer.svelte` |
| Copy module (all user-facing strings) | `frontend/src/lib/strings.ts` — `prompts` and `adminPrompts` sections |
| Elder-facing component conventions (runes, `data-testid`, quiet `role="status"` errors) | `frontend/src/lib/components/EntryEditor.svelte`, `VisibilityOverride.svelte` |
| Vitest projects (`server` = node, excludes `src/lib/sync`) | `frontend/vite.config.ts` |

## Approach

The port is a **literal translation**, not a re-design: same function names, same argument
order, same return shapes (`RenderResult`, `FanoutPlan`, `FactContext`). Anything that reads
differently between the two files is a bug waiting to happen, so the TypeScript module carries
a header comment naming its Python counterpart and the fixture that pins them together.

The composer gains two pieces of UI and no new responsibilities: `VariableHelper.svelte` inserts
a token at the cursor with plain-language labels ("their age in a year…"), and a debounced
preview renders the current text against the mirror's facts. When the text is a fan-out, the
preview lists the concrete questions and the submit button's label changes to name the count,
so nobody queues four questions believing they queued one.

Two JavaScript traps get explicit attention: `String.prototype.replace` treats `$&` and `$1` in
a *replacement string* as capture references, so every substitution uses a replacer **function**
(a sibling named "Ruth $ Co" must survive); and `RegExp` objects with `/g` carry `lastIndex`
state, so every pattern is either non-global or re-created per call.

## Implementation Steps

### Step 1 — Port the arithmetic: `frontend/src/lib/prompts/agemath.ts`
**Model:** sonnet — a mechanical translation of a fully-specified module, backed by the conformance fixture and its own unit tests.

Direct translation of `backend/src/evertold/prompts/agemath.py`: `ageIn`, `yearWhenAge`,
`eraRange`, `formatEra`, `isPlausibleBirthYear`, and the `ERA_DASH`, `MAX_PLAUSIBLE_AGE`,
`MIN_PLAUSIBLE_YEAR` constants. `null`, not `undefined`, for the "no answer" case — it matches
the wire shape (`birth_year: number | null`) and avoids an accidental `undefined` slipping
through a `??`.

Header comment must name `backend/src/evertold/prompts/agemath.py` as the counterpart and
`shared/template-cases.json` as the thing that keeps them honest.

### Step 2 — Port the context: `frontend/src/lib/prompts/facts.ts`
**Model:** sonnet — mechanical translation; the sort key and confirmed-only filter are already specified and fixture-pinned.

`FactRef`, `FactContext`, `EMPTY_CONTEXT`, `buildContext(facts: LifeFact[]): FactContext`,
`ROLE_SELF`, `ROLE_HOMETOWN`. Same eligibility rule (`deleted_at === null && status ===
'confirmed'`) and the same sort key — unknown birth years last, then `name` compared with
`localeCompare` under an explicit `'en'` locale and `{ sensitivity: 'base' }` so the ordering
matches Python's `casefold()` rather than the test machine's locale.

`collections` is a `Record<string, readonly FactRef[]>` pre-populated with every relation, and
`collection(relation)` is exported as a free function `collectionOf(context, relation)` — Svelte
5 runes state is a plain object, so a class with methods would be awkward to pass around.

### Step 3 — Port the engine: `frontend/src/lib/prompts/template.ts`
**Model:** opus — regex-replacement semantics differ between the languages; this is where a mechanical translation silently diverges.

`render(templateText, context, era?)` → `RenderResult`, and `expand(templateText, context,
era?)` → `FanoutPlan`, plus `fanoutRelations`, `isFanout`, `normalize`, `SCALAR_NAMES`,
`FUNCTION_NAMES`, `FANOUT_RELATIONS`.

Translation notes that must appear as comments in the file:

- The token pattern uses **named groups** (`(?<relation>…)`, `(?<name>…)`, `(?<arg>…)`) —
  supported in every browser the PWA targets and in Node — so the two implementations read
  identically.
- Every `.replace` call passes a **function**, never a string, because `$&`/`$1` in a
  replacement string are capture references. A fact named `"Ruth $1 Smith"` is the test case.
- The clause pattern is rebuilt per call (or declared without `/g` and driven by
  `matchAll`) so no `lastIndex` leaks between renders.
- The clause pass runs before the token pass, exactly as in Python.
- `normalize` applies the same three substitutions in the same order.

### Step 4 — The conformance test
**Model:** opus — if the loader silently fails to find the fixture, the whole cross-language guarantee evaporates with a green tick.

`frontend/src/lib/prompts/template.conformance.test.ts`:

```ts
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

// Resolved from this file, not from cwd: the `server` Vitest project runs from `frontend/`,
// but a future runner may not. A missing fixture is a hard failure, never a skip -- a
// silently-skipped conformance suite is worse than no conformance suite.
const FIXTURE = fileURLToPath(new URL('../../../../shared/template-cases.json', import.meta.url));
```

Two `describe.each` blocks over `render_cases` and `fanout_cases`, asserting text, `resolved`,
sorted `missing`, and each instance's `fact_id` + `text` — the same assertions
`backend/tests/test_template_conformance.py` makes, in the same order. Plus one test that the
fixture's `version` is `1`, so bumping the fixture forces both sides to be revisited.

Runs under the `server` Vitest project (it lives outside `src/lib/sync`), which is
`environment: 'node'` — `node:fs` is available.

### Step 5 — `frontend/src/lib/components/VariableHelper.svelte`
**Model:** sonnet — a new single-purpose component modelled on the existing `VisibilityOverride.svelte` chip pattern.

A row of chips that insert a token at the cursor. Props:
`{ onInsert: (token: string) => void; context: FactContext; testId?: string }`.

Each chip is a `min-h-touch` button with plain-language copy from `strings.ts` — never the raw
token:

| Label | Inserts | Shown when |
|---|---|---|
| "their name" | `{name}` | always |
| "where they grew up" | `{hometown}` | always |
| "their husband or wife" | `{spouse}` | always |
| "their age in a year…" | `{age_in(1972)}` | always — the year is a placeholder the writer edits |
| "the year they turned…" | `{year_when_age(30)}` | always |
| "for each of their children…" | `{each child}` | `collectionOf(context, 'child').length > 0` |
| "for each of their brothers and sisters…" | `{each sibling}` | `collectionOf(context, 'sibling').length > 0` |

Collection chips are **hidden, not disabled**, when the journal has nobody in that group:
offering an elder a button that produces an error is exactly the trap UX-PRINCIPLES §7 warns
about. A short line below the chips names what is missing, kindly, from `strings.ts`.

### Step 6 — Upgrade `frontend/src/lib/components/PromptComposer.svelte`
**Model:** opus — a shared component with two existing callers plus a phase-8 third; the debounce, the offline fallback, and not clearing text on failure are all invariants.

New optional props, defaulted so **both existing call sites keep working untouched**:

```ts
let {
    onsubmit,
    onfanout = null,          // (text) => Promise<unknown>; when null, fan-out is unavailable
    context = null,           // FactContext | null; when null, no preview and no helper
    label = strings.prompts.composeLabel,
    ...
}: {
    onsubmit: (text: string) => Promise<unknown> | unknown;
    onfanout?: ((text: string) => Promise<unknown>) | null;
    context?: FactContext | null;
    ...
} = $props();
```

Behaviour:

- `$derived` preview: `context === null ? null : expand(text, context)` when `isFanout(text)`,
  otherwise `render(text, context)`. Pure and synchronous — no debounce is needed for a local
  pure function on ≤280 characters, and a debounce would make the preview feel laggy on the
  slow devices this app targets. (The *network* preview endpoint is not used here at all; it
  exists for phase 8's Viewer path and for parity checking.)
- Preview box (`data-testid="{testId}-preview"`) renders:
  - non-fan-out, resolved → the concrete sentence
  - non-fan-out, unresolved → the degraded sentence plus a quiet note naming what is missing
  - fan-out with members → `strings.prompts.fanoutCount(n)` ("This will become 4 questions")
    and a `<ul>` of the concrete questions, `data-testid="{testId}-preview-item"`
  - fan-out with no members → the kind "nobody in that group yet" line, and submit stays
    enabled for the plain path only if the text still renders (it will not — a bare
    `{each sibling}` is unresolvable), otherwise submit is disabled with the reason shown
- Submit routes to `onfanout` when the text is a fan-out **and** `onfanout` is non-null;
  otherwise to `onsubmit`. When the text is a fan-out and `onfanout` is null (offline
  Journaler), submit is disabled and `strings.prompts.fanoutNeedsConnection` explains why —
  the typed words stay in the box.
- The existing "never clear on failure" behaviour is preserved verbatim, including the comment
  explaining it.
- `<VariableHelper>` renders above the textarea only when `context !== null`, and its
  `onInsert` splices the token at the textarea's `selectionStart`, then restores focus and
  places the caret after the inserted token.

### Step 7 — Wire the two existing call sites
**Model:** sonnet — two small, well-specified page edits that the new component tests already cover.

- `frontend/src/routes/(journaler)/questions/+page.svelte`: load the journal's facts from the
  mirror (`confirmedFacts(db, journalId)` → `buildContext`) in the same `$effect` that loads
  the pile, refresh it on the existing `engine.subscribe` callback, and pass `context` plus
  `onfanout={(text) => composeFanout(journalId, text)}` from `$lib/api/prompts`. `onfanout` is
  passed unconditionally; it will simply fail while offline, which the composer surfaces as the
  quiet status line it already renders — *and* the pre-submit check above disables the button
  when `navigator.onLine === false`.
- `frontend/src/routes/admin/journals/[id]/prompts/+page.svelte`: load facts via
  `listJournalFacts` from `$lib/api/facts` (online REST — the Steward path is online anyway),
  build the context, and pass `onfanout={(text) => composeJournalFanout(journalId, text)}`.
  After a successful fan-out, refresh the prompt list so the new questions appear.

### Step 8 — Copy and tests
**Model:** haiku — string additions plus test files generated from the Tests table; no judgment calls.

- `frontend/src/lib/strings.ts`: extend the `prompts` section with `previewTitle`,
  `previewMissing(names)`, `fanoutCount(n)` (`n === 1 ? 'This will become 1 question' : …`),
  `fanoutEmpty(relationLabel)`, `fanoutNeedsConnection`, `variableHelperTitle`, and one label
  per chip in Step 5.
- New tests: `frontend/src/lib/prompts/agemath.test.ts`,
  `frontend/src/lib/prompts/template.test.ts` (the JS-specific traps),
  `frontend/src/lib/components/PromptComposer.svelte.test.ts` (the `.svelte.test.ts` suffix
  routes it to the client Vitest project — check `vite.config.ts`'s third project block for the
  exact include pattern and match it).

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `render case [<name>]` (conformance, ×all) | every `render_cases` entry | text, `resolved`, `missing` match the fixture exactly |
| `fanout case [<name>]` (conformance, ×all) | every `fanout_cases` entry | relation, `resolved`, `missing`, instance ids and texts match exactly |
| `fixture version is 1` | the fixture | `version === 1` |
| `conformance fixture is present` | the resolved path | file exists — the test throws, never skips |
| `ageIn matches the Python boundary cases` | 1942/1972, 1942/1941, 1888/1912 | `30`, `null`, `24` |
| `formatEra uses an en dash` | `[1956, 1962]` | `'1956–1962'` with U+2013 |
| `render survives a dollar sign in a fact name` | hometown `"Bob's $1 Diner"` | the literal name appears; no capture-reference expansion |
| `render survives regex metacharacters in a name` | sibling `"Ruth (née Hall)"` | literal text, no crash |
| `render is not affected by lastIndex state` | same template rendered three times in a row | identical output each time |
| `render never emits braces` | every degradation case | no `{`, `}`, `[[`, `]]` |
| `expand orders instances oldest-first` | siblings 1944, 1938, unknown | 1938, 1944, unknown |
| `buildContext excludes suggestions and tombstones` | mixed statuses | only confirmed live facts contribute |
| `composer shows the concrete sentence for a plain template` | `{hometown}` + context | preview box holds the rendered text |
| `composer shows the degraded sentence and a missing note` | `{hometown}`, no hometown | degraded text plus the quiet note; no braces |
| `composer counts fan-out questions` | `{each sibling}`, 4 siblings | preview reads "This will become 4 questions" and lists 4 items |
| `composer counts one question in the singular` | 1 sibling | "This will become 1 question" |
| `composer explains an empty collection` | `{each sibling}`, none | kind empty-group line, submit disabled |
| `composer routes a fan-out to onfanout` | fan-out text, both handlers provided | `onfanout` called, `onsubmit` not |
| `composer routes plain text to onsubmit` | plain text | `onsubmit` called, `onfanout` not |
| `composer disables fan-out submit with no handler` | fan-out text, `onfanout = null` | button disabled, explanation shown, text retained |
| `composer keeps the text when submit fails` | handler rejects | textarea still holds the typed words, quiet `role="status"` error |
| `composer renders no helper without a context` | `context = null` | no `VariableHelper`, no preview, existing behaviour intact |
| `variable helper hides collection chips for empty groups` | context with no children | "for each of their children…" chip absent, not disabled |
| `variable helper inserts at the caret` | caret mid-text, click "their name" | `{name}` spliced at that offset, caret after it |

Shared fixture paths: `shared/template-cases.json`; the `server` Vitest project for
`src/lib/prompts/**`; the client project for `*.svelte.test.ts`.

## Verification

```powershell
cd frontend
npm run test:unit -- --run src/lib/prompts src/lib/components
npm run check
npm run lint
```

Both engines against the one fixture — both must pass:

```powershell
cd backend;  uv run pytest tests/test_template_conformance.py -q
cd ..\frontend; npm run test:unit -- --run src/lib/prompts/template.conformance.test.ts
```

Manual smoke: `npm run dev` with the backend running, sign in as the Journaler, open **My
questions**, type `A memory of {each sibling}?` — the preview must list one line per sibling and
the button must name the count before anything is queued.
