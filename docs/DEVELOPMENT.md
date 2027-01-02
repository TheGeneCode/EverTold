# Developing Evertold

For contributors and anyone running Evertold from source. Set up first:
[CONTRIBUTING.md § Development setup](../CONTRIBUTING.md#development-setup). This page holds
what that one does not: the recipe table, the test tiers, CI, the demo environment and notes on
each screen.

## Contents

- [Local environment notes](#local-environment-notes)
- [Task recipes](#task-recipes)
- [Verification tiers](#verification-tiers)
- [Continuous integration](#continuous-integration)
- [Demo environment](#demo-environment)
- [Test-state checkpoints](#test-state-checkpoints)
- [Frontend shape](#frontend-shape)
- [Production build locally](#production-build-locally)
- [Screen notes](#screen-notes)
- [Cutting a release](#cutting-a-release)
- [How Evertold was built](#how-evertold-was-built)

## Local environment notes

Day-to-day you run two terminals: `just dev-api` (FastAPI on :8010) and `just dev-web`
(Vite on :5173, proxying `/api` to the backend). Open http://localhost:5173.

`just setup` also enables the tracked git hooks in [`.githooks/`](../.githooks) by setting
`core.hooksPath` (re-run `just install-hooks` on a fresh clone). The pre-commit hook has three
stages: it auto-formats staged files with `fix-api`/`fix-web` (CI's lint jobs run
`ruff format --check` / `prettier --check` ahead of tests, so formatting drift fails the whole
run in seconds), scans the staged diff with gitleaks, and, when an untracked `.publish-denylist` exists, scans
against it. The commit-msg hook runs the same denylist scan on the
message. The pre-push hook is maintainer-only: it runs a history scanner that lives outside this
repo, and without that scanner it prints a notice and lets the push through. Installing [gitleaks](https://github.com/gitleaks/gitleaks)
(`winget install Gitleaks.Gitleaks`) is recommended but optional: without it the hook only
warns, and CI's `secrets` job scans the full history anyway.

On Windows the recipes run through Git Bash (`set windows-shell := ["sh", "-c"]`), so the
same `justfile` works on the dev machine and on the Linux NAS.

## Task recipes

| Recipe | What it does |
|---|---|
| `just` | List all recipes |
| `just setup` | Install backend and frontend dependencies, the Playwright browsers, and the git hooks. Re-run after a Playwright bump |
| `just install-hooks` | Point git at the tracked `.githooks/` dir (`core.hooksPath`): format, gitleaks, denylist scan on commit; maintainer history scan on push |
| `just secret-scan` | gitleaks over the full git history with `.gitleaks.toml` (what CI's `secrets` job runs; needs gitleaks installed) |
| `just privacy-scan` | Maintainer-only: needs an untracked `.publish-denylist`; prints SKIPPED and exits 0 otherwise |
| `just dev-api` | Run the API with auto-reload on http://localhost:8010 (claim links point at :5173, where the SPA's `/join` route lives) |
| `just dev-web` | Run the SPA dev server on http://localhost:5173 (proxies `/api` to :8010) |
| `just dev-api-lan <ip>` / `just dev-web-lan` | Same as above, but bound to `0.0.0.0` with claim links pointing at `<ip>` instead of `localhost`, so a QR code scanned from another device (testing the join flow on a phone) can actually resolve — `localhost` in a link only ever means "this device". Pass your machine's LAN IP. |
| `just test-api` | Backend tests (`pytest -x -q -n auto`, parallelized via pytest-xdist) |
| `just test-web` | Frontend unit tests (Vitest) |
| `just ci-api` | The backend gate the way CI runs it — Linux container, uv-managed CPython, 4-CPU quota (needs Docker). Reproduces CI-only failures without a push. See [Reproducing CI locally](#reproducing-ci-locally). |
| `just test-e2e` | Playwright e2e against the built app (desktop Chrome + iPhone 13) |
| `just serve-prod` | Build the SPA and serve it from FastAPI on :8010 (production shape) |
| `just lint-api` | `ruff check` + `ruff format --check` |
| `just lint-web` | ESLint + Prettier check + `svelte-check` |
| `just fix-api` | Auto-fix lint and reformat the backend |
| `just fix-web` | Reformat the frontend with Prettier |
| `just build-web` | Build the SPA to `frontend/build` |
| `just icons` | Regenerate the PWA icons from `frontend/static/icons/icon.svg` (output is committed) |
| `just migrate` | Apply Alembic migrations (`alembic upgrade head`) |
| `just revision "message"` | Create a new migration revision |
| `just rebuild-index` | Rebuild the full-text search index from `entry` (run after restoring from backup) |
| `just smoke` | Build the image, start compose, assert `/api/health` reports WAL, tear down (needs Docker) |
| `just smoke-worker` | Build the transcriber image and transcribe real audio offline (needs Docker). See [`docs/ops/TRANSCRIPTION.md`](ops/TRANSCRIPTION.md#checking-the-image). |
| `just demo` | One-command demo environment — seed, start both servers, open the browser signed in. See [Demo environment](#demo-environment). |
| `just demo-seed` | Re-seed the demo data without touching running servers |
| `just demo-resume` | Start the servers against the database that is already there — no wipe, no re-seed (use after `just ckpt-restore`) |
| `just demo-stop` | Stop the servers `just demo` started |
| `just ckpt-enable` / `just ckpt-save` / `just ckpt-restore` / `just ckpt-list` / `just ckpt-delete` / `just ckpt-show` | Named test-state snapshots. See [Test-state checkpoints](#test-state-checkpoints). |
| `just test-api-fast` | Backend tests minus the `ops` marker — `check-fast`'s backend leg |
| `just test-api-ops` | Only the `ops` tests (scripts, compose, deploy), run serially |
| `just check-fast` | Per-change gate: `lint-api` + `test-api-fast` + `lint-web` + `test-web` (~5 min, no browser) |
| `just check-e2e-smoke <specs>` | Playwright against named specs only, desktop + iPhone (e.g. `just check-e2e-smoke e2e/auth.spec.ts`) |
| `just test-matrix` | The full five-profile device matrix (audit specs on iPad, Android, small laptop, both 200% font-scale phones). Nightly in CI; run by hand for shared-layout work |
| `just test-matrix-fast` | The device matrix trimmed to the two 200% font-scale profiles — `check-full`'s device-matrix leg |
| `just check-full` | The whole gate: `check-fast` + `test-e2e` + `test-matrix-fast` + `audit` (~25 min) |
| `just check` | Alias for `just check-full` |

### Deploy helpers

Optional; see [ops/UPDATE.md](ops/UPDATE.md).

| Recipe | What it does |
|---|---|
| `just prod-up` / `just prod-rebuild` / `just prod-down` / `just prod-logs` | Bring up / rebuild / stop / tail the production (tunnel-only) stack |
| `just nas-env` | Copy the local `.env` to the NAS checkout and chmod it 600. See [`docs/ops/UPDATE.md`](ops/UPDATE.md#optional-helper-scripts-for-a-windows-pc). |
| `just nas-deploy` | Push-button deploy: sync `.env`, run the NAS updater over ssh, wait for health, report the real outcome |
| `just nas-logs` | Tail the NAS stack's logs from the dev box, without ssh'ing in by hand |

## Verification tiers

The gate comes in tiers, sized by how long a command can run where it runs:

- **`just check-fast`** (~5 minutes) — both stacks' lint and unit tests, no browser. Run it
  after every change. CI enforces a *superset*: `ci.yml` runs the unfiltered `just test-api`, so
  the `ops` tests `check-fast` skips still gate every push.
- **`just check-e2e-smoke <specs>`** — Playwright, narrowed to the specs a change touches, for
  changes a browser can break.
- **`just check-full`** (~25 minutes; `just check` is an alias) — everything, including both
  Playwright halves and the dependency audit. Run it before pushing; it must be green with zero
  warnings. Its device-matrix leg is `test-matrix-fast`, the two 200% font-scale profiles — the
  only two that have ever caught a distinct failure. The other three (`ipad`, `laptop-small`,
  `android-pixel`) are not skipped, only moved: `e2e.yml` runs the full five every night, so
  there is no reason to pay for them twice. See
  [`docs/TEST-PERFORMANCE.md`](TEST-PERFORMANCE.md) §T5 for the per-profile evidence.

`check-full` is deliberately the human's tier: automated runs cap a single command at 600
seconds, which is why the tiers exist (see
[TEST-PERFORMANCE.md](TEST-PERFORMANCE.md#t2-just-check-exceeds-implement-plans-hard-600s-command-ceiling-by-3x)).

## Continuous integration

The main workflows, in [`.github/workflows/`](../.github/workflows/):

| Workflow | Trigger | What it runs |
|---|---|---|
| `ci.yml` | Push to `main`, every pull request, manual dispatch | Backend job: `just lint-api`, `just test-api`. Frontend job: `just lint-web`, `just test-web`, `just build-web`. The two jobs run in parallel. Together those four checks are `just check-fast` plus the `ops` tests it deselects — CI runs the backend suite unfiltered. |
| `e2e.yml` | Nightly at 07:17 UTC when `main` has moved since the last green run; manual dispatch always runs | `just test-e2e` and `just test-matrix`, one runner each. Uploads the Playwright HTML report and failure traces as artifacts (7-day retention). A one-minute gate job skips the suites when HEAD already passed. The browser install is retried up to 3 times at 4 min each, capped at 15 min. |
| `worker-image.yml` | Push to `main` or pull request touching `worker/transcriber/**` or the workflow itself; manual dispatch | `just smoke-worker`: builds the transcriber image, transcribes real audio with no network, fails on any outbound attempt. |

Every step invokes a **`just` recipe**, never the underlying command — so CI and
`just check` cannot drift apart. `backend/tests/test_ci_workflow.py` enforces exactly that:
it fails if a workflow ever calls `uv run pytest`, `npm run lint`, `npx playwright test` (and
friends) directly, or names a recipe the `justfile` does not define.

### Reproducing CI locally

`just lint-api test-api` on Windows and `just lint-api test-api` on the runner are not the
same run, and the gap has cost several red builds: the runner is Linux, has four vCPUs, and
uses a **uv-managed CPython** whose bundled SQLite is a different version from the one a
Windows CPython ships. Failures that live in that gap — a thread-scheduling race that only
loses the coin-flip under contention, a POSIX path or permission assumption, a `PRAGMA`
whose behaviour changed between SQLite releases — pass locally every time and fail on push.

`just ci-api` closes it. It runs the real `lint-api` and `test-api` recipes inside
`ghcr.io/astral-sh/uv:bookworm` with the runner's interpreter and a 4-CPU quota, so `-n auto`
still starts one worker per *host* core and contends harder than the runner does. About five
minutes, no push, no queue. Two things it does **not** cover: the frontend job, and anything
that depends on the runner image itself (preinstalled tooling, GitHub-provided secrets).

Pin the interpreter or the reproducer lies: with the image's own Debian python (SQLite 3.40)
`tests/test_db_optimize.py` fails against a suite that is perfectly green in CI. That is why
the recipe passes `UV_PYTHON_PREFERENCE=only-managed`.

The Playwright suites are deliberately out of the push gate — they run for tens of minutes,
and a gate that slow gets switched off. Node is pinned once in
[`frontend/.nvmrc`](../frontend/.nvmrc), which both `actions/setup-node` and a local `nvm use`
read.

## Demo environment

`just demo` collapses the whole test-setup loop into one command:

1. Wipes and rebuilds the local database (backed up first, never deleted)
2. Applies migrations and loads the prompt reservoir
3. Seeds a full family — a Steward, two Journalers, four Viewers, entries in every
   share/trash/draft state, and a full prompt pile
4. Starts the API (`:8010`) and the Vite dev server (`:5173`), each in its own PowerShell
   window so `--reload` output stays readable. If another program holds either port, the
   command names it and stops before step 1
5. Opens the default browser already signed in as the chosen persona (Marjorie by default)

```powershell
just demo                          # seed + launch, sign in as Marjorie
just demo -Persona ruth            # sign in as a different persona
just demo -Persona steward         # sign in at the Steward login screen
just demo -Bulk 200 -NoBrowser     # add 200 filler entries for paging/search testing, skip the browser
just demo -Force                   # reset even if the existing db has no .demo-seed marker
just demo-resume                   # relaunch WITHOUT re-seeding, keeping the current database
just demo-stop                     # stop both servers
```

Every `just demo` run starts from a fresh fixture — step 1 wipes whatever was there. To come
back to a state you built by hand or restored from a checkpoint, use `just demo-resume`
(`scripts/demo.ps1 -NoSeed`): same two servers, same browser, but the database on disk is left
exactly as it is. It refuses if there is no database yet, or only an empty file with no
tables, since there would be nothing to resume.

The seeded cast:

| Persona | Role | What makes them interesting to test |
|---|---|---|
| Demo Steward | Steward + Viewer | Also reads Marjorie's journal (in her Everyone audience) — exercises the shell switcher between admin and the reading side |
| Marjorie Hale | Journaler | Daily cadence; three audiences (Everyone, Grandchildren, Just Ruth) |
| Harold Hale | Journaler | Every-3-days cadence; single default audience |
| Ruth Alvarez | Viewer | In Marjorie's default audience *and* the narrow "Just Ruth" one — sees standing plus private entries |
| Alan Hale | Viewer | Reads both journals; in Marjorie's Grandchildren audience and Harold's Family audience |
| Dana Kim | Viewer | Has a Grant on Marjorie's journal but is deliberately **not** in the default audience — the "a grant alone isn't enough" case |
| Sam Okafor | Viewer | Harold's journal only |

**Local testing only.** The Steward login is `"Demo Steward"` / `demo-password`, and every
claim link `just demo` prints is public by construction — never point the seeder at a real
instance. `--reset` (on by default) refuses to touch a database that lacks the `.demo-seed`
marker unless `--force` is passed, and always renames the old file to
`evertold.db.pre-demo-reset.<UTC time>.bak` rather than deleting it. Backups are never
overwritten or pruned, so delete old ones from the data directory yourself when you no longer
need them. The exception is a file with no tables, which the API leaves behind when it starts
before a migration: that is replaced without asking.

Each claim link is single-use — re-run `just demo` for fresh ones. One browser holds one
session, so open a second persona in a private window rather than a second tab.

For search/paging volume without restarting the servers: `just demo-seed -- --bulk 200`.

## Test-state checkpoints

A checkpoint is a verified snapshot of one whole local instance — including device sessions —
that you can freeze, break, and revert to. Unlike `just demo-seed`, a restore leaves every
signed-in device still signed in, so a test cycle never re-claims:

```powershell
just ckpt-enable                                # once: mark this instance as disposable
# ...build a family through the app...
just ckpt-save alpha-1 --note "before the invite flow"
# ...run the test that dirties everything...
just demo-stop                                  # restore needs the database closed
just ckpt-restore alpha-1                       # back to alpha-1, undoable, devices still signed in
just demo-resume                                # back into the app WITHOUT re-seeding over it
```

See [`docs/ops/CHECKPOINTS.md`](ops/CHECKPOINTS.md) for the full workflow, safety
guarantees, and schema-drift behavior. This is a testing tool, not a backup — backups are
[`docs/ops/BACKUPS.md`](ops/BACKUPS.md).

## Frontend shape

`frontend/` is a SvelteKit **static SPA** (`adapter-static` with an `index.html` fallback;
SSR and prerendering are both off in `src/routes/+layout.ts`). Elder-first design tokens
from [docs/UX-PRINCIPLES.md](UX-PRINCIPLES.md) — 18px base type, 48px touch targets,
56px primary actions — live as Tailwind v4 `@theme` variables in `src/routes/layout.css`,
so every future screen inherits them. All user-facing copy belongs in `src/lib/strings.ts`.

Hover, press and focus styling is global in the same file, so new controls need no classes for
it. A control that starts slow work sets `data-busy={flag ? '' : undefined}` and changes its
label; a loading line carries a bare `data-busy`. The words matter most: with reduced motion
there is no spinner. `src/lib/busyFeedback.test.ts` enforces this.

Unit tests run under three Vitest projects (`frontend/vite.config.ts`), and a file's name is
what routes it:

| Project | Environment | Picks up |
|---|---|---|
| `server` | node | `src/**/*.test.ts`, minus the two below — pure logic, including the template engine |
| `idb` | node + `fake-indexeddb` | `src/lib/sync/**/*.test.ts` — the mirror and outbox |
| `client` | jsdom | `src/**/*.svelte.test.ts` — anything that mounts a component |

`just test-web` runs all three.

**The template engine exists in both stacks.** `src/lib/prompts/` is a literal translation of
`backend/src/evertold/prompts/`, so the question composer can preview a personalized question
with no connection. One golden fixture, `shared/template-cases.json`, is executed by both
sides — `template.conformance.test.ts` here and `tests/test_template_conformance.py` there.
When the grammar changes, edit the fixture first and make both suites pass; never "fix" one
engine to agree with the other.

## Production build locally

In production FastAPI serves the built SPA itself (see
[ops/DEPLOY.md](ARCHITECTURE.md#deployment--ops)). To run that shape locally:

```sh
just serve-prod     # builds the SPA, then serves everything from http://localhost:8010
just test-e2e       # Playwright drives that same server, desktop + iPhone viewports
```

A blank `EVERTOLD_STATIC_DIR`, or one that isn't a directory, is refused: the app logs an
error and serves the API only rather than exposing its working directory.

## Screen notes

Implementation notes per screen, for contributors. The user-facing version is
[USER-GUIDE.md](USER-GUIDE.md).

### Steward screens

The Steward does everything from the browser; no one else sees these pages.

| Route | What it is for |
|---|---|
| `/setup` | First run only. Asks for the setup code (from `docker compose logs app`), names the Steward and sets their password, then signs them in. Once an instance is set up this route is gone — `/` sends a signed-out visitor to `/login`. |
| `/login` | Steward password sign-in. The only login screen in the product. |
| `/join` | Where a claim link lands. Never redirected away from, in any auth state. |
| `/admin` | Everyone in the family: role, journal, device count, link state. Add a Journaler or a Viewer from here. Removed people are tucked in a "People you took out" disclosure at the foot of the page. |
| `/admin/people/[id]` | One person: issue or re-issue their link, see or revoke their devices, and take them out of the family (or put them back if already removed). |
| `/admin/audiences` | Groups, and who sees new stories by default. |
| `/admin/journals/[id]/prompts` | One journal's questions and cadence: the whole pile in every state, a box to add your own, up/down and Retire on the ones the family wrote, and how often to ask. Reached from that person's page. |
| `/admin/journals/[id]/facts` | One journal's life details, and the inbox for a Viewer's suggestions. Confirm or Decline a suggestion; add, change, or remove the confirmed ones. Also reached from that person's page. |
| `/admin/journals/[id]/export` | Download one journal's archive, with the optional year-range/era filter. Reached from that journaler's row on `/admin`. |
| `/admin/import` | Upload an archive, review the plan (counts, conflicts, one row per archive person), then apply it. |
| `/admin/install` | How to put Evertold on the elder's phone, per platform. Written as instructions to give, not to follow. |

**Life details and suggestions.** A journal's life facts — birth year, hometown, spouse,
siblings, children — are what every personalized question is built from, so the panel groups
them exactly the way the engine addresses them: the two single-holder roles (`self`,
`hometown`) first, then one section per relation. A Viewer's proposal arrives as a
**suggestion** and sits in its own section at the top, doing nothing: it is excluded from
every render until a Steward confirms it. Declining is a soft delete into the same 30-day
trash as everything else, and the screen says so before the tap. Removing a confirmed fact
takes two taps with the consequence spelled out in between, because this writes into somebody
else's journal.

**Writing a question that fills itself in.** Both question boxes (the Steward's above and the
Journaler's `/questions`) share one composer. Chips above the box insert a variable in the
writer's words — "their name", "where they grew up", "for each of their brothers and
sisters…" — and a preview underneath shows the *finished* question as it types, so nobody has
to picture what `{hometown}` will turn into. A collection chip is hidden, not disabled, when
the journal has nobody in that group. Type a `{each …}` template and the preview lists every
concrete question and the button names the count ("Add all 4 questions"), so four questions
are never queued by someone who believed they were adding one. The preview is computed
locally and needs no connection; **queueing** a fan-out does, and the button says so plainly
while offline rather than failing after the tap.

**Handing over a link.** Create the person on `/admin`; the next screen shows their claim
URL and a QR code **once**. Copy it, or let them scan it. There is no way to see it again —
if it is lost, re-issue, which invalidates the previous one. With email configured
([CONFIGURATION.md § Email](CONFIGURATION.md#email)) the link can also be emailed; without it,
links are delivered by hand (text, chat, or a phone held up to a QR code).

**Revoking a device.** Open `/admin/people/[id]`, find the device row, and revoke it. The
effect is immediate: the next thing that device does lands it on `/login`, which — since
only a Steward has a password — means it is simply out. Getting back in takes a new link.

**Groups** (`Audience` in the code; the screens say "group") decide who can read new
stories. Each group holds people who already have access to that journal, and one group per
journal is the **standing default**: the group a story reaches when it is published without
choosing anyone. A journal with no default is a real state, and the screen says so plainly —
until a default is chosen, published stories stay visible to the Journaler alone. Groups can
be renamed and re-membered but never deleted; see the note under
[Steward admin API](API.md#steward-admin).

### Journaler screens

The Journaler lives inside the `(journaler)` route group — one shared shell (word-labelled
bottom tab bar, a settings sheet, and the "Need help? Call ⟨Steward⟩" footer from
[`/api/auth/help-contact`](API.md#accounts-and-sessions)) that every writing screen inherits. A
signed-in person who lands on `/` is routed by `decideLandingRoute`: a Steward to `/admin`,
someone who writes a journal to `/home`, someone who can read a journal they do not write to
`/feed`, and a person with neither — created but not yet given anything to see — is left on
`/`. That decision is re-made whenever someone arrives at `/`, not only on first load —
claiming a link ends there, and at first load the claimer was still signed out.

| Route | What it is for |
|---|---|
| `/home` | The Journaler's landing screen: a greeting, today's question with one tap to answer it, and one big "Write something" action. With no connection the greeting is dropped rather than the screen — the question card and the writing action still work. |
| `/write` | The editor. Resumes the most recently worked-on unfinished story, if there is one, with a dismissible banner explaining why; `/write?new=1` always opens a blank story instead. `?prompt=<id>` opens (or resumes) it as the answer to that question, which is shown above the title and links the entry to it. |
| `/entries/[id]/edit` | The same editor, opened on a story already written. |
| `/questions` | My questions: everything still waiting to be asked, where each came from, and a box to write your own. Read straight from the local mirror — questions *and* life facts — so the list, the variable chips, and the live preview all work offline. |
| `/journal` | My Journal: every story newest-written first, each with its badge. `?view=trash` shows the trash instead. |
| `/entries/[id]` | One story, read as written — paragraph breaks intact — with the way to change it, and, well away from it, the way to move it to the trash. |
| `/about` | About you: five gentle questions about the writer's own life, one card at a time, and a read-back of what is already known. Reached from the settings sheet, not the tab bar. Fully offline — answers go to the mirror and the outbox before any network call. |
| `/export` | Download my journal: one primary action, plus an optional year-range/era filter. Reached from the settings sheet. |

**About you.** The questions that get asked are only as good as what the app knows, so the
writer can fill that in themselves: *When were you born? Where did you grow up? Who did you
marry? Who are your brothers and sisters? Who are your children?* One question is on screen at
a time with Back and Next, siblings and children grow by "Add another", and progress reads
"Question 2 of 5" rather than a bar. Every card is skippable — a missing fact is the case the
template engine was built to degrade through — and nothing is ever removed from here: taking
somebody out of the journal is the Steward's action, with a confirm step. Answers autosave on
blur and on Next, so there is no Save button and no unsaved-changes dialog. It lives in the
settings sheet rather than as a fifth bottom tab: the tab bar is the elder's whole map of the
app, and this is somewhere they visit once, not somewhere they live.

**Larger text.** The settings sheet holds a Normal/Larger text-size toggle. The choice is
stored in `localStorage` (never server-side — it belongs to the device someone reads on) and
applied by toggling one `data-text-size="xl"` attribute on `<html>`, which rescales the whole
rem-based type scale. It takes effect instantly and survives a reload with no network round
trip. The sheet is also the only way into the trash.

**Writing and autosave.** There is no Save button and no unsaved-changes dialog, anywhere.
Typing starts a short quiet period; when it elapses the story is written to the server, and a
small chip says "Saving…" and then "Saved". It also saves when a field loses focus, when the
screen is navigated away from, and when the app is switched away from on a phone. The story is
mirrored to `localStorage` **before** each request goes out, so a save that never lands is
recovered on the next load rather than lost. A failed save says so quietly and keeps trying —
it never interrupts with a dialog. The first keystroke (not opening the screen) is what creates
the story, so opening a genuinely blank `/write` and backing out leaves nothing behind. Coming
back to `/write` while a draft is unfinished resumes it instead of starting another one — the
"Start a new story instead" link stays on screen for as long as a draft is resumed, so Write
can still mean a blank page even after the banner explaining the resume has been dismissed for
good.

**When did this happen?** A memory rarely comes with a date attached, so the editor asks in
five ways and accepts any of them: *I'm not sure* (the default), a particular day, a year,
between two years, or a time in my life. The last one offers decade shortcuts today and real
life stages once birth year is known in a later phase. Two years entered backwards are simply
swapped. Nothing here can ever block a save.

**Saving and who can read it.** "Save" publishes the story to whoever the journal's standing
group is, and says so in plain words: *"Saved. Your family can read this."* One control under
that message flips it — *Keep this private* / *Let my family read this* — and a second, quieter
link opens the full picker (everyone, only me, or only the people I pick). Picking nobody is
never saved as "shared with nobody": it falls back to private and says why.

**Nothing is ever deleted.** A story is moved to the trash from its read view, deliberately far
from the button that opens it for editing, and with no confirmation dialog — the trash *is* the
undo, and it holds for 30 days. Restoring returns the story byte-for-byte.

**The question loop.** Home shows one question at a time — never a list to get through — with
*Answer it* as the primary action and *Skip*, *Save for later*, and *A different question,
please* under it. Answering opens the editor with the question above the title and links the
resulting story to it; the server marks the question answered in the same transaction as the
story is created, so a question is never asked twice because a network call was lost. Whatever
is still waiting lives on `/questions`, where each one says whether it came from the questions
library or from the family, and where the writer can add their own. That composer writes
through the same offline outbox everything else does — a question written on a train is on the
list immediately and reaches the server later. Drawing from the reservoir is server-only (the
rotation is a server decision, and the client has no reservoir); questions themselves sync to
the Journaler like entries do, which is what makes `/questions` work with no connection.

**Curating the questions (Steward).** The elder never manages their own pile. A Steward opens
that person's page → *Questions & cadence*, where they see everything in every state, add
questions of their own, move the family's questions up and down, retire one to the 30-day
trash (two taps, with the consequence spelled out in between), and set how often to ask. Their
writes go by admin REST rather than the sync outbox: the outbox pushes as whoever is signed in,
and the sync push path is journaler-only by design, so a Steward writing into someone else's
journal has to travel a route that has already proved they are the Steward.

**Proving all of it.** `.svelte` components have no unit harness in this project, so the
guarantees that only exist in a browser are covered by Playwright across both a desktop and an
iPhone viewport: autosave surviving a reload, navigating away mid-sentence without a prompt and
without losing text, publish and the private override committing server-side, and trash →
restore returning an identical body. `frontend/e2e/a11y.spec.ts` runs axe-core over ten screen
states and fails on any serious or critical violation, and checks the two rules axe cannot —
every bottom tab at least 48px tall, and the editor's type at least 16px so iOS Safari does not
zoom the viewport when the writer taps into it.

### Viewer screens

The family reads inside the `(viewer)` route group. It binds to exactly the same elder-first
rules as the Journaler's shell — siblings and spouses are often elderly too — so it is the same
shape: word-labelled bottom tabs, ≥48px targets, the same "Need help? Call ⟨Steward⟩" footer,
and the same Larger-text preference.

| Route | What it is for |
|---|---|
| `/feed` | Home: what the family has written, newest first, as sentences ("Mary wrote: The wedding") rather than rows. Unread ones carry a **New** chip and the heading carries the count. |
| `/journals/[id]` | One person's journal end to end, each story with its memory date. |
| `/read/[id]` | One story, read as written — paragraph breaks intact — with the question that sparked it as quiet context above the title. Its one action is asking a follow-up, in place: tap **Ask ⟨name⟩ about this**, type, Send — no navigation. Also carries the print keepsake's Print/Save-as-file actions (see [The print keepsake](#print-keepsake)). |
| `/ask` | Ask a question, free-standing or about one story (`?about=<entry id>`), above **Questions you have asked** — each with what became of it, and a link to the answer when there is one to read. |

Every screen in the group carries the **What is new** bell in its header: the questions this
person asked that have since been answered *and are still readable by them*. It is online-only
and uncached on purpose — a notification is a claim that something is readable right now, and
the server re-checks that on every call, so caching it would be caching a permission decision.
With no signal it renders as a bell with no badge: never a zero (which would be a claim) and
never an error (which would be a dialog about something nobody can act on).

**An answer the asker may not read is never mentioned to them.** The mirror knows a question's
state; only the server knows whether the answering entry is readable, so an answered question
with no server-resolved answer renders as answered *with nothing to open* — no title, no link,
no hint that an entry exists. The same shape covers three cases at once: offline, an answer
written privately, and access revoked after the fact.

**Every read comes from the mirror, never from a feed endpoint.** `/api/sync/pull` already
delivers exactly the entries a Viewer may see, so Home is a Dexie query plus a sort — which
means offline is the same code path rather than a degraded mode, and there is exactly one
visibility predicate in the product and it lives on the server. A Viewer's own journal, if they
also write one, is left out of the feed: a line telling somebody what *they* wrote last Tuesday
is noise.

**"New" is one number, not a list.** `rev` is a single monotonic server counter, so a watermark
of "everything at or below this rev has been seen" answers the whole question. It is stored per
device in the mirror's `meta` table and survives a mirror wipe — a re-pull rebuilds the entries,
and re-announcing three months of family writing as new would be worse than useless.

**Whose journal.** A Viewer who reads two journals gets a labelled switcher in the header and
the Journal tab follows it; a Viewer who reads one gets no control at all, because a picker with
one option is still something to think about. The choice is remembered on the device so the tab
does not rename itself between visits.

**Settings in the Viewer shell.** Viewers now reach the same `SettingsSheet` component as
Journalers: a gear icon in the header opens the sheet where a Viewer sets their email address
and toggles nudge/digest/answered-notice/asked-notice delivery — the only place a Viewer touches
their own preferences. The same component means Viewers inherit the Larger-text toggle and the
design, so it is one familiar place whatever they write or read.

### Installing (PWA)

Evertold is installable, and on an elder's phone it is meant to be installed rather than
bookmarked. A Home-Screen launch gets its own, far more durable storage counter — iOS clears
ordinary browser storage after about a week of not visiting, and the outbox holds writes the
server has never seen. `/admin/install` is the Steward-facing walkthrough, including the iOS
Add-to-Home-Screen steps Safari gives no API for; it is part of onboarding, not a nice-to-have.

| Piece | Where |
|---|---|
| Web manifest | `frontend/static/manifest.webmanifest` (linked from `src/app.html`) |
| Icons | `frontend/static/icons/` — 192, 512, 512 maskable, plus `apple-touch-icon.png` (iOS ignores the manifest and uses that one). Regenerate with `just icons` |
| Service worker | `frontend/src/service-worker.ts` — SvelteKit registers it automatically |
| Storage persistence | `frontend/src/lib/pwa/storage.ts` — best-effort `navigator.storage.persist()`, never surfaced |
| Update flow | `frontend/src/lib/pwa/update.ts` |

**Caching is two rules.** The shell and Vite's content-hashed build output are precached and
served cache-first under a version-scoped cache name, so staleness is impossible. `/api/*` is
network-first with **no cache fallback at all** — the Dexie mirror is the offline data store,
and a second cached copy of API responses would be a competing source of truth the sync
protocol knows nothing about. A navigation that misses the cache while offline is answered
with the cached shell, which is exactly what the backend's SPA fallback would have said.

**Updates never interrupt writing.** A new service worker never calls `skipWaiting()` on its
own. It waits until the outbox is empty *and* the page is hidden, then the page tells it to
activate — so a new version lands between sessions. There is deliberately no "a new version is
available, reload?" prompt: an elder has no basis on which to answer that question.

### Print keepsake

Every reading screen — the Journaler's own and a Viewer's — carries two actions below the
story: **Print this memory** (`window.print()`) and **Save this memory as a file** (the
single-entry export above). A `@media print` stylesheet (`frontend/src/routes/layout.css`)
hides everything but the memory itself — the tab bar, the header, and both of those buttons —
and sets the story in a serif, generously-sized typeface with the question that sparked it (if
any) and the memory date as quiet context above the body. Nothing about it needs a server round
trip beyond the one that already loaded the story.

## Cutting a release

1. Bump `__version__` in `backend/src/evertold/__init__.py` (the single source; `/api/health`
   and `/api/about` report it). Then bump the frontend to match:
   `cd frontend && npm version <version> --no-git-tag-version` (updates `package.json` and
   `package-lock.json`; `test_release_metadata.py` fails CI if the two versions differ).
2. Move the `## [Unreleased]` items in `CHANGELOG.md` under `## [<version>] - <date>`.
3. Commit `chore(release): <version>`, merge to `main`, then `git tag v<version>` on that commit
   and `git push origin v<version>`. A pushed `v*` tag is permanent: a repository ruleset refuses
   to move or delete it, so one version always means one commit. If a release fails because of
   something in the code, fix it and release the next patch version.
4. The `Release image` workflow (`.github/workflows/release-image.yml`) builds amd64 and arm64
   and pushes `ghcr.io/thegenecode/evertold:<version>` and, unless the tag contains `-`
   (a pre-release), `latest`. It fails before building if the tag differs from `__version__`
   or from the `frontend/package.json` version. The `latest` image tag moves on every
   non-pre-release tag regardless of `stable`, so image installs should pin `<version>` (the
   docs already tell them to).
5. Create the GitHub release for the tag.
6. First publish only: on GitHub, Packages > `evertold` > Package settings > visibility
   **Public**. A new GHCR package starts private, and anonymous pulls fail until it is public.
7. Promote to `stable` when the release has proven itself on `main` (there is no fixed soak
   time, and not every release gets promoted):
   `git push origin v<version>^{commit}:refs/heads/stable`. Git refuses this unless it is a
   fast-forward, which is what you want. Never move `stable` backwards: installs that follow
   it would rebuild older code against a database already migrated forward.

A pull request that touches `Dockerfile`, `.dockerignore`, either lockfile,
`scripts/entrypoint.sh` or the workflow runs the same two-platform build without pushing.

## How Evertold was built

Evertold was built in thirteen phases, from an empty repo to a deployed, backed-up family
instance. Each phase was a prompt file in `plans/mvp/` (now archived), planned with `/plan-feature`, built with
`/implement-plan`, then archived to [`plans/complete/mvp/`](../plans/complete/mvp/README.md).
The MVP milestone (grandma writes, family reads) landed at phase 8. `plans/` is internal build
history, not user documentation.

