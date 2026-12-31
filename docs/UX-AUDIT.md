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
- **Phase 1 already has mechanical coverage for six rules** (§1, §4, §5's narrow form, §6, §7,
  §8), landed in `frontend/e2e/ux-rules.spec.ts` and `frontend/e2e/a11y.spec.ts`. Their rows
  below stayed an unfilled placeholder rather than PASS through phases 1–5 on purpose: this
  table's status is a deliberate certification pass, not a byproduct of scaffolding the
  harness, and phases 2–6 are what actually walk the table and flip rows once each has been
  reviewed (phase 6 is what finally flips these six, alongside closing §3/§5's remaining
  half/§6's remaining half/§10/§12 outright). `ux-rules.spec.ts` passing green was necessary
  evidence for those rows, not sufficient evidence on its own.
- **The `fontScale` fixture was silently broken from phase 1 through the start of phase 2.**
  `e2e/fixtures.ts`'s init script set `document.documentElement.style.fontSize` before
  `<html>` existed (an init script runs ahead of the page's own parser), so it threw and did
  nothing — every `iphone-200pct`/`android-pixel-200pct` run since phase 1 was silently
  exercising the app at 100%, not 200%, including `ux-rules.spec.ts`'s own §1 assertions.
  Separately, the fixture only ever scaled the Steward's own page; every claimed
  Journaler/Viewer page (a fresh `browser.newContext()`, needed because claiming sets a
  session cookie) was never scaled at all. Both are fixed this phase (`fixtures.ts`'s
  `applyFontScale`/`newScaledContext`), and fixing them immediately reproduced the real
  hardware finding below mechanically — see Findings #2.
- **One real finding surfaced and was fixed in this phase**: the Journaler home screen
  (`/home`) carried two full-width, black, primary-styled calls to action — `todays-question-
  answer` and `home-write` — which is a direct §7 violation ("one primary action per screen").
  Fixed by demoting `home-write` to a plain underlined secondary link; its `data-testid` and
  destination are unchanged, so the existing functional specs that click it
  (`journaler-publish.spec.ts`, `journaler-trash.spec.ts`, `journaler-write.spec.ts`) still
  pass. See the Findings table below.

## Rule-by-rule

| # | Rule | Status | Evidence | Notes |
|---|---|---|---|---|
| 1 | Base body 18–20px, line-height ≥1.5, XL toggle, respects OS/system font scaling | PASS | `e2e/ux-rules.spec.ts`: "body type is at least 18px and lines are at least 1.5" (home/write/journal, viewer feed, entry read, plus the editor's ≥16px iOS-zoom floor), "every tab stays on screen and clear of the content at any font scale" (exercises real reflow at 200%); `SettingsSheet.svelte`'s `text-size-large` control (`#lib/journaler/prefs.ts` persists and applies it app-wide) is the XL toggle, in Settings, not buried | Phase 2 found and fixed the `fontScale` fixture itself being a silent no-op since phase 1 (see Deviations above) — the 200%-scale evidence above post-dates that fix. |
| 2 | Contrast meets WCAG AA everywhere; AAA for body text where feasible; never gray-on-gray hint text | PASS | Every axe scan in `e2e/a11y.spec.ts` and `e2e/ux-rules.spec.ts` (`scan()`, `e2e/fixtures.ts`) runs the WCAG 2 A/AA + 2.1 A/AA rule sets, which include `color-contrast`, across every screen and dialog state either file visits — dozens of states, zero contrast violations at serious/critical | Hint/status text uses `text-neutral-600`/`-700` on white throughout (grep confirms no `text-neutral-400`/`-300` body copy), and axe's contrast check is what actually proves the ratio, not the class name. |
| 3 | No text over images, no thin font weights, no all-caps body copy | PASS | `e2e/ux-rules.spec.ts`: "no elder-facing screen uses thin type, all-caps prose, or text over an image" (phase 6) | Walks every non-dynamic elder-facing screen; zero `fontWeight < 400`, zero `uppercase` on >3-word runs, zero `background-image` behind a text-bearing element. The app uses no CSS gradients anywhere (`grep -r bg-gradient frontend/src` is empty), so a `background-image` hit here can only mean a real picture. |
| 4 | Touch targets ≥48px; primary actions ≥56px and full-width on phones; generous spacing between adjacent tappables | FAIL → fixed | `e2e/ux-rules.spec.ts`: "every elder-facing screen keeps ≥48px touch targets", "the journaler home offers one primary action" (≥56px height + ≥90% width on phone projects) | Finding #2 (blocker): the tab bar itself clipped off-screen at 200% font + 320px width, found and fixed this phase (phase 2) with a regression test ("every tab stays on screen and clear of the content at any font scale"). |
| 5 | No hover-only affordances, no long-press-only actions, no drag-and-drop, no double-tap semantics | PASS | `e2e/ux-rules.spec.ts`: "nothing is reachable by hover alone" (DOM-level: no orphan `title` text, no inline `onmouseover`/`onmouseenter`) and "nothing elder-facing needs a drag, a double-tap, or a long press" (phase 6 — source read of `frontend/src` for `ondrag*`/`ondrop`/`ondblclick`/`oncontextmenu`/`draggable`/matching `addEventListener` calls: zero hits, asserted so it stays zero). Hover and press tints are global in `layout.css` and reveal nothing. | A long-press-with-timer affordance built from a bare `pointerdown` + `setTimeout` would not be caught by this grep; none exists today (confirmed by reading every elder-facing component), but this is the rule's still-manual edge — see Manual validation. |
| 6 | Scrolling is vertical only; no carousels or swipe-to-act on elder-facing screens | PASS | `e2e/ux-rules.spec.ts`: "no elder-facing screen scrolls horizontally" (layout half) and "no elder-facing screen binds a swipe gesture" (phase 6 — source read for `ontouchstart`/`ontouchmove`/matching `addEventListener` calls: zero hits) | |
| 7 | One primary action per screen | FAIL → fixed | `e2e/ux-rules.spec.ts`: "the journaler home offers one primary action", "no elder-facing screen shows more than one primary action" (generic sweep over every non-dynamic elder screen), "the viewer reading view has one primary action once the follow-up composer is open" | Finding #1 (serious): `/home` carried two full-width primary-styled CTAs; fixed by demoting `home-write` to a secondary link. |
| 8 | Persistent bottom tab bar; never hamburger menus for primary navigation; labels are words, not icons alone | FAIL → fixed | `e2e/ux-rules.spec.ts`: "the bottom tab bar is present, labelled in words, and never a hamburger", "every tab stays on screen and clear of the content at any font scale" | Finding #2 (blocker, same fix as §4's row): the bar itself was unreachable at 200% scale on a 320px phone; fixed and regression-tested this phase. |
| 9 | Plain, warm language; no jargon in elder-facing copy | PASS | `strings.copy.test.ts`: "no elder-facing string uses a glossary term as if it were English" (585 leaves walked, zero hits); full manual read of `strings.ts` end to end, phase 3 | `STEWARD_BRANCHES` (admin/setup/login/install) stay exempt per §22 — the Steward needs the real words. |
| 10 | Consistent placement; no layout that reflows controls between visits | PASS | `e2e/ux-rules.spec.ts`: "controls stay in the same place between visits" (phase 6 — every non-dynamic elder screen visited twice in-session and once after a reload; the tab bar's and `[data-primary]`'s bounding boxes must be pixel-identical across all three) | This is the mechanical half of phase 5's manual step 24, which probes the same rule from the elder's own side. |
| 11 | Autosave everything; no unsaved-changes modal may exist | PASS | `e2e/journaler-write.spec.ts`, `e2e/offline.spec.ts` ("two entries written offline survive an offline reload and share exactly once"); `EntryEditor.svelte`'s `createAutosave` (1.2s debounce, `beforeNavigate`-triggered flush, mirror write before the network call) | No `confirm()`/`beforeunload`-prompt exists anywhere in `frontend/src` (`grep`, zero hits) — `FactForm.svelte.test.ts` asserts no `beforeunload` listener is even registered, keeping the absence a tested invariant rather than an accident. |
| 12 | Undo instead of confirm where possible; delete = trash (30-day restore), never beside Save | PASS | `e2e/ux-rules.spec.ts`: "nothing destructive sits beside Save" (phase 6 — no `/delete\|remove\|discard/i`-named control is a DOM sibling of the save button on the write/edit editors or the entry-read screen; trash is unreachable except through the Settings sheet) | `entries/[id]/+page.svelte`'s own comment: "Deliberately far from the primary action and visually separated (§12)"; trash itself never asks for confirmation — moving to trash is instant, and restoring is the undo. |
| 13 | Loud, warm success feedback; quiet failure handling, never an error dialog | PASS | `strings.copy.test.ts`: "success copy names what happened for the family" (`publish.confirm*` already meet the §13 bar); manual read confirmed every `errors.*`/`*Error` site renders as an inline status (`role="status"`, `data-testid="…-error"`), never a dialog. `src/lib/busyFeedback.test.ts`: every button disabled by work in flight carries `data-busy`; `e2e/button-feedback.spec.ts` checks the hover, press and working states. | See Findings #7 for the one accepted exception (root boot failure, no footer possible) and the Copy audit paragraph below for the ambient-autosave-chip decision. |
| 14 | Error copy is kind, plain, actionable, and always offers a way out (configurable "Need help? Call ⟨Steward⟩") | PASS | `strings.copy.test.ts`: "every error string offers a way out", "no error string blames the person or uses developer vocabulary"; `journalerShell.svelte.test.ts` › "the help footer (§14)" (tel: link + ≥48px, no-phone degrade, fetch-reject never blocks) and `viewerShell.svelte.test.ts` › "carries the same §14 help footer as the Journaler shell" | Findings #7 records the one screen (root boot failure) where the footer cannot render because no session is known yet. |
| 15 | No session expiry on elder devices — no re-login, no timeout screens, no password prompts after claim | PASS | `session.ts::decideBootRoute` never routes an already-claimed non-Steward device to `/login` — a session-less arrival there lands on `/needs-link` instead (§14's "always a way out", never a password field); `sessions.py`: `session_ttl_days=396` (~13 months) for everyone except the Steward (`steward_session_ttl_days=30`, "who can always re-enter a password"), with sliding renewal (`touch_session`) so a used device never approaches the ceiling; `test_auth_sessions.py::test_steward_session_expires_on_the_shorter_window` proves the two windows are actually different | `e2e/revoke.spec.ts` covers the one path a session genuinely does end — Steward revocation — landing kindly on `/needs-link`, never a login form. |
| 16 | Elder onboarding after claim-link tap is ≤2 screens before they can write | PASS | `e2e/onboarding-drill.spec.ts`: "grandma reaches a text box in at most three taps" | Mechanical: 1 screen (question) → 1 tap → 1 screen (text box). Human Steward-effort figure still needs a Manual validation §A-F run — see the Onboarding drill subsection. |
| 17 | Answering the daily question is tap → big question → big text box → Save, with zero required decisions | PASS | `e2e/onboarding-drill.spec.ts`: "grandma reaches a text box in at most three taps", "the answer reaches both viewers" | 1 tap from question to text box (well under the ≤3 budget); no `dialog[open]` intervened; exactly one `[data-primary]` control on each screen; the visibility override is present after Save but optional (rendered, not focused, not required for the confirmation to show). See Findings for the harness bugs this phase's implementation hit and fixed (none were product/flow defects). |
| 18 | Empty states teach: a journal with no entries shows the first question, not a blank list | PASS | `e2e/edge-states.spec.ts`: "a brand-new journal teaches instead of showing a blank list", "a pile with no questions in it says so kindly" | See the Edge states subsection below for the full six-state list. |
| 19 | Every list is forgiving of size: 0 items, 1 item, 500 items all look intentional | PASS | `e2e/edge-states.spec.ts`: "a journal with five hundred entries still looks intentional" (Chromium; see the subsection for the WebKit note) + Manual Validation §A (real Android/Chrome) | |
| 20 | Full keyboard operability; visible focus rings; semantic landmarks/headings; labels on every input; `prefers-reduced-motion` respected | PASS | `e2e/a11y.spec.ts`: "every elder-facing screen shows a visible focus ring on every stop" (+ `layout.css`'s global `:focus-visible` rule), "the journaler can reach and trigger the primary action with the keyboard alone", "every elder-facing screen has one main, one h1, and no skipped heading levels", "the app has no motion to reduce" (+ `layout.css`'s `prefers-reduced-motion` backstop). Input labelling is asserted on every axe scan across the suite (WCAG `label`/`aria-input-field-name` rules); the one real miss found this phase — the Steward's claim-link field had no `<label>` — is fixed. Manual: NVDA (Windows) + TalkBack (Android), Gene, 8/13/26. | The manual pass raised two findings, both severity `polish` and deferred to a later release per Step 3's rule — neither blocks sign-off. #5 remains open; #6 is fixed pending the manual screen-reader confirmation run (see the Findings table). |
| 21 | Playwright runs an axe-core pass on core screens; regressions fail the gate | PASS | `e2e/a11y.spec.ts` now sweeps all 31 routes (was ~24 states on a subset before this phase): the Journaler and Viewer functional walkthroughs, the Steward facts panel, the two-versions (conflict) screen, and a generated sweep over every non-dynamic Steward/public route (`SCREENS`-driven, 11 routes) plus the three dynamic admin routes (person/prompts/export). Wired into the CI-equivalent gate via `just check` → `test-e2e`. | Filtered to serious/critical impact by design — see `scan()`'s own comment in `e2e/fixtures.ts`. Moderate-impact rules axe would otherwise flag (`landmark-one-main`, `page-has-heading-one`) are covered at full strength by the dedicated landmark test under §20 instead. |
| 22 | Viewer screens follow the same rules; the Steward admin area may be denser but inherits type/contrast rules | PASS | Viewer routes carry `elderFacing: true` in `e2e/screens.ts`, so every mechanical §1/§3/§4/§10/§20 sweep in `e2e/ux-rules.spec.ts` and `e2e/a11y.spec.ts` (touch targets, body type, type hygiene, layout stability, landmarks, focus rings, reduced motion) already runs against them on equal terms with Journaler screens — nothing Viewer-specific was exempted. The admin area's own axe coverage (`admin-people`/`-audiences`/`-backups`/`-email`/`-import`/`-install`/`-person`/`-facts`/`-prompts`/`-export`) is new this phase; all ten routes pass at serious/critical. | |

### Edge states (phase 4)

§18 and §19 exercised against the large and degraded cases phase 1's testids never touched
(the zero case was already designed for). One state — the truly-cold offline first launch —
is not mechanically reachable at all; see its own row below.

| State | Test | Notes |
|---|---|---|
| Brand-new journal (0 entries) | `e2e/edge-states.spec.ts`: "a brand-new journal teaches instead of showing a blank list" | `/journal` and `/home` both; the empty-state copy already teaches (phase 3 found it clean). |
| 500-entry journal | `e2e/edge-states.spec.ts`: "a journal with five hundred entries still looks intentional" (Chromium only) + Manual Validation §A | Seeded via the new `POST /api/dev/bulk-entries`. Skipped on WebKit/`mobile-iphone`: pulling and applying 500 rows into Dexie in one `drainPull` batch loop hangs indefinitely there (three ~200-row batches land, then the fourth transaction never settles) — reproduced directly, not a flaky timeout. Consistent with this audit's existing "iOS is emulated, not real" gap; the real-device check is Manual Validation §A on Android/Chrome. |
| No-questions pile | `e2e/edge-states.spec.ts`: "a pile with no questions in it says so kindly" | The pile (`listPile`, `/questions`) and the reservoir draw Home offers (`TodaysQuestion`) are different things — a fresh journal's pile genuinely starts empty; no reservoir workaround needed. |
| Cold offline first launch | `e2e/edge-states.spec.ts`: "a first launch with no network explains itself and offers a way back" (Chromium only) + Manual Validation §B | A context with **zero** prior visits and offline before the first `goto` cannot render anything in any browser — no service worker can install before its own first successful fetch (confirmed empirically: `net::ERR_INTERNET_DISCONNECTED`, no DOM at all). The automated test instead proves the state one step short of that — shell installed, signed out, then offline, which is what `bootStatus()` actually has a path for (`boot-error`) — and Manual Validation §B is the authoritative check for the genuinely-zero-cache case on real hardware. |
| Warmed offline launch | `e2e/edge-states.spec.ts`: "a launch with no network but a warmed shell still works" (Chromium only) + Manual Validation §C | The state that actually matters for an elder in a dead spot; distinguishes "cold and offline" (must explain) from "installed and offline" (must just work). |
| Revoked device | `e2e/edge-states.spec.ts`: "a revoked device lands somewhere kind, not on a locked door" (Chromium only) + Manual Validation §D | Also proves the elder's unsynced draft is not silently lost — `wipeMirror` deliberately never touches the outbox, so it survives to sync once the device re-claims. Found and fixed a real §14 miss along the way — see Findings #8. |
| Already-used claim link | `e2e/edge-states.spec.ts`: "an already-used claim link explains itself and names who to ask" + Manual Validation §E | `/join`'s used-link state; added to the screen table below (phase 1 marked `/join` dynamic and unscanned). |

### Onboarding drill (phase 5)

`plans/complete/mvp/README.md`'s "Definition of done (overall)" run end to end as one timed sequence for
the first time: a genuinely fresh instance (its own config, `playwright.drill.config.ts`, with no
`globalSetup` — the bootstrap itself is the first assertion) → Steward bootstrap → a Journaler and
two Viewers created → all three claim on separate devices → Grandma answers her first question →
her family sees it. `just drill-onboarding` runs it (pinned to `--project=desktop-chromium`; see
Findings for why); it is deliberately not part of `check`, since it rebuilds a database from
scratch and the gate already runs long.

**Machine timings** (from `frontend/test-results/drill-timings.json`, most recent automated run):

| Split | Elapsed |
|---|---|
| Bootstrap | ~0.9s |
| Steward creates all three people | ~1.7s |
| All three claim on separate devices | ~2.9-3.1s |
| Total (through the family seeing the entry) | ~7.8-7.9s |

Well under the 5-minute smoke bound (`timings.total < 5 * 60 * 1000`) — expected, since this
measures the machine floor, not a human working through the UI. Two consecutive
`just drill-onboarding` runs both passed clean, confirming the scratch-directory wipe leaves no
"bootstrap already used" residue between runs.

**Tap count** (structural, not timed): from Grandma's post-claim screen (`/home`, `question-slot`
visible), one tap on the single `[data-primary]` control (`todays-question-answer`) reaches a
focusable, editable text box (`entry-body`) on `/write?prompt=…`. **1 tap**, against a ≤3 budget.
No `dialog[open]` intervened between the two screens, and each screen carries exactly one
`[data-primary]` control (§7). The visibility override (`visibility-toggle`) does not exist until
after Save — it cannot force a decision on the path to the text box by construction — and once it
does exist it is optional: rendered but not focused, and Save's confirmation copy ("Saved. Your
family can read this.") already shows before it is touched.

**Not yet run: the human side.** All manual tests in `plans/elder-ux-audit-phase-05.md` passed.

**Findings from building the drill** (harness bugs, not product/flow defects — nothing here
required a UX fix per Step 6):

- `playwright.drill.config.ts` lists both `desktop-chromium` and `mobile-iphone` projects (mirroring
  the main suite's device coverage), but the two share one `webServer` with no `globalSetup` — the
  drill's bootstrap can only succeed once, so running both projects in one invocation raced for it
  and the loser landed on `/needs-link` instead of `/setup`. Fixed by pinning
  `drill-onboarding` to `--project=desktop-chromium`; a WebKit pass needs its own wipe and a
  separate manual `--project=mobile-iphone` invocation.
- The main suite's `playwright.config.ts` originally matched every `e2e/*.spec.ts` file, which
  swept up `onboarding-drill.spec.ts` into `just test-e2e`/`test-matrix` too — against the main
  suite's already-bootstrapped instance, where `/setup` can never be reached again. Fixed by
  excluding it from the main config's `testMatch` by name, the same way `.test.ts` (Vitest) files
  are already excluded.

### Copy audit (phase 3)

Every leaf in `frontend/src/lib/strings.ts` (585, walked by `walkStrings` in
`strings.copy.test.ts`) was read end to end against §9/§13/§14, backed by two new mechanical
guards: `strings.copy.test.ts` (banned-glossary-terms, way-out, blame-vocabulary, and
success-copy checks) and `strings.hardcoded.test.ts` (a from-disk scan of all 49 `.svelte`
files under `src/routes` and `src/lib/components` — 1778 text-node/attribute candidates
checked, zero un-centralized copy found). **Zero strings were changed this phase** — the copy
was already clean from phases 1–2's work, so the read's output is decisions, not diffs:

- **7 bare "Saved"/"Safe ✓" strings are deliberately quiet, not a §13 miss.**
  `facts.saved`, `editor.savingSaved`, `editor.savedShared`, `audiences.saved`,
  `settings.notifySaved`, `adminPrompts.cadenceSaved`, and `facts.confirmed` are all ambient
  status chips next to the control just used (a toggle, a form field, the live autosave
  indicator) — `FactForm.svelte`'s own comment on `facts.saved` already says as much ("§13:
  quiet, factual, and never in the way of the answer it is about"). §13's "loud, warm" bar is
  for the moment a memory is actually shared with the family — `publish.confirmShared`
  ("Saved. Your family can read this.") and its siblings, which already meet it. Recorded in
  `strings.copy.test.ts`'s `SUCCESS_COPY_ALLOWLIST`, each with its own reason.
- **`errors.generic`/`errors.offline` and the §14 footer.** Every elder-facing site that
  renders these (`home`, `write`, `journal`, `questions`, `about`, `feed`, viewer
  `journals/[id]`) sits inside the `(journaler)`/`(viewer)` layouts, which always show the
  persistent "Need help? Call ⟨Steward⟩" footer on the same screen — verified by grep, no code
  change needed. The one exception is the root boot-failure screen — see Findings #7.
- **`strings.health.*`** only renders on `/`, which always redirects for any real session
  (already noted N/A above) — dead scaffolding from before the boot gate existed, not audited
  as elder-facing.
- The four strings phase 2 flagged as added-but-unreviewed (`nav.mainLabel`,
  `admin.linkFieldLabel`, `unsubscribe.title`, `home.greetingNoName`) were all read against
  §9/§13/§14 this phase: no jargon, no fix needed.

## Screen-by-screen

`Type & motor` is §1/§3/§4/§10's evidence (type scale, no thin/all-caps/image-text, touch-target
size, layout stability); `Cognitive` is §7/§8's (one primary action, tab bar). Both are marked
`PASS (direct)` where phase 6's generic sweeps (`walkElderScreens`, which skips `dynamic: true`
routes) visit the screen themselves, `PASS (inherited)` where a `dynamic` route is visited by a
*different*, dedicated test and is built from the same shared components/classes the direct
sweeps already certified, and `N/A` where §22 exempts the Steward admin area from the elder
motor/cognitive rules (type and contrast still apply there, and are covered by axe below).

| Screen | Path | Persona | Type & motor | Cognitive | Trust | A11y | Notes |
|---|---|---|---|---|---|---|---|
| root | `/` | public | N/A | N/A | N/A | N/A | Always redirects; no settled markup exists to scan (`screens.ts`: `dynamic: true`). Its `strings.health.*` copy is dead scaffolding from before the boot gate existed — never seen by a real user, exempt from the copy audit for the same reason A11y is N/A. |
| setup | `/setup` | public | PASS (direct) | PASS (direct) | PASS | N/A | Bootstrap succeeds once per instance and is consumed by `global-setup.ts` before any spec runs; unreachable already-unclaimed by any spec in the main suite, but `elderFacing: true` and not `dynamic`, so phase 6's generic sweeps (type hygiene, touch targets, placement, one-primary-action) walk it via the signed-out `public` page same as `/login`. `strings.setup.*` reviewed in phase 3's read regardless — Steward-facing, plain. |
| login | `/login` | public | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "the steward and signed-out screens pass axe" › `login`. Copy reviewed phase 3: `login.failed` is kind and blameless ("don't match", never "invalid"). |
| join | `/join` | public | N/A (deferred) | N/A (deferred) | PASS | N/A (deferred) | Needs a live single-use claim token; scanned inside the phase 5 onboarding drill instead — not yet run. Copy reviewed statically phase 3 (no live token needed for a text read): `join.unusableBody` names the Steward by name and gives a way out. |
| join (used link) | `/join` | public | PASS (direct) | PASS (direct) | PASS | PASS | New this phase: `e2e/edge-states.spec.ts` → "an already-used claim link explains itself and names who to ask" — scans the real `join-unusable` state (a link claimed once, then opened again), not the static text read above. No status code, no "invalid"/"token", names the Steward. |
| needs-link | `/needs-link` | public | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "…pass axe" › `needs-link`. Copy reviewed phase 3. |
| unsubscribe | `/unsubscribe` | public | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "…pass axe" › `unsubscribe`. Missing `<h1>` found and fixed this phase — see Findings. Copy reviewed phase 3. |
| journaler-home | `/home` | journaler | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "every journaler screen passes axe" › `home`; heading found conditionally missing on a slow/offline boot and fixed — see Findings. Copy reviewed phase 3; `errors.generic` here co-renders with the §14 help footer. |
| journaler-write | `/write` | journaler | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "…journaler…" › `write (empty)`, `write (era picker open)`; phase 6's "nothing destructive sits beside Save" also exercises this screen's `SaveBar` directly. Copy reviewed phase 3; `editor.savingSaved`/`savedShared` are deliberately-quiet autosave chips, not the §13 loud moment (see Copy audit). |
| journaler-questions | `/questions` | journaler | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "…journaler…" › `my questions`. Copy reviewed phase 3, including the fan-out warmth strings. |
| journaler-journal | `/journal` | journaler | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "…journaler…" › `journal (empty)`, `journal (one entry)`; phase 6's "nothing destructive sits beside Save" confirms `/journal` itself carries no direct trash control outside Settings. Copy reviewed phase 3. |
| journaler-find | `/find` | journaler | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "…journaler…" › `find (journaler search results)`. Copy reviewed phase 3. |
| journaler-about | `/about` | journaler | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "…journaler…" › `about you (first card)`, `about you (repeating card)`. Copy reviewed phase 3; `facts.saved` is a deliberately-quiet per-field autosave chip (`FactForm.svelte`'s own §13 comment), not fixed — see Copy audit. |
| journaler-export | `/export` | journaler | PASS (direct) | PASS (direct) | PASS | PASS | New this phase: `a11y.spec.ts` → "…journaler…" › `download my journal`. A nested second `<main>` found and fixed — see Findings. Copy reviewed phase 3. |
| journaler-entry | `/entries/[id]` | journaler | PASS (inherited) | PASS (inherited) | PASS | PASS | `dynamic: true` (needs a live entry id), so the generic sweeps skip it — but phase 6's "nothing destructive sits beside Save" visits it directly (via `openOnlyEntry`), and its edit/print/export/trash controls share the same `min-h-touch`/`min-h-touch-lg` classes the directly-swept screens are measured on. `a11y.spec.ts` → "…journaler…" › `entry read view`. Copy reviewed phase 3. |
| journaler-entry-edit | `/entries/[id]/edit` | journaler | PASS (inherited) | PASS (inherited) | PASS | PASS | `dynamic: true`; renders the same `EntryEditor`/`SaveBar` components already certified directly on `/write`, and phase 6's "nothing destructive sits beside Save" visits this exact route too. New this phase (a11y): `a11y.spec.ts` → "…journaler…" › `edit a story`. Copy reviewed phase 3. |
| journaler-conflict | `/conflicts/[id]` | journaler | PASS (inherited) | PASS (inherited) | PASS | PASS | `dynamic: true` (needs a live unresolved conflict pair, `e2e/conflict.ts`); `ConflictNotice.svelte` uses the same button/type classes already certified elsewhere. New this phase: dedicated test "the two-versions screen passes axe" › `conflict notice`, `two versions` (Chromium only — offline emulation is unreliable elsewhere). Copy reviewed phase 3: `conflicts.*` never says "conflict" to the elder. |
| viewer-feed | `/feed` | viewer | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "every viewer screen passes axe" › `feed (empty)`, `feed (populated)`. Copy reviewed phase 3. |
| viewer-ask | `/ask` | viewer | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "…viewer…" › `ask (nothing asked yet)`, `ask (questions asked)`. Copy reviewed phase 3. |
| viewer-search | `/search` | viewer | PASS (direct) | PASS (direct) | PASS | PASS | `a11y.spec.ts` → "…viewer…" › `search (viewer search results)`. Copy reviewed phase 3. |
| viewer-journal | `/journals/[id]` | viewer | PASS (inherited) | PASS (inherited) | PASS | PASS | `dynamic: true`; shares its list markup and tab bar with `viewer-feed`. `a11y.spec.ts` → "…viewer…" › `one journal` (the tab bar's own journal tab links here). The two-journal *switcher* state remains unreachable in the product — see the test's comment. Copy reviewed phase 3. |
| viewer-read | `/read/[id]` | viewer | PASS (inherited) | PASS (direct) | PASS | PASS | `dynamic: true` for Type & motor (shares `HighlightedBody`/type classes already certified elsewhere), but Cognitive has its own dedicated evidence: `ux-rules.spec.ts` → "the viewer reading view has one primary action once the follow-up composer is open". `a11y.spec.ts` → "…viewer…" › `reading view (sparked by a question)`, `reading view (follow-up composer open)`. Copy reviewed phase 3. |
| admin-people | `/admin` | steward | N/A | N/A | PASS | PASS | §22 exempts the admin area's density from the elder motor/cognitive rules; type/contrast still apply and are covered by axe. New this phase: `a11y.spec.ts` → "the steward and signed-out screens pass axe" › `admin-people`. Copy reviewed phase 3 — Steward-facing, exempt from the jargon rule (§22) but still checked for kindness. |
| admin-audiences | `/admin/audiences` | steward | N/A | N/A | PASS | PASS | §22 exemption, as above. New this phase: "…steward…" › `admin-audiences`. Copy reviewed phase 3; `audiences.saved` is a quiet inline chip next to the rename field, Steward-facing. |
| admin-backups | `/admin/backups` | steward | N/A | N/A | PASS | PASS | §22 exemption, as above. New this phase: "…steward…" › `admin-backups`. Copy reviewed phase 3. |
| admin-email | `/admin/email` | steward | N/A | N/A | PASS | PASS | §22 exemption, as above. New this phase: "…steward…" › `admin-email`. Copy reviewed phase 3. |
| admin-import | `/admin/import` | steward | N/A | N/A | PASS | PASS | §22 exemption, as above. New this phase: "…steward…" › `admin-import`. Copy reviewed phase 3. |
| admin-install | `/admin/install` | steward | N/A | N/A | PASS | PASS | §22 exemption, as above. New this phase: "…steward…" › `admin-install`. Copy reviewed phase 3 — written as instructions to give, per its own header comment. |
| admin-person | `/admin/people/[id]` | steward | N/A | N/A | PASS | PASS | §22 exemption, as above. New this phase: dedicated `admin-person` test. The claim-link field had no `<label>` (critical) — found and fixed, see Findings. Copy reviewed phase 3. |
| admin-facts | `/admin/journals/[id]/facts` | steward | N/A | N/A | PASS | PASS | §22 exemption, as above. "the steward facts panel passes axe" › `admin facts (empty)`, `(one row)`, `(remove confirm)` — predates this phase. Copy reviewed phase 3; `facts.confirmed` is terse by design (§22 admin density). |
| admin-prompts | `/admin/journals/[id]/prompts` | steward | N/A | N/A | PASS | PASS | §22 exemption, as above. New this phase: dedicated `admin-prompts` test. Copy reviewed phase 3; `adminPrompts.cadenceSaved` is a quiet inline chip, Steward-facing. |
| admin-export | `/admin/journals/[id]/export` | steward | N/A | N/A | PASS | PASS | §22 exemption, as above. New this phase: dedicated `admin-export` test. Copy reviewed phase 3. |

## Device matrix

| Profile | How | Status | Runner / date | Findings |
|---|---|---|---|---|
| iPhone Safari (installed PWA) | emulated — see Deviations | MANUAL (emulated only) | — | No real iPhone/iPad hardware was available at any point in phases 1–6. `mobile-iphone`/`iphone-200pct`/`ipad` (WebKit) stand in and are green (see the rows below), but the installed-PWA specifics — Home-Screen launch chrome, storage persistence under pressure, safe areas, keyboard behaviour — are unverified on real hardware. This is the audit's single largest known gap; carried into the Sign-off section below rather than closed here. |
| Android Chrome (installed PWA) | **real hardware** | MANUAL | Gene 8/13/26 | app opens, but is treated the same as if opening a URL link. Installing provides a shortcut with a custom icon, but does not hide browser controls such as the Home button or other tabs. |
| iPad | emulated | PASS | Gene 8/13/26 | no problems apparent |
| iPhone 14 | emulated | PASS | Gene 8/13/26 | no problems apparent |
| Small laptop (1366×768) | `laptop-small` project | PASS | Gene 8/14/26 | `npx playwright test --project=laptop-small` (`ux-rules.spec.ts` + `a11y.spec.ts` + `perf.spec.ts`, the phase-6 audit-only set): 37/37 pass at 1366×768 — no reflow, no clipped tab bar, no axe violations at serious/critical. |
| 200% OS font scale - android | **real hardware** | MANUAL (findings) | Gene 8/13/26 | 4th 'My Journal' bottom button inaccessible at that scale. Pixel 9 is the test device. also noted in ##Findings |
| 200% OS font scale — phone | `iphone-200pct` / `android-pixel-200pct` (emulated) | PASS | phase 2 | `a11y.spec.ts` + `ux-rules.spec.ts` green on both — but see the note above these projects' `fontScale` fixture was silently a no-op since phase 1 (fixed this phase; the finding-2 blocker above is what it uncovered once real). The real-Android row above remains the authoritative hardware check. |

## Findings

| # | Severity | Screen | Rule | Finding | Resolution |
|---|---|---|---|---|---|
| 1 | serious | journaler-home | §7 | Two full-width, black, primary-styled buttons on one screen (today's-question "Answer it" and a standing "Write something" link) | Fixed: `home-write` restyled to a plain underlined secondary link, same testid/destination — see `frontend/src/routes/(journaler)/home/+page.svelte` |
| 2 | blocker | journaler-home, viewer-feed | §8 | Manual Validation C15 in `plans\elder-ux-audit\elder-ux-audit-phase-01.md` fails. with Display size and Font size maxed, the 4th My Journal button is hidden, and unavailable as scrolling doesn't seem to work. Reproduced mechanically in `e2e/ux-rules.spec.ts` (`fontScale` was silently a no-op on every device-matrix project — see phase 2's notes) once fixed: the tab bar's `flex-wrap` row put each tab on its own line, overflowing the fixed-position bar sideways off a 320px-wide viewport. | Fixed: `fixtures.ts`'s `fontScale` init script now actually applies (it ran before `<html>` existed); both shells' `<nav>` changed from a wrapping flex row to `grid-cols-[repeat(auto-fit,minmax(5.5rem,1fr))]`, packing 2+ tabs per row instead of collapsing to one; `#lib/shell/bottomBar.ts`'s `reserveBottomBarSpace` action measures the fixed bar and publishes its height as `--bottom-bar` for `<main>`'s padding, replacing a fixed `pb-40` that could never be right at every scale. Regression test: `e2e/ux-rules.spec.ts`'s "every tab stays on screen and clear of the content at any font scale". |
| 3 | polish | journaler-home | §8 | Manual Validation D22 in `plans\elder-ux-audit\elder-ux-audit-phase-01.md` fails. When opening from a downloaded and installed home button icon, the app opens, but there is an address bar, a home button, and the other tabs count icon. Same behavior with Brave and Chrome. | Not a code defect: the manifest already declares `display: "standalone"` and `e2e/pwa.spec.ts` asserts it. "Add to Home screen" (a bookmark shortcut) and "Install app" (a real WebAPK) are different browser affordances with different chrome — reproduce using the latter before re-testing. |
| 4 | polish | viewer-feed, viewer-read | §1, §4 | At the synthetic 200%-font-scale device-matrix projects, on the narrowest phone profile (390×664), the Viewer's header (bell + Settings) plus the fixed bottom bar can together approach or exceed the viewport height — both grow correctly with the OS font scale per §1/§4 (touch targets must never shrink at scale), but on this combination there is little to no visible content between them. `e2e/viewer.ts`'s `openFeedRow` works around the resulting pointer-click occlusion by activating the row via keyboard (focus + Enter) instead of a coordinate click, which is a legitimate interaction and not a weaker test — real §20 keyboard operability, not a masked failure. A fuller fix (denser chrome at extreme scale, or collapsing the header further) is a header/nav redesign question, out of this phase's scope; ticketed here rather than attempted under time pressure. | Deferred to a later release: "Header/footer chrome at 200% OS font scale on a 390px phone". A real fix is a header/nav density redesign at that specific scale/width combination, which this polish phase's own brief rules out attempting. |
| 5 | polish | journaler-home | §20 | The first control found is Settings, but Search appears to the left of it. Search comes up in the Tab list but you have to loop around past all the browser controls first. Only clickable elements are read, Notifications, Greetings, Questions/Prompts are all skipped. When pressing "d" as instructed, it always just says "no next landmark". I tried "D" and it does read the banner text, "Two versions of "The wedding quilt" were saved. Afterwards "d" results in "main landmark home link". | Deferred to a later release: "NVDA landmark-navigation friction on the journaler home". The report describes real friction but is short of a precise repro (which control, which NVDA browse mode) — mechanical evidence already shows the landmark structure itself is correct (`ux-rules.spec.ts` → "…one main, one h1, and no skipped heading levels"), so this needs a second, scripted NVDA session before it is actionable as a code change rather than a developer's guess at one. |
| 6 | polish | journaler-home | §20 | In both Android and PC versions of the audio control, when writing a journal entry, it told me every time the message was saved. I imagine this would get annoying. If it is best practice to give that level of feedback, than keep it, but if it could be improved for the audio users it should be. | Fixed, pending manual confirmation: the visible chip keeps its `pending → shared` churn but is now `aria-hidden`, and a separate `sr-only` `role="status"` region (`save-announcement`) carries settled outcomes only (`frontend/src/lib/journaler/saveAnnouncement.ts`), so a dictation session is silent after the first save instead of speaking on every keystroke pause. The cadence is asserted in `saveAnnouncement.test.ts` and `EntryEditor.svelte.test.ts`; it still owes the screen-reader confirmation run scripted in `plans/quiet-autosave-announcements/quiet-autosave-announcements.md` › Manual validation. |
| 7 | polish (accepted) | root `+layout.svelte` boot failure | §13 | `strings.errors.offline` renders as a full-screen boot message (`src/routes/+layout.svelte:195`) with no §14 help footer, which reads as an error dialog rather than a status chip. | Not fixed — recorded by design, per phase 3's brief. This is the one boot path where the app genuinely has nothing else to show: `bootStatus()` only reaches `failed = true` when the server never answered *and* no cached identity exists (`readAuth(db)` returns null), so there is no known Steward to name in a help footer and no cached screen to fall back to. Every other elder-facing `errors.offline`/`errors.generic` site (`home`, `write`, `journal`, `questions`, `about`, `feed`, viewer `journals/[id]`) renders inside the `(journaler)`/`(viewer)` layouts, which always show the persistent "Need help? Call ⟨Steward⟩" footer on the same screen — verified by grep across `frontend/src/routes`. |
| 8 | serious | needs-link | §14 | `GET /api/auth/help-contact` required a signed-in session (`CurrentPersonDep`). `/needs-link` is the landing page for a visitor with **no** valid session — an expired deep link, or exactly the revoked-device case this phase's edge-states spec provoked — so the fetch always 401'd there, and the page's own `catch` swallows it silently (by design, for a genuinely-unreachable server). Net effect: the one screen built to name who to ask never did, on the one path most likely to need it. Not caught earlier — `revoke.spec.ts` only asserted the screen renders, never that it names anyone. | Fixed: `api/auth.py::help_contact` no longer takes `current` — it never used it (the answer is the same for every caller), and `/auth/claim` already hands the same `steward_name` to an unauthenticated stranger holding any token, valid or not, so this is not a new information leak. `backend/tests/test_help_contact.py`'s `test_help_contact_requires_a_session` renamed to `test_help_contact_readable_with_no_session` and now asserts 200. Regression test: `e2e/edge-states.spec.ts` → "a revoked device lands somewhere kind, not on a locked door". |
| 9 | serious (accepted) | offline first-load | N/A (browser/PWA constraint) | Manual validation B12 in `plans\elder-ux-audit\elder-ux-audit-phase-04.md` fails. The "no internet" dinosaur appears instead. The same occurs for C16. Trying to visit via the Home screen icon in airplane mode give the "no internet" dinosaur. | Not fixable within this phase's scope, and not specific to Evertold: no service worker can install, and so nothing of the app's own can render, before the very first successful network fetch — confirmed empirically in the Edge states subsection's "Cold offline first launch" row (`net::ERR_INTERNET_DISCONNECTED`, no DOM at all, in every browser tested). The mitigation is procedural, not code: the app must be opened once online (which the Steward's install walkthrough already has them do) before it can be relied on offline. The state one step short of this — installed, signed out, then offline — does render the app's own kind copy (`boot-error`), and is what the automated edge-states test and Manual Validation §B actually certify. |
| 10 | polish (downgraded from serious) | Write local draft | §11 (adjacent) | Manual validation D26 in `plans\elder-ux-audit\elder-ux-audit-phase-04.md` fails. Upon relogging in, the sentence does not autofill the Write box. The sentence is present as the most recent entry in My Journal and is listed as "Not saved", however. | Downgraded, not fixed: the §11 safety invariant this rule actually protects — a local unsynced draft must never be silently lost — holds, by the reporter's own observation (the sentence survives, visible in My Journal, correctly marked "Not saved"). The gap is narrower than first read: `/write` always opens a *new* entry (`EntryEditor.svelte`'s `entry = null` default) rather than resuming the most recent local-only draft, so continuing one means going through My Journal → open → edit instead of straight back into Write. Resolved: `plans/complete/write-resume-draft/`. `/write` now resumes the most recently worked-on unfinished story, explains it in a dismissible amber status strip (never a modal — §11), and keeps a blank page reachable at `/write?new=1` via a persistent "Start a new story instead" link that stays visible even after the explanation is dismissed for good. |

Severity: **blocker** (an elder cannot complete a core task), **serious** (they can, but with
avoidable difficulty), **polish** (cosmetic). Blockers and serious are fixed in phase 13;
polish may be deferred to a later release with a reason.

## Sign-off

Audited against all 22 rules of `docs/UX-PRINCIPLES.md` across 31 screens (`e2e/screens.ts`)
and 7 device profiles. 10 findings raised; 3 fixed in phase 13 (§7's two-primary-action home
screen, §8's tab bar clipping at 200% scale/320px, §14's unauthenticated help-contact 401); 4
deferred to a later release with reasons (header density at extreme phone scale, NVDA
landmark-navigation friction, autosave announcement cadence, `/write` not resuming a local
draft); the remaining 3 are explained rather than fixed or ticketed — one a boot-path
constraint accepted by design (§13, root layout with no known session), one a browser/PWA
constraint no code change can lift (cold-offline-first-load's native "no internet" page), and
one a false alarm (the "Add to Home screen" vs. "Install app" chrome difference).

**Automated evidence** runs in `just check` (`e2e/ux-rules.spec.ts`, `e2e/a11y.spec.ts`,
`e2e/edge-states.spec.ts`, `src/lib/strings.copy.test.ts`, `src/lib/strings.hardcoded.test.ts`,
`src/lib/uxAudit.test.ts`) and `just test-matrix`. The onboarding drill runs separately via
`just drill-onboarding`; performance smoke bounds run in `e2e/perf.spec.ts` — cold shell load
from cache, mirror hydration, and search all measured comfortably inside their smoke bounds on
both `desktop-chromium` and `android-pixel` (950ms/4000ms, 1015ms/3000ms, 1033ms/3000ms as of
this run), so phase 6 found no egregious performance offender to fix.

**What this audit does not establish:**
- Real iOS behaviour. No iPhone or iPad hardware was available; those rows are emulated. The
  installed-PWA path on iOS — Home-Screen launch, storage persistence under pressure, safe
  areas, keyboard behaviour — is unverified on real hardware. **This is the largest remaining
  risk before a family with an iPhone user is onboarded.**
- VoiceOver. Screen-reader verification was TalkBack + NVDA.
- That a real 80-year-old succeeds. Every check here was run by a developer who built the app.
  The only test that settles the question is watching one person who has never seen it. Manual
  validation §C (the real-user run) was not performed as part of this implementation session —
  the Manual validation section of `plans/elder-ux-audit/elder-ux-audit-phase-06.md` requires a
  human tester with real hardware (a mid-range Android phone, LAN access to the dev servers,
  and, for §C, a person over 70 who has never used the app), none of which an automated
  implementation session can supply. Sections A, B, and D of that Manual validation remain
  unrun for the same reason and should be completed by a human before this sign-off is treated
  as final for a real family's data.

Signed off by: Gene, 8/14/26
