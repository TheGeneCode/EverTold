# Plan: Elder-UX audit & polish — Phase 2: Accessibility formalization

## Notes for future plans (from phase 1)

- `screens.ts`'s `ready` values are the *real* testids read out of each route's markup, not the
  brief's original guesses — several were wrong and got corrected: `setup` is `setup-submit`
  (not `setup-form`), `journaler-export` is `export-submit` (not `export-download`),
  `journaler-conflict` is `conflict-version-kept` (not `conflict-notice`), and `viewer-read` is
  `viewer-entry-read` (not `entry-read`, which belongs to the Journaler's own reading view —
  don't reuse it for the Viewer's).
- Four admin screens had no settled marker at all and gained one: `admin-audiences`,
  `admin-backups`, `admin-email`, `admin-import` each now carry `data-testid="admin-<name>"` on
  their outermost `<main>`. `admin-prompts` and `admin-export` reused existing ids
  (`cadence-form`, `admin-export-submit`) instead — no markup change there.
- `[data-primary]` now exists on `TodaysQuestion`'s answer button, `SaveBar`'s `entry-save`, and
  `PromptComposer`'s submit button (the last covers `/questions`, `/ask`, the viewer follow-up
  composer, and the admin prompt composer). `/home`'s `home-write` link was demoted from a
  full-width black button to a plain underlined secondary link to fix a real two-primary-action
  §7 violation — same `data-testid`/`href`, so nothing that clicks it needed to change.
- `ux-rules.spec.ts` already sweeps every non-dynamic `ELDER_SCREENS` entry for at-most-one
  `[data-primary]` (added during phase 1's QA pass, not just the `/home`-only check the brief
  described) — a new elder-facing screen that ships with two primary-looking CTAs will already
  fail that test; no need to add a parallel check here.

## Phase Context

Phase 2 of 6. Phase 1 built the harness: `e2e/screens.ts` (the route inventory),
`e2e/fixtures.ts` (the shared `scan()` axe helper and the `fontScale` option), the
device-matrix projects, and `docs/UX-AUDIT.md`.

This phase makes UX-PRINCIPLES §20–§22 real: axe over **every** route rather than the ~24
states covered today, plus the three §20 guarantees axe cannot check on its own (visible
focus, semantic landmarks, `prefers-reduced-motion`). Violations found are fixed here.

Run after `elder-ux-audit-phase-01.md` is complete and its tests pass. Independent of
phases 3–5. Strategy index: `plans/elder-ux-audit/strategy-elder-ux-audit.md`.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`e2e/a11y.spec.ts` sweeps the Journaler and Viewer core loops, the Steward facts panel, and
the two signed-out deep links — good coverage of what elders touch most, but **15 routes have
never been scanned**: `/setup`, `/login`, `/join`, `/`, `/admin`, `/admin/audiences`,
`/admin/backups`, `/admin/email`, `/admin/import`, `/admin/journals/[id]/export`,
`/admin/journals/[id]/prompts`, journaler `/export`, `/entries/[id]/edit`,
`/conflicts/[id]`, and viewer `/journals/[id]`. §22 binds the admin area to the same
type/contrast rules, and the Steward is often the one family member who *cannot* get help.

Separately: a grep for `transition`, `animate-`, `motion-safe` and `motion-reduce` across
`src/` returns **nothing**. §20's reduced-motion clause passes today by construction — which
is worth locking in with a guard before someone adds a fade.

## Critical reference files / infrastructure to reuse

| Capability | File or import path |
|---|---|
| Screen inventory | `frontend/e2e/screens.ts` (`SCREENS`, `ELDER_SCREENS`, `Screen`) — phase 1 |
| axe helper + `fontScale` test | `frontend/e2e/fixtures.ts` (`scan`, `test`, `expect`) — phase 1 |
| Existing sweeps to extend | `frontend/e2e/a11y.spec.ts` |
| Steward helpers | `frontend/e2e/steward.ts` (`signInAsSteward`, `createJournaler`, `createViewerLink`, `uniqueName`) |
| Journaler helpers | `frontend/e2e/journaler.ts` (`signInAsNewJournaler`, `claimJournalerOn`, `writeBody`, `writeOffline`, `openOnlyEntry`) |
| Viewer helpers | `frontend/e2e/viewer.ts` (`aFamily`, `publishEntry`, `answerPileQuestion`, `reloadUntil`) |
| Conflict fixture pattern | `frontend/e2e/offline.spec.ts` — how a conflict copy is provoked |
| Global styles | `frontend/src/routes/layout.css` |
| The audit record | `docs/UX-AUDIT.md` |

## Approach

Split the sweep by cost. The 11 admin and signed-out routes are cheap — one Steward session
walks all of them — so they go in a single data-driven `test.describe` iterating the
`persona === 'steward' || persona === 'public'` entries of `SCREENS`. The four dynamic
elder-facing routes (`/export`, `/entries/[id]/edit`, `/conflicts/[id]`, viewer
`/journals/[id]`) each need a state to be built first, so they get named tests appended to
the existing Journaler/Viewer sweeps rather than a loop.

Then three guard tests for what axe misses: focus visibility (tab through and assert a
non-`none` outline or ring on each stop), landmark structure (exactly one `<main>`, exactly
one `<h1>`, `nav` labelled), and reduced-motion (a source-level assertion that no animation
or transition exists, plus a runtime check under `prefers-reduced-motion: reduce`). Rejected:
asserting focus order matches DOM order programmatically — Playwright can only observe the
order it gets, so it would tautologically pass; focus *order* is a manual step below.

## Implementation steps

### Step 1 — `frontend/e2e/a11y.spec.ts`: sweep the admin and signed-out routes
**Model:** sonnet — a data-driven loop over an inventory that already exists, with axe as the
verifier.

Add at the end of the file:

```ts
/**
 * §22: "The Steward admin area may be denser, but inherits type/contrast rules." These
 * screens were never swept — the sweeps above follow the elder's path, and the Steward's
 * path leaves it at /admin. A Steward is frequently the one family member with nobody to
 * ask for help, so a broken control here is worse, not better, than one on an elder screen.
 */
test.describe('the steward and signed-out screens pass axe', () => { … });
```

Inside: one `test.beforeAll`-free, per-screen `test()` generated from
`SCREENS.filter((s) => !s.dynamic && (s.persona === 'steward' || s.persona === 'public'))`.
Each test signs in as Steward when `persona === 'steward'` (skip sign-in for `public`),
navigates to `screen.path`, waits for `page.getByTestId(screen.ready)` to be visible, and
asserts `expect(await scan(page), screen.id).toEqual([])`.

Then three named tests for the dynamic admin routes, which need a person first — reuse
`createJournaler` to get a person id from the URL after creation:

- `admin-person` — `createJournaler(page, uniqueName('AxeP'))`, then scan the person page it
  lands on.
- `admin-prompts` — from the person page click `person-prompts-link` (confirm the real testid
  in `src/routes/admin/people/[id]/+page.svelte`), scan.
- `admin-export` — same navigation to the journal export screen, scan.

`/setup`, `/join` and `/` stay excluded and each carries a one-line comment saying why:
setup's bootstrap is consumed once by `global-setup.ts`; `/join` needs a live single-use
token (it is scanned inside the phase-5 drill instead); `/` only ever redirects.

### Step 2 — `frontend/e2e/a11y.spec.ts`: the four dynamic elder-facing states
**Model:** opus — each needs a specific app state provoked correctly (a real conflict copy, a
real second-journal grant), and getting the state wrong makes the scan pass against markup
that is not the screen under test.

Append four scans to the **existing** Journaler and Viewer sweep tests rather than creating
new sessions:

**a) journaler `/export`** — inside the Journaler sweep, after the trash scan:
`await app.getByTestId('settings-open').click()`, follow the export link, wait for
`export-download`, scan as `'download my journal'`.

**b) journaler `/entries/[id]/edit`** — after the "journal (one entry)" scan, open the entry
and click its edit affordance; wait for `entry-editor`; scan as `'edit a story'`. The editor
prefilled with a body is a different DOM from the empty one already scanned.

**c) journaler `/conflicts/[id]`** — provoke a real conflict copy using the pattern in
`e2e/offline.spec.ts` (write offline against an entry that has moved on server-side, then
come back online), wait for `conflict-notice`, navigate into the conflict screen, scan as
`'two versions'`. **If the existing offline spec's conflict setup cannot be reused inside the
a11y sweep without duplicating ~40 lines, extract that setup into an exported helper in
`e2e/viewer.ts` or a new `e2e/conflict.ts` and call it from both places** — CLAUDE.md's
zero-duplication rule applies to test code too.

**d) viewer `/journals/[id]`** — the existing sweep's own comment (lines 118–124) says a
two-journal Viewer is unreachable in the product. The single-journal case *is* reachable:
inside the Viewer sweep, navigate to the journal's own page (from `viewer-journal-list`) and
scan as `'a journal page'`. Keep and update the comment explaining that the *switcher* state
remains unreachable.

### Step 3 — `frontend/e2e/a11y.spec.ts`: landmark and heading structure
**Model:** sonnet — well-specified assertions with axe alongside as a second opinion.

Add one data-driven test over `ELDER_SCREENS` (non-dynamic), asserting per screen:

- exactly one `main` element
- exactly one `h1`, and its text is non-empty
- every `nav` has a non-empty accessible name (`aria-label` or `aria-labelledby`)
- heading levels never skip: collect `h1…h6` in DOM order and assert each level is at most
  one greater than the previous non-decreasing run's level

Name it `'every elder-facing screen has one main, one h1, and no skipped heading levels'`.
axe's `page-has-heading-one` and `landmark-one-main` rules are `moderate` impact and are
therefore filtered out by `scan()` — this test is why that filter is safe to keep.

### Step 4 — `frontend/e2e/a11y.spec.ts`: visible focus and full keyboard operability
**Model:** opus — the "is this focus ring actually visible" question is a judgment call
encoded as a heuristic, and a lazy version of it (asserting `:focus` exists) passes vacuously.

Add `'every elder-facing screen shows a visible focus ring on every stop'`:

For each non-dynamic elder-facing screen, press `Tab` up to 40 times. After each press, read
the active element and its computed style. Assert that **at least one** of the following
differs from the same element's unfocused computed style: `outlineStyle` is not `none` and
`outlineWidth` is ≥2px; or `boxShadow` is not `none`. Skip when the active element is `body`
(end of the tab ring). Record the failing selector in the assertion message.

Then add `'the journaler can reach and trigger the primary action with the keyboard alone'`:
on `/home`, press `Tab` until the active element carries `data-primary` (max 40 presses),
press `Enter`, and assert the write editor becomes visible. This is §20's "full keyboard
operability" reduced to the one path that must never break.

### Step 5 — `frontend/e2e/a11y.spec.ts` + `frontend/src/routes/layout.css`: reduced motion
**Model:** opus — the belt-and-braces CSS rule interacts with every future animation, and
choosing the right scope (global override vs opt-in) is a design decision, not transcription.

**a) The guard test** `'the app has no motion to reduce'`:

```ts
/**
 * §20: "prefers-reduced-motion respected (animations are decorative only)."
 *
 * Today the app has no transitions and no animations at all, so the rule passes by
 * construction — which is exactly the state that quietly stops being true the first time
 * someone adds a fade. This asserts the invariant at runtime rather than trusting a grep:
 * under `prefers-reduced-motion: reduce`, no element on any elder-facing screen may report a
 * non-zero transition-duration or a named animation.
 */
```

Run it in a context created with `reducedMotion: 'reduce'`. Walk `ELDER_SCREENS`; on each,
evaluate over `document.querySelectorAll('*')` and collect any element whose computed
`animationName !== 'none'` or whose `transitionDuration` parses to `> 0`. Assert the
collection is empty, reporting offending selectors.

**b) The CSS backstop** — append to `frontend/src/routes/layout.css`:

```css
/* UX-PRINCIPLES §20: animations here are decorative by rule, so honouring the preference is
   an unconditional override rather than a per-component opt-in. Nothing in the app animates
   today (e2e/a11y.spec.ts asserts it), and this makes the first animation somebody adds
   respect the preference without them having to remember to. */
@media (prefers-reduced-motion: reduce) {
	*,
	*::before,
	*::after {
		animation-duration: 0.01ms !important;
		animation-iteration-count: 1 !important;
		transition-duration: 0.01ms !important;
		scroll-behavior: auto !important;
	}
}
```

Note the interaction in a comment: the guard test in (a) asserts `> 0`, and `0.01ms` parses
to `0.00001s` — round-off aside, assert `>= 1` millisecond in the test so the backstop does
not trip its own guard. Specify the test's threshold as `> 0.001` seconds.

### Step 6 — Fix every violation found
**Model:** opus — each fix is a judgment call about the right accessible markup for that
control, and the wrong fix (an `aria-label` papering over a missing `<label>`) passes axe
while leaving the screen worse.

Run the extended suite. For each serious/critical violation, fix the **markup**, not the
scan. Preference order, in the spirit of the existing code:

1. Native semantics (`<label for>`, `<button>`, `<h1>`, `<nav aria-label>`) — first choice.
2. `aria-*` only where no native equivalent exists.
3. Never add an axe exclusion or widen the impact filter.

Every fix gets a row in the `## Findings` table of `docs/UX-AUDIT.md`: screen, rule number,
what failed, and the file changed.

Also fix the two hardcoded strings found during exploration: `aria-label="Main"` in
`src/routes/(journaler)/+layout.svelte:102` and `src/routes/(viewer)/+layout.svelte:164`
must come from `strings` (add `strings.nav.mainLabel`), per the frontend standard that all
user-facing copy is centralized — a screen-reader user hears this one.

### Step 7 — `docs/UX-AUDIT.md`: record §20, §21, §22
**Model:** haiku — filling named cells in an existing table from results the previous steps
produced.

Replace the `TODO` in the rule table for rules 20, 21 and 22 with PASS/FAIL-→-fixed and the
test name that proves each. Fill the `A11y` column for every screen row. Leave rules 1–19 as
their phases left them.

## Tests

Shared setup: `frontend/e2e/global-setup.ts`; helpers per the reuse table.

| Test | Setup | Expected |
|---|---|---|
| the steward and signed-out screens pass axe (×11, generated) | Steward session per screen; none for `public` | zero serious/critical violations per screen |
| the steward person / prompts / export screens pass axe | `createJournaler` then navigate | zero serious/critical violations |
| every journaler screen passes axe (extended) | existing sweep + export, edit, conflict states | zero serious/critical violations on all states incl. the 3 new |
| every viewer screen passes axe (extended) | existing sweep + the journal page | zero serious/critical violations incl. the new state |
| every elder-facing screen has one main, one h1, and no skipped heading levels | walk `ELDER_SCREENS` | exactly one `main`, one non-empty `h1`, named `nav`, no level skip |
| every elder-facing screen shows a visible focus ring on every stop | tab ≤40 times per screen | each stop differs in `outline` (≥2px, not `none`) or `box-shadow` |
| the journaler can reach and trigger the primary action with the keyboard alone | `/home`, Tab to `[data-primary]`, Enter | the write editor becomes visible |
| the app has no motion to reduce | context with `reducedMotion: 'reduce'`, walk `ELDER_SCREENS` | no element reports `animationName !== 'none'` or `transitionDuration > 0.001s` |

Expect first-run failures on the 15 never-scanned routes; each is a finding, each gets fixed
and recorded before the suite goes green.

## Verification

```bash
cd frontend && npm run lint
cd frontend && npm run check
just build-web
cd frontend && npx playwright test e2e/a11y.spec.ts
just test-matrix
just test-e2e
```

`docs/UX-AUDIT.md` rules 20–22 must no longer read `TODO`, and every screen row must have its
`A11y` cell filled.

## Manual validation

axe finds roughly a third of real accessibility problems. The rest is these two screen-reader
runs. Do them in order; they take about 25 minutes each the first time.

### A. NVDA on Windows — the Journaler core loop

1. Download NVDA from `https://www.nvaccess.org/download/` and install it (the free version;
   the portable copy is fine).
2. Start NVDA. It will begin speaking. **Turn your speakers up** — you are testing what it
   says, so you must be able to hear it.
3. Learn the two keys you need: **NVDA key** is `Insert` (or `CapsLock` if you chose laptop
   layout during install). **`Insert`+`Q`** quits NVDA when you are done.
4. Start the app: from `c:\Users\localuser\dev\evertold` run `just dev-api` in one terminal and
   `just dev-web` in another. Open `http://localhost:5173/` in **Chrome**.
   **Do not re-seed here** (`just demo-seed` wipes the database) — this phase reuses phase 1's
   already-installed phone session in section B below, so run phase 1 first if you haven't.
5. Sign in as Steward: `Demo Steward` / `demo-password` (created when phase 1 ran
   `just demo-seed`). You land on the admin dashboard's people list — click **Marjorie Hale**,
   then **Make a new link** (this issues an additional claim link without touching her
   existing session on the phone). Open the link it shows in this same Chrome window to sign
   in as her here too.
6. Press `Ctrl+Home` to move to the top of the page, then press `Tab` **once**.
7. Now press `Tab` repeatedly through the entire screen, and **write down, in order, the name
   NVDA speaks for each stop.** Do not look at the screen while you do this — the whole point
   is what a blind user gets.
8. **Pass criteria for step 7, all four must hold:**
   - a. Every stop is announced with words, not "button" alone, not "link" alone, not "clickable".
   - b. The order you heard matches the visual order top-to-bottom, left-to-right.
   - c. The main action ("Answer this question" or whatever Home's primary button says) is
     reached within the **first 5 stops**.
   - d. You never land on something invisible (if NVDA announces something you cannot see on
     screen, that is a finding).
9. Press `Insert`+`F7` to open NVDA's **Elements List**. Choose the **Headings** radio button.
   **Pass:** there is exactly one heading at level 1, and it names this screen (not "Evertold").
10. In the same Elements List, choose **Landmarks**. **Pass:** you see a `main` landmark and a
    `navigation` landmark named "Main".
11. Close the list (`Escape`). Press `D` repeatedly (NVDA's landmark quick-key in browse mode).
    **Pass:** you can reach the main content and the tab bar without using Tab at all.
12. Navigate to the Write screen using only the keyboard. Type a sentence into the text box.
    **Pass:** when you focus the text box, NVDA announces a label for it (e.g. "Your story,
    edit, multi line"). **Fail:** if it says only "edit" or "blank", that is a §20 finding.
13. Save the entry with the keyboard alone. **Pass:** NVDA speaks the confirmation message
    within a few seconds without you having to go looking for it. **Fail:** if the "Saved…"
    confirmation is silent, it needs `role="status"` / `aria-live="polite"` — record it.
14. Repeat steps 6–13 on the **Viewer** side: back in the Steward tab, click **Ruth Alvarez**
    (a Viewer on Marjorie's journal) and **Make a new link**, then open it in a new private
    window — then run the loop feed → open an entry → ask a follow-up.
15. Quit NVDA with `Insert`+`Q`.
16. Record every finding in `docs/UX-AUDIT.md`'s Findings table with severity, and mark rule
    20's row with "MANUAL — NVDA, <your name>, <today's date>".

### B. TalkBack on the real Android — the same two loops

17. On the phone: **Settings → Accessibility → TalkBack** and turn it **on**. Accept the
    warning. (On Samsung: Settings → Accessibility → Installed apps → TalkBack.)
18. **Learn the gestures before you start, or you will not be able to turn it off:**
    - **Swipe right** = next item. **Swipe left** = previous item.
    - **Double-tap anywhere** = activate the item TalkBack last announced.
    - **Two-finger swipe** = scroll.
    - To turn TalkBack off again: Settings → Accessibility → TalkBack → toggle, remembering
      that you now need double-taps to activate anything.
19. Open the **installed Evertold app** from the home screen (the one you installed in phase
    1's manual step 20). Testing the installed app, not the Chrome tab, is the point — the
    installed shell is what the elder will actually use.
20. Swipe right repeatedly from the top of the Home screen, listening to each announcement.
    **Pass:** same four criteria as step 8 (a–d).
21. Double-tap the primary action. **Pass:** you land on the Write screen and TalkBack
    announces the screen. **Fail:** silence after a navigation is a finding — the new screen's
    title is not being announced.
22. Swipe to the text box and double-tap it. Type a sentence with the on-screen keyboard.
    **Pass:** the box was announced with a label before you typed.
23. Swipe to Save, double-tap. **Pass:** the confirmation is spoken without you searching for it.
24. Swipe to the bottom tab bar. **Pass:** each of the 4 tabs is announced by its word label
    and its selected state ("Home, selected" / "Write"). **Fail:** if a tab is announced only
    as "button" or by an image filename, record it.
25. Repeat 20–24 for the Viewer loop: in Chrome on the phone (a regular tab, not the installed
    app — the Viewer doesn't need to be installed), open the same **Ruth Alvarez** link you
    made in step 14 if it's still unused, or go back to the PC's Steward tab and click
    **Make a new link** for her again. Opening a Viewer link on the phone does not touch the
    installed Journaler app's session from step 19.
26. Turn TalkBack **off** (step 18's last bullet).
27. Record findings and mark rule 20's row with "MANUAL — TalkBack, <your name>, <date>".

### C. Contrast spot check (§2, AAA for body where feasible)

28. On the PC in Chrome, open the Journaler Home screen. Press **F12**, then **Ctrl+Shift+C**,
    and hover over the main body text.
29. In the tooltip Chrome shows, read the **Contrast** line. **Pass:** the ratio is **≥7:1**
    (AAA) for body text, or ≥4.5:1 (AA) with a note in the audit explaining why AAA was not
    feasible there.
30. Repeat on: the help footer at the bottom, any grey secondary text, and the tab bar's
    inactive tab labels. The inactive tab label is the single likeliest AA failure in the app —
    check it carefully.
31. Record each measured ratio in the Notes column of rule 2's row in `docs/UX-AUDIT.md`.
