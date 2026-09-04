# Plan: Elder-UX audit & polish — Phase 1: Audit spine & device-matrix harness

## Phase Context

Phase 1 of 6. Nothing precedes it. Phases 2–5 all hang off the harness built here.

This phase creates the audit record (`docs/UX-AUDIT.md`), extends Playwright with the device
matrix, and lands `e2e/ux-rules.spec.ts` — the spec that mechanically asserts the
UX-PRINCIPLES rules a machine *can* check (type scale, touch targets, tab bar, one primary
action, no horizontal scroll, no hover-only affordance) across every device profile.

Strategy index: `plans/elder-ux-audit/strategy-elder-ux-audit.md`. Read its decision table
before deviating.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

The app has 31 routes and a `docs/UX-PRINCIPLES.md` with 22 binding rules, but no record
anywhere of which screen satisfies which rule. Today's mechanical checks live in one test at
the bottom of `e2e/a11y.spec.ts` and cover exactly two things on one screen (tab height,
editor font size). This phase turns "we designed for elders" into evidence.

## Critical reference files / infrastructure to reuse

| Capability | File or import path |
|---|---|
| The 22 rules being audited | `docs/UX-PRINCIPLES.md` |
| Existing axe helper + touch-target test to extract from | `frontend/e2e/a11y.spec.ts` (lines 15–28, 238–267) |
| Playwright projects + webServer env | `frontend/playwright.config.ts` |
| Steward sign-in / person creation | `frontend/e2e/steward.ts` |
| Journaler session helpers | `frontend/e2e/journaler.ts` |
| Viewer/family helpers | `frontend/e2e/viewer.ts` |
| Touch + type design tokens | `frontend/src/routes/layout.css` (`--spacing-touch`, `--spacing-touch-lg`, `--text-*`) |
| Centralized copy | `frontend/src/lib/strings.ts` |
| Gate recipes | `justfile` (`test-e2e`, `check`) |

## Approach

Three artefacts, in dependency order. First `e2e/screens.ts`: one exported inventory of every
route with the identity it needs and the testid that proves it settled — so phases 2 and 4
iterate a list rather than re-deriving the app's surface. Second, `e2e/fixtures.ts`: the
extracted `scan()` axe helper plus a `fontScale` Playwright **option fixture**, which is the
idiomatic way to parameterize projects (Playwright has no OS-font-scale knob; moving
`document.documentElement.style.fontSize` in an init script is exactly equivalent here because
`layout.css` pins `html { font-size: 100% }` and the whole scale is rem-based). Third,
`ux-rules.spec.ts`, which runs on every project.

The four new projects are filtered with `testMatch` to the two audit specs only — the full
functional suite would triple `just check`. Rejected alternatives: OS-level font scaling via
`deviceScaleFactor` (that zooms pixels, not type, so it proves nothing about reflow), and
per-device full-suite runs (runtime).

## Implementation steps

### Step 1 — `frontend/e2e/screens.ts` (new)
**Model:** sonnet — a new file that is a literal inventory, modeled on the route list, with
the type definition fully specified below.

Export the app's screen inventory, used by this phase's spec and by phases 2 and 4.

```ts
/**
 * The app's elder-facing and admin surface, in one place.
 *
 * Phase 13's sweeps iterate this rather than each re-deriving the route list, so a route
 * added later fails one list rather than silently escaping three audits.
 */
export type Persona = 'public' | 'journaler' | 'viewer' | 'steward';

export interface Screen {
	/** Stable id used in docs/UX-AUDIT.md row headings. */
	readonly id: string;
	/** Path to navigate to. Params are filled by the caller for `[id]` routes. */
	readonly path: string;
	readonly persona: Persona;
	/** data-testid that proves the screen has settled, not merely navigated to. */
	readonly ready: string;
	/** True for screens bound by the elder-first rules (§22 includes Viewer screens). */
	readonly elderFacing: boolean;
	/** Routes needing a param or a prior action; skipped by the generic sweeps. */
	readonly dynamic?: true;
}

export const SCREENS: readonly Screen[] = [ /* … */ ];
```

Populate `SCREENS` with all 31 routes. Exact entries — `path`, `persona`, `ready`,
`elderFacing`:

- `root` `/` `public` — no ready testid, mark `dynamic: true` (it redirects)
- `setup` `/setup` `public` `setup-form` true — **`dynamic: true`**: bootstrap succeeds once
  per instance and `global-setup.ts` has already consumed it
- `login` `/login` `public` `login-submit` true
- `join` `/join` `public` — `dynamic: true` (needs a live claim token in the fragment)
- `needs-link` `/needs-link` `public` `needs-link` true
- `unsubscribe` `/unsubscribe` `public` `unsubscribe-done` true
- `journaler-home` `/home` `journaler` `question-slot` true
- `journaler-write` `/write` `journaler` `entry-editor` true
- `journaler-questions` `/questions` `journaler` `questions-composer` true
- `journaler-journal` `/journal` `journaler` `journal-empty` true
- `journaler-find` `/find` `journaler` `search-input` true
- `journaler-about` `/about` `journaler` `fact-slot-birth` true
- `journaler-export` `/export` `journaler` `export-download` true
- `journaler-entry` `/entries/[id]` `journaler` `entry-read` true `dynamic: true`
- `journaler-entry-edit` `/entries/[id]/edit` `journaler` `entry-editor` true `dynamic: true`
- `journaler-conflict` `/conflicts/[id]` `journaler` `conflict-notice` true `dynamic: true`
- `viewer-feed` `/feed` `viewer` `feed-empty` true
- `viewer-ask` `/ask` `viewer` `asks-empty` true
- `viewer-search` `/search` `viewer` `search-input` true
- `viewer-journal` `/journals/[id]` `viewer` `viewer-journal-list` true `dynamic: true`
- `viewer-read` `/read/[id]` `viewer` `entry-read` true `dynamic: true`
- `admin-people` `/admin` `steward` `admin-people` **false**
- `admin-audiences` `/admin/audiences` `steward` — false
- `admin-backups` `/admin/backups` `steward` — false
- `admin-email` `/admin/email` `steward` — false
- `admin-import` `/admin/import` `steward` — false
- `admin-install` `/admin/install` `steward` `install-guide` false
- `admin-person` `/admin/people/[id]` `steward` `person-name` false `dynamic: true`
- `admin-facts` `/admin/journals/[id]/facts` `steward` `admin-facts-add` false `dynamic: true`
- `admin-prompts` `/admin/journals/[id]/prompts` `steward` — false `dynamic: true`
- `admin-export` `/admin/journals/[id]/export` `steward` — false `dynamic: true`

**Before writing, read each route's `+page.svelte` and use its real settled `data-testid`.**
Where a route has none, add one to that page in the same step — a `data-testid` on the
outermost content element, named `<screen-id>` (e.g. `data-testid="admin-audiences"`), and
record the real value here. Do not guess a testid that does not exist; every value in this
file must resolve or phases 2 and 4 fail on a lie.

Also export the elder-facing subset:

```ts
export const ELDER_SCREENS = SCREENS.filter((screen) => screen.elderFacing);
```

### Step 2 — `frontend/e2e/fixtures.ts` (new)
**Model:** opus — the fixture-option wiring is the one piece where a silent mistake (init
script not applied, option not declared) makes every downstream device-matrix assertion pass
vacuously against an unscaled page.

Create the shared test surface. Two exports.

**a) `scan(page)`** — move verbatim from `e2e/a11y.spec.ts` lines 15–28 (including its
doc-comment explaining the serious/critical filter) and export it. Then edit `a11y.spec.ts`
to `import { scan } from './fixtures'` and delete its local copy. Do the same for
`pwa.spec.ts`'s inline duplicate (lines 86–94) — it must call `scan` too.

**b) A `test` re-export carrying a `fontScale` option:**

```ts
import { test as base } from '@playwright/test';

/**
 * OS/browser font scaling, emulated.
 *
 * Playwright has no OS-font-scale control. `layout.css` pins `html { font-size: 100% }` and
 * defines the entire type scale in rem, so moving the root font size is precisely what an OS
 * scale does to this app — including how it reflows. A `deviceScaleFactor` would zoom pixels
 * instead and prove nothing about reflow.
 *
 * `addInitScript` rather than a post-load `evaluate`: the scale has to be in place for first
 * paint, or a layout assertion can read a frame laid out at 100%.
 */
export const test = base.extend<{ fontScale: number }>({
	fontScale: [1, { option: true }],
	page: async ({ page, fontScale }, use) => {
		if (fontScale !== 1) {
			await page.addInitScript((scale) => {
				document.documentElement.style.fontSize = `${scale * 100}%`;
			}, fontScale);
		}
		await use(page);
	}
});

export { expect } from '@playwright/test';
```

Note in a comment that the `page` override must come *after* the option declaration and must
call `use(page)` exactly once.

### Step 3 — `frontend/playwright.config.ts` (modify)
**Model:** sonnet — one well-specified edit to the `projects` array with a named test as backstop.

Import the config type for the option: change the `defineConfig` call to
`defineConfig<{ fontScale: number }>({ … })`.

Add a constant above `export default`:

```ts
// The device-matrix projects run the audit specs only. Running the full ~25-spec suite on
// six profiles puts `just check` into tens of minutes, and a gate that slow gets switched
// off — which costs more accessibility than the extra coverage buys. The functional suite
// stays on desktop-chromium + mobile-iphone, which is where behaviour actually differs.
const auditOnly = /(ux-rules|a11y)\.spec\.ts/;
```

Then extend `projects` to:

```ts
projects: [
	{ name: 'desktop-chromium', use: { ...devices['Desktop Chrome'] } },
	{ name: 'mobile-iphone', use: { ...devices['iPhone 13'] } },
	// UX-PRINCIPLES §1: "respect OS/system font scaling — never lock font size." 200% is the
	// top of the Android and iOS accessibility sliders, and the scale at which a fixed-height
	// control clips its own label.
	{
		name: 'iphone-200pct',
		testMatch: auditOnly,
		use: { ...devices['iPhone 13'], fontScale: 2 }
	},
	{ name: 'android-pixel', testMatch: auditOnly, use: { ...devices['Pixel 7'] } },
	{
		name: 'android-pixel-200pct',
		testMatch: auditOnly,
		use: { ...devices['Pixel 7'], fontScale: 2 }
	},
	{ name: 'ipad', testMatch: auditOnly, use: { ...devices['iPad (gen 7)'] } },
	// A small laptop, not a desktop: 1366×768 is still the commonest non-phone screen, and it
	// is where a viewport-height layout first runs out of room.
	{
		name: 'laptop-small',
		testMatch: auditOnly,
		use: { ...devices['Desktop Chrome'], viewport: { width: 1366, height: 768 } }
	}
],
```

Leave `webServer`, `globalSetup`, `fullyParallel` and every env var untouched.

### Step 4 — `frontend/e2e/ux-rules.spec.ts` (new)
**Model:** opus — the assertions encode judgment about what each rule means mechanically, and
several (one-primary-action, no-horizontal-scroll) have a real false-positive risk that has
to be reasoned about rather than transcribed.

The mechanical half of the audit. Import `test`/`expect` from `./fixtures`, `scan` likewise,
plus `signInAsNewJournaler`/`warmShell` from `./journaler`, `aFamily` from `./viewer`,
`signInAsSteward` from `./steward`, and `strings` from `../src/lib/strings`.

Write one helper and six tests.

**Helper `assertTouchTargets(page, scope)`** — collects every `a[href]`, `button`,
`input:not([type=hidden])`, `select`, `textarea`, and `[role=button]` inside `scope` that is
visible, reads `boundingBox()`, and asserts `height >= 48`. Skip elements whose computed
`display` is `contents`. Report failures as a single aggregated message listing each failing
selector and its height — a one-at-a-time failure makes a 12-target screen take 12 runs to fix.

**Test 1 — "every elder-facing screen keeps ≥48px touch targets"**
Sign in one Journaler and build one family (reuse `aFamily`); walk each non-`dynamic`
elder-facing screen from `ELDER_SCREENS`, wait on its `ready` testid, call
`assertTouchTargets`. Mark `test.slow()`.

**Test 2 — "body type is at least 18px and lines are at least 1.5"**
On `/home`, `/write`, `/journal` and viewer `/feed` and `/read/[id]`, read
`getComputedStyle(document.body)` for `fontSize` and `lineHeight`; assert
`fontSize >= 18` (at `fontScale: 1`; assert `>= 18 * fontScale` generally — expose the
current scale by reading it back from `document.documentElement.style.fontSize`) and
`lineHeight / fontSize >= 1.5`. Also assert the editor textarea is `>= 16px` — the existing
iOS-zoom check from `a11y.spec.ts`, which this test replaces; **delete** the old
"the phone layout keeps its touch targets and its non-zooming type" test from `a11y.spec.ts`
once both of its assertions live here, so the rule has one home.

**Test 3 — "the bottom tab bar is present, labelled in words, and never a hamburger"** (§8)
For a Journaler: `[data-testid^="tab-"]` count is 4 (or 5 with grants), each contains a
non-empty text node (not icon-only), and `nav[aria-label="Main"]` is visible on every
journaler screen. For a Viewer: same over its own tab set. Additionally assert **no**
element matching `[aria-label*="menu" i]`, `[data-testid*="hamburger"]` exists anywhere.

**Test 4 — "no elder-facing screen scrolls horizontally"** (§6)
On each non-`dynamic` elder-facing screen, assert
`document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1`. The +1
absorbs sub-pixel rounding. This is the test that earns the 200%-font projects their keep.

**Test 5 — "the journaler home offers one primary action"** (§7)
On `/home`, count elements matching `[data-primary]`; assert exactly 1, and assert its
`boundingBox().height >= 56` and that it spans ≥90% of `main`'s width on the phone projects.
This requires marking primary actions in the app — **add `data-primary` to the single primary
control on each elder-facing screen** as part of this step (home's Answer button, write's
Save, ask's Send, and so on). Where a screen has none, that is itself a §7 finding: record it
in `docs/UX-AUDIT.md` rather than inventing a button.

**Test 6 — "nothing is reachable by hover alone"** (§5)
Query every element whose computed style differs between default and `:hover` in a way that
changes `visibility`/`display`/`opacity` is not feasible cross-browser. Instead assert the
narrower, checkable rule: **no elder-facing screen contains a `title=` attribute carrying
copy that appears nowhere else in the DOM's text**, and no element has
`onmouseover`/`onmouseenter` inline handlers. Document in a comment that the general form of
§5 is a manual check (it is scripted in this plan's Manual validation section).

### Step 5 — `frontend/e2e/a11y.spec.ts` (modify)
**Model:** haiku — purely mechanical: swap two imports and delete two blocks whose
replacements are named exactly.

1. Replace the local `scan` definition (lines 15–28) with `import { scan } from './fixtures'`.
2. Change `import { expect, test, type Page }` to import `test`/`expect` from `./fixtures`
   and `type Page` from `@playwright/test`.
3. Delete the whole `'the phone layout keeps its touch targets and its non-zooming type'`
   test (lines 238–267) — both of its assertions now live in `ux-rules.spec.ts` tests 1 and 2.
4. Leave every other test byte-identical.

### Step 6 — `docs/UX-AUDIT.md` (new)
**Model:** sonnet — a structured document whose content is fully dictated below.

Create the audit record. Structure:

```markdown
# Elder-UX audit (MVP phase 13)

Audited against `docs/UX-PRINCIPLES.md` — 22 binding rules — across every screen in the app.
Rules that a machine can check are checked by a test; the test is named in the Evidence
column. Rules that need a human are ticked by the scripted procedures in
`plans/elder-ux-audit/`, and the person and date who ran them are recorded here.

Status vocabulary: **PASS** (evidence exists), **FAIL → fixed** (finding, with the commit or
file that closed it), **N/A** (rule does not apply to that screen), **MANUAL** (checked by a
human, with runner and date).

## Deviations from the phase brief

- **iOS is emulated, not real.** No iPhone or iPad hardware is available. The iPhone and iPad
  rows below are Playwright WebKit (`mobile-iphone`, `iphone-200pct`, `ipad`) plus Chrome
  DevTools device emulation. Installed-PWA behaviour on iOS — Home-Screen launch, storage
  persistence, safe areas, keyboard — is therefore **unverified on real hardware** and is the
  single largest gap in this audit.
- **No VoiceOver pass.** Screen-reader verification is TalkBack (real Android) + NVDA
  (Windows). VoiceOver requires Apple hardware that is not available.

## Rule-by-rule

| # | Rule | Status | Evidence | Notes |
|---|---|---|---|---|
| 1 | Base body 18–20px, XL toggle, respects OS scaling | TODO | | |
… one row per rule, 1–22, all TODO …

## Screen-by-screen

| Screen | Path | Persona | Type & motor | Cognitive | Trust | A11y | Notes |
|---|---|---|---|---|---|---|---|
… one row per entry in `frontend/e2e/screens.ts`, all TODO …

## Device matrix

| Profile | How | Status | Runner / date | Findings |
|---|---|---|---|---|
| iPhone Safari (installed PWA) | emulated — see Deviations | TODO | | |
| Android Chrome (installed PWA) | **real hardware** | TODO | | |
| iPad | emulated | TODO | | |
| Small laptop (1366×768) | `laptop-small` project | TODO | | |
| 200% OS font scale — phone | `iphone-200pct` / `android-pixel-200pct` + real Android | TODO | | |

## Findings

| # | Severity | Screen | Rule | Finding | Resolution |
|---|---|---|---|---|---|

Severity: **blocker** (an elder cannot complete a core task), **serious** (they can, but with
avoidable difficulty), **polish** (cosmetic). Blockers and serious are fixed in phase 13;
polish may be ticketed to `docs/FUTURE-IDEAS.md` with a reason.

## Sign-off

Filled in by phase 6.
```

Fill the rule table's 22 rows with the exact rule text from `docs/UX-PRINCIPLES.md` (short
form) and status `TODO`. Fill the screen table from `SCREENS`. Later phases replace TODOs.

### Step 7 — `justfile` (modify)
**Model:** haiku — two recipe additions with copy given verbatim.

Add after `test-e2e`:

```just
# The device matrix: ux-rules + a11y across iPad, Android, a small laptop, and a 200%
# font-scale pass on both phones. Separate from `test-e2e` because these projects run the
# audit specs only — see the testMatch note in playwright.config.ts.
test-matrix: build-web
    cd frontend && npx playwright test --project=iphone-200pct --project=android-pixel --project=android-pixel-200pct --project=ipad --project=laptop-small
```

And extend the gate:

```just
check: lint-api test-api lint-web test-web test-e2e test-matrix audit
```

## Tests

Shared setup: `frontend/e2e/global-setup.ts` (Steward bootstrap), helpers in
`e2e/steward.ts` / `e2e/journaler.ts` / `e2e/viewer.ts`.

| Test | File | Setup | Expected |
|---|---|---|---|
| every elder-facing screen keeps ≥48px touch targets | `ux-rules.spec.ts` | one Journaler + one family, walk `ELDER_SCREENS` | no visible tappable is shorter than 48px on any project |
| body type is at least 18px and lines are at least 1.5 | `ux-rules.spec.ts` | Journaler on `/home`,`/write`,`/journal`; Viewer on `/feed` | `fontSize ≥ 18 × fontScale`, `lineHeight/fontSize ≥ 1.5`, editor `≥16px` |
| the bottom tab bar is present, labelled in words, and never a hamburger | `ux-rules.spec.ts` | Journaler and Viewer shells | 4–5 tabs, each with text, `nav[aria-label=Main]` visible, zero hamburger markers |
| no elder-facing screen scrolls horizontally | `ux-rules.spec.ts` | walk `ELDER_SCREENS` | `scrollWidth ≤ clientWidth + 1` — **including at `fontScale: 2`** |
| the journaler home offers one primary action | `ux-rules.spec.ts` | Journaler on `/home` | exactly one `[data-primary]`, ≥56px tall, ≥90% width on phone |
| nothing is reachable by hover alone | `ux-rules.spec.ts` | walk `ELDER_SCREENS` | no orphan `title=` copy, no inline mouseover handlers |
| (regression) existing axe sweeps still pass after the `scan` extraction | `a11y.spec.ts` | unchanged | identical results to before the refactor |

Expect tests 1, 4 and 5 to **fail on first run** — that is the point. Every failure is a
finding: record it in the `## Findings` table of `docs/UX-AUDIT.md` with a severity, fix
blockers and serious ones in this phase, and only then let the suite go green.

## Verification

```bash
cd frontend && npm run lint          # prettier + eslint, 0 warnings
cd frontend && npm run check         # svelte-check, 0 errors
just build-web
cd frontend && npx playwright test e2e/ux-rules.spec.ts e2e/a11y.spec.ts
just test-matrix
just test-e2e                        # the functional suite must be unaffected by the refactor
```

Confirm `docs/UX-AUDIT.md` exists with all 22 rule rows and one row per screen.

## Manual validation

Run these after the automated verification is green. Each step states exactly what to do and
exactly what counts as a pass. If a step fails, add a row to the `## Findings` table in
`docs/UX-AUDIT.md` before continuing — do not fix and forget.

### A. Start a local instance you can reach from your phone

1. Find your PC's LAN IP: open PowerShell and run `ipconfig`. Read the **IPv4 Address**
   under your active adapter (Wi-Fi or Ethernet) — it looks like `192.168.1.23`. Write it
   down; every step below calls it `<IP>`.
2. Confirm your phone is on the **same Wi-Fi network** as the PC. (Phone Settings → Wi-Fi →
   the network name must match the PC's.)
3. In one terminal, from `c:\Users\localuser\dev\evertold`, seed a demo family with claim links
   built for the LAN address so they work from the phone (do this **before** starting the
   servers below — reseeding while they're running can fail to release the database file on
   Windows): `just demo-seed --base-url http://<IP>:5173`
   Wait for the persona table to print (also saved to `.demo/personas.json`), then start the
   API in the same terminal: `just dev-api-lan <IP>`
   Wait for the line `Uvicorn running on http://0.0.0.0:8000`.
4. In a second terminal, run: `just dev-web-lan`
   Wait for the line showing `Network: http://<IP>:5173/`.
5. On the PC, open `http://<IP>:5173/` in Chrome. **Pass:** you see a sign-in screen — the
   family seeded in step 3 already has a Steward, so this just confirms the LAN address
   resolves before you move to the phone.
6. On your Android phone, open Chrome and go to `http://<IP>:5173/`. **Pass:** the page
   loads. **Fail:** if it times out, your PC firewall is blocking the port — allow Node.js
   and Python through Windows Defender Firewall on Private networks, then retry.

### B. Real-Android touch-target and reflow pass at normal font size

7. On the **phone**, open the **Marjorie Hale** claim link from step 3's persona table in
   Chrome — it signs you straight in as that Journaler and lands you on the home screen. Claim
   links are single-use; hang onto the table, since section E below reuses **Harold Hale**'s
   link from it, on the PC.
8. On the phone, look at the bottom tab bar. **Pass:** you can see 4 tabs, each with a word
   underneath an icon, and the bar does not scroll sideways.
9. Tap each of the 4 tabs once, in order, using the pad of your thumb (not a fingernail).
   **Pass:** every tap lands on the tab you aimed at, first try, 4 for 4. **Fail:** if any
   tap misses or activates a neighbour, that is a §4 finding — record which tab.
10. On each of the 4 screens, put a finger at the left edge of the screen and swipe right,
    then swipe left. **Pass:** the page does not move sideways at all. **Fail:** any
    horizontal movement is a §6 finding — record the screen.
11. On the Home screen, confirm there is exactly one large, obviously-primary button.
    **Pass:** one button is visibly the biggest, full-width thing on the screen. Record what
    it says in the audit notes.

### C. Real-Android 200% font-scale pass

12. On the phone: **Settings → Display → Display size and text**. (On some Android skins:
    Settings → Accessibility → Display size and text, or Settings → Font and screen style.)
13. Drag the **Font size** slider to its **maximum** (rightmost) position. Leave **Display
    size** at default for now.
14. Return to Chrome and reload the Evertold tab (pull down to refresh).
15. Repeat steps 8, 9 and 10 exactly. **Pass:** all three still pass — tab labels are still
    fully readable and not cut off mid-word, taps still land, and nothing scrolls sideways.
    **Fail:** note precisely what clipped or overlapped, and on which screen.
16. Tap into the Write screen's big text box and type one sentence. **Pass:** the text you
    type is comfortably readable and the keyboard does not cover the line you are typing on.
17. Now also drag **Display size** to maximum (same settings screen as step 12) and repeat
    steps 14–16. **Pass:** same criteria. This combination is the worst case an elder can
    reach and is the row that most often finds a clipped label.
18. **Reset both sliders to their default positions** before continuing — leaving them
    maxed will confuse later phases' checks.

### D. Installed-PWA pass on the real Android

19. In Chrome on the phone, with Evertold open, tap the **⋮** menu (top right).
20. Tap **Add to Home screen** (or **Install app** if offered). Confirm the prompt.
21. Press the phone's Home button and find the **Evertold** icon on your home screen.
    **Pass:** the icon is the Evertold icon, not a generic globe or a screenshot of the page.
22. Tap the Evertold icon to launch it. **Pass:** it opens with **no browser address bar and
    no Chrome tabs visible** — that is `display: standalone` working.
23. Inside the installed app, tap through all 4 tabs. **Pass:** the bottom tab bar is fully
    visible and is not overlapped by the phone's on-screen navigation bar or gesture pill.
24. Record the result of steps 19–23 in the **Device matrix** table's "Android Chrome
    (installed PWA)" row, with today's date and your name.

### E. Emulated iOS pass (substitute for real hardware — record it as such)

25. On the PC, open Chrome and press **F12** to open DevTools.
26. Press **Ctrl+Shift+M** to toggle device emulation.
27. In the device dropdown at the top of the viewport, choose **iPhone 14 Pro** (or the
    closest iPhone available).
28. In this Chrome window (still in device emulation), open the **Harold Hale** claim link
    from step 3's persona table — that claims a second Journaler in this browser profile
    without needing to reseed (which would invalidate the phone's session from step 7).
29. Repeat the checks from steps 8, 10 and 11 using the mouse in place of a thumb. **Pass:**
    same criteria. Step 9 (thumb accuracy) cannot be emulated — leave it unrecorded rather
    than marking it passed.
30. In DevTools, choose **iPad** from the same dropdown and repeat step 29.
31. Record both in the Device matrix with the note "emulated — see Deviations".

### F. Close out

32. Open `docs/UX-AUDIT.md` and fill in the **Device matrix** table's five rows with
    PASS/FAIL, your name, and today's date.
33. For every FAIL, add a row to the **Findings** table with a severity (blocker / serious /
    polish) and leave Resolution blank — later phases close them.
34. Stop the dev servers: press **Ctrl+C** in both terminals from steps 3 and 4.
