# Plan: Journaler writing experience — Phase 5: E2E + axe sweep

## Phase Context

Phase 5 of 5. Phases 1–4 delivered the backend support, the Journaler shell, the editor with
autosave, and the publish / My Journal / trash loop, each with its own Vitest and pytest
coverage.
This phase adds the cross-cutting browser proof: a claim-link sign-in helper for Journalers,
the four end-to-end scenarios across both the desktop and mobile Playwright projects, and an
axe-core accessibility sweep with zero serious violations.
Run this after `journaler-writing-experience-phase-04.md` is complete and all its tests pass.
Strategy index: `plans/journaler-writing-experience/strategy-journaler-writing-experience.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

Svelte components have no unit harness in this project — `frontend/e2e/audiences.spec.ts`
documents that gap explicitly, and Playwright is how component behaviour gets covered here. The
autosave-survives-reload guarantee and the "no unsaved-changes modal" invariant are only
provable in a real browser, and UX-PRINCIPLES §21 makes the axe pass a CI gate rather than a
nice-to-have.

Everything the specs need already exists: `playwright.config.ts` defines both
`desktop-chromium` and `mobile-iphone` projects, `e2e/global-setup.ts` bootstraps the Steward
once, and `e2e/steward.ts` exposes `createJournaler`, which returns the one-time claim URL.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Steward sign-in + journaler creation | `signInAsSteward`, `createJournaler`, `uniqueName` — `frontend/e2e/steward.ts` |
| Both browser projects + webServer env | `frontend/playwright.config.ts` |
| One-time Steward bootstrap | `frontend/e2e/global-setup.ts` |
| Spec style (per-test isolation via `uniqueName`) | `frontend/e2e/audiences.spec.ts` |
| Claim landing page | `frontend/src/routes/join/+page.svelte`; `strings.join.journalerAction` |
| Copy module (assert against it, never literals) | `frontend/src/lib/strings.ts` |
| Test ids from phases 2–4 | `tab-home`, `home-write`, `entry-body`, `save-status`, `entry-save`, `save-confirmation`, `visibility-toggle`, `journal-entry`, `badge-private`, `entry-trash`, `entry-restore`, `settings-open`, `settings-trash-link` |

## Approach

The helper mirrors `signInAsSteward`: create a Journaler as the Steward, take the returned
claim URL, then open it **in a fresh browser context** so the Journaler's session cookie does
not sit on top of the Steward's. Each spec makes its own Journaler via `uniqueName`, which is
what lets `fullyParallel` stay on against the one shared SQLite file — the same reasoning
`audiences.spec.ts` documents.

Assertions read copy from `$lib/strings` rather than duplicating literals, so a copy change
fails the build honestly instead of silently passing a stale string.

The axe sweep runs as its own spec over every new screen, filtered to `serious` and `critical`
impact. Filtering rather than asserting zero violations of any impact keeps the gate meaningful:
a `moderate` colour-contrast note on a disabled control should not block a release, but a
missing label should.

## Implementation Steps

### Step 1 — Add the axe dependency
**Model:** haiku — a single dependency addition.

```bash
cd frontend && npm install --save-dev @axe-core/playwright
```

Confirm `@axe-core/playwright` lands in `devDependencies` in `frontend/package.json` and that
`package-lock.json` is updated. It pulls `axe-core` transitively — no CDN asset is involved, so
this stays consistent with the no-external-assets rule in `CLAUDE.md`.

### Step 2 — Journaler sign-in helper
**Model:** opus — cross-context cookie handling; getting it wrong makes every downstream spec flaky in a way that looks like a product bug.

Create `frontend/e2e/journaler.ts`:

```ts
import { expect, type Browser, type Page } from '@playwright/test';
import { createJournaler, signInAsSteward, uniqueName } from './steward';
import { strings } from '../src/lib/strings';

export interface JournalerSession {
	page: Page;
	name: string;
	/** Close the context this helper opened. Always call it in a `finally` or at test end. */
	dispose: () => Promise<void>;
}

/**
 * Create a Journaler and sign in as them on a fresh context.
 *
 * A fresh context is essential: claiming sets a session cookie, and reusing the Steward's
 * page would leave two identities on one cookie jar — whichever the server saw last would
 * win, and the resulting failures look like product bugs rather than harness bugs.
 *
 * Each call makes its own uniquely named Journaler, so specs stay parallel-safe against the
 * single SQLite file both Playwright projects share.
 */
export async function signInAsNewJournaler(
	browser: Browser,
	stewardPage: Page,
	prefix = 'Jo'
): Promise<JournalerSession> {
	await signInAsSteward(stewardPage);
	const name = uniqueName(prefix);
	const claimUrl = await createJournaler(stewardPage, name);

	const context = await browser.newContext();
	const page = await context.newPage();
	await page.goto(claimUrl);

	// The claim landing page greets them, then hands off to the journaler shell.
	await page.getByText(strings.join.journalerGreeting(name)).waitFor();
	await page.getByRole('button', { name: strings.join.journalerAction }).click();
	await expect(page.getByTestId('tab-home')).toBeVisible();

	return { page, name, dispose: () => context.close() };
}
```

If the claim landing page renders `journalerAction` as a link rather than a button, adjust the
role — check `frontend/src/routes/join/+page.svelte` before writing this.

### Step 3 — Write → autosave → reload spec
**Model:** opus — proves the §11 invariant; the assertions must be precise about *what* survives.

Create `frontend/e2e/journaler-write.spec.ts` with two tests:

1. **`typing autosaves and survives a reload`**
   - Sign in as a new Journaler; from Home tap `home-write`.
   - Fill `entry-body` with a distinctive multi-paragraph string built from `uniqueName`.
   - Wait for `save-status` to read `strings.editor.savingSaved`.
   - `page.reload()`, navigate to `tab-journal`, open the single entry.
   - Assert `entry-body-read` contains the exact text, **including the paragraph break** —
     `white-space: pre-wrap` is what makes that true and it is easy to regress.

2. **`navigating away mid-edit never prompts and never loses text`**
   - Type into `entry-body`, then immediately tap `tab-journal` **without** waiting for the
     debounce.
   - Assert no dialog appears: register `page.on('dialog', ...)` and fail if it fires. This is
     the direct test of "no unsaved-changes modal can exist".
   - Return to the entry and assert the text is present — the `beforeNavigate` flush caught it.

### Step 4 — Publish and override spec
**Model:** sonnet — well-specified flows over stable test ids.

Create `frontend/e2e/journaler-publish.spec.ts` with two tests:

1. **`saving publishes and the entry appears in My Journal`**
   - Write a body, tap `entry-save`.
   - Assert `save-confirmation` is visible and reads exactly
     `strings.publish.confirmShared`.
   - Go to `tab-journal`; assert one `journal-entry` and that it carries **no** badge —
     `expect(card.getByTestId('badge-draft')).toHaveCount(0)` and likewise for `badge-private`.

2. **`the override switches an entry to private`**
   - Publish as above, then tap `visibility-toggle` (reading `strings.publish.keepPrivate`).
   - Assert the confirmation updates to `strings.publish.confirmPrivate`.
   - Reload, go to My Journal, assert the card shows `badge-private` — proving it committed
     server-side rather than only updating local state.

### Step 5 — Trash and restore spec
**Model:** sonnet — well-specified flow; the assertions are list membership.

Create `frontend/e2e/journaler-trash.spec.ts`, one test —
**`trashing an entry hides it, and restoring brings it back unchanged`**:

- Publish an entry with a distinctive body.
- Open it from My Journal, tap `entry-trash`.
- Assert My Journal no longer lists it (`journal-entry` count is 0, and the empty state shows).
- Open `settings-open` → `settings-trash-link`; assert the entry is listed there.
- Tap `entry-restore`; assert `strings.journal.restored` is announced.
- Return to My Journal; assert the entry is back and its body is byte-identical to what was
  written. Restoring a memory that comes back altered is the failure this test exists to catch.

### Step 6 — axe-core sweep
**Model:** opus — the a11y gate; a wrongly-scoped sweep passes while the app is unusable.

Create `frontend/e2e/a11y.spec.ts`:

```ts
import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { signInAsNewJournaler } from './journaler';

/**
 * UX-PRINCIPLES §21: an axe pass on the core screens, and regressions fail CI.
 *
 * Filtered to serious and critical impact deliberately. Asserting zero violations at every
 * impact level makes the gate noisy enough that people start disabling it; serious/critical
 * is the band where an elder actually cannot use the screen.
 */
async function scan(page: import('@playwright/test').Page) {
	const results = await new AxeBuilder({ page })
		.withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
		.analyze();
	return results.violations.filter(
		(violation) => violation.impact === 'serious' || violation.impact === 'critical'
	);
}
```

Then one test per new screen, all inside a single `test('every journaler screen passes axe')`
so the Journaler is created once:

- `/home` (with the question slot rendered)
- `/write` (empty editor)
- `/write` with text typed and the memory date picker expanded to `era` mode — the radio
  group and the era buttons are the densest controls in the app
- The save confirmation state (after `entry-save`)
- The visibility dialog, opened (`visibility-choose`)
- `/journal` with one entry
- `/journal` empty
- `/entries/{id}` read view
- The settings sheet, open — a dialog is where focus-trap and labelling violations hide
- The settings trash view

For each: navigate/act, then `expect(await scan(page)).toEqual([])`. On failure, the violation
array prints the rule id and the offending selector, which is enough to fix without a rerun.

Additionally assert the two mechanical UX rules axe cannot check, on the mobile project only:

- Every element matching `[data-testid^="tab-"]` has a bounding box with `height >= 48`.
- `entry-body`'s computed `font-size` parses to `>= 16` — below that, iOS Safari zooms the
  viewport on focus.

## Tests

The specs above *are* the tests. Expected coverage:

| Spec | Scenario | Passes when |
|---|---|---|
| `journaler-write.spec.ts` | Write → autosave → reload | Body text, including paragraph breaks, is intact after a full reload |
| `journaler-write.spec.ts` | Navigate mid-edit | No dialog event fires; text is present on return |
| `journaler-publish.spec.ts` | Publish | `save-confirmation` reads `strings.publish.confirmShared`; the entry appears in My Journal with no badge |
| `journaler-publish.spec.ts` | Override to private | Confirmation flips to the private copy; `badge-private` survives a reload |
| `journaler-trash.spec.ts` | Trash → restore | Entry leaves My Journal, appears in trash, returns with an identical body |
| `a11y.spec.ts` | 10 screen states | Zero serious or critical violations on both projects |
| `a11y.spec.ts` | Touch targets | Every bottom tab ≥48px tall on `mobile-iphone` |
| `a11y.spec.ts` | iOS zoom guard | `entry-body` computed font-size ≥16px |

## Verification

```bash
cd frontend
npm run lint
npm run check
npm run build          # the webServer serves ./build — specs run against stale output otherwise
npx playwright test    # both desktop-chromium and mobile-iphone
```

To debug a single project or spec:

```bash
npx playwright test --project=mobile-iphone e2e/journaler-write.spec.ts
npx playwright test --project=desktop-chromium e2e/a11y.spec.ts --reporter=list
```

Full-stack regression check before handing off:

```bash
cd backend && uv run pytest -n auto -q && uv run ruff check src tests
cd ../frontend && npm run test && npm run check && npm run lint
```

After this phase, update `README.md` with the Journaler screen set and confirm `GLOSSARY.md`
still matches the vocabulary used in the new copy (notably that elder-facing text says
"question" and "your family can read this", never "prompt" or "audience").
