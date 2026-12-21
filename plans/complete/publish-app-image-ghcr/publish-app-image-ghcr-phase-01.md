# Plan: Publish mechanism: release workflow, `EVERTOLD_IMAGE` knob, updater guard

## Phase Context
Phase 1 of 2. Nothing exists yet for publishing. This phase adds the `Release image` workflow,
the opt-in `EVERTOLD_IMAGE` compose knob, a guard in the scheduled updater, the maintainer's
release how-to, and the tests. No runbook switches to pulling yet (phase 2 does that, after a
human publishes the first image). Strategy: `plans/publish-app-image-ghcr/strategy-publish-app-image-ghcr.md`.
Sized for one `/implement-plan` session. If interrupted, re-run `/implement-plan <this file>`; it
resumes from its checkpoint.

## Context
GitHub issue #6: Stewards build the app image on their own server, which is slow on a small NAS
and needs the full toolchain there. After this phase, pushing a `v*` tag publishes
`ghcr.io/thegenecode/evertold:<version>` for amd64 and arm64, and an install can opt in to it by
setting one `.env` line. Every existing build path behaves exactly as before.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Workflow style to copy (header comment, permissions, concurrency, pinned checkout) | `.github/workflows/worker-image.yml` |
| Auto-merge trigger list (test-enforced) | `.github/workflows/dependabot-auto-merge.yml` line 20 `workflows: [CI, Worker image, Compose smoke]` |
| Workflow text tests | `backend/tests/test_ci_workflow.py` (`WORKFLOW_DIR`, `_workflow_files()`; not `ops`-marked, so in `check-fast`) |
| Compose config tests | `backend/tests/test_ops_compose.py`, helpers in `backend/tests/compose_support.py` (`run_compose(args, env_file)`, `write_env(path, values)`, `CLOUDFLARE_PROD`, `BACKUP_VARS`) |
| Updater functional tests | `backend/tests/test_nas_scripts_functional.py` (`_nas_update_env`, `_run_nas_update`, `_read_status`, fixtures `bash_env_stubs`, `git_env`, `origin_and_clone`; copied-updater setup at ~line 882) |
| `.env` reader to move | `scripts/prod-compose-args.sh` lines 28-32 `env_file_value()` and its call sites (lines ~36, ~53) |
| Updater failure path | `scripts/nas-update.sh` `abort_run()` (~line 103) |
| App version (single source) | `backend/src/evertold/__init__.py` `__version__ = "1.0.0"` |
| Config doc auto-check | `backend/tests/test_config_docs.py` (`compose_names()` picks up `${EVERTOLD_IMAGE`) |

## Approach
Publish from one workflow that builds both platforms under QEMU and pushes only for a `v*` tag
pushed to this repository. Pull requests that touch what the image is built from get the same
two-platform build with push disabled, because arm64 is built nowhere else. The tag must equal
`__version__`, so `/api/health` never reports a different version than the image tag. Compose
gains `image: ${EVERTOLD_IMAGE:-evertold-app}`. Unset, that is the name Compose already gives the
local build, so nothing changes. The default deliberately is **not** the registry name (see the
strategy's Stack Decisions: a later `pull` would silently downgrade a `main` build). The
git-building scheduled updater refuses to run while `EVERTOLD_IMAGE` is set. Rejected: a separate
`docker-compose.image.yml` overlay (it would need `build: !reset` and a fourth `-f` in every prod
command and in `prod-compose-args.sh`), and `latest` as the documented pin (it lets compose files
and image drift apart).

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Release workflow
**Model:** sonnet — full content given; the tests in Step 2 pin its invariants.

Create `.github/workflows/release-image.yml` with exactly this content (action SHAs were resolved
on 2026-12-21 from each action's release tag; keep the `# vX.Y.Z` comments so Dependabot's
`github-actions` group can bump them):

```yaml
name: Release image

# Publishes the app image to ghcr.io/thegenecode/evertold when a `v*` tag is pushed, so a
# Steward can pull a release instead of building it on a small NAS (docs/ops/DEPLOY.md).
# On a pull request that touches what the image is built from, it builds both platforms and
# pushes nothing: arm64 is built nowhere else, and a lockfile that resolves on amd64 can still
# fail there (an npm lockfile written on Windows can miss linux-arm64 optional binaries).
#
# Tags: `1.2.3` from `v1.2.3`, plus `latest` for a tag without a `-`, so a pre-release such as
# v1.3.0-rc.1 never moves `latest`. The tag must match backend/src/evertold/__init__.py.
# No build cache: a release image is built from scratch, so nothing a PR run wrote into the
# Actions cache can end up inside it.
#
# This name is listed in dependabot-auto-merge.yml `workflows:`; rename both together.
on:
  push:
    tags: ['v*']
  pull_request:
    paths:
      - 'Dockerfile'
      - '.dockerignore'
      - 'backend/uv.lock'
      - 'frontend/package-lock.json'
      - 'scripts/entrypoint.sh'
      - '.github/workflows/release-image.yml'
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  # A superseded PR run is cancelled; a release run is never cancelled half-pushed.
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

env:
  IMAGE: ghcr.io/thegenecode/evertold

jobs:
  image:
    name: Release image (amd64 + arm64)
    runs-on: ubuntu-latest
    # arm64 is emulated (QEMU); npm ci and the SPA build dominate.
    timeout-minutes: 60
    permissions:
      contents: read
      packages: write
    env:
      # Only a tag pushed to this repository publishes. A fork's tag, a pull request and a
      # manual run build both platforms and push nothing.
      PUBLISH: ${{ github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v') && github.repository == 'TheGeneCode/EverTold' }}
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1

      - name: Tag matches the app version
        if: env.PUBLISH == 'true'
        env:
          TAG: ${{ github.ref_name }}
        run: |
          version=$(sed -n 's/^__version__ = "//p' backend/src/evertold/__init__.py | tr -d '"')
          if [ "v$version" != "$TAG" ]; then
            echo "::error::tag $TAG does not match __version__ $version in backend/src/evertold/__init__.py"
            exit 1
          fi

      - uses: docker/setup-qemu-action@99012661954931238ded8c8b007157a8430204e1 # v4.4.0

      - uses: docker/setup-buildx-action@f87e5991a6d7451dcb8d9637bfbc97413f497069 # v4.4.1

      - name: Login to GHCR
        if: env.PUBLISH == 'true'
        uses: docker/login-action@8aa5831fb8d48d8f76594c7ddde61ae58019f550 # v4.8.0
        with:
          registry: ghcr.io
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}

      - id: meta
        uses: docker/metadata-action@dc802804100637a589fabce1cb79ff13a1411302 # v6.2.0
        with:
          images: ${{ env.IMAGE }}
          flavor: latest=false
          tags: |
            type=semver,pattern={{version}}
            type=raw,value=latest,enable=${{ env.PUBLISH == 'true' && !contains(github.ref_name, '-') }}

      - uses: docker/build-push-action@c3c9e263c25d99ce0380d002d59b67737d91b0dc # v7.4.0
        with:
          context: .
          platforms: linux/amd64,linux/arm64
          push: ${{ env.PUBLISH == 'true' }}
          tags: ${{ steps.meta.outputs.tags }}
          labels: ${{ steps.meta.outputs.labels }}
          annotations: ${{ steps.meta.outputs.annotations }}
```

Constraints: no `cache-from`/`cache-to`. Do not write any of the strings in
`test_ci_workflow.py::_FORBIDDEN_DIRECT_COMMANDS` (`npm run build`, `uv run pytest`, …) anywhere
in the file, comments included. The comment above says "the SPA build" for that reason.

### Step 2 — Auto-merge list and workflow tests
**Model:** sonnet — mechanical edit plus text-based tests modeled on neighbours.

1. `.github/workflows/dependabot-auto-merge.yml` line 20: becomes
   `    workflows: [CI, Worker image, Compose smoke, Release image]`. The new workflow has a
   `pull_request:` trigger, so the existing
   `test_dependabot_auto_merge_waits_on_every_pull_request_workflow` fails until this is done.
2. `backend/tests/test_ci_workflow.py`: add after
   `test_compose_smoke_workflow_runs_both_smoke_recipes`:
   - `test_release_image_workflow_publishes_only_from_version_tags() -> None`. Read
     `WORKFLOW_DIR / "release-image.yml"` and assert, string-level like its neighbours:
     `"tags: ['v*']"` in text; the `PUBLISH:` line contains `github.event_name == 'push'`,
     `startsWith(github.ref, 'refs/tags/v')` and `github.repository == 'TheGeneCode/EverTold'`;
     `"push: ${{ env.PUBLISH == 'true' }}"` in text; the `Login to GHCR` step block contains
     `if: env.PUBLISH == 'true'` (reuse the step-block helper used by
     `test_step_block_helper_stops_at_the_next_step` if it fits, else a regex from
     `- name: Login to GHCR` to the next `      - `); `"flavor: latest=false"` in text and the
     `latest` raw tag line contains `!contains(github.ref_name, '-')`;
     `"platforms: linux/amd64,linux/arm64"` in text; `"cache-from" not in text` and
     `"cache-to" not in text`; `"backend/src/evertold/__init__.py"` in text (version gate).
     Docstring: why each matters (a publish from a PR, a pre-release moving `latest`, a
     cache-poisoned release, an image whose tag disagrees with `/api/health`).
   - `test_release_image_workflow_builds_on_image_input_changes() -> None`: each of
     `Dockerfile`, `.dockerignore`, `backend/uv.lock`, `frontend/package-lock.json`,
     `scripts/entrypoint.sh`, `.github/workflows/release-image.yml` appears as `- '<path>'`
     exactly once (PR-only filter; contrast with worker-image's `== 2`).
   - `@pytest.mark.parametrize("workflow", _workflow_files(), ids=lambda p: p.name)`
     `test_every_third_party_action_is_pinned_to_a_commit_sha(workflow: Path) -> None`: for each
     line in `_uncommented_lines(...)` matching `^\s*(?:-\s*)?uses:\s*(\S+)`, skip values
     starting with `./`; assert the value matches `^[\w.-]+/[\w./-]+@[0-9a-f]{40}$`. If an
     **existing** workflow fails this, stop and report it to the user instead of editing that
     workflow (out of scope).

### Step 3 — `EVERTOLD_IMAGE` compose knob, `.env.example`, CONFIGURATION.md
**Model:** sonnet — small config edits; `test_config_docs.py` and Step 3's compose tests catch slips.

1. `docker-compose.yml`, service `app`: replace the `build: .` line and the label comment so the
   block reads:
   ```yaml
     app:
       # Unset (the default) names the image built from this checkout, exactly as before:
       # `--build` makes it and nothing is pulled. Set EVERTOLD_IMAGE in .env to a published
       # release (ghcr.io/thegenecode/evertold:<version>) to pull that instead of building
       # (docs/ops/DEPLOY.md); `up -d` pulls a version it does not have yet. `build:` stays
       # either way, so `--build` always means "from this checkout". The default must never be
       # the registry name: a host that builds from git and then ran `docker compose pull`
       # would silently swap its build for an older release.
       image: ${EVERTOLD_IMAGE:-evertold-app}
       build: .
       labels:
         # Never updated behind the Steward's back: a new version arrives by `--build` or by
         # changing EVERTOLD_IMAGE (docs/ops/UPDATE.md), never by watchtower. This also
         # silences watchtower's registry check on a local build, a guaranteed 401 every cycle.
         com.centurylinklabs.watchtower.enable: 'false'
   ```
   Leave `transcriber` and `backup` (prod file) untouched; they stay build-only.
2. `.env.example`, Production section, directly after the `EVERTOLD_INGRESS=cloudflare` line and
   its blank line (comments above the key, never inline):
   ```env
   # Run a published release instead of building the image on this machine:
   # ghcr.io/thegenecode/evertold:<version>, the version from the project's Releases page,
   # with this checkout on the matching tag (git checkout v<version>). Blank builds from this
   # checkout (`up -d --build`). Read by docker compose, not by the app. Updating, and why the
   # scheduled updater refuses to run while this is set: docs/ops/UPDATE.md.
   EVERTOLD_IMAGE=
   ```
3. `docs/CONFIGURATION.md` § Deploy and compose table: add a row in alphabetical position (after
   `EVERTOLD_DEV_BIND`):
   `| \`EVERTOLD_IMAGE\` | optional | blank (\`evertold-app\`, built here) | Compose-only. A published app image to run instead of building, e.g. \`ghcr.io/thegenecode/evertold:<version>\`; pin a version, not \`latest\`, and keep the checkout on the matching \`v<version>\` tag. A digest pin (\`…:<version>@sha256:…\`) also works. \`scripts/nas-update.sh\` refuses to run while it is set. |`
4. `backend/tests/test_ops_compose.py`: add three tests after `test_dev_bind_override_is_honoured`
   (module is already `ops`-marked; use `run_compose(["config", "--format", "json"], env)`):
   - `test_app_image_defaults_to_the_local_build_name(empty_env_file: Path)`: base + override
     (no `-f`) → `services.app.image == "evertold-app"` and `"build" in services.app`.
   - `test_app_image_blank_falls_back_to_the_local_build_name(tmp_path: Path)`:
     `write_env(tmp_path / "blank.env", {"EVERTOLD_IMAGE": ""})` → `"evertold-app"`.
   - `test_prod_app_image_honours_evertold_image_and_keeps_build(tmp_path: Path)`:
     `write_env(..., {**BACKUP_VARS, "CLOUDFLARE_TUNNEL_TOKEN": "qa", "EVERTOLD_IMAGE": "ghcr.io/thegenecode/evertold:9.9.9"})`,
     args `[*CLOUDFLARE_PROD, "config", "--format", "json"]` → image equals that value and
     `"build" in services.app` (so `--build` still means "from this checkout").
   `subprocess.run` inherits the caller's environment, and an exported `EVERTOLD_IMAGE` beats
   `--env-file`. Start each of the three tests with
   `monkeypatch.delenv("EVERTOLD_IMAGE", raising=False)`, and leave `run_compose` unchanged.

### Step 4 — `scripts/lib/dotenv.sh`, updater guard
**Model:** opus — deploy script that runs as root under cron on Synology busybox, sourced-path and
copied-updater test pitfalls.

Self-contained context: `scripts/nas-update.sh` (`set -euo pipefail`, bash) is the scheduled
updater. It runs from the deploy clone as `sh /path/scripts/nas-update.sh` or via cron, possibly as
root. It computes `SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"` and `REPO_DIR` near the top,
later `cd "$REPO_DIR"`, then deploys with `$COMPOSE up -d --build`. `abort_run "<reason>" "<fix line>"…`
logs, writes `deploy-status.json` with `result: "failed"`, alerts, and `exit 1` (the EXIT trap
removes the lock). `scripts/prod-compose-args.sh` holds the only `.env` reader:
```bash
# The last NAME=value line in .env, quotes/CR/whitespace stripped; empty if absent.
env_file_value() {
    [ -f "${prefix}.env" ] || return 0
    sed -n "s/^$1=//p" "${prefix}.env" | tail -n 1 | tr -d "[:space:]\"'"
}
```
called as `env_file_value EVERTOLD_INGRESS` and `env_file_value TAILSCALE_AUTHKEY`, where
`prefix` is `""` or `"<dir>/"` from its optional first argument.

1. Create `scripts/lib/dotenv.sh` (LF line endings, no shebang needed; mirror the header style of
   `scripts/lib/smoke.sh`):
   ```bash
   # shellcheck shell=bash
   # Sourced, never executed. One reader for .env values in the deploy scripts, so they all
   # agree on what a line means. .env is read with sed and never sourced: it is not guaranteed
   # to be valid shell, and sourcing would run whatever it contains.
   #
   #   dotenv_value <file> <NAME>
   # Prints the value of the last NAME=... line (the last one wins, as in Compose), with
   # quotes, CR and whitespace stripped. Prints nothing when the file or the key is absent.
   dotenv_value() {
       [ -f "$1" ] || return 0
       sed -n "s/^$2=//p" "$1" | tail -n 1 | tr -d "[:space:]\"'"
   }
   ```
2. `scripts/prod-compose-args.sh`: delete `env_file_value` and its comment. After the `prefix=`
   line add `. "$(dirname "$0")/lib/dotenv.sh"`, with a one-line comment: located next to this
   script, never under `$dir`, the clone being described. Replace each call with
   `dotenv_value "${prefix}.env" <NAME>`. No behaviour change. `backend/tests/test_prod_compose_args.py`
   must stay green unchanged.
3. `scripts/nas-update.sh`:
   - Directly after the `SCRIPT_DIR=` line add `. "$SCRIPT_DIR/lib/dotenv.sh"`.
   - Directly after the `git config --global --add safe.directory …` line (so before the
     deploy-branch resolution and the fetch), add:
     ```bash
     # This updater deploys by building the checkout. With EVERTOLD_IMAGE set, compose would tag
     # that build with a release's registry name, and a later `docker compose pull` would swap it
     # for an older release whose code predates the live schema. An install on a published image
     # updates by hand instead (docs/ops/UPDATE.md). Exported value first, then .env, the same
     # precedence prod-compose-args.sh uses.
     PINNED_IMAGE="${EVERTOLD_IMAGE-}"
     [ -n "$PINNED_IMAGE" ] || PINNED_IMAGE=$(dotenv_value "$REPO_DIR/.env" EVERTOLD_IMAGE)
     if [ -n "$PINNED_IMAGE" ]; then
         abort_run "EVERTOLD_IMAGE is set ($PINNED_IMAGE): this install runs a published image, and the scheduled updater only builds from git" \
             "fix: update by hand (docs/ops/UPDATE.md), or blank EVERTOLD_IMAGE in $REPO_DIR/.env to build from git again"
     fi
     ```
4. Tests that run a **copy** of the scripts must copy the lib too. In
   `backend/tests/test_nas_scripts_functional.py` near line 882
   (`(scripts / PROD_COMPOSE_ARGS.name).write_bytes(...)`), add
   `(scripts / "lib").mkdir(exist_ok=True)` and copy `REPO_ROOT / "scripts" / "lib" / "dotenv.sh"`
   into it (add a module constant `DOTENV_LIB` beside `PROD_COMPOSE_ARGS`, with its "located next
   to itself" comment). Grep `backend/tests/` for any other place that copies
   `nas-update.sh` or `prod-compose-args.sh` and do the same there.
5. Add to `test_nas_scripts_functional.py`, in the "deploy-decision boundaries" section, using the
   same fixtures and helpers as `test_first_deploy_no_stamp_builds_and_stamps_on_healthy`.
   Write `.env` into the clone (`repo / ".env"`); it is untracked, so the hard reset leaves it.
   Also make sure `EVERTOLD_IMAGE` is absent from the env dict `_nas_update_env` returns
   (`env.pop("EVERTOLD_IMAGE", None)` inside the helper):
   - `test_evertold_image_in_env_file_stops_the_run_before_any_build`: `.env` has
     `EVERTOLD_IMAGE=ghcr.io/thegenecode/evertold:9.9.9` → returncode 1; `_read_status(...)["result"] == "failed"`
     and its detail mentions `EVERTOLD_IMAGE`; `docker.log` (if present) contains no `up -d`;
     the stamp file does not exist.
   - `test_evertold_image_exported_stops_the_run`: no `.env` key, `env["EVERTOLD_IMAGE"] = "x:1"`
     → returncode 1, status failed.
   - `test_blank_evertold_image_deploys_normally`: `.env` has `EVERTOLD_IMAGE=` → returncode 0,
     stamp written, `up -d --build` in `docker.log`.
   Check how `_read_status` exposes the reason (the key `write_status` writes, `detail` or
   similar) before asserting on it.

### Step 5 — Maintainer release how-to
**Model:** sonnet — short prose with exact commands.

Append a `## Cutting a release` section to the end of `docs/DEVELOPMENT.md` (check its headings
with `grep -n '^#' docs/DEVELOPMENT.md` first; if a better home exists, such as a CI or
deployment section, put it there instead). Content, in plain numbered steps:
1. Bump `__version__` in `backend/src/evertold/__init__.py` (the single source;
   `/api/health` and `/api/about` report it).
2. Move `## [Unreleased]` items in `CHANGELOG.md` under `## [<version>] - <date>`.
3. Commit `chore(release): <version>`, merge to `main`, then `git tag v<version>` on that
   commit and `git push origin v<version>`.
4. The `Release image` workflow (`.github/workflows/release-image.yml`) builds amd64 + arm64 and
   pushes `ghcr.io/thegenecode/evertold:<version>` and, unless the tag contains `-`
   (pre-release), `latest`. It fails before building if the tag and `__version__` differ.
5. Create the GitHub release for the tag as before.
6. First publish only: on GitHub, Packages → `evertold` → Package settings → visibility
   **Public**. A new GHCR package starts private, and anonymous pulls fail until it is public.
Plus one sentence: a PR touching `Dockerfile`, `.dockerignore`, either lockfile,
`scripts/entrypoint.sh` or the workflow runs the same two-platform build without pushing.
This doc is public: no maintainer-specific hosts or paths.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `test_ci_workflow.py::test_release_image_workflow_publishes_only_from_version_tags` | read `release-image.yml` | tag trigger, gated login/push, prerelease never `latest`, no cache, version gate present |
| `test_ci_workflow.py::test_release_image_workflow_builds_on_image_input_changes` | read `release-image.yml` | each of the 6 paths listed once |
| `test_ci_workflow.py::test_every_third_party_action_is_pinned_to_a_commit_sha[*]` | every workflow | every non-local `uses:` is `owner/repo@<40 hex>` |
| `test_ci_workflow.py::test_dependabot_auto_merge_waits_on_every_pull_request_workflow` (existing) | — | passes once `Release image` is listed |
| `test_ops_compose.py::test_app_image_defaults_to_the_local_build_name` | empty env file, `EVERTOLD_IMAGE` unset in process env | image `evertold-app`, `build` present |
| `test_ops_compose.py::test_app_image_blank_falls_back_to_the_local_build_name` | `EVERTOLD_IMAGE=` | image `evertold-app` |
| `test_ops_compose.py::test_prod_app_image_honours_evertold_image_and_keeps_build` | prod + cloudflare, value set | image equals value, `build` present |
| `test_nas_scripts_functional.py::test_evertold_image_in_env_file_stops_the_run_before_any_build` | clone `.env` sets it | exit 1, status failed naming `EVERTOLD_IMAGE`, no `up -d`, no stamp |
| `test_nas_scripts_functional.py::test_evertold_image_exported_stops_the_run` | exported var | exit 1, failed |
| `test_nas_scripts_functional.py::test_blank_evertold_image_deploys_normally` | `EVERTOLD_IMAGE=` | exit 0, stamped, `up -d --build` |
| `test_config_docs.py` (existing) | — | passes once CONFIGURATION.md has the row |
| `test_prod_compose_args.py` (existing, unchanged) | — | still green after the `dotenv.sh` move |

Shared fixtures: `backend/tests/compose_support.py`; the functional fixtures live in
`backend/tests/test_nas_scripts_functional.py` itself.

## Verification
- `just check-fast`: lint + unit tests both stacks. Covers `test_ci_workflow.py`, `test_config_docs.py`, `test_env_example.py`.
- `just test-api-ops`: required, since this phase touches `scripts/` and `docker-compose.yml`. Covers `test_ops_compose.py`, `test_nas_scripts_functional.py`, `test_prod_compose_args.py`.
- Smoke (local, no network): from the repo root with Docker available, `docker compose config --services` still lists `app`. With `EVERTOLD_IMAGE` blank, building and running the dev stack behaves as before: `just smoke` passes (it runs `docker compose up -d --build`).
- Not verifiable inside this session: the workflow's first real run. That happens on the PR (two-platform build, no push) and on the first tag. See the strategy's End-to-End Verification steps 2-5.
