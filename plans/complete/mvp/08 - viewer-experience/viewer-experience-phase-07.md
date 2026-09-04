# Plan: Viewer Experience — Phase 7: End-to-end family simulation, accessibility, and docs

## Notes for future plans (from phase 6, as implemented)

- **Selectors the e2e simulation will need.** The Viewer's ask composer is the shared
  `PromptComposer`, so its parts are `ask-composer` / `ask-composer-text` / `ask-composer-submit`
  on `/ask`, and `viewer-followup*` on the reading view — there is no `ask-text` / `ask-submit`
  any more. The asks list is `asks-list` / `ask-row` / `ask-row-status` / `ask-row-open`, and the
  bell is `bell-open` / `bell-count` / `bell-panel` / `bell-item` / `bell-mark-all` /
  `bell-empty`. The Journaler's pile now renders `question-attribution` ("From Ruth") when the
  server named an author and `question-source` only when it did not — `prompt-loop.spec.ts` was
  updated for that and is the model to copy.
- **The no-leak assertion has a precise shape.** A private answer renders `ask-row` with
  `askAnswered(name)` and **no** `ask-row-open` at all; assert the *absence of a link*, not the
  presence of different copy. The same holds offline: `listAsks` rejecting is a plain
  `catch(() => [])`, so every answered row degrades to link-less rather than the list failing.
- **The bell is online-only and uncached by design.** With no signal it renders as a bell with
  no badge — never a zero and never an error. An offline e2e assertion must therefore expect
  `bell-count` to be *absent*, and must not expect a bell to work at all in an offline context.
- **`(viewer)/ask` drops its `?about` when the entry's journal is not the one being asked.**
  Following the reading view's inline composer keeps the context; opening `/ask?about=<id>` and
  then switching journals in the picker deliberately sends a free-standing question. An e2e that
  switches journals mid-flow must not expect a follow-up.
- **jsdom has no `HTMLDialogElement.showModal`/`close`;** `src/lib/components/test-setup.ts`
  polyfills them for the `client` Vitest project. Real focus-trapping and inertness are therefore
  **only** covered by Playwright — the bell panel and the settings sheet both need an e2e
  keyboard/focus check rather than a component one.
- **A fifth Journaler tab exists** (`tab-family` → `/feed`) for a writer with `has_grants`, and
  the Viewer header carries `viewer-back-to-own` → `/home` for a reader with `journal_id`. Both
  read the *cached* session, so an axe/tab-count sweep must seed `rememberAuth` accordingly
  rather than assuming four tabs.
- **`viewer.askSending` was deleted** from `strings.ts` (the shared composer owns its own working
  label). Do not reintroduce it.

## Phase Context

Phase 7 of 7. Phases 1–6 built the Viewer's server surface, sync path, shell, reading view,
ask flows, and bell. Each was tested at its own layer. This phase proves the **whole loop**
works across real browser contexts — Grandma publishes, Ruth reads and asks, Grandma sees "From
Ruth" and answers, Ruth is notified and reads the answer — and proves the leak that must not
happen does not happen. It also sweeps every new screen with axe-core and brings the docs back
in line with what the code now does.

Run this after `viewer-experience-phase-06.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

**This is the MVP milestone** (`docs/ARCHITECTURE.md` §Milestones): when this phase is green,
"steward sets up, grandma answers Today's Question, family reads and asks follow-ups" is true
end to end.

## Context

The phase-8 requirement names its own acceptance test: *"Playwright multi-context family
simulation: Grandma publishes → Ruth's feed shows it → Ruth asks a follow-up → Grandma's pile
shows 'From Ruth' → she answers → Ruth gets notified and reads it; axe-core on all new
screens."* Plus the two negative cases: **the answered-but-private no-leak case** and a
**revoked grant mid-session**.

The harness for all of it already exists. `frontend/e2e/steward.ts` can create a Journaler and
a Viewer link; `frontend/e2e/journaler.ts::signInAsNewJournaler` shows the fresh-context
pattern and explains exactly why it matters (one cookie jar per identity). Both Playwright
projects — `desktop-chromium` and `mobile-iphone` — share one uvicorn server and one SQLite
file with `fullyParallel: true`, so every fixture must be uniquely named
(`steward.ts::uniqueName`).

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Steward flows + unique naming | `frontend/e2e/steward.ts::signInAsSteward`, `::createJournaler`, `::createViewerLink`, `::uniqueName` |
| The fresh-context claim pattern (and why) | `frontend/e2e/journaler.ts::signInAsNewJournaler`, `::claimAsJournaler`, `::writeBody` |
| axe scan helper + the serious/critical filter rationale | `frontend/e2e/a11y.spec.ts::scan` |
| Offline-mode spec conventions | `frontend/e2e/offline.spec.ts` |
| The full-loop precedent to model the new spec on | `frontend/e2e/prompt-loop.spec.ts`, `frontend/e2e/fanout.spec.ts` |
| Revocation precedent | `frontend/e2e/revoke.spec.ts` |
| The Viewer-lands-on-root spec this phase must **update** | `frontend/e2e/viewer-landing.spec.ts` (it asserts a Viewer stays on `/`; phase 5 changed that to `/feed`) |
| Two-project config, shared DB, `fullyParallel` | `frontend/playwright.config.ts` |
| Copy assertions read from the real strings module | `frontend/src/lib/strings.ts` (specs import it — never hard-code copy) |
| Docs to update | `docs/ARCHITECTURE.md`, `README.md`, `GLOSSARY.md`, `plans/mvp/phase-09-search.md` |

## Approach

One shared helper file (`e2e/viewer.ts`) so no spec re-derives how to make a Viewer, then three
specs that each prove one thing: the loop works, the leak does not happen, and the offline
promises hold. Accessibility is folded into the existing `a11y.spec.ts` rather than a new file,
because §21's gate is "core screens", and the Viewer's screens are now core.

Specs assert **through the UI**, not through the API — the point is that the wiring between six
phases actually connects. Where a spec needs a state the UI cannot reach quickly (a revoked
grant), it uses the Steward's own admin screens, which is both realistic and the only path a
real family has.

The no-leak spec asserts **absence**, and asserts it in more than one place: no bell count, no
feed row, no link on the Ask tab, and — the one that catches a client-side filter pretending to
be a server-side one — the entry is not in the Viewer's IndexedDB mirror at all.

Docs last, and deliberately: `docs/ARCHITECTURE.md`'s "prompts pull **Journaler-only**" line
became untrue in phase 4, and this is where it is corrected rather than left to rot.

## Implementation Steps

### Step 1 — Viewer e2e helpers
**Model:** sonnet — modelled directly on `journaler.ts`, with the same fresh-context contract.

New file `frontend/e2e/viewer.ts`, mirroring `journaler.ts`'s shape and docstring style:

```ts
export interface ViewerSession {
	page: Page;
	name: string;
	dispose: () => Promise<void>;
}

/**
 * Create a Viewer on an existing Journaler's journal and claim their link on a fresh context.
 *
 * Fresh context for exactly the reason `signInAsNewJournaler` gives: claiming sets a session
 * cookie, and two identities in one cookie jar produce failures that look like product bugs.
 * Requires `journalerName` to already exist in the Steward's people list — `createViewerLink`
 * picks the journal by that label.
 */
export async function signInAsNewViewer(
	browser: Browser,
	stewardPage: Page,
	journalerName: string,
	prefix = 'Vi'
): Promise<ViewerSession>;

/** Publish an entry as the signed-in Journaler and return its title. Standing audience. */
export async function publishEntry(page: Page, title: string, body: string): Promise<void>;

/** Publish an entry with "Keep this private" chosen. The no-leak spec's setup. */
export async function publishPrivateEntry(page: Page, title: string, body: string): Promise<void>;

/** Answer a specific pile question as the Journaler, then publish the answer. */
export async function answerPileQuestion(page: Page, questionText: string, body: string): Promise<void>;
```

Reuse `writeBody` from `journaler.ts` rather than re-implementing the editor interaction.

### Step 2 — The family loop
**Model:** opus — a six-actor, two-context integration spec; the ordering and the sync-settle points are where these become flaky.

New file `frontend/e2e/viewer-family-loop.spec.ts`. One test, narrated in comments at each
hand-off:

1. Steward creates Journaler `Mary` and Viewer `Ruth` on Mary's journal.
2. Mary claims, writes an entry titled with a `uniqueName`, publishes to the standing audience.
3. Ruth claims → **asserts she lands on `/feed`**, not `/`.
4. Ruth's feed shows a row naming Mary and the entry, carrying the "new" badge; after the
   feed settles the badge clears (reload and assert it is gone — this is the read-state
   watermark doing its job).
5. Ruth opens the entry → the body renders, and the memory-date line is present.
6. Ruth taps "Ask Mary about this", types a uniquely-worded question, sends it; the
   `askSent` status line appears.
7. Mary's Questions tab shows that exact question, prefixed **"From Ruth"**.
8. Mary answers it and publishes to the standing audience.
9. Ruth's bell shows `1`; opening it lists an item naming Mary; tapping it lands on the
   answering entry and renders its body.
10. Ruth's Ask tab shows her question as answered **with a working link**.

Waiting rules, stated as comments so they are not "fixed" later: each cross-context hand-off
waits on a **UI signal** (`expect(locator).toBeVisible()`), never a `waitForTimeout`. Where the
receiving side needs a sync cycle, trigger one the way the app does — `page.reload()`, or
bringing the tab to the foreground — rather than sleeping. All copy comes from
`strings.viewer.*` / `strings.prompts.*` imported from `../src/lib/strings`.

### Step 3 — The leak that must not happen
**Model:** opus — this spec is the reason phase 8 has a security story; asserting the wrong absence is worse than no test.

New file `frontend/e2e/viewer-no-leak.spec.ts`, two tests:

**`an answer the asker cannot see is never mentioned`**
1. Mary publishes an entry; Ruth reads it and asks a follow-up.
2. Mary answers that question but publishes the answer with **"Keep this private"**.
3. Ruth reloads and:
   - the bell shows **no** count and its panel is empty;
   - the feed does **not** contain the answer's title;
   - the Ask tab shows the question, and that row contains **no link**;
   - the answer's title appears **nowhere** in `document.body.innerText`;
   - `page.evaluate` over the `evertold` IndexedDB `entries` store contains no row whose
     `title` is the answer's — proving the entry never reached the device, rather than being
     hidden by client-side code.
4. Ruth navigating directly to `/entries/{answerId}` (id obtained from Mary's page) renders
   the kind not-found copy, not the entry.

**`a revoked grant takes effect mid-session`**
1. Mary publishes; Ruth reads it successfully in her open session.
2. The Steward revokes Ruth's access (through `/admin`, the way a real family would).
3. Ruth — **without re-claiming, in the same tab** — reloads: the feed is empty, the
   previously-open entry URL renders not-found, and the bell is empty. Model the revocation
   interaction on `frontend/e2e/revoke.spec.ts`.

### Step 4 — Offline viewer behaviour
**Model:** sonnet — the offline harness already exists in `offline.spec.ts`; this adds two scenarios to a proven pattern.

Extend `frontend/e2e/offline.spec.ts` (or add `viewer-offline.spec.ts` if the existing file's
fixtures do not compose — prefer extending):

| Scenario | Assertion |
|---|---|
| Ruth opens an entry online, goes offline, reloads | the entry still renders in full — the mirror served it |
| Ruth offline composes a follow-up | the composer accepts it, the words are not lost, and the Ask tab lists it as waiting |
| Ruth comes back online | the question reaches Mary's pile with the "From Ruth" attribution |
| Ruth offline opens the bell | the bell degrades quietly — no error dialog, no boot error (§13) |

### Step 5 — Accessibility sweep of every new screen
**Model:** sonnet — additive to an existing spec with an established `scan()` helper and filter policy.

Extend `frontend/e2e/a11y.spec.ts` with a second test, `every viewer screen passes axe`, using
one Viewer for all states (the file's existing comment explains why one is enough) and
scanning:

- `/feed` populated, and `/feed` empty (a Viewer whose Journaler has published nothing);
- `/journals/{id}`;
- an entry reading view, **with** the sparking-question context line present;
- the same view with the follow-up composer open;
- `/ask`, with the "Questions you've asked" list populated;
- the notification bell panel **open** — a `<dialog>` is where focus-trap and label failures
  actually live, so scan it open rather than closed;
- the journal switcher rendered (a Viewer with two journals).

Each scan asserts `toEqual([])` at serious/critical impact, matching the existing policy.

### Step 6 — Correct the specs phase 5 invalidated
**Model:** haiku — a mechanical retarget of one assertion, plus a docstring correction; the suite is the verifier.

`frontend/e2e/viewer-landing.spec.ts` currently asserts a newly claimed Viewer lands on `/` and
sees the health placeholder, and its docstring says their screens "land in phase 8". Retarget
it: the Viewer now lands on `/feed`, and the regression it guards — the boot gate's re-check
effect must not spin, loop, or flash the offline error — is asserted against the feed screen
instead. Keep the test (the boot-gate branch it covers is still real); update the docstring to
say phase 8 delivered it. Grep the whole `e2e/` and `src/` tree for other references to the
phase-8 placeholder and fix each:

```bash
cd frontend && rg -n "phase 8|phase-8" src e2e
```

### Step 7 — Documentation
**Model:** haiku — prose edits against specific, named lines; no judgement calls left open.

- `docs/ARCHITECTURE.md` §Sync protocol → Pull: replace *"Prompts pull **Journaler-only** (no
  Viewer ever sees a prompt row)"* with the Journaler-or-author rule phase 4 implemented, and
  note that a Viewer still never receives a prompt they did not author. Keep the tombstone
  sentence that follows.
- `docs/ARCHITECTURE.md` §Data model: note that `notification.payload` carries
  `{entry_id, prompt_id, journal_id}` for `kind="answered"`, and that **every** read of a
  notification re-checks `visible_entry_filter` — this is the one place a future reader will
  look to understand why the rows are not trusted on their own.
- `docs/ARCHITECTURE.md` §Visibility resolution: add feeds and notifications to the list of
  paths that filter through the one predicate (it already names search, feeds, exports).
- `docs/ARCHITECTURE.md` §Milestones: mark the phase-8 MVP milestone reached.
- `README.md`: add the Viewer to whatever role/feature summary it carries — reading, asking
  follow-ups, contributing questions, the bell.
- `GLOSSARY.md`: confirm **Follow-up** and **Ask** are defined and used exactly as the code
  uses them; add them if not.
- `plans/mvp/phase-09-search.md`: prepend the "Notes for future plans" section
  `plans/mvp/README.md` asks for — the Viewer entry points search will build on
  (`lib/viewer/feed.ts`, the `(viewer)` route group, `myAsks`), and the two gotchas worth
  inheriting: reads are mirror-only, and every server read path composes `visible_entry_filter`.

## Tests

This phase *is* tests; the table below names each new spec and what makes it pass.

| Test name | Setup | Expected result |
|---|---|---|
| `viewer-family-loop.spec.ts::the family loop closes` | Steward → Mary → Ruth, full ten-step walk | every step's UI assertion passes in both Playwright projects |
| `viewer-no-leak.spec.ts::an answer the asker cannot see is never mentioned` | private answer to Ruth's follow-up | empty bell, no feed row, no link, title absent from the DOM **and** from IndexedDB, direct URL 404s |
| `viewer-no-leak.spec.ts::a revoked grant takes effect mid-session` | Steward revokes while Ruth's tab is open | feed empties, entry URL not-found, bell empty, no re-claim needed |
| `offline.spec.ts::a viewer re-reads an opened entry offline` | online read, then offline reload | full body renders |
| `offline.spec.ts::a viewer's offline question survives and lands` | offline compose, then online | listed as waiting offline; reaches Mary's pile as "From Ruth" online |
| `offline.spec.ts::the bell degrades quietly offline` | offline, open bell | no error dialog, no `boot-error` |
| `a11y.spec.ts::every viewer screen passes axe` | one Viewer, seven screen states incl. the open dialog | `[]` at serious/critical for each |
| `viewer-landing.spec.ts::a newly claimed Viewer lands on their feed` | claim a viewer link | URL `/feed`, feed content visible, no `boot-error`, correct `<title>` |

## Verification

```bash
# Full suite, in the order CI runs it
cd backend && uv run pytest -n auto
cd backend && uv run ruff check src tests

cd frontend && npm run lint
cd frontend && npm run check
cd frontend && npm run test:unit -- --run
cd frontend && npm run build
cd frontend && npx playwright test                      # both projects: desktop-chromium + mobile-iphone

# The two new specs on their own, both projects, when iterating
cd frontend && npx playwright test e2e/viewer-family-loop.spec.ts e2e/viewer-no-leak.spec.ts
```

Manual acceptance — the definition of done from `plans/mvp/README.md`, walked once by hand on a
real phone-sized viewport:

1. Steward sets up, creates Grandma and two family members, everyone claims from links.
2. Grandma answers Today's Question in ≤3 taps and publishes.
3. A family member's feed shows it, they open it and ask a follow-up.
4. Grandma's pile shows "From ⟨name⟩"; she answers it.
5. The asker's bell lights up and links to the answer.
6. Repeat step 4 with "Keep this private": the bell stays empty and nothing appears anywhere.
7. Airplane mode: an already-opened entry still reads, and a new question queues and lands.
