# Plan: Elder-UX audit & polish — Phase 5: Onboarding friction drill

## Notes for future plans (from phase 4)

- `frontend/e2e/steward.ts` now exports `journalIdFromPersonPage(page)` (moved out of
  `fanout.spec.ts`, which imports it too) — use it instead of re-deriving a journal id from
  the person page's `person-facts-link` href.
- `GET /api/auth/help-contact` no longer requires a session (`api/auth.py::help_contact`
  dropped `CurrentPersonDep` — it never scoped the answer to the caller). It is now callable
  signed-out, including pre-bootstrap. If a future spec asserted 401 on this route with no
  session, that assumption is stale.
- A new dev-only seeding path exists if a plan needs bulk data in e2e: `EVERTOLD_DEV_SEED_API`
  gates `POST /api/dev/bulk-entries` (`{journal_id, count}` → `{created}`, count clamped to
  1000), separate from `EVERTOLD_DEV_MAILBOX_API`. Already `1` in `playwright.config.ts`'s
  webServer env.
- **WebKit/`mobile-iphone` cannot reliably pull-and-apply large batches into the Dexie
  mirror.** `edge-states.spec.ts`'s 500-entry test reproduced a hang (not a timeout — no
  progress at all past ~600 rows pulled, even at a 90s bound) that Chromium never hits. That
  test is Chromium-only as a result. If phase 6's mirror-hydration performance work exercises
  anything beyond a small/nominal entry count on WebKit, expect the same wall — scope such
  assertions to Chromium, or to a real-device manual check, rather than raising the timeout.

## Phase Context

Phase 5 of 6. Phase 1 built the harness (`e2e/screens.ts`, `e2e/fixtures.ts`, the device
projects, `docs/UX-AUDIT.md`). This phase turns the MVP's own definition of done into a
runnable, timed regression: fresh instance → Steward bootstrap → create a Journaler and two
Viewers → all three claim on separate devices → Grandma answers her first question.

Targets from the brief: **<10 minutes of Steward effort**, **≤3 elder taps from app-open to
writing**, and the drill script joins the repo for regression use.

Run after `elder-ux-audit-phase-01.md`. Independent of phases 2, 3 and 4.
Strategy index: `plans/elder-ux-audit/strategy-elder-ux-audit.md`.

Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`plans/mvp/README.md`'s "Definition of done (overall)" is the drill, and it has never been
run end to end as one measured sequence. Every existing spec starts from a Steward that
`e2e/global-setup.ts` bootstrapped once — so the **very first screen the product ever shows**,
`/setup`, is currently untested by anything, and the bootstrap-to-writing path has never been
timed.

§16 ("Elder onboarding after claim-link tap is ≤2 screens before they can write") and §17
("tap → big question → big text box → Save; zero decisions required") are the rules under test.

## Critical reference files / infrastructure to reuse

| Capability | File or import path |
|---|---|
| Steward creds + creation helpers | `frontend/e2e/steward.ts` (`STEWARD_NAME`, `STEWARD_PASSWORD`, `createJournaler`, `createViewerLink`, `uniqueName`) |
| Claim helpers | `frontend/e2e/journaler.ts` (`claimJournalerOn`), `frontend/e2e/viewer.ts` (`claimViewerOn`) |
| Why global setup exists (and why this spec must avoid it) | `frontend/e2e/global-setup.ts` |
| Setup screen | `frontend/src/routes/setup/+page.svelte` |
| Claim landing | `frontend/src/routes/join/+page.svelte` |
| axe helper | `frontend/e2e/fixtures.ts` (`scan`) — phase 1 |
| Playwright server config to mirror | `frontend/playwright.config.ts` (`webServer`, all env vars) |
| Just recipes | `justfile` |
| The audit record | `docs/UX-AUDIT.md` |

## Approach

The drill needs something no other spec needs: a **genuinely fresh instance**, because
bootstrap succeeds exactly once per database and `global-setup.ts` has already spent the
instance's one bootstrap. So the drill does not join the main Playwright suite. It gets its
own config (`playwright.drill.config.ts`) with its own `webServer`, its own scratch
`EVERTOLD_DATA_DIR` wiped before each run, and **no `globalSetup`** — driven by
`just drill-onboarding`.

Timings are asserted as **smoke thresholds** (generous multiples of the target), not budgets:
the drill's job is to catch "onboarding grew a new required screen", not to police seconds on
a shared machine. The precise human-effort number comes from the manual stopwatch run, which
is the honest measurement; the script measures the machine-executable floor.

The tap count is measured structurally, not by timing: from a freshly claimed Journaler's
first screen, count the *deliberate activations* needed to reach a text box accepting words.
Rejected: instrumenting the app with a tap counter (production code carrying test scaffolding).

## Implementation steps

### Step 1 — `frontend/playwright.drill.config.ts` (new)
**Model:** opus — a second server config with its own data directory is exactly where a
copy-paste mistake points the drill at the *main* e2e database, and it would then pass by
using a Steward it did not create.

Mirror `playwright.config.ts` with these deliberate differences, each carrying a comment:

- **No `globalSetup`.** The drill's first assertion *is* the bootstrap; a pre-bootstrapped
  instance makes the whole spec vacuous.
- `testDir: 'e2e'`, `testMatch: /onboarding-drill\.spec\.ts/`.
- `fullyParallel: false`, `workers: 1` — the drill is a sequence, and a parallel worker racing
  for the one bootstrap is the exact failure `global-setup.ts` exists to prevent.
- A different port (`8174`) and matching `origin` / `EVERTOLD_PUBLIC_BASE_URL`, so the drill
  can run while the main suite's server is up.
- `dataDir = path.join(here, 'test-results', 'drill-data')` — **its own** directory, never the
  e2e one.
- Keep `EVERTOLD_COOKIE_SECURE: '0'` and the raised `EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR` /
  `EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR` for the same reasons the main config documents.
- Omit the mail and digest env block — the drill sends no mail.
- `projects`: `desktop-chromium` and `mobile-iphone` only. Three claimants "on separate
  devices" are three independent **browser contexts**, which is what a separate device is from
  the server's point of view (its own cookie jar and its own storage).

The scratch directory must be wiped before the server starts. Playwright's `webServer.command`
runs before the suite, so prefix it: on Windows the shell is Git Bash via the justfile, so
`rm -rf test-results/drill-data && mkdir -p test-results/drill-data && <migrate> && <uvicorn>`
is fine — **but** verify the command string works under the shell `npx playwright` spawns; if
not, do the wipe in the `just` recipe (step 4) instead and note it in a comment here.

### Step 2 — `frontend/e2e/onboarding-drill.spec.ts` (new)
**Model:** opus — the tap-count measurement and the "zero decisions required" assertion are
the phase's actual product judgments, and a lenient version of either passes while the rule is
being broken.

One `test.describe.serial` block, because each step depends on the last. Import `test`/
`expect`/`scan` from `./fixtures`, the steward/journaler/viewer helpers, and `strings`.

Record timings with `Date.now()` into a `const timings: Record<string, number>` and print them
at the end via `test.info().attach('timings', …)` so a run leaves evidence, not just a pass.

**Test 1 — `'a fresh instance shows the setup screen and accepts a bootstrap'`**
`goto('/')`; assert it lands on `/setup` (a fresh instance has nowhere else to send anyone);
`scan(page)` clean — this is the first screen the product ever renders and nothing has ever
scanned it. Fill name + password, submit, assert `/admin` and `admin-people` visible. Record
`timings.bootstrap`.

**Test 2 — `'the steward creates a journaler and two viewers'`**
`createJournaler(page, 'Grandma')` → capture claim URL. `createViewerLink(page, 'Kate',
'Grandma')` and `createViewerLink(page, 'Tom', 'Grandma')` → capture both URLs. Assert all
three URLs are distinct and each is an absolute URL on the drill origin. Record
`timings.createPeople`.

**Test 3 — `'all three claim on separate devices'`**
Three fresh contexts (`browser.newContext()`), one per person — never reuse a context, since
sharing one would share a cookie jar and the second claim would land on top of the first.
`claimJournalerOn` for Grandma, `claimViewerOn` for Kate and Tom. Assert each lands in their
own shell (Grandma at `/home` with `question-slot`; Kate and Tom at `/feed`). Record
`timings.claims`. Also `scan()` Grandma's claim landing **before** she completes it — `/join`
is the one route phase 2 deliberately could not scan, and this is where a live token exists.

**Test 4 — `'grandma reaches a text box in at most three taps'`** (§16, §17)

This is the phase's headline assertion. Implement it as an explicit, counted sequence rather
than a loop, so the failure message says which tap was the extra one:

```ts
/**
 * §17: "tap notification/home → big question → big text box → Save. Zero decisions required."
 * §16: "≤2 screens before they can write."
 *
 * Counted structurally, not by timing: a tap is one deliberate activation of a control. The
 * count starts from the first screen after the claim — the elder has already tapped the link
 * in their message, and that tap is not the app's to spend.
 */
let taps = 0;
```

From Grandma's post-claim screen: assert `question-slot` is visible (screen 1, zero taps
spent). Activate the single `[data-primary]` control (phase 1 added the attribute) — `taps++`.
Assert a focusable text box is now visible and editable (screen 2). Type a sentence; assert it
appears in the box. Assert `taps <= 3` with a message naming the actual count and the route
sequence taken.

Then the **zero-decisions** clause: assert that between the question screen and the text box,
no control the elder *must* answer intervened — concretely, assert no `dialog[open]` was
shown, and that the visibility override is present but **optional** (rendered, not focused,
not required to proceed). Assert exactly one `[data-primary]` on each of the two screens (§7).

**Test 5 — `'the answer reaches both viewers'`**
Save Grandma's entry. Assert the confirmation copy. Then in Kate's and Tom's contexts, reload
until the entry appears in the feed (reuse `reloadUntil` from `./viewer`). Record
`timings.total`. Assert `timings.total < 5 * 60 * 1000` — five minutes of *machine* time,
which is a smoke bound on the ten-minute *human* target and will not flake.

Finally, attach the whole `timings` record to the test report and also write it to
`frontend/test-results/drill-timings.json`, so the manual run below has a machine baseline to
sit beside.

### Step 3 — `frontend/e2e/journaler.ts` / `viewer.ts` (modify, only if needed)
**Model:** sonnet — small, well-specified helper adjustments with the drill spec as verifier.

`claimJournalerOn` and `claimViewerOn` are written against the main suite's origin and its
already-bootstrapped Steward. Read both and confirm they take the claim URL as a parameter and
make no assumption about port or prior state. If either hardcodes an origin or calls
`signInAsSteward`, parameterize it — **do not fork a drill-only copy** (CLAUDE.md: zero
duplication). Leave them alone if they are already clean.

### Step 4 — `justfile` (modify)
**Model:** haiku — one recipe with its command given verbatim.

```just
# The onboarding friction drill: a genuinely fresh instance, bootstrapped, populated, and
# claimed on three separate devices, ending with Grandma's first answer reaching her family.
# Its own config and its own scratch database — the main e2e instance has already spent its
# one bootstrap in global-setup.ts, so the drill cannot share it. Never touches ./data.
drill-onboarding: build-web
    cd frontend && rm -rf test-results/drill-data
    cd frontend && npx playwright test --config playwright.drill.config.ts
```

Do **not** add it to `check`: it rebuilds a database from scratch and the gate already runs
long. Note that in a comment.

### Step 5 — `docs/UX-AUDIT.md`: record §16 and §17
**Model:** haiku — filling named cells from results the previous steps produced.

Set rules 16 and 17 to PASS / FAIL-→-fixed with the drill test names as Evidence, and add an
"Onboarding drill" subsection recording: the measured machine timings from
`drill-timings.json`, the measured tap count, and — after the manual run — the stopwatch
figure for Steward effort with the date and who ran it.

### Step 6 — Fix what the drill finds
**Model:** opus — a tap over budget is a flow-design problem, and the fix (which screen merges,
which decision gets a default) is exactly the judgment §17 is about.

If `taps > 3` or a required decision intervenes, fix the **flow**. Legitimate moves, in
descending preference: give the decision a standing default so it is not asked (§17's "standing
audience applies"); merge two screens; make an optional control visibly optional rather than
blocking. Not legitimate: relaxing the assertion.

Record every fix in `docs/UX-AUDIT.md`'s Findings table.

## Tests

Shared setup: **none** — that is the point. `playwright.drill.config.ts` runs with no
`globalSetup` against a wiped `test-results/drill-data`.

| Test | Setup | Expected |
|---|---|---|
| a fresh instance shows the setup screen and accepts a bootstrap | wiped data dir, `goto('/')` | lands on `/setup`, axe clean, bootstrap succeeds, `/admin` renders |
| the steward creates a journaler and two viewers | bootstrapped Steward | three distinct absolute claim URLs on the drill origin |
| all three claim on separate devices | three fresh browser contexts | Grandma → `/home` + `question-slot`; Kate, Tom → `/feed`; `/join` axe clean with a live token |
| grandma reaches a text box in at most three taps | Grandma's post-claim screen | `taps <= 3`, no blocking dialog, exactly one `[data-primary]` per screen, text is accepted |
| the answer reaches both viewers | Grandma saves | confirmation copy shown; the entry appears in both feeds; total machine time < 5 min |

## Verification

```bash
cd frontend && npm run lint && npm run check
just build-web
just drill-onboarding
just test-e2e     # confirm the main suite is unaffected by any helper change in step 3
```

After a successful run, `frontend/test-results/drill-timings.json` must exist and contain
`bootstrap`, `createPeople`, `claims` and `total`.

Run `just drill-onboarding` **twice in a row** — a second run that fails on "bootstrap already
used" means the scratch-directory wipe is not working, which would make the drill pass only
once per checkout and then silently rot.

## Manual validation

The script measures the machine floor. The brief's real target — **under 10 minutes of Steward
effort** — is a human number, and only a stopwatch produces it. Do this run once, honestly,
without practising first: your second attempt will always be faster than a real Steward's
first, and the first is the one that matters.

### A. Set up a genuinely fresh instance

1. Open PowerShell in `c:\Users\localuser\dev\evertold`.
2. Stop anything already running (`Ctrl+C` in any `just dev-*` terminals).
3. Make a scratch data directory so you do not touch your real dev database:
   `New-Item -ItemType Directory -Force .\.drill-data`
4. Delete anything left from a previous drill:
   `Remove-Item -Recurse -Force .\.drill-data\* -ErrorAction SilentlyContinue`
5. Find your PC's LAN IP with `ipconfig` (the **IPv4 Address** under your active adapter).
   Call it `<IP>`.
6. Start the backend against the scratch directory, in its own terminal:
   ```
   cd backend
   $env:EVERTOLD_DATA_DIR = "..\.drill-data"
   $env:EVERTOLD_PUBLIC_BASE_URL = "http://<IP>:5173"
   $env:EVERTOLD_COOKIE_SECURE = "0"
   uv run alembic upgrade head
   uv run uvicorn evertold.main:app --host 0.0.0.0 --port 8000
   ```
7. In a second terminal: `just dev-web-lan`
8. On the PC, open `http://<IP>:5173/`. **Confirm you see the Welcome/setup screen.** If you
   see a sign-in screen instead, the data directory was not empty — go back to step 4.

### B. Before you start the clock

9. Have these ready, because a real Steward would: your phone (charged, on the same Wi-Fi),
   and a second device or a second browser profile for each Viewer. Two incognito windows on
   the PC count as two Viewer devices for this drill — say so in the record.
10. Decide the three names now (e.g. Grandma, Kate, Tom) and a Steward password. Deciding
    names is not part of the measured effort.
11. Open a stopwatch (your phone's clock app is fine).

### C. The measured run — Steward effort

12. **Start the stopwatch** and immediately begin: complete the setup screen (your name, your
    password) and submit.
13. Create the Journaler. Get her claim link onto your phone by whatever means you would
    actually use — scan the QR code with the phone's camera is the intended path; test that,
    not copy-paste.
14. Create Viewer 1 and Viewer 2, and get each of their claim links onto their device (the two
    incognito windows).
15. **Stop the stopwatch the moment the third claim link is delivered** — that is the end of
    Steward effort. Everything after this is the family's, not yours.
16. **Write the elapsed time down.** Target: **under 10 minutes.**
    - Under 10:00 → rule 16 PASS. Record the figure.
    - Over 10:00 → FAIL. Before recording it, write down **which step ate the time** — that
      sentence is worth more than the number, because it is what a fix would target.

### D. The elder's side — tap count

17. On the phone, open the claim link you delivered in step 13 (tap it in whatever app it
    arrived in — that is how a real elder gets there).
18. Complete whatever the claim screen asks for.
19. **Now count taps.** From the first screen you see *after* the claim completes, count every
    deliberate tap until your finger is in a text box and letters are appearing.
20. **Pass: 3 taps or fewer.** Write down the actual number and the exact sequence of what you
    tapped (e.g. "1: Answer this question. 2: the text box. → typing").
21. While counting, note anything you had to **decide**: any question you had to answer, any
    option you had to pick, any dialog you had to dismiss. §17 says zero decisions are
    required. **Every decision you had to make is a finding** — write down what it asked.
22. Type a real sentence — a full one, not "test". Then find and tap Save.
23. **Pass:** the confirmation tells you, in plain words, that your family can now read it.
    Write down the exact wording it used.
24. **Count the taps from app-open to writing a second time**, now that you know the layout —
    this simulates the elder's *second* day. **Pass:** still ≤3, and ideally fewer. If it is
    higher on the second run than the first, the layout reflows between visits, which §10
    forbids — record it.

### E. The family's side

25. In each of the two Viewer windows, refresh. **Pass:** Grandma's entry appears in both
    feeds within about 30 seconds, with her name on it.
26. In one Viewer window, open the entry and ask a follow-up question.
27. On the phone, refresh Grandma's **My questions** tab. **Pass:** the follow-up appears there
    as a question she can answer, phrased as a question, not as a notification.

### F. Record and clean up

28. Open `docs/UX-AUDIT.md` and fill in the **Onboarding drill** subsection with:
    - Steward effort: the stopwatch figure from step 16.
    - Elder taps, first run: the figure from step 20, with the sequence.
    - Elder taps, second run: the figure from step 24.
    - Decisions required: the list from step 21 (or "none").
    - Confirmation copy: the wording from step 23.
    - Runner and date.
29. Set rules 16 and 17 to PASS or FAIL-→-fixed accordingly, and add a Findings row for each
    fail from steps 16, 21 and 24.
30. Stop both terminals (`Ctrl+C`) and delete the scratch data:
    `Remove-Item -Recurse -Force .\.drill-data`
31. Confirm your real dev database is untouched: start `just dev-api` and `just dev-web` and
    check that your usual demo family is still there.
