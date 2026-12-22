# Plan: Require the Tailscale auth key only for the first login

## Context
`docker-compose.tailscale.yml` sets `TS_AUTHKEY=${TAILSCALE_AUTHKEY:?set TAILSCALE_AUTHKEY in .env}`,
so Compose refuses to start the stack whenever the variable is empty. That includes every start
after the first, when `./tailscale-state` already holds a valid login and `TS_AUTH_ONCE=true`
means the key would not be used anyway. Auth keys expire after 90 days at most, so a Steward who
tidies `.env` loses their way in. After this change the key is needed only until the first login
is saved. A first run without it still fails early with a clear message.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Overlay | `docker-compose.tailscale.yml` (`TS_AUTHKEY` line; `./tailscale-state:/var/lib/tailscale` mount) |
| Arg printer that already fails early on a bad ingress (exit 2, stderr, empty stdout) | `scripts/prod-compose-args.sh` |
| Its tests (`ops`-marked; `_run`, `_with_env` helpers) | `backend/tests/test_prod_compose_args.py` |
| Compose-config tests; the pin that must change | `backend/tests/test_ops_compose_ingress.py:118-125` `test_tailscale_overlay_requires_authkey`; helpers `write_env`, `run_compose`, `prod_with`, `BACKUP_VARS`, `_TS_KEY`, `_config` (from `backend/tests/compose_support.py`) |
| Docs to update | `docs/ops/DEPLOY.md:206-211` and the troubleshooting row at `:349`; `docs/CONFIGURATION.md:170`; `.env.example:255-258` |

## Approach
Compose interpolation can't express "required only if a directory is empty". So the overlay
takes `${TAILSCALE_AUTHKEY:-}`, and the first-run check moves into `prod-compose-args.sh`, which
every documented production command already runs (`docker compose $(bash
scripts/prod-compose-args.sh) …`, `nas-update.sh`, `prod-profile-check.sh`). The check refuses when
the ingress is `tailscale`, the key is empty (exported, else `.env`, the same precedence the
script already uses for `EVERTOLD_INGRESS`), and `tailscale-state/` holds no login. An unreadable
state directory counts as logged in. tailscaled creates it as root, and a false "first run" error
would block a working stack, which is the defect being fixed. Someone who bypasses the script and
starts the stack with no key and no state gets a container waiting for an interactive login,
which is safe. The rejected docs-only option would have left the trap in place.

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — Overlay: key optional
**Model:** sonnet — one line plus comment.
`docker-compose.tailscale.yml`: change to `- TS_AUTHKEY=${TAILSCALE_AUTHKEY:-}` and put this
comment on the line above:
`# Needed only for the first login. Once ./tailscale-state holds one (TS_AUTH_ONCE below), the key`
`# may expire or be removed. scripts/prod-compose-args.sh refuses a first run without it.`

### Step 2 — First-run guard in `prod-compose-args.sh`
**Model:** sonnet — small bash change with an existing test file as backstop.
In `scripts/prod-compose-args.sh`:
- Extract the existing `.env` read into a function and use it for both variables (no duplicated sed):
  ```bash
  # The last NAME=value line in .env, quotes/CR/whitespace stripped; empty if absent.
  env_file_value() {
      [ -f "${prefix}.env" ] || return 0
      sed -n "s/^$1=//p" "${prefix}.env" | tail -n 1 | tr -d "[:space:]\"'"
  }
  ```
  and replace the ingress read with `ingress=$(env_file_value EVERTOLD_INGRESS)` inside the
  existing `if [ -z "$ingress" ]` guard (drop the now-redundant `-f` test there).
- After the `case` that validates the ingress, add:
  ```bash
  # A Tailscale first run needs an auth key; later runs reuse the login kept in tailscale-state/.
  # Unreadable counts as logged in: tailscaled creates the directory as root, and refusing a
  # working stack is worse than letting a keyless first run wait for an interactive login.
  if [ "$ingress" = tailscale ]; then
      key="${TAILSCALE_AUTHKEY-}"
      [ -n "$key" ] || key=$(env_file_value TAILSCALE_AUTHKEY)
      state="${prefix}tailscale-state"
      if [ -z "$key" ] && { [ ! -d "$state" ] || { [ -r "$state" ] && [ -z "$(ls -A "$state")" ]; }; }; then
          echo "prod-compose-args: set TAILSCALE_AUTHKEY in .env for the first Tailscale login (docs/ops/DEPLOY.md, step 5)" >&2
          exit 2
      fi
  fi
  ```
- Add one line to the header comment: the script also refuses a Tailscale first run with no auth key.

### Step 3 — Tests
**Model:** sonnet — rewrite one pin, add script cells; both files are `ops`-marked.
- `backend/tests/test_ops_compose_ingress.py`: replace `test_tailscale_overlay_requires_authkey`
  with `test_tailscale_overlay_starts_without_authkey`, keeping the same `unset`/`empty`
  parametrize. Assert `run_compose([*TAILSCALE_PROD, "config", "-q"], env).returncode == 0`, and
  via `_config(TAILSCALE_PROD, env)` that the tailscale service's environment has `TS_AUTHKEY` equal
  to `""` (Compose may render the list form as a dict; read it the way the neighbouring
  `test_tailscale_auth_once_and_hostname_default_and_override` does).
- `backend/tests/test_prod_compose_args.py`: update `test_accepts_tailscale_and_proxy`. The
  tailscale case now needs a key, so write `EVERTOLD_INGRESS={name}\nTAILSCALE_AUTHKEY=tskey-x\n`
  for both names. Then add the cells in the Tests table below. Extend `_run` with an optional
  `authkey: str | None` that sets or strips `TAILSCALE_AUTHKEY` in the child env, just as it
  handles `EVERTOLD_INGRESS`, so a developer's shell never leaks into a cell.

### Step 4 — Docs and example env
**Model:** sonnet — copy edits in four places.
- `docs/ops/DEPLOY.md:209-211`: replace "Leave the auth key in `.env` after first boot…" with: the
  key is needed only for the first boot; after that the login lives in `tailscale-state/`, and the
  key can expire or be removed. If `tailscale-state/` is ever deleted (or moved to a new machine
  without it), put a fresh key back before starting.
- `docs/ops/DEPLOY.md:349` troubleshooting row: say `TAILSCALE_AUTHKEY` is only demanded on the
  first Tailscale boot, by `prod-compose-args.sh`.
- `docs/CONFIGURATION.md:170`: Required column `first run (tailscale)`. Description: "…for the
  first login of the `tailscale` container; the login is then kept in `./tailscale-state` and the
  key may expire or be removed. `scripts/prod-compose-args.sh` refuses a first run without it."
- `.env.example:255-257`: same sense in the comment above `TAILSCALE_AUTHKEY=`. Comments go on
  their own lines, never inline after `=`.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `test_tailscale_overlay_starts_without_authkey[unset/empty]` | `write_env` with `BACKUP_VARS` (+ `TAILSCALE_AUTHKEY=""` for `empty`) | `config -q` exits 0; `TS_AUTHKEY` renders as `""` |
| `test_tailscale_first_run_without_key_fails` | tmp `.env` `EVERTOLD_INGRESS=tailscale`, no `tailscale-state/`, `authkey=None` | exit 2; stderr contains `TAILSCALE_AUTHKEY`; stdout empty |
| `test_tailscale_empty_state_dir_without_key_fails` | as above plus an empty `tmp_path/"tailscale-state"` dir | exit 2 |
| `test_tailscale_saved_login_needs_no_key` | `tailscale-state/tailscaled.state` file present, no key | exit 0; stdout ends with `docker-compose.tailscale.yml` |
| `test_tailscale_key_from_env_file_allows_first_run` | `.env` with `TAILSCALE_AUTHKEY=tskey-x`, no state dir | exit 0 |
| `test_tailscale_exported_key_allows_first_run` | no key in `.env`, `authkey="tskey-x"` exported | exit 0 |
| `test_quoted_blank_key_counts_as_missing` | `.env` `TAILSCALE_AUTHKEY=""\r\n`, no state | exit 2 |
| `test_cloudflare_and_proxy_ignore_tailscale_key` | `EVERTOLD_INGRESS=proxy`, no key, no state | exit 0 |

(The unreadable-directory branch is not tested: `chmod` cannot make a directory unreadable on
Windows Git Bash or when the tests run as root. The comment in the script carries the reasoning.)

QA mode: wiring.

## Verification
- `just check-fast`
- `just test-api-ops` (required: touches `scripts/` and a `docker-compose*.yml`)
- Smoke, from the repo root with a scratch copy of `.env` (do not touch the real one): with
  `EVERTOLD_INGRESS=tailscale` and no `TAILSCALE_AUTHKEY`,
  `bash scripts/prod-compose-args.sh` exits 2 with the first-login message when `tailscale-state/`
  is absent, and prints the three `-f` arguments once `tailscale-state/` contains a file.
