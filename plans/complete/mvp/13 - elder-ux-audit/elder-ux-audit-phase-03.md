# Plan: Elder-UX audit & polish — Phase 3: Copy audit & strings guard

## Notes for future plans (from phase 2)

- Four strings were added mid-implementation, not yet reviewed for tone/plain-language: `strings.nav.mainLabel` ("Main"), `strings.admin.linkFieldLabel` ("The link to send them"), `strings.unsubscribe.title` ("Email preferences"), `strings.home.greetingNoName` ("Hello"). Sweep these along with everything else — they were added to fix accessibility findings (a missing landmark name, a missing input label, two missing headings), not audited against §9/§13/§14.
- `e2e/fixtures.ts`'s `fontScale` device-matrix projects (`iphone-200pct`, `android-pixel-200pct`) were silently running at 100% scale since phase 1 — the init script ran before `<html>` existed. Fixed this phase. If any new e2e helper creates a claimed Journaler/Viewer page via `browser.newContext()`, route it through `fixtures.ts`'s `newScaledContext(browser)` instead, or the device-matrix projects will silently audit it unscaled again.
- `e2e/elder-pages.ts` (`buildElderPages`/`walkElderScreens`) and `e2e/conflict.ts` (`aConflictedJournaler`) are now shared helpers — reuse rather than re-inlining if a new spec needs a three-persona walk or a provoked sync conflict.
- `e2e/viewer.ts`'s `openFeedRow(row)` activates a feed-item link via keyboard (focus + Enter) rather than `.click()`. At extreme font scale on the narrowest phone profile a pointer click's target point can resolve underneath the fixed bottom bar no matter how the row is scrolled — use this helper for any new test that opens a feed row.
- The Viewer's header + fixed bottom bar can together approach or exceed the viewport height at 200% scale on a 390px-wide phone (`docs/UX-AUDIT.md` finding #4, polish, deliberately deferred). Not this phase's problem to fix, but worth knowing if a later phase touches either shell's chrome.

## Phase Context

Phase 3 of 6. Phase 1 built the harness (`e2e/screens.ts`, `e2e/fixtures.ts`, the device
projects, `docs/UX-AUDIT.md`). This phase audits every elder-facing word against
UX-PRINCIPLES §9, §13 and §14, and adds the guard that keeps copy centralized.

Run after `elder-ux-audit-phase-01.md`. Independent of phases 2, 4 and 5.
Strategy index: `plans/elder-ux-audit/strategy-elder-ux-audit.md`.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`src/lib/strings.ts` is 781 lines and, per exploration, already holds essentially all
user-facing copy — a grep across `src/routes` and `src/lib/components` for hardcoded
`aria-label=` and `placeholder=` returns exactly two hits (`aria-label="Main"` in the two
shell layouts, closed by phase 2). So this phase is not a migration. It is (a) a line-by-line
read of the copy against the plain-warm-language rules, and (b) the guard that stops the next
component from hardcoding a sentence.

The rules being audited:
- **§9** — plain, warm, no jargon. "your family can read this", not "shared with audience".
  **"question", never "prompt", in elder-facing copy** (the glossary term stays in code).
- **§13** — loud warm success ("Saved. Your family can read this now."); quiet failure —
  offline is a status chip, never an error dialog.
- **§14** — errors are kind, plain, actionable, and always offer a way out, including the
  configurable **"Need help? Call ⟨Steward⟩"** footer with a `tel:` link.

## Critical reference files / infrastructure to reuse

| Capability | File or import path |
|---|---|
| All user-facing copy | `frontend/src/lib/strings.ts` |
| The rules | `docs/UX-PRINCIPLES.md` §9, §13, §14 |
| Terms that must stay exact in code | `GLOSSARY.md` |
| Vitest setup for component tests | `frontend/src/lib/components/test-setup.ts` |
| An existing unit-test shape to model on | `frontend/src/lib/components/settingsSheet.svelte.test.ts` |
| Help-footer implementation (§14) | `frontend/src/routes/(journaler)/+layout.svelte` lines 85–100 |
| Help-contact API | `frontend/src/lib/api/auth.ts` (`fetchHelpContact`, `HelpContact`) |
| The audit record | `docs/UX-AUDIT.md` |

## Approach

The guard is a **Vitest unit test that reads the `.svelte` source files off disk** — not a
lint rule. A custom ESLint rule for this would need an AST visitor for Svelte templates and a
plugin package; a test that globs `src/**/*.svelte`, strips `<script>`/`<style>`/comments, and
flags residual prose in text nodes and copy-bearing attributes is ~60 lines and fails in the
same `just test-web` everyone already runs. It carries an explicit allowlist so the handful of
legitimate literals (a bare `—`, a unit like `MB`) do not force awkward indirection.

The copy audit itself is a read, not a script: a second test asserts the *mechanical* subset
of §9/§13/§14 over the exported `strings` object (no "prompt"/"audience"/"sync"/"entry" in
elder-facing copy, every error string ends in a way out, success strings are warm), and the
non-mechanical half — tone, warmth, plainness — is the scripted human read in Manual
validation.

Rejected: moving copy to JSON/i18n resource files. v1 is English-only and the module already
gives i18n a tractable seam; a format change now is churn with no user visible.

## Implementation steps

### Step 1 — `frontend/src/lib/strings.copy.test.ts` (new): the mechanical copy rules
**Model:** opus — deciding which words count as jargon *in which branch of the strings tree*
is judgment; a blanket ban would fail on `strings.titles.adminPrompts`, which is Steward copy
and legitimately says "Questions & cadence".

Create a Vitest suite over the imported `strings` object.

First, a helper that walks `strings` and yields `{ path, value }` for every string leaf,
resolving function-valued entries by calling them with placeholder arguments (inspect
`Function.length` and pass `'Steward'`/`'1'`/`'x'` as needed). Export it as `walkStrings` from
the test file's top so both tests use it.

Then a constant naming the branches that are **Steward-facing** and therefore exempt from the
no-jargon rule — the admin area is denser by §22:

```ts
/**
 * §9 bans jargon in *elder-facing* copy; §22 explicitly lets the Steward's admin area be
 * denser. The Steward is the person who configures prompts and audiences and needs the real
 * words for them, so these branches are audited for kindness but not for vocabulary.
 */
const STEWARD_BRANCHES = ['admin', 'setup', 'login', 'install', 'email', 'backups', 'import'];
```

**Test A — `'no elder-facing string uses a glossary term as if it were English'`**
Banned substrings (case-insensitive, word-boundary matched): `prompt`, `audience`, `entry`,
`entries`, `journaler`, `viewer`, `steward`, `sync`, `mirror`, `outbox`, `revision`,
`tombstone`, `claim token`, `device session`. For every leaf whose path does **not** start
with a `STEWARD_BRANCHES` prefix, assert none match. Report path + value + the offending word.

Two deliberate carve-outs, each with a comment: the word **"Steward"** may appear where it is
interpolated as a *person's actual name* (`needHelpCall(steward)` renders "Call Sam"), so the
check runs on the resolved value with a placeholder name that contains no banned word; and
`titles.*` are document titles the audit treats as elder-facing (a screen reader speaks them),
so they are **not** exempt.

**Test B — `'every error string offers a way out'`**
For every leaf under `errors` and every leaf whose path ends in `Error`/`errors`, assert the
value either contains an actionable clause (matches `/try again|check your|ask |call |tap |we
saved|nothing (was |is )?lost/i`) **or** appears in a named allowlist with a stated reason.
§14 requires "always offers a way out"; a bare "Something went wrong." is a finding.

**Test C — `'no error string blames the person or uses developer vocabulary'`**
Assert no error string matches `/invalid|failed|error|forbidden|unauthorized|denied|illegal|
you (must|cannot|can't)|\b4\d\d\b|\b5\d\d\b/i`. Report each hit. This is the test that catches
an HTTP status leaking into elder copy.

**Test D — `'success copy names what happened for the family'`**
For every leaf under `publish` and any path containing `confirm` or `saved`, assert the value
is at least 20 characters and mentions the reader or the memory (matches
`/family|they|saved|kept|safe|read/i`). §13's example bar is "Saved. Your family can read this
now." — an unadorned "Saved" is a finding.

### Step 2 — `frontend/src/lib/strings.hardcoded.test.ts` (new): the centralization guard
**Model:** opus — the prose-detection heuristic is the whole test, and a sloppy version either
passes everything (useless) or fails on every Tailwind class (deleted within a week).

A Vitest test that reads the component sources from disk.

```ts
/**
 * CLAUDE.md's frontend standard — "all user-facing copy in a central strings module" — as a
 * test rather than a convention.
 *
 * It reads the .svelte sources rather than rendering them: rendering only catches copy on a
 * branch some test happens to reach, and the copy that escapes centralization is precisely
 * the copy on the branch nobody renders (an error state, an empty state, a disabled reason).
 */
```

Implementation:

1. `import { globSync } from 'node:fs'` (Node 22+) or `fast-glob` if already present —
   otherwise walk `src/routes` and `src/lib/components` with `fs.readdirSync(..., {
   recursive: true })` and filter `.svelte`. Use `fileURLToPath(import.meta.url)` to anchor
   paths so the test passes regardless of cwd.
2. For each file, strip in this order: `<script ...>…</script>` blocks, `<style>…</style>`
   blocks, `<!-- … -->` comments, and every `{…}` mustache expression (non-greedy, handling
   nesting one level — a `{#if}`/`{/if}` block's *markers* go, its inner text stays).
3. From the remainder, collect **(a)** text nodes: runs of characters between `>` and `<`;
   and **(b)** the values of copy-bearing attributes: `aria-label`, `aria-description`,
   `placeholder`, `title`, `alt`, `label`, `value` (on `<option>`), `content` (on `<meta
   name=description>`).
4. A candidate is a **finding** when it contains **two or more consecutive words of ≥3 letters
   separated by a space**, after trimming. That threshold is the heuristic's whole judgement:
   it catches "Add someone who writes" and ignores `&nbsp;`, `—`, `1/3`, `MB`, and single
   words like `Save` that are almost always already `{strings…}` anyway.
5. Allowlist, declared inline with a reason per entry:

```ts
/** Literals that are not copy. Each needs a reason — this list is the escape hatch and it
 *  is meant to stay short enough to read. */
const ALLOWED: readonly RegExp[] = [
	// Punctuation and separators carry no meaning to translate.
	/^[\s\p{P}\p{S}]+$/u
	// …add entries only with a stated reason.
];
```

6. Assert the finding list is empty, formatting failures as
   `` `${file}:${line} — ${text}` `` so the message points at the exact place.

Run it once and expect a handful of hits; each is either moved into `strings.ts` (preferred)
or allowlisted **with a written reason**. Do not allowlist to make the test pass.

### Step 3 — Read every string and fix what fails §9/§13/§14
**Model:** opus — this is the phase's actual audit: tone and plainness are exactly the
judgment a cheaper model cannot supply, and a wrong "improvement" changes what an elder is
told at the moment something has gone wrong.

Read `frontend/src/lib/strings.ts` end to end against the three rules. For each finding:

- Fix the string in place.
- Add a row to `docs/UX-AUDIT.md`'s Findings table: severity, the string's path, the old text,
  the new text.

Specific things to look for, drawn from §9/§13/§14 and from what the module already shows:

- Any elder-facing use of `prompt`, `audience`, `entry`, `sync` → plain replacement.
  ("question", "your family", "story", "saving" respectively.)
- `errors.generic` ("Something went wrong. Please try again in a moment.") — §14 wants a way
  out *and* the help contact. Consider appending the help-footer affordance rather than
  leaving the elder with nothing but "try again".
- `errors.offline` — §13 says offline is a **status chip, never an error dialog**. Verify at
  the call sites (grep `strings.errors.offline`) that it is rendered as a chip, not a dialog;
  the root layout renders it as a full-screen boot message (`src/routes/+layout.svelte:195`),
  which is a genuine §13 tension worth a Findings row and a decision recorded there. **Do not
  silently redesign the boot failure screen** — a boot with no cached identity genuinely has
  nothing else to show; record the reasoning either way.
- `health.*` — developer-facing vocabulary ("Schema", "database", "not in its safest mode")
  visible on an elder screen? Check where `strings.health` renders; if it is Steward-only,
  note it as exempt in the audit.
- Every `titles.*` — spoken first by a screen reader, so they must name the screen in plain
  words. Audit them as elder-facing.

Reading order suggestion: `errors` → `titles` → the journaler branches → the viewer branches →
everything else.

### Step 4 — Verify the §14 help footer end to end
**Model:** sonnet — a focused component test modeled on `settingsSheet.svelte.test.ts`, with
the behaviour fully specified below.

§14 makes the "Need help? Call ⟨Steward⟩" footer binding, and it is currently rendered from a
`fetchHelpContact()` that swallows failures. Add
`frontend/src/routes/helpFooter.svelte.test.ts` (or extend an existing shell test) asserting:

| Case | Expectation |
|---|---|
| contact with a phone | an `<a href="tel:…">` is rendered, its text is `strings.journaler.needHelpCall(name)`, and its height class keeps it ≥48px |
| contact without a phone | the no-phone copy renders and **no** `tel:` link exists |
| `fetchHelpContact` rejects | the footer is absent and **nothing else on the screen changes** — writing must never be blocked by a missing footer |

Then confirm the **Viewer** shell renders the same footer. §22 binds Viewer screens to the
same rules and `src/routes/(viewer)/+layout.svelte` must be checked for it — if it is missing,
that is a §14/§22 finding: add it, mirroring the Journaler layout's markup exactly rather than
writing a second variant.

### Step 5 — `docs/UX-AUDIT.md`: record §9, §13, §14
**Model:** haiku — filling named cells from results the previous steps produced.

Set rules 9, 13 and 14 to PASS / FAIL-→-fixed with the test names
(`strings.copy.test.ts`, `strings.hardcoded.test.ts`, the help-footer test) as Evidence.
Fill the `Trust` column of every screen row. Add a short "Copy audit" paragraph under the rule
table stating how many strings were reviewed and how many were changed.

## Tests

Shared setup: `frontend/src/lib/components/test-setup.ts` (jsdom + jest-dom), Vitest via
`npm run test:unit`.

| Test | File | Setup | Expected |
|---|---|---|---|
| no elder-facing string uses a glossary term as if it were English | `strings.copy.test.ts` | walk `strings`, skip `STEWARD_BRANCHES` | zero banned words; failure names path + word |
| every error string offers a way out | `strings.copy.test.ts` | walk `errors` + `*Error` paths | each matches an actionable clause or is allowlisted with a reason |
| no error string blames the person or uses developer vocabulary | `strings.copy.test.ts` | same set | zero matches for `invalid/failed/error/4xx/5xx/you must` |
| success copy names what happened for the family | `strings.copy.test.ts` | `publish.*` + `*confirm*`/`*saved*` | ≥20 chars and mentions family/memory |
| no component hardcodes user-facing copy | `strings.hardcoded.test.ts` | glob `src/routes` + `src/lib/components` | zero un-allowlisted prose literals |
| the help footer offers a tel: link when a phone is configured | help-footer test | mocked `fetchHelpContact` returning a phone | `a[href^="tel:"]` with the §14 copy |
| the help footer degrades to plain text with no phone | help-footer test | contact without a phone | copy present, no `tel:` link |
| a failing help-contact fetch never blocks the screen | help-footer test | `fetchHelpContact` rejects | footer absent, rest of the shell renders |

## Verification

```bash
cd frontend && npm run test:unit -- --run
cd frontend && npm run lint
cd frontend && npm run check
just test-web
just test-e2e        # copy changes ripple into specs that assert on strings.*
```

`just test-e2e` is not optional here: several e2e specs assert against `strings.publish.
confirmShared` and friends, so a copy fix that reads better can still break a spec — and the
spec is what proves the new copy is what actually renders.

## Manual validation

The mechanical tests catch vocabulary. They cannot catch tone. This is the read that does.

### A. Print the copy and read it aloud

1. From `c:\Users\localuser\dev\evertold`, run:
   `code frontend/src/lib/strings.ts`
2. Read **every string in the file out loud**, at normal speaking pace. Reading aloud is not
   a flourish — it is the only reliable way to catch copy that scans fine and sounds
   bureaucratic.
3. For each string, ask these three questions and note any "no":
   - a. **Would I say this sentence to my own grandmother, in this order, in these words?**
   - b. **If this is an error: does it tell her what to do next?** ("Try again in a moment" is
     a way out. "Something went wrong" alone is not.)
   - c. **If this is a success: does it say what it means for her family?** ("Saved" is not
     enough. "Saved. Your family can read this now." is the bar §13 sets.)
4. Write each "no" into `docs/UX-AUDIT.md`'s Findings table with the string's path.

### B. Walk the app and read the copy in place

5. Start the app: `just dev-api` in one terminal, `just dev-web` in another. Open
   `http://localhost:5173/`.
   **Do not re-seed here** (`just demo-seed` wipes the database) — step 18 below reuses phase
   1's already-installed phone session, so run phase 1 first if you haven't.
6. Sign in as Steward: `Demo Steward` / `demo-password` (created when phase 1 ran
   `just demo-seed`). On the admin dashboard's people list, click **Marjorie Hale**, then
   **Make a new link** (this doesn't disturb her existing session on the phone), and open the
   link it shows to reach the Journaler Home screen.
7. Visit each of these screens in order and read every visible word on it:
   Home → Write → My questions → My Journal → an entry → Settings sheet → Trash → About you
   → Download my journal → Search.
8. On each screen, check: **is there any word on this screen that a 1940s-born person who has
   never used a smartphone would have to guess at?** Note the word and the screen.
9. Particular things to look at, because they are where jargon survives:
   - the Settings sheet's option labels
   - the empty-state text on My Journal and My questions
   - the text on any disabled button, and the reason given for it being disabled
   - the confirmation shown immediately after saving
   - the trash screen's explanation of what "30 days" means

### C. Provoke the error copy, which is the copy nobody reads until it matters

10. **Offline error:** with the app open on the Write screen, open DevTools (`F12`) →
    **Network** tab → set the throttling dropdown to **Offline**. Type a sentence and save.
    - **Pass:** you see a calm status indicator saying the work is kept and will be sent
      later. **Fail:** a red error, a modal dialog, or any wording implying the writing was
      lost. §13 is explicit: offline is a status chip, never an error dialog.
11. Set throttling back to **No throttling**. **Pass:** within a few seconds the indicator
    clears itself without you doing anything.
12. **Server error:** stop the backend (`Ctrl+C` in the `just dev-api` terminal). In the app,
    try to save an entry.
    - **Pass:** kind, plain copy that says what to do next, and the "Need help? Call ⟨name⟩"
      footer is visible on the same screen.
    - **Fail:** any HTTP status code, the word "failed", "invalid", or "error" as a noun, or
      a screen with no way forward.
13. Restart the backend (`just dev-api`) and reload. **Pass:** the app recovers on its own.
14. **Expired/used link:** on the PC, as Steward create a Journaler and copy the claim link.
    Open it once in a private window and complete the claim. Now open the **same link again**
    in a second private window.
    - **Pass:** plain copy explaining the link has already been used and telling them exactly
      who to ask for a new one, by name.
    - **Fail:** "invalid token", "410", "unauthorized", or a blank screen.

### D. The help footer

15. On the PC as Steward, go to the admin area and set a **phone number** for the Steward
    contact (the field on the Steward's own person page or the settings screen — find it via
    the admin navigation).
16. Reload the Journaler app. **Pass:** the bottom of the screen shows "Need help? Call
    ⟨Steward's name⟩" and the name is the real configured name, not a placeholder.
17. Click that link on the PC. **Pass:** the browser offers to open a calling application —
    that confirms the `tel:` scheme is right.
18. On your **Android phone**, open the installed Evertold app, and tap the same footer link.
    **Pass:** the phone's dialler opens with the number **already filled in**. This is the
    only way to confirm the `tel:` link actually works, and it is the single most important
    escape hatch in the app.
19. Now **clear** the Steward phone number in admin and reload the Journaler app.
    **Pass:** the footer either shows the no-phone wording or disappears entirely — and
    nothing else on the screen shifts or breaks.
20. Repeat steps 16 and 18 on the **Viewer** side: back in the Steward tab, click
    **Ruth Alvarez**, then **Make a new link**. Open it in the PC browser for step 16's check,
    and open the same link in a phone Chrome tab (not the installed app — a Viewer doesn't
    need to be installed) for step 18's check. §22 binds Viewer screens to the same rule and
    the footer is easy to forget there.

### E. Close out

21. Fill in rules 9, 13 and 14 in `docs/UX-AUDIT.md`, each with "MANUAL — <your name>,
    <today's date>" alongside the automated evidence.
22. Every "no" from step 3 and every fail above must be either fixed in this phase or written
    into `docs/FUTURE-IDEAS.md` with a one-line reason. Nothing may be left unrecorded.
