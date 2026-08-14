# Plan: Elder-UX audit & polish — Phase 4: Empty & edge states

## Notes for future plans (from phase 3)

- Any new elder-facing string (empty-state copy, a degraded-entry message, etc.) now runs
  through two mechanical guards: `frontend/src/lib/strings.copy.test.ts` (no glossary-term
  jargon outside `STEWARD_BRANCHES`, every error offers a way out, no blame/dev vocabulary,
  and — for anything under `publish.*` or with `confirm`/`saved` in its path — ≥20 chars and a
  family/reader mention) and `frontend/src/lib/strings.hardcoded.test.ts` (fails on any
  `.svelte` text node or copy attribute with 2+ consecutive 3+-letter words that isn't routed
  through `strings.ts`). If a new string is a legitimate exception (a button label, a status
  chip, a Steward-only string), add it to the relevant allowlist in `strings.copy.test.ts`
  with a one-line reason rather than working around the test.
- The empty-state strings this phase will exercise more (`journal.empty`, `viewer.feedEmpty`,
  `prompts.myQuestionsEmpty`, etc.) were already read against §9/§13/§14 in phase 3's audit and
  found clean — no changes expected there, but any *new* empty/degraded-state string this phase
  adds is new territory for the two guards above.

## Phase Context

Phase 4 of 6. Phase 1 built the harness (`e2e/screens.ts`, `e2e/fixtures.ts`, the device
projects, `docs/UX-AUDIT.md`). This phase makes UX-PRINCIPLES §18 and §19 real for the six
states the brief names: brand-new journal, 500-entry journal, no-prompts pile, offline
first-launch, revoked-device landing, expired-link page.

Run after `elder-ux-audit-phase-01.md`. Independent of phases 2, 3 and 5.
Strategy index: `plans/elder-ux-audit/strategy-elder-ux-audit.md`.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

§18 — "Empty states teach: a journal with no entries shows the first question, not a blank
list." §19 — "Every list is forgiving of size: 0 items, 1 item, 500 items all look
intentional." The app has empty-state testids already (`journal-empty`, `feed-empty`,
`asks-empty`), so the zero case is designed; what has never been exercised is the **large**
case and the four **degraded-entry** cases, which are exactly the states an elder hits on a
bad day and the states no happy-path spec touches.

`backend/src/evertold/demo_seed/bulk.py` already generates deterministic bulk entries
(`BULK_SEED = 1979`) and `just demo-seed -Bulk 200` drives it — the 500-entry state does not
need new seeding machinery.

## Critical reference files / infrastructure to reuse

| Capability | File or import path |
|---|---|
| Screen inventory | `frontend/e2e/screens.ts` — phase 1 |
| axe helper + `fontScale` test | `frontend/e2e/fixtures.ts` — phase 1 |
| Deterministic bulk entries | `backend/src/evertold/demo_seed/bulk.py` (`BULK_SEED = 1979`) |
| Bulk CLI entry point | `backend/src/evertold/demo_seed/__main__.py` (`--bulk`) |
| Offline / service-worker patterns | `frontend/e2e/offline.spec.ts`, `frontend/e2e/pwa.spec.ts` |
| Revocation flow | `frontend/e2e/revoke.spec.ts`; landing at `src/routes/needs-link/+page.svelte` |
| Claim-link single-use behaviour | `frontend/e2e/auth.spec.ts`, `src/routes/join/+page.svelte` |
| Journaler helpers | `frontend/e2e/journaler.ts` (`signInAsNewJournaler`, `claimJournalerOn`, `warmShell`, `writeBody`) |
| Viewer/family helpers | `frontend/e2e/viewer.ts` (`aFamily`, `publishEntry`, `reloadUntil`) |
| Copy | `frontend/src/lib/strings.ts` |
| The audit record | `docs/UX-AUDIT.md` |

## Approach

One new spec, `e2e/edge-states.spec.ts`, with one test per state, because each needs a
different setup and mixing them into the existing specs would make an unrelated failure look
like a regression in the happy path. Every test asserts the same three things — the state is
**named** (a heading or explanatory line, not a blank region), it offers **a way forward** (a
control the elder can act on), and it **passes axe** — plus whatever is specific to that state.

The 500-entry case is provoked through the backend's own bulk seeder via a dev-only API rather
than 500 UI writes; check whether `POST /api/dev/…` already exposes it (the dev mailbox
endpoints are gated behind `EVERTOLD_DEV_MAILBOX_API`) and follow that exact gating pattern if
a new endpoint is needed. Rejected: seeding through 500 sequential `create_entry` HTTP calls
(minutes per run, and it would dominate the suite).

## Implementation steps

### Step 1 — Seeding path for the 500-entry state
**Model:** opus — it adds a server route, so the gating decision (never reachable in
production) is a security boundary, not a formatting choice.

First **check whether one already exists**: grep `backend/src/evertold/api/` for a dev router
and for `EVERTOLD_DEV_MAILBOX_API`. If a dev router is already mounted behind a config flag,
add the bulk endpoint to it and reuse its gate verbatim. Only if none exists, create one.

The endpoint: `POST /api/dev/bulk-entries` taking `{ journal_id: str, count: int }`, calling
into `evertold.demo_seed.bulk`, returning `{ created: int }`.

Non-negotiable gating, matching the mailbox precedent exactly:

- Registered **only** when the dev flag is set (a new `EVERTOLD_DEV_SEED_API` in
  `backend/src/evertold/config.py`, defaulting to **off**), so the route does not exist at all
  in production — not merely 403s.
- A backend test asserting `POST /api/dev/bulk-entries` returns **404** with the flag off.
- `count` clamped to a maximum of 1000; a larger request is a 422.

Add `EVERTOLD_DEV_SEED_API: '1'` to `frontend/playwright.config.ts`'s `webServer.env`, with a
comment saying it is the e2e server only and pointing at the 404 test as the production proof.
Follow the existing `.env.example` convention — comments on the line **above** the key.

### Step 2 — `frontend/e2e/edge-states.spec.ts`: the three list-size states
**Model:** sonnet — three tests against a seeding path step 1 has already specified, with axe
and named testids as verifiers.

Import `test`/`expect`/`scan` from `./fixtures`, journaler and viewer helpers, and `strings`.

**a) `'a brand-new journal teaches instead of showing a blank list'`** (§18)
Fresh Journaler via `signInAsNewJournaler`. Go to `/journal`. Assert `journal-empty` is
visible; assert its text is **not** empty and contains no bare "No entries"-style copy
(assert it matches the strings-module empty copy, which after phase 3 must teach); assert a
control leading to writing is present and is ≥56px tall; assert `scan(page)` is clean.
Then assert the same for `/home`: a brand-new journal still shows **today's question**, per
§18's own example — `question-slot` is visible and non-empty.

**b) `'a journal with five hundred entries still looks intentional'`** (§19)
Fresh Journaler; call the step-1 endpoint with `count: 500` against their journal; go to
`/journal`. Assert: the list renders (`journal-entry` count > 0); the page does **not** scroll
horizontally; the first screenful is interactive within a generous bound (assert
`journal-entry` first item visible within 10s — a smoke bound, not a budget); `scan(page)` is
clean; and the bottom tab bar is still visible and fixed (a 500-row list that pushes the tab
bar off-screen is a §8 failure). Mark `test.slow()`.

**c) `'a pile with no questions in it says so kindly'`**
Fresh Journaler; go to `/questions` before anything is added. Assert the empty state is named,
offers the composer as the way forward (`questions-composer` visible), and passes axe. If the
reservoir means a fresh Journaler's pile is never truly empty, **say so in a comment and
assert the reachable minimum instead** — do not fabricate a state the product cannot reach.

### Step 3 — `frontend/e2e/edge-states.spec.ts`: offline first-launch
**Model:** opus — "first launch with no network and no cache" is the one state where getting
the setup subtly wrong (a warmed service worker, a populated Dexie) makes the test pass
against the *cached* path and prove nothing.

**`'a first launch with no network explains itself and offers a way back'`**

Setup, in this order, and the order is load-bearing:
1. Create a browser context with **no** prior visit — do not reuse a page that has loaded the
   app, and do not call `warmShell`.
2. `await context.setOffline(true)` **before** the first `goto`.
3. `await page.goto('/')`.

Assert: the boot error state renders (`boot-error`, per `src/routes/+layout.svelte:195`); its
copy is `strings.errors.offline`; **the screen is not blank**; and after
`context.setOffline(false)` and a reload, the app boots normally.

Then the contrasting case, `'a launch with no network but a warmed shell still works'`: warm
the shell with `warmShell(page)` while online, go offline, reload, and assert the Journaler
home renders from cache — `question-slot` visible, no `boot-error`. This is the state that
actually matters for an elder in a dead spot, and it distinguishes "cold and offline" (must
explain) from "installed and offline" (must just work).

If the cold-offline screen turns out to be a bare sentence with no way forward, that is a §13
/§14 finding: fix it to name the state, tell them what to do, and — where a help contact is
cached — show it. Record the finding either way.

### Step 4 — `frontend/e2e/edge-states.spec.ts`: revoked device and expired link
**Model:** opus — both are security-adjacent states, and a fix that softens them (e.g. telling
a revoked device *why*) leaks information; the right copy has to be reasoned about.

**a) `'a revoked device lands somewhere kind, not on a locked door'`**
Reuse the revocation flow from `e2e/revoke.spec.ts` (Steward revokes the device from the
person page). After revocation, reload the elder's page. Assert: it lands on `/needs-link`;
`needs-link` testid visible; the copy names who to ask (the Steward's name, from the
help-contact fetch) and does **not** say "unauthorized"/"revoked"/"denied"; `scan(page)` is
clean; and — importantly — assert the elder's **local drafts are not silently destroyed**
without warning, or that the copy says what happened to them. (CLAUDE.md: "A local unsynced
draft must never be silently lost." `src/routes/+layout.svelte` wipes the mirror on a 401;
whether that is right for a *draft* is a real question — if drafts are wiped, record it as a
finding at **blocker** severity and raise it rather than quietly asserting current behaviour.)

**b) `'an already-used claim link explains itself and names who to ask'`**
Create a Journaler, capture the claim URL, claim it once, then open the same URL in a second
context. Assert: a named state renders (not a blank page, not a raw error); the copy contains
no status code, no "invalid", no "token"; it names the Steward or tells the reader to ask the
person who sent it; `scan(page)` is clean.

Add `/join`'s used-link state to `docs/UX-AUDIT.md`'s screen table as its own row — phase 1
marked `/join` dynamic and it is scanned here.

### Step 5 — Fix the findings
**Model:** opus — empty-state and error-state copy plus layout are design decisions; §18's
"empty states teach" is not satisfied by adding a sentence.

For each failing assertion, fix the screen, not the test. Rules of thumb, in the spirit of the
existing code:

- Every empty state gets: a **heading naming the state**, one line saying **what will fill
  it**, and one **primary control** that starts filling it (§7 — exactly one).
- Every degraded state gets: what happened, in plain words; what to do next; and who to ask,
  by name (§14).
- No new copy is written inline — it goes in `frontend/src/lib/strings.ts` (phase 3's guard
  test will fail otherwise, and rightly).

Record each fix in `docs/UX-AUDIT.md`'s Findings table.

### Step 6 — `docs/UX-AUDIT.md`: record §18 and §19
**Model:** haiku — filling named cells from results the previous steps produced.

Set rules 18 and 19 to PASS / FAIL-→-fixed with `edge-states.spec.ts` test names as Evidence.
Add a short "Edge states" subsection listing the six states and the test that covers each, so
a future reader can see at a glance which states are proven and which are not.

## Tests

Shared setup: `frontend/e2e/global-setup.ts`; helpers per the reuse table.

| Test | Setup | Expected |
|---|---|---|
| a brand-new journal teaches instead of showing a blank list | fresh Journaler, `/journal` and `/home` | named empty state + ≥56px way forward + today's question present + axe clean |
| a journal with five hundred entries still looks intentional | fresh Journaler + `POST /api/dev/bulk-entries {count:500}` | list renders, no horizontal scroll, tab bar still fixed, axe clean, first item visible <10s |
| a pile with no questions in it says so kindly | fresh Journaler, `/questions` | named state, composer reachable, axe clean |
| a first launch with no network explains itself and offers a way back | cold context, offline **before** first goto | `boot-error` with `strings.errors.offline`, non-blank, recovers on reconnect |
| a launch with no network but a warmed shell still works | `warmShell` online → offline → reload | `question-slot` visible, **no** `boot-error` |
| a revoked device lands somewhere kind, not on a locked door | Steward revokes, elder reloads | `/needs-link`, names the Steward, no "unauthorized"/"revoked", axe clean, draft fate stated |
| an already-used claim link explains itself and names who to ask | claim once, open again | named state, no status code / "invalid" / "token", axe clean |
| the dev seed endpoint does not exist in production | backend pytest, flag off | `POST /api/dev/bulk-entries` → **404** |

## Verification

```bash
cd backend && uv run pytest -x -q tests/ -k dev_seed
just lint-api
cd frontend && npm run lint && npm run check
just build-web
cd frontend && npx playwright test e2e/edge-states.spec.ts
just test-e2e
just test-matrix
```

The 500-entry test is slow by nature; confirm it stays under Playwright's `test.slow()` budget
rather than raising the global timeout.

## Manual validation

Automated tests prove these states *render*. Only a person can say whether they read as
intentional or as broken.

### A. The 500-entry journal on the real Android

1. On the PC, from `c:\Users\localuser\dev\evertold`, wipe and seed a demo family with bulk
   entries: `just demo-seed -Bulk 500`
   Wait for it to print the persona manifest. Note **Marjorie Hale**'s claim link from the
   output — the bulk filler entries land on her journal.
2. Start the servers so the phone can reach them: `just dev-api-lan <IP>` and `just dev-web-lan`
   (get `<IP>` from `ipconfig` — see phase 1's manual step 1).
3. On the phone, open the claim link from step 1 in Chrome and complete the claim.
4. Tap the **My Journal** tab.
5. **Pass criteria, all four:**
   - a. The first screenful of entries appears within about **two seconds** of the tap.
   - b. You can scroll with a normal flick and the list keeps up — no blank gaps that stay
     blank for more than a moment.
   - c. The bottom tab bar stays visible and fixed the whole time you scroll.
   - d. Nothing on screen suggests an error, a loading failure, or a truncated list.
6. Scroll to the very bottom of the list. **Pass:** you reach an end that looks deliberate
   (the last entry, or a clear "that's everything") — not an abrupt cut or an infinite spinner.
7. Use the search box on this screen for a word you know is in the bulk text (try "quilt" or
   "porch"). **Pass:** results appear within about two seconds and are readable.
8. Record the result in `docs/UX-AUDIT.md` rule 19's row.

### B. Offline first-launch, on the real phone

9. On the phone, open Chrome and go to **Settings → Privacy and security → Delete browsing
   data → Advanced**, select **Cookies and site data** and **Cached images and files**, set
   the time range to **All time**, and delete. (This is what makes the next step a genuine
   *first* launch rather than a cached one.)
10. Turn on **Airplane mode** on the phone.
11. Open Chrome and navigate to `http://<IP>:5173/`.
12. **Pass:** you get a page that says, in plain words, that it cannot reach Evertold right
    now. **Fail:** a browser "no internet" dinosaur, a blank white screen, or a spinner that
    never resolves — all three are findings.
13. Turn Airplane mode **off**. Reload the page. **Pass:** the app loads normally without you
    clearing anything or reinstalling.

### C. Offline with a warmed shell — the state that actually matters

14. Still on the phone, with the network on, open the **Harold Hale** claim link from step 1's
    persona table — a fresh sign-in, since step 9 wiped the phone's cookies and site data. If
    the Evertold icon isn't already on your home screen (from an earlier phase), tap Chrome's
    **⋮** menu → **Add to Home screen** now, then open it from there. Tap through all four tabs
    so the shell is fully cached.
15. Turn on **Airplane mode**.
16. Close the app fully (swipe it away from the recent-apps list) and relaunch it from the
    home-screen icon.
17. **Pass, all four:**
    - a. The app opens to the Home screen — **not** to an error page.
    - b. Today's question is visible.
    - c. You can tap Write, type a full sentence, and save it.
    - d. After saving, you see a calm indicator that it is kept and will be sent later — not
      an error.
18. Turn Airplane mode **off** and wait up to 30 seconds without touching anything.
    **Pass:** the entry syncs on its own and the indicator clears itself.
19. **Critically:** confirm the sentence you typed in step 17c is **still there and intact**
    after the sync. If any character of it changed or it vanished, stop — that is a violation
    of the "memories are sacred" invariant in CLAUDE.md and is a blocker, not a UX finding.
20. Record the result in rule 11's row and in the Findings table.

### D. Revoked device

21. On the PC, sign in as Steward — `Demo Steward` / `demo-password` at the login URL step 1
    printed — then open **Harold Hale**'s person page and find the device list.
22. **Before revoking**, on the phone: open the app, go to Write, and type a sentence
    **without saving it**. Leave it on screen. This is the draft whose fate you are testing.
23. On the PC, revoke the phone's device session.
24. On the phone, pull down to refresh (or close and relaunch the installed app).
25. **Pass:**
    - a. You land on a page that explains, in plain words, that this device needs a new link.
    - b. It names **who to ask**, by their actual name.
    - c. It does **not** say "unauthorized", "revoked", "denied", "403", or "401".
26. **Now check the draft.** On the PC, issue the Journaler a new claim link and open it on
    the phone to sign back in. Go to Write.
    - **Pass:** your sentence from step 22 is still there.
    - **Fail:** it is gone. Record this at **blocker** severity — CLAUDE.md states a local
      unsynced draft must never be silently lost, and a revocation is not an exception.
      Do not "fix" it by weakening the revocation; raise it and decide deliberately.

### E. Expired / already-used link

27. On the PC as Steward, create a new Viewer and copy their claim link.
28. Open that link on the phone and complete the claim.
29. Open the **same link again** on the PC in an incognito window.
30. **Pass:** plain copy saying the link has already been used, and telling the reader to ask
    the Steward (by name) for a new one.
    **Fail:** a status code, the words "invalid" or "token", a blank page, or a screen with
    no next step.
31. Repeat with a link you never claim, but wait past its expiry if the instance has a short
    one configured; if expiry is long, note in the audit that the *expired* case (as opposed
    to the *used* case) was verified by the automated test only.

### F. Close out

32. Fill in rules 18 and 19 in `docs/UX-AUDIT.md`, plus the "Edge states" subsection, with
    PASS/FAIL, your name, and today's date.
33. Every fail above becomes a Findings row with a severity. Blockers and serious fails are
    fixed in this phase; polish may go to `docs/FUTURE-IDEAS.md` with a reason.
34. Stop the servers (`Ctrl+C` in both terminals) and re-seed a clean demo if you want your
    dev instance back to normal: `just demo-seed`.
