# Plan: Elder-UX audit & polish — Phase 6: Performance sanity & audit sign-off

## Notes for future plans (from phase 5)

- **The onboarding drill lives entirely outside the main suite** —
  `frontend/playwright.drill.config.ts` + `frontend/e2e/onboarding-drill.spec.ts`, run via
  `just drill-onboarding`. It has no `globalSetup` (its own bootstrap is the first assertion) and
  is explicitly excluded from `playwright.config.ts`'s `testMatch` by name. Don't fold it into
  `test-e2e`/`test-matrix`/`check`, and don't remove that exclusion — the drill spec fails by
  construction against an already-bootstrapped instance.
- **A Playwright config with no `globalSetup` can only run one project per invocation.**
  `playwright.drill.config.ts` declares both `desktop-chromium` and `mobile-iphone` but
  `just drill-onboarding` pins `--project=desktop-chromium`, because two projects sharing one
  `webServer` with no shared bootstrap race for the one-time bootstrap. If phase 6 adds its own
  perf-only config for a similar single-shot reason, the same constraint applies.
- **§16/§17 are PASS mechanically, but Manual validation §A-F (the human stopwatch/tap-count run)
  has not been executed.** `docs/UX-AUDIT.md`'s "Onboarding drill" subsection has the automated
  timings and tap count filled in, with the human figures left blank pending that run. Phase 6's
  sign-off should record this explicitly as a known-unverified item rather than treat §16/§17 as
  fully closed.
- **`frontend/e2e/urls.ts::isOnOrigin(url, origin)`** now exists for exact origin comparison
  (scheme+host+port), added because `url.startsWith(origin)` accepts port/host prefix collisions.
  Reuse it for any URL-points-at-this-server assertion; don't reintroduce `startsWith`.

## Phase Context

Phase 6 of 6, and the only phase that depends on all the others. Phases 1–5 built the harness,
formalized accessibility, audited the copy, hardened the edge states, and timed onboarding —
each filling in its own rows of `docs/UX-AUDIT.md`.

This phase adds the last requirement in the brief (performance sanity on modest hardware),
closes the remaining rules, and **signs the audit off**: no `TODO` cells, no `FAIL` without a
linked fix, and an explicit written statement of what was not verified and why.

Run after phases 1–5 are complete and their tests pass.
Strategy index: `plans/elder-ux-audit/strategy-elder-ux-audit.md`.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

The brief's performance clause is deliberately modest: "cold app-shell load from cache, mirror
hydration, and search each feel instant on a mid-range Android profile; **fix egregious
offenders only — this is polish, not an optimization project**." So this phase adds smoke
bounds with generous headroom, not budgets. A tight threshold on a machine sharing eight
Playwright workers produces flakes, and a flaky perf gate gets deleted within a month, which
is worse than no gate.

The other half of the phase is the sign-off. An audit that ends with fifteen `TODO` cells is
not an audit; it is a to-do list wearing one.

## Critical reference files / infrastructure to reuse

| Capability | File or import path |
|---|---|
| The audit record, partly filled by phases 1–5 | `docs/UX-AUDIT.md` |
| The rules | `docs/UX-PRINCIPLES.md` (all 22) |
| Screen inventory | `frontend/e2e/screens.ts` — phase 1 |
| axe helper + `fontScale` test | `frontend/e2e/fixtures.ts` — phase 1 |
| Shell warming / offline patterns | `frontend/e2e/journaler.ts` (`warmShell`), `frontend/e2e/offline.spec.ts` |
| Service-worker readiness pattern | `frontend/e2e/pwa.spec.ts` (lines 51–63) |
| Mirror hydration | `frontend/src/lib/sync/engine.ts`, `frontend/src/lib/sync/mirror.ts` |
| Search screens | `frontend/src/lib/components/SearchScreen.svelte`; specs `e2e/search.spec.ts`, `e2e/search-offline.spec.ts` |
| Bulk seeding (phase 4) | `POST /api/dev/bulk-entries` behind `EVERTOLD_DEV_SEED_API` |
| Scope-creep sink | `docs/FUTURE-IDEAS.md` |
| Gate recipes | `justfile` |

## Approach

Performance is measured with Playwright's CDP session for CPU and network throttling —
`Emulation.setCPUThrottlingRate` and `Network.emulateNetworkConditions` — which is the only
way to approximate a mid-range Android from a dev box. It is Chromium-only, so the perf spec
runs on `desktop-chromium` and `android-pixel` and skips elsewhere with a stated reason.

Three measurements, matching the brief exactly: cold app-shell load **from cache** (the second
launch, which is the launch an installed elder actually makes), mirror hydration (time from
boot to the journal list being populated from Dexie), and search (submit to first result).
Each is asserted against a smoke bound roughly **4×** the target-feel figure.

Sign-off is a read of the whole document plus a completeness test — a small check that
`docs/UX-AUDIT.md` contains no `TODO`, so the document cannot rot back into one silently.
Rejected: Lighthouse CI (a second toolchain, a second set of thresholds, and its scores move
with Chrome versions rather than with this app).

## Implementation steps

### Step 1 — `frontend/e2e/perf.spec.ts` (new): the throttled profile
**Model:** opus — CDP throttling has to be applied to the right session at the right moment
(before navigation, on the page's own client), and a version applied after load measures an
unthrottled page while reporting a throttled one.

Create the spec with a shared helper and three tests. Import `test`/`expect` from
`./fixtures`, journaler helpers, and the bulk-seed call from phase 4.

**Helper `throttled(page)`** — opens a CDP session and applies a mid-range Android profile:

```ts
/**
 * A mid-range Android, approximated.
 *
 * 4× CPU slowdown and a "Fast 3G"-ish network is the standard stand-in for a mid-range
 * handset. It is an approximation by construction — the point is to catch a change that makes
 * the app *dramatically* worse on a slow device, not to predict a specific phone's numbers.
 * Chromium-only: CDP is not available in WebKit or Firefox under Playwright.
 */
async function throttled(page: Page): Promise<void> {
	const client = await page.context().newCDPSession(page);
	await client.send('Emulation.setCPUThrottlingRate', { rate: 4 });
	await client.send('Network.emulateNetworkConditions', {
		offline: false,
		latency: 150,
		downloadThroughput: (1.6 * 1024 * 1024) / 8,
		uploadThroughput: (750 * 1024) / 8
	});
}
```

Every test begins `test.skip(browserName !== 'chromium', 'CDP throttling is Chromium-only')`.

**Test 1 — `'the app shell loads from cache in under four seconds on a slow phone'`**
Sign in a Journaler; `warmShell(page)` so the service worker has the shell (mirroring
`pwa.spec.ts`'s "control arrives on the next navigation" note — reload once and poll for
`navigator.serviceWorker.controller !== null`). Then apply `throttled`, mark the start with
`Date.now()`, reload, and wait for `question-slot` to be visible. Assert the elapsed time is
**< 4000ms**. Comment that the target *feel* is ~1s and 4s is the smoke bound; a regression
that matters will blow past it.

**Test 2 — `'the mirror hydrates the journal list in under three seconds on a slow phone'`**
Journaler with ~50 entries (via the phase-4 bulk endpoint — 50, not 500: this measures
hydration, and 500 is measured by test 3's sibling in phase 4). Warm the shell, apply
`throttled`, go offline (`context.setOffline(true)`) so the list can only come from Dexie,
reload, and time until `journal-entry` has a non-zero count. Assert **< 3000ms**. Going
offline is what makes this a *mirror* measurement rather than a network one — say so in a
comment, because an online version of this test would silently measure the API.

**Test 3 — `'search returns its first result in under three seconds on a slow phone'`**
Journaler with 500 entries via the bulk endpoint (search over a trivial corpus proves
nothing). Apply `throttled`, go to `/find`, fill a term known to be in `bulk.py`'s vocabulary
(read `_SUBJECTS` / `_PLACES` and pick one, e.g. `quilt`), mark the start, submit, and wait
for the first `search-hit`. Assert **< 3000ms**. Mark `test.slow()`.

Attach each measured figure via `test.info().attach()` so a run leaves numbers behind, and
write them to `frontend/test-results/perf-timings.json` alongside phase 5's drill timings.

### Step 2 — `frontend/playwright.config.ts` (modify)
**Model:** haiku — one regex edit whose exact replacement is given.

Extend phase 1's `auditOnly` constant so the perf spec runs on the Android profile too:

```ts
const auditOnly = /(ux-rules|a11y|perf)\.spec\.ts/;
```

Perf then runs on `desktop-chromium` (full suite) and `android-pixel` (audit-only), and skips
itself on the WebKit projects via its own `test.skip`.

### Step 3 — Fix egregious offenders only
**Model:** opus — "is this egregious or is this the shape of the product" is precisely the
judgment the brief is asking for, and the failure mode here is turning a polish phase into an
optimization project.

For each failing measurement, diagnose before changing anything: use Playwright's trace
(`--trace on`) and the Chrome performance panel to find where the time goes. Then apply the
**narrowest** fix that clears the bound. Legitimate: a missing index, an unbatched Dexie
write, a synchronous parse on the boot path, an unnecessary round trip before first paint.

**Not** in scope, and each goes to `docs/FUTURE-IDEAS.md` with a one-line reason instead:
list virtualization, code-splitting the shell, bundle-size work, an image pipeline, a caching
layer. If a measurement fails and the only fix is one of those, record it as a **finding with
severity "polish"** and ticket it — do not build it. Say so plainly in the audit.

### Step 4 — Close the remaining rules in `docs/UX-AUDIT.md`
**Model:** opus — rules 3, 5, 6, 10 and 12 have no automated evidence and closing them is a
judgment call about what counts as sufficient proof; a cheaper pass would mark them PASS
because nothing failed, which is not the same thing.

Phases 1–5 filled rules 1, 2, 4, 7, 8, 9, 11, 13, 14, 16, 17, 18, 19, 20, 21, 22. Remaining:

- **§3** — no text over images, no thin font weights, no all-caps body copy. Add a check to
  `ux-rules.spec.ts`: assert no elder-facing screen has an element with computed
  `fontWeight < 400`, none has `textTransform: uppercase` on an element containing more than
  three words, and no text element has a `background-image`. Mechanical and cheap.
- **§5** — no hover-only, long-press-only, drag-and-drop, or double-tap semantics. Phase 1's
  test 6 covers the checkable subset. Close the rest by **reading** every elder-facing
  component for `dragstart`/`drop`/`dblclick`/`contextmenu`/`pointerdown`-with-timer handlers:
  `grep -rn "ondrag\|ondrop\|ondblclick\|oncontextmenu\|draggable" frontend/src`. Record the
  grep and its result as the evidence. Add the grep as an assertion in `ux-rules.spec.ts` if
  it comes back empty, so it stays empty.
- **§6** — vertical scrolling only, no carousels or swipe-to-act. Phase 1's horizontal-scroll
  test covers the layout half; add a source assertion that no elder-facing component binds
  `touchstart`/`touchmove`/`swipe` handlers.
- **§10** — consistent placement, no reflow between visits. Add a test: visit each elder-facing
  screen twice in one session and once after a reload, capturing the bounding box of the tab
  bar and of `[data-primary]`; assert the boxes are identical across all three visits. This is
  the rule phase 5's manual step 24 also probes from the elder's side.
- **§12** — undo instead of confirm; nothing elder-facing is destructive; delete = trash, one
  level down, never beside Save. Add a test asserting that on the entry-read and editor
  screens, no control whose accessible name matches `/delete|remove|discard/i` is a sibling of
  the save control, and that reaching trash requires going through the settings sheet.

Add each new test to `ux-rules.spec.ts` (not a new file — it is the mechanical-rules home) and
name each after the rule it closes.

### Step 5 — `docs/UX-AUDIT.md`: complete it and sign it off
**Model:** opus — the sign-off is a claim about the whole product's readiness for real family
data, and writing an honest "what we did not verify" section is the most important paragraph
in the document.

1. Replace every remaining `TODO` in the rule table and the screen table.
2. Verify every `FAIL` row has a Resolution naming the file or commit that closed it. A `FAIL`
   with a blank Resolution is not allowed — it is either fixed, or it is downgraded to a
   Findings row with severity `polish` and a `docs/FUTURE-IDEAS.md` link.
3. Fill the Device matrix's five rows from phases 1–5's manual runs.
4. Write the **Sign-off** section:

```markdown
## Sign-off

Audited against all 22 rules of `docs/UX-PRINCIPLES.md` across <N> screens and <M> device
profiles. <X> findings raised; <Y> fixed in phase 13; <Z> ticketed to `docs/FUTURE-IDEAS.md`
with reasons.

**Automated evidence** runs in `just check` (`e2e/ux-rules.spec.ts`, `e2e/a11y.spec.ts`,
`e2e/edge-states.spec.ts`, `src/lib/strings.copy.test.ts`, `src/lib/strings.hardcoded.test.ts`)
and `just test-matrix`. The onboarding drill runs separately via `just drill-onboarding`;
performance smoke bounds run in `e2e/perf.spec.ts`.

**What this audit does not establish:**
- Real iOS behaviour. No iPhone or iPad hardware was available; those rows are emulated. The
  installed-PWA path on iOS — Home-Screen launch, storage persistence under pressure, safe
  areas, keyboard behaviour — is unverified on real hardware. **This is the largest remaining
  risk before a family with an iPhone user is onboarded.**
- VoiceOver. Screen-reader verification was TalkBack + NVDA.
- That a real 80-year-old succeeds. Every check here was run by a developer who built the app.
  The only test that settles the question is watching one person who has never seen it.

Signed off by: <name>, <date>.
```

Fill `<N>`, `<M>`, `<X>`, `<Y>`, `<Z>` with the real counts.

### Step 6 — `frontend/src/lib/uxAudit.test.ts` (new): keep the record honest
**Model:** sonnet — a small, fully specified file-content assertion with an obvious failure mode.

A Vitest test that reads `docs/UX-AUDIT.md` from disk and asserts:

- it contains no `TODO`
- it contains a `## Sign-off` section with a non-placeholder name and date (no `<name>`/`<date>`)
- every table row whose status cell contains `FAIL` also contains a non-empty Resolution cell
- the rule table has exactly 22 numbered rows, matching `docs/UX-PRINCIPLES.md`'s rule count

```ts
/**
 * The audit is a claim about the product, not a document that happens to exist. This keeps it
 * from decaying back into a to-do list: a rule added to UX-PRINCIPLES.md without a row here, or
 * a FAIL left without a resolution, fails `just test-web`.
 */
```

Resolve the path with `fileURLToPath(import.meta.url)` so it passes regardless of cwd.

### Step 7 — Update `plans/mvp/README.md` and archive the phase
**Model:** haiku — mechanical doc edits and a file move, fully specified.

1. In `plans/mvp/README.md`, add `docs/UX-AUDIT.md` to the "Reference docs the plans build
   against" list with a one-line description.
2. Following the repo's established convention (`plans/complete/12 - ops-backups-deploy/`),
   move this feature's plans:
   `plans/mvp/phase-13-elder-ux-audit.md` and all six files in `plans/elder-ux-audit/` →
   `plans/complete/13 - elder-ux-audit/`.
3. Leave `plans/mvp/README.md`'s phase table intact — it is the historical record of the build.

## Tests

| Test | File | Setup | Expected |
|---|---|---|---|
| the app shell loads from cache in under four seconds on a slow phone | `perf.spec.ts` | warmed SW, 4× CPU + Fast-3G, reload | `question-slot` visible < 4000ms |
| the mirror hydrates the journal list in under three seconds on a slow phone | `perf.spec.ts` | 50 entries, warmed shell, throttled, **offline**, reload | `journal-entry` count > 0 in < 3000ms |
| search returns its first result in under three seconds on a slow phone | `perf.spec.ts` | 500 entries, throttled, submit a known term | first `search-hit` < 3000ms |
| no elder-facing screen uses thin type, all-caps prose, or text over an image | `ux-rules.spec.ts` | walk `ELDER_SCREENS` | no `fontWeight < 400`; no `uppercase` on >3 words; no `background-image` behind text |
| nothing elder-facing needs a drag, a double-tap, or a long press | `ux-rules.spec.ts` | source grep + DOM handler check | zero `ondrag`/`ondrop`/`ondblclick`/`oncontextmenu`/`draggable` |
| no elder-facing screen binds a swipe gesture | `ux-rules.spec.ts` | source/DOM check | zero `touchstart`/`touchmove` handlers |
| controls stay in the same place between visits | `ux-rules.spec.ts` | visit each screen 3× (twice in-session, once after reload) | tab-bar and `[data-primary]` bounding boxes identical |
| nothing destructive sits beside Save | `ux-rules.spec.ts` | entry-read + editor screens | no `/delete\|remove\|discard/i` control is a sibling of save; trash only via settings |
| the audit record is complete and signed off | `uxAudit.test.ts` | read `docs/UX-AUDIT.md` | no `TODO`, signed section present, 22 rule rows, no unresolved FAIL |

## Verification

```bash
cd frontend && npm run lint && npm run check
cd frontend && npm run test:unit -- --run
just build-web
cd frontend && npx playwright test e2e/perf.spec.ts e2e/ux-rules.spec.ts
just test-matrix
just check          # the full gate, end to end
just drill-onboarding
```

`just check` must pass clean, with zero lint warnings on either stack.

## Manual validation

### A. The performance feel test — the one a stopwatch cannot replace

The automated bounds catch a regression. Only a person can answer "does this feel instant?"

1. On the PC, seed a realistic journal: `just demo-seed -Bulk 500`
2. Start the servers for LAN access: `just dev-api-lan <IP>` and `just dev-web-lan`
   (get `<IP>` from `ipconfig`).
3. On your **real Android phone**, claim the Journaler link and **install the app to the home
   screen** (Chrome ⋮ → Add to Home screen).
4. Put the phone into a realistic bad state, because this is the state that matters:
   Settings → Network & internet → **turn Wi-Fi off, mobile data on**, and if your phone has a
   developer option for network throttling, set it low. Otherwise simply move to the weakest
   signal spot in your home.
5. **Close the app fully** (swipe it out of recent apps).
6. Tap the Evertold icon and **count silently: "one thousand, two thousand…"** until Today's
   question is readable.
   - **Pass:** 2 seconds or less.
   - **Borderline:** 2–4 seconds — record the figure, do not fix.
   - **Fail:** over 4 seconds, or a visible blank/white screen at any point. Record it as a
     finding with the count.
7. Tap **My Journal**. Count again until entries are readable.
   - **Pass:** 2 seconds or less. Same borderline/fail bands.
8. Scroll fast through the 500-entry list with repeated flicks. **Pass:** it keeps up — no
   stutter that makes you wait, no blank regions that stay blank for more than a moment.
9. Tap search, type `quilt`, and submit. Count until the first result is readable.
   - **Pass:** 2 seconds or less.
10. **Turn on Airplane mode** and repeat steps 5–8. **Pass:** the app opens and the journal
    list renders from the mirror, and it is **not slower** than the online run — if it is, the
    offline path is waiting on a network request it should not be making. Record it.
11. Turn Airplane mode off. Record all four figures in `docs/UX-AUDIT.md` under a "Performance"
    subsection, with the phone's model name and today's date.

### B. Final read of the audit document

12. Open `docs/UX-AUDIT.md` and read it top to bottom, slowly.
13. Check, one at a time:
    - a. **Search the document for the word `TODO`.** There must be zero hits. (In VS Code:
      `Ctrl+F`, type `TODO`, read the match count.)
    - b. Search for `FAIL`. For **every** hit, confirm the same row names a file or commit that
      fixed it. A FAIL with an empty Resolution cell is not allowed to survive this step.
    - c. Confirm the rule table has 22 rows numbered 1–22, and that each row's rule text still
      matches `docs/UX-PRINCIPLES.md`. Open both files side by side and compare.
    - d. Confirm every screen listed in `frontend/e2e/screens.ts` has a row in the screen table.
    - e. Confirm the Device matrix has all five rows filled with a runner name and a date.
    - f. Read the **"What this audit does not establish"** section aloud. Ask yourself: *if a
      family onboarded tomorrow and something went wrong, would this paragraph have warned
      them?* If not, add what is missing.
14. Sign the document: replace `<name>` and `<date>` with your name and today's date.

### C. The test the audit cannot run itself

15. This is optional for the phase to complete, but it is the only check that actually settles
    the question the brief poses. If you can, sit **one person over 70 who has never seen the
    app** in front of a phone with the app installed, hand them the phone, and say exactly
    this and nothing more: *"Can you answer today's question?"*
16. Then **do not speak again.** Not a hint, not a nudge, not "it's the blue one". Watch, and
    write down every place they hesitate, every thing they tap that does not do what they
    expected, and every question they ask you.
17. Every hesitation is a finding. Add them to `docs/UX-AUDIT.md` with severity, and note in
    the Sign-off section that a real-user run was performed, with the date.
18. If you cannot do this before sign-off, leave the third bullet of "What this audit does not
    establish" exactly as written — it is an honest statement and it should stay until it is
    no longer true.

### D. Close out the phase

19. Run the full gate one final time and confirm it is green:
    `just check`
20. Run the drill once more to confirm it still passes after this phase's changes:
    `just drill-onboarding`
21. Move the plan files to `plans/complete/13 - elder-ux-audit/` per step 7.
22. Commit with a message naming the audit and its outcome, e.g.
    `docs(ux): complete phase 13 elder-UX audit — <X> findings, <Y> fixed, <Z> ticketed`.
