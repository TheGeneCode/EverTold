# Plan: Split the production compose file and add an ingress selector

## Phase Context
Phase 1 of 3. Strategy: `plans/tailscale-proxy-ingress-options/strategy-tailscale-proxy-ingress-options.md`.
Nothing exists yet. This phase moves `cloudflared` out of `docker-compose.prod.yml` into a new
`docker-compose.cloudflare.yml` overlay and adds `scripts/prod-compose-args.sh`. That script turns
`EVERTOLD_INGRESS` (default `cloudflare`) into the `-f` file list. Every recipe and deploy script
switches to it. **For an existing Cloudflare install nothing changes**: same containers, same
forced env. Phase 2 adds the Tailscale and proxy overlays; phase 3 the docs.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it
resumes from its checkpoint.

## Context
`docker-compose.prod.yml` mixes production hardening, the Cloudflare ingress and the backup
sidecars. So any other way in means writing your own compose file and losing backups. Splitting
the ingress out is the prerequisite for offering Tailscale Funnel (no domain needed) and an
own-reverse-proxy option alongside Cloudflare.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Current prod overlay (source of the moved block) | `docker-compose.prod.yml` (`cloudflared:` service, app `environment:`) |
| Compose-config test runner + repo `.env` guard | `backend/tests/test_ops_compose.py` `_run_compose` (l.51), `_ensure_repo_root_env_file` (l.38) — **moved**, not copied |
| Bash on Windows from pytest | `from script_support import BASH, posix_path` (`backend/tests/script_support.py`) |
| Helper-module import precedent | `backend/tests/test_ops_restic_backup.py` (`from script_support import ...`, `ops` marker) |
| Compose variable doc guard | `backend/tests/test_config_docs.py` `compose_names()` (l.38) |
| Unattended updater | `scripts/nas-update.sh` (`COMPOSE=` l.67, `abort_run` l.107, `cd "$REPO_DIR"` l.153) |
| Updater functional harness | `backend/tests/test_nas_scripts_functional.py` (fake docker l.67, self-locating test l.818) |
| Remote deploy | `scripts/nas-deploy.ps1` `$composeCmd` (l.101); fake-ssh tests `backend/tests/test_ops_deploy_scripts.py` l.295–800 |
| Host-capability check | `scripts/prod-profile-check.sh` |

## Approach
Overlay-per-ingress, not compose `profiles:`. A profile cannot change the app's forced
`EVERTOLD_TRUSTED_PROXY`, and an inactive profile's `${VAR:?}` guard still has to parse.
`docker-compose.prod.yml` keeps everything shared and forces `EVERTOLD_TRUSTED_PROXY=off` as a
fail-safe. The ingress overlay, loaded after it, overrides that one key (Compose merges
`environment` per key, later file wins). Rejected: a sudo'd wrapper script, because the NAS sudoers grant
elevates only the docker binary. So the resolver *prints* arguments and always runs unprivileged
inside `$(...)`, outside `sudo`. The restore drill and `nas-checkpoint.ps1` keep the two-file
pair on purpose: they operate on `app` only, and base+prod with no overlay is the ingress-free shape.

## Implementation Steps
**Model profile:** 1 opus · 5 sonnet · 0 haiku

### Step 1 — Move `cloudflared` into `docker-compose.cloudflare.yml`
**Model:** sonnet — mechanical move with exact spec; tests in step 5 pin it.

`docker-compose.prod.yml`:
- Header comment (l.1–8): rewrite to say this is the production overlay **shared by every
  ingress**. It is always run with exactly one ingress overlay picked by `EVERTOLD_INGRESS` in
  `.env`: `docker compose $(bash scripts/prod-compose-args.sh) up -d` (or `just prod-up`). Keep
  the "naming files with -f suppresses docker-compose.override.yml, so no port is published"
  sentence. Add: run alone (base + prod, as the restore drill and `nas-checkpoint.ps1` do) there
  is no ingress and no published port — locked out, never exposed.
- In `app.environment`, replace the two-line comment + `- EVERTOLD_TRUSTED_PROXY=cloudflare` with:
  ```yaml
      # Fail-safe: with no ingress overlay nothing vouches for any proxy header. Each overlay
      # (docker-compose.<ingress>.yml) re-forces the mode its edge can vouch for; a later -f
      # file wins per key. `environment:` outranks env_file, so .env cannot loosen this.
      - EVERTOLD_TRUSTED_PROXY=off
  ```
- Delete the whole `cloudflared:` service block (image through `memory: 128m`).

New `docker-compose.cloudflare.yml`:
```yaml
# Cloudflare Tunnel ingress: EVERTOLD_INGRESS=cloudflare (the default). Layered on
# docker-compose.yml + docker-compose.prod.yml by scripts/prod-compose-args.sh.
#
# Tunnel-only: cloudflared dials out to Cloudflare's edge, so no port is published and the
# only way in is through the edge that sets CF-Connecting-IP. That is what lets
# EVERTOLD_COOKIE_SECURE stay 1 — there is no plain-http path an elder can land on.
services:
  app:
    environment:
      # The tunnel is this stack's only ingress, so CF-Connecting-IP is the edge's word,
      # not a caller's. Overrides docker-compose.prod.yml's fail-safe `off`.
      - EVERTOLD_TRUSTED_PROXY=cloudflare

  cloudflared:
    # ...the deleted block, verbatim: image pin + digest, its comments, command, environment
    # (TUNNEL_TOKEN=${CLOUDFLARE_TUNNEL_TOKEN:?set CLOUDFLARE_TUNNEL_TOKEN in .env}),
    # depends_on app service_healthy + comment, restart: always, logging, cpu_shares: 256,
    # deploy.resources.limits.memory: 128m
```
Also update the `cloudflared/litestream bumps` comment in `.github/dependabot.yml` (l.76–77)
only if it names `docker-compose.prod.yml` (the `directory: "/"` entry already scans every
compose file at the root).

### Step 2 — `scripts/prod-compose-args.sh`
**Model:** sonnet — fully specified below; step 5 tests every branch.

New file (LF line endings; `.gitattributes` `*.sh text eol=lf` covers it):
```bash
#!/usr/bin/env bash
# Prints the `-f` arguments for the production stack: the base file, the shared production
# overlay, and the one ingress overlay EVERTOLD_INGRESS names (default: cloudflare).
#
#   docker compose $(bash scripts/prod-compose-args.sh) up -d
#   bash scripts/prod-compose-args.sh /path/to/repo   # absolute -f paths, .env read from there
#   bash scripts/prod-compose-args.sh --list          # every ingress name, one per line
#
# It only prints. Always run it unprivileged, inside the substitution and outside `sudo`: the
# NAS sudoers grant elevates the docker binary alone (docs/ops/UPDATE.md), never a script from
# a git clone.
#
# Precedence mirrors Compose's own: an exported EVERTOLD_INGRESS beats .env, which beats the
# default. .env is read with sed, never sourced — it is not guaranteed to be valid shell.
set -euo pipefail

INGRESSES="cloudflare"

if [ "${1-}" = "--list" ]; then
    printf '%s\n' $INGRESSES
    exit 0
fi

dir="${1-}"
prefix="${dir:+${dir%/}/}"

ingress="${EVERTOLD_INGRESS-}"
if [ -z "$ingress" ] && [ -f "${prefix}.env" ]; then
    ingress=$(sed -n 's/^EVERTOLD_INGRESS=//p' "${prefix}.env" | tail -n 1 | tr -d "[:space:]\"'")
fi
ingress="${ingress:-cloudflare}"

case " $INGRESSES " in
    *" $ingress "*) ;;
    *)
        echo "prod-compose-args: EVERTOLD_INGRESS=$ingress is not one of: $INGRESSES" >&2
        exit 2
        ;;
esac

printf -- '-f %sdocker-compose.yml -f %sdocker-compose.prod.yml -f %sdocker-compose.%s.yml\n' \
    "$prefix" "$prefix" "$prefix" "$ingress"
```
Notes: `tr -d` strips a CRLF `\r` and surrounding quotes. Last duplicate key wins, as in
dotenv. The `^` anchor ignores a commented `# EVERTOLD_INGRESS=` line.

### Step 3 — justfile, restore drill, prod-profile check
**Model:** sonnet — repetitive edits against named lines.

`justfile`:
- `prod-up`, `prod-rebuild`, `prod-logs`, `prod-down` (l.413–428): replace
  `docker compose -f docker-compose.yml -f docker-compose.prod.yml` with
  `docker compose $(bash scripts/prod-compose-args.sh)`. Update the `prod-up` comment: "app + the
  ingress `EVERTOLD_INGRESS` picks (default the Cloudflare Tunnel); the explicit -f files suppress
  docker-compose.override.yml, which is what keeps port 8081 off the LAN."
- `compose-check` (l.452–454): second line becomes `docker compose $(bash scripts/prod-compose-args.sh) config -q`
  (it validates what *this host* would run; `prod-profile-check` covers every overlay).

`scripts/restore-drill.sh`: delete the `CLOUDFLARE_TUNNEL_TOKEN=unused-in-drill` line from the
`compose.env` heredoc (l.107). Above the `COMPOSE=(...)` line (l.181) add a comment: the drill
deliberately loads no ingress overlay (base + prod + drill override), so it needs no ingress
secret and can never open a way in. Then `grep -rn unused-in-drill backend/tests`. If any test asserts
the line, remove that assertion.

`scripts/prod-profile-check.sh`: run the create check once **per ingress overlay**:
- Required-var scratch env: keep the three backup vars and `CLOUDFLARE_TUNNEL_TOKEN=prod-profile-check`.
  Add a comment that every ingress overlay's required secret gets a throwaway value here.
- Wrap the stub + `rendered` CPU-quota check + `create --no-build` in `check_ingress() { ingress="$1"; ... }`.
  Use project `evertold-prodcheck-$ingress` and
  `-f docker-compose.yml -f docker-compose.prod.yml -f "docker-compose.$ingress.yml" -f "$SCRATCH/stub-$ingress.yml" --env-file "$SCRATCH/env"`.
- Generate the stub from the resolved services instead of a fixed list:
  `docker compose -f docker-compose.yml -f docker-compose.prod.yml -f "docker-compose.$ingress.yml" --env-file "$SCRATCH/env" config --services`.
  For each service emit `  <svc>:\n    image: $STUB_IMAGE`. For `app` and `backup` (the two
  services with `build:`) also emit `    build: !reset null`. The profile-gated `transcriber`
  is absent from `--services` because no profile is active.
- Loop: `for ingress in $(bash scripts/prod-compose-args.sh --list); do check_ingress "$ingress"; done`.
  `cleanup` must `down --remove-orphans` every project the loop created: track them in an array.
- Keep every existing failure message, and add `($ingress overlay)` to each.

### Step 4 — Updater and remote deploy use the resolver
**Model:** opus — sudo boundary, bash self-replacement during `git reset --hard`, PowerShell `$(` escaping, and two fake harnesses that must stay green.

Invariants (do not break):
- `scripts/prod-compose-args.sh` must never run under `sudo`. Only `$DOCKER_BIN` is elevated.
  `docs/ops/UPDATE.md`'s sudoers block names only the docker binary, and
  `test_update_md_sudoers_block_matches_the_script` pins it. Do not touch that block.
- Every `up -d` in `nas-update.sh` still goes through `$COMPOSE`
  (`test_nas_update_uses_explicit_compose_files`, `backend/tests/test_ops_compose.py` l.425).
- `write_status` must record a failed run (never `ok`, never silence) when the resolver fails.

`scripts/nas-update.sh`:
1. Near the top, before any `cd`: locate the helper next to this script. Reuse the
   script-directory variable if the file already computes one (it has self-locating defaults —
   see `test_nas_scripts_functional.py` l.818). Otherwise add
   `SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"`. The helper path is
   `"$SCRIPT_DIR/prod-compose-args.sh"`. Do **not** use a path relative to `$REPO_DIR`: the functional
   tests run the real script against a throwaway clone that contains only `a.txt`.
2. Delete the `COMPOSE=...` assignment at l.65–67 and its comment. Right after `cd "$REPO_DIR"` (l.153), before
   the first `$COMPOSE` use (l.205 today — check with grep that nothing earlier uses it), add:
   ```bash
   # Explicit -f files: base + shared prod overlay + the ingress overlay EVERTOLD_INGRESS picks
   # (scripts/prod-compose-args.sh). A bare `docker compose` would auto-merge
   # docker-compose.override.yml and publish port 8081 on the LAN. The resolver runs
   # unprivileged; only $DOCKER carries sudo.
   if ! COMPOSE_FILES=$(bash "$SCRIPT_DIR/prod-compose-args.sh"); then
       abort_run "EVERTOLD_INGRESS in .env is not a known ingress (see docs/ops/DEPLOY.md)"
   fi
   COMPOSE="$DOCKER compose $COMPOSE_FILES"
   ```
   Read `abort_run` (l.107–118) first and pass the arguments it actually takes. If it needs more than a
   reason string, match its signature.
3. Read the fake docker in `test_nas_scripts_functional.py` (l.67–106). If it pattern-matches the
   literal `-f docker-compose.yml -f docker-compose.prod.yml`, extend the pattern so the
   three-file form matches too.
4. In `test_nas_scripts_functional.py`'s self-locating test (l.818+), which copies `nas-update.sh` alone into
   `tmp/home/repo/scripts/`: copy `scripts/prod-compose-args.sh` alongside it.
5. Add one functional test in `test_nas_scripts_functional.py`, modelled on the existing
   deploy-decision tests (l.250+), using `origin_and_clone` + a pushed commit. Write
   `EVERTOLD_INGRESS=bogus\n` into the clone's `.env`. Assert that the run exits non-zero, that
   `deploy-status.json` has `"result": "failed"` with a reason naming `EVERTOLD_INGRESS`, and that the
   fake docker log records **no** `up -d`.
6. Update `test_nas_update_uses_explicit_compose_files` (`test_ops_compose.py` l.425): replace the two
   `-f docker-compose...` substring asserts with `assert "prod-compose-args.sh" in content` and
   `assert 'COMPOSE="$DOCKER compose $COMPOSE_FILES"' in content`. Keep the `$COMPOSE` loop.

`scripts/nas-deploy.ps1` l.101:
```powershell
# The -f files come from scripts/prod-compose-args.sh on the server, run by the remote shell as
# the ssh user inside $(...): only the docker binary is under sudo (see the sudoers grant below).
$composeCmd = "$sudo$DockerBin compose `$(bash $RepoDir/scripts/prod-compose-args.sh $RepoDir)"
```
The backtick keeps `$(` literal for the remote shell; without it PowerShell evaluates a
subexpression locally. Then read the fake-ssh fixture (`fake_ssh_bin`, l.295) and
`_ssh_calls`/`_docker_calls` (l.531–542) in `test_ops_deploy_scripts.py`, and confirm these still hold:
`test_nas_deploy_runs_every_remote_docker_command_under_sudo`,
`test_nas_deploy_calls_docker_by_absolute_path`, `test_nas_deploy_nosudo_drops_the_sudo_prefix`,
`test_nas_deploy_health_probe_uses_a_tool_the_app_image_ships`. If `_docker_calls` would now
classify `bash .../prod-compose-args.sh` as a docker call, tighten the parser, never the
assertion. Add one assert-only test: `$composeCmd`'s literal in the ps1 contains
`` `$(bash $RepoDir/scripts/prod-compose-args.sh $RepoDir) `` and no `docker-compose.prod.yml`.

`scripts/nas-checkpoint.ps1`: **no command change.** Above its first compose line (l.120) add a
comment: these commands act on `app` only (exec/stop/start/run), so they deliberately use the
ingress-free base + prod pair. A one-off `run` gets the fail-safe `TRUSTED_PROXY=off`, which is
correct for a restore. `test_nas_checkpoint_uses_explicit_compose_files` keeps passing unchanged.

### Step 5 — Shared compose test helpers, ingress tests, resolver tests
**Model:** sonnet — new files modelled on named patterns; Tests table below is the spec.

New `backend/tests/compose_support.py` (plain module, imported as `from compose_support import ...`,
same as `script_support`):
```python
"""Shared helpers for the tests that shell out to `docker compose config` (no daemon needed)."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BASE: tuple[str, ...] = ("-f", "docker-compose.yml")
PROD: tuple[str, ...] = (*BASE, "-f", "docker-compose.prod.yml")
# Throwaway values for the backup sidecars' `:?` guards in docker-compose.prod.yml.
BACKUP_VARS: dict[str, str] = {
    "LITESTREAM_REPLICA_PATH": "/tmp/qa-litestream-replica",
    "RESTIC_REPOSITORY": "/tmp/qa-restic-repo",
    "RESTIC_PASSWORD_FILE": "/tmp/qa-restic-password",
}


def prod_with(ingress: str) -> tuple[str, ...]:
    """`-f` args for base + prod + `docker-compose.<ingress>.yml`."""
    return (*PROD, "-f", f"docker-compose.{ingress}.yml")


CLOUDFLARE_PROD: tuple[str, ...] = prod_with("cloudflare")


def ingress_overlays() -> set[str]:
    """Ingress names that have an overlay file: every docker-compose.<name>.yml except prod/override."""
    ...  # glob REPO_ROOT "docker-compose.*.yml", strip prefix/suffix, drop {"prod", "override"}


def ensure_repo_root_env_file() -> None:
    """(move the body + docstring of test_ops_compose._ensure_repo_root_env_file here)"""


def run_compose(args: Sequence[str], env_file: Path) -> subprocess.CompletedProcess[str]:
    """(move test_ops_compose._run_compose here unchanged)"""


def write_env(path: Path, values: Mapping[str, str]) -> Path:
    """Write `KEY=VALUE` lines to `path` and return it."""
```
`test_ops_compose.py`:
- Delete `REPO_ROOT`, `_run_compose`. The autouse fixture's body calls
  `ensure_repo_root_env_file()`. Import `REPO_ROOT, CLOUDFLARE_PROD, BACKUP_VARS, run_compose`.
- Replace every literal `["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", ...]`
  (and `base = [...]` in the transcriber test) with `[*CLOUDFLARE_PROD, ...]`. Every one of those
  tests sets the tunnel token, so behaviour is identical. `_NEW_REQUIRED_VARS` becomes `BACKUP_VARS`;
  `_OTHER_REQUIRED_VARS` is built from it.
- `test_prod_sidecar_images_are_digest_pinned`: scan every `docker-compose.*.yml` except
  `docker-compose.override.yml` (it will cover phase 2's overlays automatically). Assert the
  collected list is non-empty.
- Module docstring: the token requirement now lives in `docker-compose.cloudflare.yml`.

New `backend/tests/test_ops_compose_ingress.py`: same `pytestmark` as `test_ops_compose.py`
(`ops` + skip when `docker` is missing) and an autouse module fixture calling
`ensure_repo_root_env_file()`. Tests 1–5 from the table.

New `backend/tests/test_prod_compose_args.py`: `pytestmark = pytest.mark.ops`. Run
`subprocess.run([BASH, posix_path(REPO_ROOT / "scripts" / "prod-compose-args.sh"), *args], env=env, capture_output=True, text=True, timeout=30)`.
`env` is `os.environ` minus `EVERTOLD_INGRESS`, plus the override where a test needs one. Each
test uses its own `tmp_path` as the dir argument. Tests 6–14 from the table.

`backend/tests/test_config_docs.py` `compose_names()`: replace the fixed tuple with
`sorted(p.name for p in REPO_ROOT.glob("docker-compose*.yml"))`, so a new overlay's variables are
held to the doc guard automatically.

### Step 6 — `.env.example` and CONFIGURATION.md
**Model:** sonnet — small doc/config edits with test backstop (`test_config_docs.py`, `test_env_example.py`).

`.env.example`, section header `# --- Production (tunnel-only) ---` (l.243): retitle it
`# --- Production ---` (keep the dash-padding width). Directly above `CLOUDFLARE_TUNNEL_TOKEN=`
add (comment lines above the key, never inline):
```
# How the family reaches the server. Read by scripts/prod-compose-args.sh (every `just prod-*`
# recipe and deploy script), not by the app. Only `cloudflare` (Cloudflare Tunnel) exists today.
EVERTOLD_INGRESS=cloudflare
```
Adjust the existing comment above `CLOUDFLARE_TUNNEL_TOKEN` to say it is needed when
`EVERTOLD_INGRESS=cloudflare`.

`docs/CONFIGURATION.md` § Deploy and compose table: add the row, keeping the table's alphabetical order
(after `EVERTOLD_DEV_BIND`):
`| \`EVERTOLD_INGRESS\` | optional | \`cloudflare\` | Read by \`scripts/prod-compose-args.sh\`, not by compose or the app. Picks the production ingress overlay \`docker-compose.<value>.yml\`. An unknown value stops every prod recipe and the updater with an error. |`
Change the `CLOUDFLARE_TUNNEL_TOKEN` row's Required cell to `required (cloudflare)` and its
meaning to "Cloudflare Tunnel connector token. The Cloudflare overlay refuses to start without it."

## Tests
Shared fixtures/helpers: `backend/tests/compose_support.py` (compose), `backend/tests/script_support.py` (bash).

| # | Test name | Setup | Expected |
|---|---|---|---|
| 1 | `test_prod_pair_alone_has_no_ingress_and_no_port` | `run_compose([*PROD, "config", "--format", "json"], write_env(..., BACKUP_VARS))` — no tunnel token | rc 0; `cloudflared` not in services; `app` has no `ports` |
| 2 | `test_prod_pair_alone_forces_trust_off_whatever_env_says` | as 1 plus `EVERTOLD_TRUSTED_PROXY=cloudflare` in the env file | `app.environment.EVERTOLD_TRUSTED_PROXY == "off"` |
| 3 | `test_cloudflare_overlay_overrides_trust_to_cloudflare` | `CLOUDFLARE_PROD` + token + `BACKUP_VARS` + `EVERTOLD_TRUSTED_PROXY=forwarded` | `"cloudflare"`; `cloudflared` present; `app` no `ports` |
| 4 | `test_every_selectable_ingress_has_an_overlay_file_and_back` | `bash prod-compose-args.sh --list` vs `ingress_overlays()` | sets equal (today `{"cloudflare"}`) |
| 5 | `test_no_ingress_overlay_redefines_a_backup_sidecar` | yaml-load each overlay file directly | none defines `litestream` or `backup` (backups stay in the shared overlay) |
| 6 | `test_defaults_to_cloudflare_without_env_file` | empty `tmp_path` | rc 0; stdout ends `-f <dir>/docker-compose.cloudflare.yml` |
| 7 | `test_reads_ingress_from_env_file` | `.env`: `EVERTOLD_INGRESS=cloudflare` | cloudflare overlay |
| 8 | `test_crlf_and_quotes_are_stripped` | `.env`: `EVERTOLD_INGRESS="cloudflare"\r\n` | cloudflare overlay, no `\r` in stdout |
| 9 | `test_blank_value_means_default` | `.env`: `EVERTOLD_INGRESS=` | cloudflare overlay |
| 10 | `test_unknown_value_fails_and_prints_nothing_on_stdout` | `.env`: `EVERTOLD_INGRESS=caddy` | rc 2; stdout empty; stderr names `caddy` and `cloudflare` |
| 11 | `test_commented_line_is_ignored` | `.env`: `# EVERTOLD_INGRESS=caddy` | rc 0, cloudflare |
| 12 | `test_exported_variable_beats_env_file` | `.env` `=caddy`, env `EVERTOLD_INGRESS=cloudflare` | rc 0, cloudflare |
| 13 | `test_dir_argument_prefixes_every_file_once` | dir arg with trailing `/` | three `-f` paths each `<dir>/docker-compose…`, no `//` |
| 14 | `test_no_argument_prints_relative_paths` | `cwd=tmp_path`, no args | stdout exactly `-f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.cloudflare.yml` |
| 15 | `test_nas_update_aborts_on_unknown_ingress` (functional, step 4) | clone `.env` `EVERTOLD_INGRESS=bogus`, new commit pushed | non-zero; status `failed` naming `EVERTOLD_INGRESS`; no `up -d` recorded |

## Verification
- `just check-fast`
- `just test-api-ops` (this phase touches `scripts/` and `docker-compose*.yml`; every new test is `ops`-marked)
- `bash scripts/prod-profile-check.sh` (needs the Docker daemon; must pass for the `cloudflare` overlay)
- Smoke (never edit the real `.env`; use a scratch env file): write the three throwaway backup vars
  plus `CLOUDFLARE_TUNNEL_TOKEN=x` to a scratch file. Run
  `docker compose --env-file <scratch> $(bash scripts/prod-compose-args.sh) config --services` from
  the repo root: expect `app`, `backup`, `cloudflared`, `litestream` (any order). Drop the token
  line and run `docker compose --env-file <scratch> -f docker-compose.yml -f docker-compose.prod.yml config --services`:
  expect no `cloudflared` and no `CLOUDFLARE_TUNNEL_TOKEN` error. Only `--services` output: the
  full `config` render includes env values.
