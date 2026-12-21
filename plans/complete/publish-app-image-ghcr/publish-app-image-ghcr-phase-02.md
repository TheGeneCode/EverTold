# Plan: Pull-first runbooks for the published app image

## Notes for future plans
- `.env` values in deploy scripts are read only through `dotenv_value <file> <NAME>` in `scripts/lib/dotenv.sh` (sourced next to the script, never from the clone being described). Reason: one reader, so every script agrees on what a line means.
- Tests that run a *copy* of `nas-update.sh` / `prod-compose-args.sh` must copy `scripts/lib/` too (`DOTENV_LIB` in `test_nas_scripts_functional.py`). Reason: both scripts source the lib.
- `test_prod_sidecar_images_are_digest_pinned` skips image values starting with `${EVERTOLD_IMAGE`. Reason: that line is the app's own image (a local build name or a release the Steward picks), not a sidecar. A doc example that pins a digest is optional, not enforced.
- `test_every_third_party_action_is_pinned_to_a_commit_sha` now covers every workflow, so any new `uses:` must be `owner/repo@<40-hex>` plus a `# vX.Y.Z` comment.
- The `nas-update.sh` guard aborts when `EVERTOLD_IMAGE` is set, either exported or in `.env`, so the runbooks must give image installs a manual update path.

## Phase Context
Phase 2 of 2. Phase 1 added the `Release image` workflow (`.github/workflows/release-image.yml`),
the `EVERTOLD_IMAGE` compose knob (`image: ${EVERTOLD_IMAGE:-evertold-app}` beside `build: .` in
`docker-compose.yml`), the `.env.example` / `docs/CONFIGURATION.md` entries, the
`scripts/nas-update.sh` guard (it refuses to run while `EVERTOLD_IMAGE` is set), and
`docs/DEVELOPMENT.md` § Cutting a release. This phase rewrites the Steward-facing docs so a real
install pulls a pinned release by default. Strategy:
`plans/publish-app-image-ghcr/strategy-publish-app-image-ghcr.md`.
Run after `publish-app-image-ghcr-phase-01.md` is complete and green **and** after a human has
pushed a `v*` tag and made the GHCR package public (strategy § End-to-End Verification steps 3-5).
Sized for one `/implement-plan` session. If interrupted, re-run `/implement-plan <this file>`; it
resumes from its checkpoint.

## Context
The mechanism exists, but every runbook still says `up -d --build`. Stewards on a small NAS should
pull a release instead: faster, no toolchain, and an update becomes "change one version number".
Building from source stays fully supported and documented, as a labelled breakout.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| First boot command | `docs/ops/DEPLOY.md` § 6 (lines ~247-300; `up -d --build` at ~252 and ~265) |
| Clone + `$EVERTOLD_HOME` tree | `docs/ops/DEPLOY.md` § 2 (lines ~39-63) |
| `.env` walkthrough | `docs/ops/DEPLOY.md` § 5 (from ~174) |
| Keep it updated | `docs/ops/DEPLOY.md` § 9 (~333) |
| Synology notes | `docs/ops/DEPLOY.md` § On a Synology NAS (~353) |
| Update routes table, by-hand steps, rollback, disk cleanup | `docs/ops/UPDATE.md` (§ The ways an update happens ~14, § By hand ~22, § Rolling back ~56, § Forcing a rebuild ~76, § Disk cleanup ~112, § Automatic updates ~130) |
| Quickstart start step (smoke-tested) | `docs/QUICKSTART.md` § 3 (~41) and the `<!-- quickstart-env:start/end -->` block, which `scripts/quickstart-smoke.sh` parses: **do not edit inside it** |
| README quickstart | `README.md` § Quickstart (~60-96) |
| Transcriber turn-on | `docs/ops/TRANSCRIPTION.md` § Turning it on (~35-41) |
| Deploy architecture bullet | `docs/ARCHITECTURE.md` (~650-672, the "One container serves everything" bullet) |
| Changelog | `CHANGELOG.md` `## [Unreleased]` → `### Added` |
| Public-docs style | generic (no maintainer hosts or paths); plain main path; edge cases in labelled breakouts |

## Approach
Main path everywhere a real install is described: clone, `git checkout v<version>`, set
`EVERTOLD_IMAGE=ghcr.io/thegenecode/evertold:<version>`, `up -d` (no `--build`). One version
number picks both the compose files and the image, so they cannot drift apart. Never hard-code a
release number in prose that will go stale: write `<version>` and point at the project's Releases
page. Building it yourself becomes a short breakout ("Building the image yourself instead") in
DEPLOY and UPDATE. It is also the only route the scheduled updater supports, so the UPDATE routes
table says so. The quickstart keeps building as its main path (it is proven per PR by
`just quickstart-smoke`) and gains a "skip the build" breakout. Rejected: `latest` in docs (silent
drift between compose files and image), and switching the quickstart main path (it would stop
testing the PR's code).

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — DEPLOY.md: pull a pinned release
**Model:** sonnet — prose edits with exact commands; link checker guards anchors.

`docs/ops/DEPLOY.md`:
1. § 2: after the `git clone … && cd` block, add a step putting the clone on the newest release:
   ```bash
   git checkout v<version>
   ```
   Add one sentence: `<version>` is the newest release on the project's GitHub Releases page
   (e.g. `1.2.0`); the same number goes in `.env` in step 5. Update the tree comment for
   `.deployed_commit` to "(scheduled updater only) which commit the running images were built from".
2. § 5: after the existing `EVERTOLD_INGRESS / PUBLIC_BASE_URL / COOKIE_SECURE` block, add:
   ```
   EVERTOLD_IMAGE=ghcr.io/thegenecode/evertold:<version>
   ```
   with a sentence: the same version as the tag you checked out. It runs the published image (amd64 and
   arm64) instead of building on this machine.
3. § 6 First boot: the main command becomes
   `docker compose $(bash scripts/prod-compose-args.sh) up -d` (shorthand: `just prod-up`). The
   first run downloads the image. Keep the "What `$(bash scripts/prod-compose-args.sh)` does"
   paragraph, and change its expanded example to the same command without `--build`. Then add a
   labelled breakout (blockquote or `###` subsection, matching how the page labels other
   breakouts) titled **Building the image yourself instead**: leave `EVERTOLD_IMAGE` blank and run
   `docker compose $(bash scripts/prod-compose-args.sh) up -d --build` (`just prod-rebuild`). That
   takes several minutes and needs no registry access. It is the route the optional scheduled
   updater uses (UPDATE.md).
4. § 9: replace the paragraph with: updating is UPDATE.md. By hand, it means changing the version
   in two places (the tag you check out, and `EVERTOLD_IMAGE`). An optional schedule exists for
   installs that build from git.
5. § On a Synology NAS: add a bullet that the published image avoids building on the NAS, which
   takes many minutes on the small CPUs most models have.

### Step 2 — UPDATE.md: by hand on a published image, build breakout, rollback
**Model:** sonnet — prose edits; must stay consistent with the phase-1 updater guard.

`docs/ops/UPDATE.md`:
1. § The ways an update happens table: "By hand (the default)" row: "Change the version, then
   `up -d`" (any time, and always for troubleshooting or a rollback). "Scheduled (optional)" row:
   add "Only for installs that build from git (`EVERTOLD_IMAGE` blank); it refuses to run while
   `EVERTOLD_IMAGE` is set."
2. § By hand, numbered steps rewritten (keep step 1 backups check and steps 4-6 watch/verify
   unchanged in substance):
   2. **Get the new version**: `cd "$EVERTOLD_HOME/repo" && git fetch --tags && git checkout v<new-version>`.
   3. **Point at it**: in `.env`, change `EVERTOLD_IMAGE` to `ghcr.io/thegenecode/evertold:<new-version>`.
   4. **Update**: `docker compose $(bash scripts/prod-compose-args.sh) up -d` (shorthand: `just prod-up`).
      Compose downloads the new version because it does not have it yet. Migrations run
      automatically inside the container and are gated.
   Then a labelled breakout **If you build the image yourself** (`EVERTOLD_IMAGE` blank): step 2
   is `git pull --ff-only` on your deploy branch, step 3 is skipped, step 4 is
   `… up -d --build` (`just prod-rebuild`).
   Add one line under the steps: for a stricter pin, `EVERTOLD_IMAGE` also accepts a digest,
   `ghcr.io/thegenecode/evertold:<version>@sha256:<digest>`, shown by
   `docker buildx imagetools inspect ghcr.io/thegenecode/evertold:<version>`.
3. § Rolling back: lead with the published-image route: `git checkout v<previous-version>`, set
   `EVERTOLD_IMAGE` back to that version, `up -d` (the old image is usually still on disk, so
   nothing downloads). Keep the existing schema/pre-migration restore paragraph and the
   detached-HEAD note. Reword "rebuild as in step 3" to "as in step 4 of *If you build the image
   yourself*" for the build route.
4. § Forcing a rebuild: add one sentence at the top: applies only when you build the image
   yourself.
5. § Disk cleanup: add one sentence: on a published image, each update leaves the previous version's image
   behind; `docker image prune -a -f --filter "until=720h"` removes unused images older than 30 days (whole
   Docker host). Keep the last version until the new one has run for a while, since it is the
   rollback.
6. § Automatic updates (optional): first paragraph gains: the scheduled updater follows a git
   branch and builds it, so it is for installs with `EVERTOLD_IMAGE` blank. With it set, every run
   stops with `EVERTOLD_IMAGE is set …` in `update.log` and a failed `deploy-status.json`.
   Remove the schedule, or blank the variable.

### Step 3 — Quickstart, README, Transcription breakouts
**Model:** sonnet — small prose edits around a smoke-tested block.

1. `docs/QUICKSTART.md` § 3 Start it: keep `docker compose up -d --build` and "The first build
   takes several minutes." exactly as they are (the smoke runs `docker compose up -d --build`).
   After them add a labelled breakout **Skip the build**: run `git checkout v<version>` (newest
   on the Releases page), add `EVERTOLD_IMAGE=ghcr.io/thegenecode/evertold:<version>` to `.env`,
   and run `docker compose up -d` instead. That downloads the published image rather than
   building it. Do not touch the `quickstart-env` marker block. Update the "**Time:**" line only
   if it still reads true; it says "The first build takes several of them", so append
   "(less if you skip the build, step 3)".
2. `README.md` § Quickstart: after the `docker compose up -d --build` / `logs` code block, add one
   sentence: to download a published release instead of building, see "Skip the build" in
   docs/QUICKSTART.md (link with the anchor the link checker accepts for that heading or breakout).
3. `docs/ops/TRANSCRIPTION.md` § Turning it on, step 3: add a sentence that the transcriber is
   not published, so it always builds on your machine. On an install that runs a published app
   image, build only it and then start it:
   `docker compose $(bash scripts/prod-compose-args.sh) build transcriber`, then
   `docker compose $(bash scripts/prod-compose-args.sh) up -d`. Reason, as a short clause:
   `up --build` would also rebuild the app from the checkout.

### Step 4 — ARCHITECTURE and CHANGELOG
**Model:** sonnet — two short records.

1. `docs/ARCHITECTURE.md`, the "One container serves everything" bullet (~line 656): append:
   release tags (`v*`) publish this image for amd64 and arm64 to
   `ghcr.io/thegenecode/evertold` (`.github/workflows/release-image.yml`). Compose runs it when
   `EVERTOLD_IMAGE` names a version, and builds from the checkout when that is blank. The default
   image name is the local build's, so a host that builds from git can never be swapped onto a
   release by a stray pull.
2. `CHANGELOG.md` `## [Unreleased]` → `### Added`: one entry in the file's voice: each release
   now publishes the app image to `ghcr.io/thegenecode/evertold` (amd64 and arm64). Set
   `EVERTOLD_IMAGE` to run it instead of building on your server (docs/ops/DEPLOY.md). Building
   from source still works, and the scheduled updater still uses it.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `backend/tests/test_check_links.py` (existing, in `check-fast`) | edited docs | every relative link and anchor resolves (README → QUICKSTART breakout anchor, DEPLOY ↔ UPDATE anchors) |
| `backend/tests/test_config_docs.py` (existing) | — | unchanged: `EVERTOLD_IMAGE` documented once in CONFIGURATION.md (phase 1) |
| `just quickstart-smoke` (existing, CI `Compose smoke`) | QUICKSTART edited outside the marker block | still extracts the same two `.env` lines and passes with `up -d --build` |
| Doc consistency check (manual, in-session) | `grep -n -- "--build" README.md docs/QUICKSTART.md docs/ops/*.md` | every remaining `--build` is inside a build-it-yourself breakout, the quickstart main path, the scheduled-updater text, OPS-CHECKS' dev-shaped local test, or TRANSCRIPTION's dev line |

## Verification
- `just check-fast`: lint + unit tests (includes the link checker via `test_check_links.py`).
- `just lint-docs`: prints the link checker's readable report if `test_check_links.py` fails.
- Smoke (intent): follow the new DEPLOY § 2/5/6 commands as written against a scratch clone with the real published version. `docker compose $(bash scripts/prod-compose-args.sh) config --services` lists the stack, and the `app` image resolves to `ghcr.io/thegenecode/evertold:<version>` (check with `docker compose … config --images`, never a full `config` dump, which prints secrets). The PR's `Compose smoke` CI run proves the quickstart main path is still intact.
