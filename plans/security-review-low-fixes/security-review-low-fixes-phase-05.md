## Phase Context
Phase 5 of 6. Phases 1–4 closed every application-code Low item (#33–#39) and added
`EVERTOLD_LOGIN_FAILURES_PER_ACCOUNT_PER_HOUR` and `EVERTOLD_SETUP_CODE` to `.env.example`.
This phase closes the deploy, config and repo-hygiene items #40 (duplicate
`EVERTOLD_TRUSTED_PROXY`), #41 (committed cookie jar) and #42 (rest-server open to the LAN), and
covers the automation half of #43 (dependabot ecosystems, scheduled audit, SHA and digest pins).
The non-root container half of #43 is phase 6. Index:
`plans/security-review-low-fixes/strategy-security-review-low-fixes.md`.
Run after `security-review-low-fixes-phase-04.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

# Plan: Deploy config, backups, dependency automation (BACKLOG #40, #41, #42, #43a)

## Context
`.env.example` sets `EVERTOLD_TRUSTED_PROXY` twice and the production `=1` wins. Run with the dev
override's all-interfaces `8081` port, that lets any LAN caller forge `CF-Connecting-IP` and skip
every per-client rate limit. A curl cookie jar is committed at `backend/cookies.txt`.
`docs/ops/BACKUPS.md` starts rest-server with `--no-auth`, and wrongly claims restic enforces
append-only, so any LAN device can delete the only off-NAS copy. Nothing watches
`uv.lock`, `package-lock.json` or the base images, CI never audits, and some actions and every
`FROM` float on tags. After this phase the trusted-proxy value lives only in the prod
overlay, the dev port binds to localhost, the jar is gone, the backup repo needs credentials,
and dependency drift opens PRs and fails a weekly audit.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Duplicate key | `.env.example:76` (`=0`, keep) and `:211` (`=1`, prod block — remove) |
| Prod overlay app service | `docker-compose.prod.yml` (app service block; `cloudflared` has its own `environment:` at ~line 49) |
| Dev override | `docker-compose.override.yml` (`ports: - "8081:8000"`) |
| Compose tests | `backend/tests/test_ops_compose.py` (`_run_compose`, `empty_env_file`, `token_env_file`; asserts `published == "8081"` at ~lines 104 and 280) |
| Trusted-proxy contract doc | `docs/ops/SECURITY.md` `## The EVERTOLD_TRUSTED_PROXY contract` |
| Jar | `backend/cookies.txt`; `.gitignore` lines 39-41 (`jar`, `*.cookiejar`) |
| Backups doc | `docs/ops/BACKUPS.md` `## 3. One-time desktop setup` (~line 83) |
| Restic env | `.env.example` `RESTIC_REPOSITORY` (~line 229) and its comment block |
| Restic consumers | `ops/backup/restic-backup.sh`, `ops/Dockerfile.backup`, any `RESTIC_REPOSITORY` echo (grep) |
| Dependabot | `.github/dependabot.yml` (github-actions only) |
| Workflows | `.github/workflows/ci.yml` (`extractions/setup-just@v4`, `actions/setup-node@v6` unpinned), `.github/workflows/e2e.yml` (all unpinned) |
| Audit recipe | `justfile` `audit:` (~line 404) |
| Base images | `Dockerfile` lines 2, 16, 36; `ops/Dockerfile.backup` line 4 |

## Approach
Config and docs only, plus one new workflow. **#40.** `.env.example` keeps one key, default
`0`. `docker-compose.prod.yml` sets `EVERTOLD_TRUSTED_PROXY=1` in the app service's
`environment:`, which compose ranks above `env_file`, so production is right whatever `.env` says.
The dev override binds `${EVERTOLD_DEV_BIND:-127.0.0.1}:8081:8000`, so LAN phone testing over compose
is an explicit opt-in. **#41.** `git rm` the jar and ignore `cookies.txt`. History is not
rewritten (the backlog's own condition). **#42.** rest-server gets `--htpasswd-file` plus
`--private-repos` with the user `evertold`, which matches the existing `C:\restic-repos\evertold`
path, so nothing moves. Credentials go into `RESTIC_REPOSITORY`. The false append-only claim is
removed. **#43a.** Dependabot for uv, npm, docker and docker-compose, with minor and patch updates
grouped. A weekly `audit.yml` runs `just audit`. Every `uses:` is pinned to a commit SHA and every
`FROM` to a digest, and dependabot keeps both current.

## Implementation Steps
**Model profile:** 0 opus · 7 sonnet · 0 haiku

### Step 1 — One `EVERTOLD_TRUSTED_PROXY`; localhost dev port (#40)
**Model:** sonnet — config edit with compose tests as backstop
- `c:\Users\localuser\dev\evertold\.env.example`: delete line 211 and its three-line comment above it
  (`# On only here: ...`). Rewrite the comment above line 76:
  ```
  # Whether an upstream proxy's client-IP header may be believed. Keep 0 here.
  # docker-compose.prod.yml sets 1 for the app itself, because the tunnel-only production
  # stack is the one shape where CF-Connecting-IP cannot be forged. 1 on any directly
  # published port is a rate-limit bypass (docs/ops/SECURITY.md).
  ```
  In the `# --- Production (tunnel-only)` block, add one comment line in place of the removed key:
  `# EVERTOLD_TRUSTED_PROXY is set to 1 by docker-compose.prod.yml — do not add it here.`
  Add under the dev section (or the top of the file if there isn't one), comment above:
  ```
  # Host address the dev compose override publishes port 8081 on. 127.0.0.1 keeps it off the
  # LAN; set 0.0.0.0 only to test from a phone, and only with EVERTOLD_TRUSTED_PROXY=0.
  EVERTOLD_DEV_BIND=127.0.0.1
  ```
- `c:\Users\localuser\dev\evertold\docker-compose.prod.yml`: in the `app:` service (create the key if
  absent; read the file first), add
  ```yaml
  environment:
    # The tunnel is this stack's only ingress, so CF-Connecting-IP is the edge's word,
    # not a caller's. Wins over env_file — prod is correct whatever .env says (BACKLOG #40).
    - EVERTOLD_TRUSTED_PROXY=1
  ```
- `c:\Users\localuser\dev\evertold\docker-compose.override.yml`: `- "${EVERTOLD_DEV_BIND:-127.0.0.1}:8081:8000"`
  and update its header comment.
- `docs/ops/SECURITY.md` trusted-proxy section: replace any `.env` instruction with "set by
  `docker-compose.prod.yml`". Tell the human, in the step summary only and never by editing it,
  to check their own untracked `.env` for a second `EVERTOLD_TRUSTED_PROXY` line.

### Step 2 — Compose and env-template tests (#40)
**Model:** sonnet — extends a named test file
`c:\Users\localuser\dev\evertold\backend\tests\test_ops_compose.py` (these are `ops`-marked, run by
`just test-api-ops`):
- Extend the dev-override test: the 8081 port's `host_ip == "127.0.0.1"`.
- New `test_prod_compose_forces_trusted_proxy`: `docker compose -f docker-compose.yml -f docker-compose.prod.yml config --format json`
  with `token_env_file` containing `EVERTOLD_TRUSTED_PROXY=0`. The app's `environment["EVERTOLD_TRUSTED_PROXY"] == "1"`.
- New pure test, no docker, in `backend/tests/test_env_example.py` (`ops` marker, if the file's
  peers carry it): parse `.env.example` lines matching `^[A-Z][A-Z0-9_]*=`. Assert there are no
  duplicate keys and that no value contains ` #` (the inline-comment rule from the user's global
  instructions).

### Step 3 — Remove the cookie jar (#41)
**Model:** sonnet — two commands and one line
`git rm backend/cookies.txt`. In `c:\Users\localuser\dev\evertold\.gitignore`, under
`# curl cookie jars (dev/test session tokens)`, add `cookies.txt`. Run `git ls-files | grep -i -E "cookie|(^|/)jar$"`
and confirm nothing remains tracked.

### Step 4 — Authenticated rest-server (#42)
**Model:** sonnet — doc rewrite against a named section
`c:\Users\localuser\dev\evertold\docs\ops\BACKUPS.md` § 3:
- Step 3 command becomes
  `C:\rest-server\rest-server.exe --path C:\restic-repos --listen :8000 --htpasswd-file C:\rest-server\.htpasswd --private-repos`.
- New sub-step before it, "Create the password file". Generate a bcrypt entry for user
  `evertold` without installing Apache, using the Docker Desktop already on that PC:
  `docker run --rm httpd:2.4-alpine htpasswd -nbB evertold <a long random password>` → save the
  output line as `C:\rest-server\.htpasswd`. Store the password with the restic password
  backup.
- Replace the `--no-auth is deliberate ...` paragraph with the accurate model. `--private-repos`
  confines the `evertold` user to `/evertold/`, and the existing repository directory already
  has that name, so nothing moves. Append-only is not used, because `restic forget --prune`
  (`ops/backup/restic-backup.sh`) needs delete rights. Credentials cross the LAN in plain HTTP,
  which is a residual risk. Snapshot contents stay encrypted client-side.
- Update the Task Scheduler step's arguments to match.
- Add a "Migrating an existing desktop" note: stop the task, create `.htpasswd`, update task
  arguments, update `.env`, run `just nas-env`, and check the next nightly status.
- `c:\Users\localuser\dev\evertold\.env.example`: `RESTIC_REPOSITORY=rest:http://evertold:CHANGE-ME@desktop.lan:8000/evertold/`
  with the comment above stating that the user/password match the desktop's `.htpasswd`.
- `grep -rn "RESTIC_REPOSITORY" ops scripts backend/src docs` and make sure nothing echoes or logs
  the full value. The backup screen uses `RESTIC_REPOSITORY_LABEL`. Mask any echo you find
  (`${RESTIC_REPOSITORY%%@*}` style is wrong, since it keeps the password; print the label instead).

### Step 5 — Dependabot ecosystems (#43a)
**Model:** sonnet — config file
`c:\Users\localuser\dev\evertold\.github\dependabot.yml`: keep the `github-actions` entry. Add entries,
each `schedule: interval: "monthly"`, `open-pull-requests-limit: 3`, with a `groups:` block
grouping `update-types: ["minor","patch"]` into one PR:
- `package-ecosystem: "uv"`, `directory: "/backend"`, commit prefix `deps(api)`
- `package-ecosystem: "npm"`, `directory: "/frontend"`, prefix `deps(web)`
- `package-ecosystem: "docker"`, `directories: ["/", "/ops"]`, prefix `deps(image)`
- `package-ecosystem: "docker-compose"`, `directory: "/"`, prefix `deps(compose)`. Comment that
  cloudflared/litestream bumps still follow `docs/ops/UPDATE.md`, and that a PR is a prompt, not
  an auto-merge.
Check the ecosystem names against GitHub's current dependabot options reference (one lookup). If
`docker-compose` is not a supported value, drop that entry and note it in the step summary.

### Step 6 — Scheduled audit workflow and SHA pins (#43a)
**Model:** sonnet — new workflow modelled on `ci.yml`
- New `c:\Users\localuser\dev\evertold\.github\workflows\audit.yml`: `name: Audit`; `on: schedule: - cron: '41 6 * * 1'`
  (off the hour, like e2e.yml) plus `workflow_dispatch`; `permissions: contents: read`; one job
  `audit` on `ubuntu-latest`, `timeout-minutes: 15`. Steps: checkout, setup-just, setup-uv (cache
  on `backend/uv.lock`), setup-node (`node-version-file: frontend/.nvmrc`, cache npm,
  `cache-dependency-path: frontend/package-lock.json`), `uv sync --locked` in `backend`, `npm ci`
  in `frontend`, `just audit`. Copy step shapes from `ci.yml`.
- SHA-pin every `uses:` in `ci.yml`, `e2e.yml` and `audit.yml` that is not already pinned. Resolve each
  with `gh api repos/<owner>/<repo>/commits/<tag> --jq .sha`, and write
  `uses: owner/repo@<sha> # <tag>`, matching the existing `actions/checkout` line. Use the same SHA
  for the same action in every file (e2e.yml uses `actions/checkout@v6`. Move it to ci.yml's
  pinned v7.0.1 only if nothing in e2e.yml relies on v6 behaviour; otherwise pin v6's SHA).
  Afterwards, `grep -n "uses:" .github/workflows/*.yml | grep -v "@[0-9a-f]\{40\}"` must print nothing.

### Step 7 — Digest-pin base images, then backlog (#43a)
**Model:** sonnet — mechanical with a lookup per image
- For each `FROM` in `c:\Users\localuser\dev\evertold\Dockerfile` (`node:24-slim`,
  `ghcr.io/astral-sh/uv:python3.13-bookworm-slim` ×2) and `ops/Dockerfile.backup` (`alpine:3.21`),
  get the index digest with `docker buildx imagetools inspect <ref> --format "{{json .Manifest.Digest}}"`.
  Rewrite as `FROM <ref>@sha256:<digest>`, keeping `AS <stage>`. Both uv stages must carry the same
  digest, because the venv symlinks rely on an identical base (see the Dockerfile comment at line 34).
- Run `just compose-check` to make sure the build still resolves. If it does not build images, run
  `docker compose build app`.
- `c:\Users\localuser\dev\evertold\docs\BACKLOG.md`: remove #40, #41 and #42 from `## Open`, adding closing
  paragraphs. Edit #43's text down to what remains: "app container runs as root; phase 6 of
  `plans/security-review-low-fixes/`". Adjust the intro range.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `test_dev_bare_compose_publishes_override_port_and_has_no_cloudflared` (extended) | `empty_env_file`, bare `docker compose config` | 8081 published with `host_ip == "127.0.0.1"` |
| `test_dev_bind_override_is_honoured` | env file with `EVERTOLD_DEV_BIND=0.0.0.0` | `host_ip == "0.0.0.0"` |
| `test_prod_compose_forces_trusted_proxy` | `token_env_file` + `EVERTOLD_TRUSTED_PROXY=0` | app environment `EVERTOLD_TRUSTED_PROXY == "1"` |
| `test_prod_compose_with_token_set_publishes_no_port` (existing) | unchanged | still passes |
| `test_env_example_has_no_duplicate_keys` (`test_env_example.py`) | parse `.env.example` | no key twice |
| `test_env_example_has_no_inline_comments` | same | no value contains `" #"` |

## Verification
- `just check-fast`
- `just test-api-ops` (required: touches `docker-compose*.yml`, `ops/` and deploy config)
- `just compose-check`
- `grep -n "uses:" .github/workflows/*.yml | grep -v "@[0-9a-f]\{40\}"`: prints nothing.
- `git ls-files backend/cookies.txt`: prints nothing.
- After merge (human): run `Audit` once via `workflow_dispatch` on GitHub and check it goes green.
  Redo the desktop rest-server per the new BACKUPS.md § 3 and update the real `.env`
  `RESTIC_REPOSITORY`, then `just nas-env`. The next morning's backup screen should show restic
  green.
