# Strategy: Publish the app image to GHCR on release tags (GitHub issue #6)
**Verify:** `just check-fast`
**Queue:** not fit (a human must push a release tag and make the GHCR package public between phase 1 and phase 2; phase 1 changes a workflow and deploy scripts that `check-fast` does not exercise, since the `ops` tests are deselected there); run each phase with /implement-plan

## Before queueing

Nothing before phase 1. Between the phases (human only, see End-to-End Verification):
merge phase 1, bump `__version__`, push a `v*` tag, confirm the image, make the package public.

## Overview

Today every install builds the app image itself (`docker compose up -d --build`), which is slow
on a small NAS and needs the whole Node + uv toolchain to work there. Phase 1 adds the mechanism:
a `Release image` workflow that builds `linux/amd64` + `linux/arm64` and pushes
`ghcr.io/thegenecode/evertold:<version>` (+ `latest` for non-pre-release tags) when a `v*` tag is
pushed, plus an opt-in `EVERTOLD_IMAGE` compose knob, and a guard so the git-building scheduled
updater cannot run against an install that is set to a published image. Phase 2 switches the
deploy and update runbooks to pull a pinned release as their main path, keeps building it yourself
as a labelled breakout, and adds a "skip the build" breakout to the quickstart. Phased because the
docs must not tell Stewards to pull an image that has never been published. A human release sits
between the two.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Image selection | `image: ${EVERTOLD_IMAGE:-evertold-app}` beside `build: .` in `docker-compose.yml` | Unset keeps today's exact image name (`evertold-app`, Compose's own default for project `evertold`, service `app`), so dev, CI, smoke scripts, the restore drill and the maintainer's NAS do not change. The default must **never** be the registry name: a host that builds `main` and later runs `docker compose pull` would silently swap its build for an older release whose code predates the live schema. |
| Update trigger on the pull path | A pinned version tag in `EVERTOLD_IMAGE`; `up -d` pulls it because the default `pull_policy: missing` pulls a tag that is not present locally | Changing the version is the whole update. No `latest` drift, compose files and image chosen together by tag. Confirmed in Compose source (`mustPull`, default branch "pull if missing"). |
| Fallback when no image is published under the default name | Compose ignores a failed pull for a buildable service and builds (`pullRequiredImages`: "image can be built, so we can ignore pull failure") | A fresh `docker compose up -d` without `--build` still works exactly as before. |
| arm64 | Build both platforms in one job under QEMU | Both base images are pinned by multi-arch index digests that include `linux/arm64` (checked with `docker buildx imagetools inspect`). Many small NAS models and Pis are arm64. Release-only plus path-filtered PRs, so the emulation cost is rare. Native arm runners plus a manifest merge are faster but add a second job and a merge step. Deferred. |
| PR-time build | Same workflow on `pull_request` for `Dockerfile`, `.dockerignore`, both lockfiles, `scripts/entrypoint.sh` and the workflow itself, with push disabled | arm64 is built nowhere else. An npm lockfile written on Windows can miss linux-arm64 optional binaries, and a uv bump can drop an aarch64 wheel. Better to find out on the PR than on release day. |
| Build cache | None | A release image is built from scratch, so nothing a PR run wrote into the Actions cache can end up inside a published image. |
| Watchtower | Keep `com.centurylinklabs.watchtower.enable: 'false'` | An update stays a deliberate Steward step (backups checked first, docs/ops/UPDATE.md), even now that the image is pullable. |
| Scheduled updater | `scripts/nas-update.sh` refuses to run while `EVERTOLD_IMAGE` is set | It deploys by `up -d --build`. With the knob set it would tag a `main` build with a release's name, and a later pull would downgrade it. |
| Quickstart main path | Stays build-from-checkout. Pulling is a breakout. | `scripts/quickstart-smoke.sh` follows `docs/QUICKSTART.md` literally against the working tree, so the trial path stays proven per PR. A pull path would test the last release instead. |

## Architecture Overview

```
.github/workflows/
  release-image.yml          NEW   build amd64+arm64; push to GHCR on v* tags only
  dependabot-auto-merge.yml  EDIT  `workflows:` gains "Release image"
docker-compose.yml           EDIT  app: image: ${EVERTOLD_IMAGE:-evertold-app}
.env.example                 EDIT  EVERTOLD_IMAGE= (Production section)
scripts/
  lib/dotenv.sh              NEW   dotenv_value <file> <NAME> (moved out of prod-compose-args.sh)
  prod-compose-args.sh       EDIT  sources lib/dotenv.sh
  nas-update.sh              EDIT  refuses to run while EVERTOLD_IMAGE is set
docs/
  CONFIGURATION.md           EDIT  EVERTOLD_IMAGE row (phase 1)
  DEVELOPMENT.md             EDIT  "Cutting a release" section (phase 1)
  ops/DEPLOY.md, ops/UPDATE.md, QUICKSTART.md, ops/TRANSCRIPTION.md, ARCHITECTURE.md  (phase 2)
README.md, CHANGELOG.md      EDIT  (phase 2)
backend/tests/
  test_ci_workflow.py, test_ops_compose.py, test_nas_scripts_functional.py  EDIT (phase 1)
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `.github/workflows/worker-image.yml` | Workflow header-comment style, `permissions`, `concurrency`, SHA-pinned `actions/checkout`, path filters on push + PR |
| `scripts/prod-compose-args.sh` `env_file_value` | The `.env` reader (sed, never sourced). Moved verbatim into `scripts/lib/dotenv.sh` |
| `scripts/nas-update.sh` `abort_run` | Failure reporting (log + status file + alert + exit 1) |
| `backend/tests/compose_support.py` | `run_compose`, `write_env`, `CLOUDFLARE_PROD`, `BACKUP_VARS` |
| `backend/tests/test_nas_scripts_functional.py` | `_nas_update_env`, `_run_nas_update`, `_read_status`, `origin_and_clone`, `bash_env_stubs` fixtures |
| `backend/tests/test_ci_workflow.py` | `WORKFLOW_DIR`, `_workflow_files()`, `_invoked_recipes`; the auto-merge test already enforces the `workflows:` list |
| `backend/tests/test_config_docs.py` | Auto-discovers `${EVERTOLD_IMAGE` in compose files and fails until `docs/CONFIGURATION.md` documents it |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `publish-app-image-ghcr-phase-01.md` | Publish mechanism | Release workflow, `EVERTOLD_IMAGE` knob, updater guard, release how-to, tests | — |
| 2 | `publish-app-image-ghcr-phase-02.md` | Pull-first runbooks | DEPLOY/UPDATE pull a pinned release by default; quickstart/README breakout; CHANGELOG | Phase 1 merged **and** a release image published and public |

## Deferred / Out of Scope for v1

- Publishing the `transcriber` and `backup` images (still built locally; the transcriber is opt-in and large).
- Native arm64 runners plus a manifest merge, for faster release builds.
- Signed provenance / SBOM attestations (`actions/attest-build-provenance`) and documented `cosign`/`gh attestation verify`.
- A pull-path smoke (`just image-smoke`: pull `EVERTOLD_IMAGE`, run the claim round-trip) and a post-push boot check in the workflow.
- Moving the scheduled updater onto published releases (it stays a git-following, building updater).
- `{{major}}.{{minor}}` floating tags.

## End-to-End Verification

1. Phase 1 green: `just check-fast` and `just test-api-ops`.
2. Push the phase-1 branch and open the PR. The `Release image` workflow runs (the workflow file
   is in its path filter) and builds both platforms with push disabled. Expect green, and no
   `Login to GHCR` step executed.
3. After merge (human): bump `__version__` in `backend/src/evertold/__init__.py` and date the
   CHANGELOG entry (following `docs/DEVELOPMENT.md` § Cutting a release), push tag `v<version>`.
   Expect the run to push `ghcr.io/thegenecode/evertold:<version>` and `:latest`.
4. Human, one time only: GitHub → Packages → `evertold` → Package settings → change visibility to
   **Public**. Confirm the repository link appears (from the `org.opencontainers.image.source` label).
5. From a machine signed out of ghcr.io (`docker logout ghcr.io`):
   `docker buildx imagetools inspect ghcr.io/thegenecode/evertold:<version>` lists `linux/amd64`
   and `linux/arm64`. Then, in a scratch clone at `v<version>` with
   `EVERTOLD_IMAGE=ghcr.io/thegenecode/evertold:<version>` plus the quickstart `.env` lines,
   `docker compose up -d` pulls (no build output) and `curl http://localhost:8081/api/health`
   reports `"version":"<version>"`.
6. Phase 2 green: `just check-fast`. Quickstart still proven by `just quickstart-smoke` (CI `Compose smoke`).
