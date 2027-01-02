set windows-shell := ["sh", "-c"]

# Recipe arguments reach the shell as real positional parameters, so variadic recipes can
# forward them with `"$@"`. Interpolating `{{args}}` instead would splice them into the
# command line as unquoted text for the shell to re-split, turning
# `just ckpt-save alpha-1 --note "manual smoke"` into two arguments and an argparse error.
set positional-arguments := true

# Recipes launch Windows PowerShell 5.1 (`powershell -File scripts/*.ps1`). Run from a pwsh 7
# terminal, an inherited PSModulePath lists pwsh 7's module folders first, so 5.1 loads pwsh 7's
# Microsoft.PowerShell.Utility -- which lacks 5.1's script-defined Get-FileHash, breaking
# nas-checkpoint push/pull. pwsh scrubs this itself only when *it* starts powershell.exe; here
# sh does, so drop the variable and let each PowerShell rebuild its own default path.
unexport PSModulePath

# Host port for the local API (dev-api, dev-api-lan, serve-prod). Not 8000: docs/ops/BACKUPS.md
# puts the family's backup rest-server there, often on this same PC. scripts/demo.ps1 and
# frontend/vite.config.ts hold the same number (backend/tests/test_dev_server_ports.py).
dev_api_port := "8010"

# Wraps the gate recipes' commands: a passing run prints its last 3 lines, a failing run prints
# everything. Output stays in the conversation and is re-read every turn, so dots are not free.
# Underscore-prefixed so test_ci_workflow.py's recipe regex does not read it as a recipe.
# It must expand to ONE simple command (`sh -c '…' _q CMD…`), so `{{_q}} A && {{_q}} B` chains
# like plain commands. A `run() {…}; run` expansion put a `;` mid-chain and the recipe's exit
# status became B's alone: lint failures passed silently
# (tests/test_justfile_quiet_wrapper.py). `'''` is a raw string, so the body reads verbatim.
_q := '''sh -c 'out=$("$@" 2>&1) || { rc=$?; printf "%s\n" "$out"; exit $rc; }; printf "%s\n" "$out" | tail -n 3' _q'''

# List available recipes
default:
    @just --list

# Install backend and frontend deps, the Playwright browsers, and the git hooks
#
# Re-run after any @playwright/test bump: each version pins its own browser build, and
# `test-e2e` fails every test at launch ("Executable doesn't exist") until it is downloaded.
# Same browsers as e2e.yml's download step (tests/test_ci_workflow.py keeps them equal).
setup:
    cd backend && uv sync
    cd frontend && npm install
    cd frontend && npx playwright install chromium webkit
    just install-hooks

# Point git at the tracked hook dir (.githooks/): pre-commit = format staged files
# (scripts/format-staged.sh) -> gitleaks staged scan -> local denylist scan; commit-msg =
# denylist scan of the message; pre-push = maintainer-only history scan (no-op without the
# scanner). Once per clone; `just setup` runs it.
install-hooks:
    git config core.hooksPath .githooks

# Run the API with auto-reload (dev). Claim links point at the Vite dev server (:5173),
# not the API's own port, since that's where the SPA's /join route actually lives.
dev-api:
    cd backend && EVERTOLD_PUBLIC_BASE_URL=http://localhost:5173 uv run uvicorn evertold.main:app --reload --port {{dev_api_port}}

# Same as dev-api, but bound to the LAN and pointing claim links at a real IP instead of
# localhost, so a QR code scanned from another device (e.g. testing the join flow on a
# phone) actually resolves. `localhost` in a link only ever means "this device" — it can
# never work from a second device by construction. Pass your machine's LAN IP:
# `just dev-api-lan 192.168.1.23` (see `ipconfig` / `ifconfig` for the address). Pair with
# `dev-web-lan`.
#
# Always plain http by construction (a LAN IP is never a browser-trusted secure context,
# unlike localhost), so the Secure cookie flag has to come off here too — otherwise the
# session cookie from /api/claim is silently dropped and the second device never signs in.
dev-api-lan ip:
    cd backend && EVERTOLD_PUBLIC_BASE_URL=http://{{ip}}:5173 EVERTOLD_COOKIE_SECURE=0 uv run uvicorn evertold.main:app --reload --host 0.0.0.0 --port {{dev_api_port}}

# Backend tests
test-api:
    @cd backend && {{_q}} uv run pytest -x -q -n auto --no-header --tb=short

# The backend suite minus the `ops` marker: everything Python or Svelte feature work can
# actually break. This is `check-fast`'s backend leg, and the only recipe in the repo that
# filters the suite — `test-api`, `ci-api` and `.github/workflows/ci.yml` all still run
# every test, so nothing is ever skipped for more than one push cycle. The deselected set
# is scripts/, ops/, docker-compose*.yml and the deploy toolkit; run it with `test-api-ops`.
# See docs/TEST-PERFORMANCE.md §T4.
test-api-fast:
    @cd backend && {{_q}} uv run pytest -x -q -n auto --no-header --tb=short -m "not ops"

# Only the `ops` set: the tests that shell out to bash/powershell/docker compose to check
# `scripts/`, `ops/`, `docker-compose*.yml` and the deploy scripts. A plan touching any of those
# names this recipe in its `## Verification` block (CLAUDE.md § Workflow).
#
# Serial on purpose — no `-n auto`. These are the exact tests the qa-boundary-tester memory
# `qa-boundary-tester-msys-bash-xdist-timeout` records as flaking under `-n auto` on this
# box: Git Bash/MSYS fork-exec contention across 16 workers pushes a normally-sub-second
# `bash -n` past its subprocess timeout, and the same test passes every time in isolation.
# The set is small enough that serial is affordable, so it is also flake-free.
test-api-ops:
    @cd backend && {{_q}} uv run pytest -x -q --no-header --tb=short -m ops

# Scan for the maintainer's private strings (untracked .publish-denylist; format in
# scripts/privacy_scan.py). Default: tracked files + paths. `--history`: every blob, path,
# commit message, author/committer and ref reachable from all refs (release phase 6).
# No denylist (CI, contributors) -> prints SKIPPED and exits 0, so this is not in check-fast.
privacy-scan *args:
    uv run --no-project --python 3.13 python scripts/privacy_scan.py "$@"

# Secret scan of the full git history with the repo's .gitleaks.toml (fixture allowlists
# inside). CI's `secrets` job runs exactly this. Needs gitleaks on PATH
# (winget install Gitleaks.Gitleaks / brew install gitleaks).
secret-scan:
    gitleaks git --config .gitleaks.toml --redact --no-banner .

# Release phase 6: rewrite history into a scratch clone (../evertold-publish by default) and
# verify it — never pushes. Needs git-filter-repo, gitleaks, uv and the untracked
# .publish-denylist + .publish-mailmap. Runbook: plans/complete/public-release/GO-PUBLIC-CHECKLIST.md.
publish-rewrite *args:
    bash scripts/publish_rewrite.sh "$@"

# Relative links, #anchors and image alt text in every tracked/untracked *.md outside
# plans/complete/ (scripts/check_links.py, stdlib only). check-fast and CI already run it via
# backend/tests/test_check_links.py; this recipe just prints the readable report.
lint-docs:
    cd backend && uv run python ../scripts/check_links.py ..

# Backend lint + format check. `alembic` is in scope too: migrations are hand-edited after
# autogenerate, so they drift like any other source file — and one had already slipped
# through while the scope was `src tests` alone. Then basedpyright (config and
# baseline policy in backend/pyproject.toml): only errors absent from
# backend/.basedpyright/baseline.json fail. Ruff ~1s, basedpyright ~19s (2026-11-28, dev box).
lint-api:
    @cd backend && {{_q}} uv run ruff check --output-format concise src tests alembic ../scripts && {{_q}} uv run ruff format --check src tests alembic ../scripts && {{_q}} uv run basedpyright

# The transcriber worker (worker/transcriber/): its own uv project, tested without the heavy
# `engine` extra -- the tests drive a fake engine. Part of check-fast because it is fast (<5s).
test-worker:
    @cd worker/transcriber && {{_q}} uv run pytest -x -q --no-header --tb=short

lint-worker:
    @cd worker/transcriber && {{_q}} uv run ruff check . && {{_q}} uv run ruff format --check .

# The real image and engine: builds with the `tiny` model, transcribes the committed clips with
# no network, fails on any outbound attempt (telemetry), checks the default CMD. Needs Docker, so
# it is in no `check*` tier; CI runs it when worker/transcriber changes
# (.github/workflows/worker-image.yml).
smoke-worker:
    bash worker/transcriber/smoke/run.sh

# The backend gate as GitHub Actions actually runs it: Linux, a uv-managed CPython, and a
# 4-CPU quota. Reproduces the CI-only failure classes a Windows `just lint-api test-api`
# cannot -- thread-scheduling races that only lose the coin-flip on a small contended
# runner, POSIX path/permission behaviour, and SQLite version differences (a Windows
# CPython ships 3.49, the runner's managed CPython 3.50, Debian's system python 3.40, and
# `PRAGMA optimize` genuinely behaves differently across them). ~5 minutes, no push.
#
# Details that are load-bearing:
#   * `--cpus 4` is a CPU *quota*, not a core count -- `-n auto` inside still sees the
#     host's cores and starts that many workers, so contention is at least as harsh as the
#     4-vCPU runner's. That is the point: this is a flake amplifier, not a simulator.
#   * `UV_PYTHON_PREFERENCE=only-managed` is what pins the interpreter (and therefore the
#     bundled SQLite) to the runner's. Without it the image's Debian python is picked up
#     and tests fail here that pass in CI, which is worse than no reproducer at all.
#   * `UV_PROJECT_ENVIRONMENT=/opt/venv` keeps the container's Linux venv out of the
#     bind-mounted `backend/.venv`, which is a Windows build the host still needs.
#   * The container runs the real `lint-api` / `test-api` recipes through `just` (from
#     PyPI's `rust-just`) rather than re-typing their commands, for the same anti-drift
#     reason ci.yml does -- see backend/tests/test_ci_workflow.py.
#
# Run the backend gate the way CI runs it: Linux, the runner's CPython, 4 CPUs (needs Docker)
ci-api:
    MSYS_NO_PATHCONV=1 docker run --rm --cpus 4 -e UV_PROJECT_ENVIRONMENT=/opt/venv -e UV_PYTHON_PREFERENCE=only-managed -e UV_PYTHON=3.13 -v "{{ replace(justfile_directory(), '\', '/') }}":/repo -w /repo ghcr.io/astral-sh/uv:bookworm sh -c "uv tool run --from rust-just just lint-api test-api"

# Auto-fix lint + reformat backend
fix-api:
    cd backend && uv run ruff check --fix src tests alembic && uv run ruff format src tests alembic

# Apply migrations to the local DB
migrate:
    cd backend && uv run alembic upgrade head

# New migration: just revision "message"
revision message:
    cd backend && uv run alembic revision -m "{{message}}"

# Rebuild the full-text search index from `entry`. Run this after restoring the database
# from a backup — the FTS triggers cannot have fired for rows a restore wrote directly.
# Safe to run at any time; it only ever rewrites `entry_fts`, never an entry.
rebuild-index:
    cd backend && uv run python -m evertold.search.maintenance

# Run the SPA dev server (Vite, proxies /api to dev-api)
dev-web:
    cd frontend && npm run dev

# Same as dev-web, but bound to the LAN (0.0.0.0) so another device can reach the Vite
# dev server. Pair with dev-api-lan.
dev-web-lan:
    cd frontend && npm run dev -- --host 0.0.0.0

# One-command demo environment: wipe the local database, seed a whole family (Steward,
# two Journalers, four Viewers, entries in every share/trash/draft state, a full prompt
# pile), start both servers, and open the browser already signed in. Local testing only —
# every password and claim link it prints is public by construction.
# Args pass straight through: `just demo -Persona ruth -Bulk 200`
demo *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/demo.ps1 "$@"

# Re-seed only: wipe and rebuild the demo data without touching running servers. Useful
# when a test run has dirtied the data but the dev servers are still fine.
demo-seed *args:
    cd backend && uv run python -m evertold.demo_seed --json ../.demo/personas.json --base-url http://localhost:5173 "$@"

# Start the servers against the database that is already there — no wipe, no re-seed. This
# is how you get back into the app after `just ckpt-restore` (or any hand-built state worth
# keeping): a plain `just demo` would re-seed straight over it. Sessions survive, so the
# browser opens already signed in; the claim links from the first seed are spent.
demo-resume *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/demo.ps1 -NoSeed "$@"

# Stop the servers `just demo` started.
demo-stop:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/demo.ps1 -Stop

# --- Test-state checkpoints -------------------------------------------------------------
# A checkpoint is a verified snapshot of the WHOLE local instance: people, journals, entries,
# facts, audiences AND device sessions — so after `ckpt-restore` every persona is still signed
# in on every device. Build state through the app, freeze it, break it, revert. Not a backup:
# `docs/ops/BACKUPS.md` owns backups. See docs/ops/CHECKPOINTS.md.

# Mark this instance as disposable so `ckpt-restore` will overwrite it without --force.
# NEVER run this against a real family's database.
ckpt-enable:
    cd backend && uv run python -m evertold.checkpoint enable

# Save the current state under a name: `just ckpt-save alpha-1 --note "before the invite flow"`
ckpt-save name *args:
    cd backend && uv run python -m evertold.checkpoint save "$@"

# Revert to a named checkpoint. Always auto-saves the current state first (as _pre-restore-*),
# so this is undoable. Stop `just demo` first — the API must not hold the database open — and
# come back with `just demo-resume`, never `just demo` (which re-seeds over the restore).
ckpt-restore name *args:
    cd backend && uv run python -m evertold.checkpoint restore "$@"

# List saved checkpoints, newest first. `just ckpt-list --all` also shows the internal
# _pre-restore-* auto-saves, which is where an accidental restore is undone from.
ckpt-list *args:
    cd backend && uv run python -m evertold.checkpoint list "$@"

# Retire a checkpoint. Renames it aside rather than deleting; pruned automatically later.
ckpt-delete name:
    cd backend && uv run python -m evertold.checkpoint delete {{name}}

# One named checkpoint's metadata as JSON.
ckpt-show name:
    cd backend && uv run python -m evertold.checkpoint show {{name}}

# --- Checkpoints on the NAS -------------------------------------------------------------
# Same checkpoints, on the family NAS. Operations run inside the app container; the files
# live in <repo>/data/checkpoints on the NAS host. See docs/ops/CHECKPOINTS.md.

# List the checkpoints saved on the NAS.
ckpt-nas-list *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-checkpoint.ps1 -Action list "$@"

# Snapshot the NAS instance's current state under a name. Safe while the app is running.
# `-Name "$@"` (not {{args}}) so `-Note "two words"` reaches nas-checkpoint.ps1 as one
# argument -- {{args}} splices unquoted and the shell would re-split it (see justfile's
# `positional-arguments` note above). `name` supplies $1; -Name binds it and the rest of
# "$@" (e.g. -Note/-Overwrite) is parsed by nas-checkpoint.ps1 itself.
ckpt-nas-save name *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-checkpoint.ps1 -Action save -Name "$@"

# Revert the NAS instance to a named checkpoint. STOPS the app container for the duration and
# starts it again afterwards, even if the restore fails. Prompts unless -Force.
ckpt-nas-restore name *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-checkpoint.ps1 -Action restore -Name "$@"

# Copy a local checkpoint up to the NAS (verifies the digest after transfer).
ckpt-push name *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-checkpoint.ps1 -Action push -Name "$@"

# Copy a NAS checkpoint down to the dev box, to reproduce a tester's state locally.
ckpt-pull name *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-checkpoint.ps1 -Action pull -Name "$@"

# Frontend unit tests
test-web:
    @cd frontend && {{_q}} npm run test:unit -- --run --reporter=dot

# Frontend lint + format check + typecheck
lint-web:
    @cd frontend && {{_q}} npm run lint && {{_q}} npm run check

# Auto-fix formatting in the frontend
fix-web:
    cd frontend && npm run format

# Regenerate the PWA icons from static/icons/icon.svg (output is committed)
icons:
    cd frontend && npm run icons

# Build the SPA to frontend/build
build-web:
    cd frontend && npm run build

# Build everything that has a build step (the backend has none; the image is `docker compose build`)
build: build-web

# Build the SPA and serve it from FastAPI (production shape, no Vite)
serve-prod: build-web
    cd backend && EVERTOLD_STATIC_DIR=../frontend/build EVERTOLD_PUBLIC_BASE_URL=http://localhost:{{dev_api_port}} uv run uvicorn evertold.main:app --port {{dev_api_port}}

# Playwright e2e against the built app (desktop + iPhone projects)
#
# The two projects are named explicitly. Bare `npx playwright test` runs *every* project,
# so this was silently pulling in the five device-matrix profiles as well — running them
# once here and again in `test-matrix`, and stacking all seven into one `fullyParallel`
# run against the single uvicorn+SQLite server. That contention, not any product fault,
# is what failed 134 of 319 tests; the same suite is green when the two halves run apart.
# The split itself is still right — seven projects in one `fullyParallel` run is browser load,
# not just server load — but the "single uvicorn+SQLite server" half of that reasoning is now
# frontend/e2e/instances.ts's job: each worker boots its own backend.
test-e2e: build-web
    cd frontend && npx playwright test --project=desktop-chromium --project=mobile-iphone

# The FULL device matrix, all five profiles: ux-rules + a11y + perf across iPad, Android, a
# small laptop, and a 200% font-scale pass on both phones — 195 tests, 39 per profile.
# Separate from `test-e2e` because these projects run the audit specs only; see the
# testMatch/auditOnly note in playwright.config.ts for what each project is for.
#
# WHERE THIS RUNS: `.github/workflows/e2e.yml`'s `device-matrix` leg, nightly, on its own
# runner. Nothing local invokes it — `check-full` runs `test-matrix-fast` instead (T5 in
# docs/TEST-PERFORMANCE.md). Running it here by hand is still the right move when you are
# changing shared layout, the bottom bar, or Tailwind config and want the whole five-profile
# answer now rather than tomorrow morning; budget 8m12s (2026-09-05, pre-T3) or 3.4m
# (2026-09-05, post-T3 per-worker instances) on this box.
#
# The full 5-profile device matrix (audit specs). Nightly in CI; by hand for layout work
test-matrix: build-web
    cd frontend && npx playwright test --project=iphone-200pct --project=android-pixel --project=android-pixel-200pct --project=ipad --project=laptop-small

# The device matrix trimmed to the two profiles that have ever caught a distinct failure:
# the 200% font-scale passes on WebKit (`iphone-200pct`) and Chromium
# (`android-pixel-200pct`). 78 tests, measured 2026-09-08 on the 16-core Windows dev box at
# 1.9m for the Playwright run and 124s wall including `build-web` — 72 passed, 6 skipped.
# This is `check-full`'s device-matrix leg, and it is short enough to name directly in a
# plan's `## Verification` block when the change touches shared layout or the bottom bar.
#
# Those 6 skips are the whole "one engine each" argument, measured rather than asserted: they
# are exactly the Chromium-only tests skipping on the WebKit half — perf.spec.ts's three
# CDP-throttled bounds, a11y.spec.ts's offline/service-worker check, and its two
# focus-ring/keyboard walks. Drop `android-pixel-200pct` and all six stop running locally.
#
# Why these two and not the other three — from `docs/UX-AUDIT.md`'s device table and findings
# list (phases 1-6, the only per-profile evidence this repo has):
#   * The 200% profiles produced the only two device-matrix findings on record: finding 2
#     (blocker — the bottom bar's `flex-wrap` row put each tab on its own line and overflowed
#     a 320px viewport sideways, leaving "My Journal" unreachable) and finding 4 (polish,
#     ticketed — header plus bottom bar consuming a 390x664 viewport). Neither reproduced on
#     any other profile. `ux-rules.spec.ts`'s "every tab stays on screen and clear of the
#     content at any font scale" is finding 2's regression lock: it runs on every project, but
#     only at `fontScale: 2` does it put the layout into the state that failed. That file says
#     so itself at its "no elder-facing screen scrolls horizontally" test — "this is the test
#     that earns the 200%-font projects their keep".
#   * `ipad`: "PASS — no problems apparent" (UX-AUDIT device table, 8/13/26). Never a finding.
#   * `laptop-small`: 37/37 green at 1366x768, "no reflow, no clipped tab bar, no axe
#     violations at serious/critical" (8/14/26). Never a finding, and its viewport is the
#     closest of the five to `desktop-chromium`, which every push already exercises.
#   * `android-pixel`: never a finding. Its one distinctive job is `perf.spec.ts`, which
#     already runs on `desktop-chromium` inside `test-e2e` under the same in-spec CDP 4x-CPU
#     and Fast-3G throttle — the profile changes viewport and UA, not the throttling.
#
# One engine each is deliberate, not a coincidence of picking the 200% pair: `perf.spec.ts`
# and `a11y.spec.ts`'s focus-ring walk both skip on WebKit, so `android-pixel-200pct` is what
# keeps them in the local pass, and `iphone-200pct` is what keeps WebKit reflow in it.
#
# Trimming here loses no coverage anywhere: the nightly `device-matrix` leg still runs all
# five profiles, and `backend/tests/test_ci_workflow.py` pins both halves — this recipe's
# projects must stay a subset of `test-matrix`'s, and e2e.yml's leg must stay `test-matrix`.
#
# The device matrix trimmed to the two 200% font-scale profiles — check-full's matrix leg
test-matrix-fast: build-web
    cd frontend && npx playwright test --project=iphone-200pct --project=android-pixel-200pct

# The onboarding friction drill: a genuinely fresh instance, bootstrapped, populated, and
# claimed on three separate devices, ending with Grandma's first answer reaching her family.
# Its own config and its own scratch database — the main e2e instance has already spent its
# one bootstrap in global-setup.ts, so the drill cannot share it. Never touches ./data.
# Not part of `check`: it rebuilds a database from scratch and the gate already runs long.
# Pinned to desktop-chromium: playwright.drill.config.ts has no globalSetup (the bootstrap IS
# the first assertion), so two projects sharing its one webServer would race for that one-time
# bootstrap. For a WebKit pass, wipe drill-data again and run with --project=mobile-iphone.
drill-onboarding: build-web
    cd frontend && rm -rf test-results/drill-data
    cd frontend && npx playwright test --config playwright.drill.config.ts --project=desktop-chromium

# Regenerate docs/images/*.png from the fictional demo family (demo_seed) — iPhone 13 at
# DPR 2 and desktop 1280x800 — via playwright.screenshots.config.ts. Re-run after a UI change
# that touches a pictured screen; commit the PNGs. backend/tests/test_docs_structure.py caps
# each at 200 KB.
screenshots: build-web
    cd frontend && rm -rf test-results/shots-data
    cd frontend && npx playwright test --config playwright.screenshots.config.ts

# Compose smoke test (requires Docker; runs on any Docker host)
smoke:
    bash scripts/compose-smoke.sh

# The README/docs/QUICKSTART.md trial, followed literally from a clean copy of the working
# tree (no .env, no data/). Needs Docker and port 8081 free. CI: .github/workflows/compose-smoke.yml.
quickstart-smoke:
    bash scripts/quickstart-smoke.sh

# Restore drill: prove the backups actually restore. Quarterly; see docs/ops/RESTORE-DRILL.md.
# Runs in an isolated compose project against a scratch directory — it cannot touch ./data.
drill target="restic":
    bash scripts/restore-drill.sh --from {{target}}

# The Docker-host half of the gate: compose profiles, the compose smoke test, and a restore
# drill. Not part of `check`, which must stay runnable on a machine without Docker.
check-ops: compose-check prod-profile-check smoke quickstart-smoke
    bash scripts/restore-drill.sh --from restic

# Bring up the production stack: app + the ingress EVERTOLD_INGRESS picks (default the
# Cloudflare Tunnel). The explicit -f files suppress docker-compose.override.yml, which is
# what keeps port 8081 off the LAN.
prod-up:
    docker compose $(bash scripts/prod-compose-args.sh) up -d

# Rebuild and restart the production stack. This is what scripts/nas-update.sh runs.
prod-rebuild:
    docker compose $(bash scripts/prod-compose-args.sh) up -d --build

# Tail the production stack's logs.
prod-logs:
    docker compose $(bash scripts/prod-compose-args.sh) logs -f --tail 100

# Stop the production stack. Does not touch ./data.
prod-down:
    docker compose $(bash scripts/prod-compose-args.sh) down

# Copy the local .env to the NAS checkout (and chmod 600 it — /volume1/docker is
# world-readable on DSM and that file holds the tunnel token). Run this after changing any
# secret; `nas-deploy` does it for you. Args pass through: `just nas-env -DryRun`
nas-env *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-deploy.ps1 -SkipDeploy "$@"

# Push-button deploy: sync .env, run the NAS updater over ssh, then report the real outcome
# from deploy-status.json and a live health check. Exits non-zero on a failed deploy, so this
# is safe to chain. `just nas-deploy -Force` rebuilds even when the commit is already deployed.
nas-deploy *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-deploy.ps1 "$@"

# Tail the NAS stack's logs from here, without ssh'ing in by hand. Ctrl-C to stop.
nas-logs *args:
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts/nas-deploy.ps1 -SkipEnv -LogsOnly "$@"

# Validate that both compose profiles parse and resolve (catches a bad override or a
# missing required env var before it reaches the NAS). Not part of `check` — the Windows
# dev box has Docker but `check` must stay runnable without it.
#
# Schema-level only: a setting can be perfectly valid here and still be refused by the
# daemon at container-create time. `prod-profile-check` is the one that catches that.
compose-check:
    docker compose config -q
    docker compose $(bash scripts/prod-compose-args.sh) config -q

# Create (never start) the production containers on this host, with stub images, then tear
# them down — so a setting this kernel does not support fails on a throwaway project instead
# of half-way through a real deploy. See the header of scripts/prod-profile-check.sh.
prod-profile-check:
    bash scripts/prod-profile-check.sh

# Dependency vulnerability audit, both stacks. Advisory-database-backed, so it needs network
# access and its result can change without any code changing — which is the point.
#
# pip-audit has no way to audit an environment that contains a local editable install: even
# with --skip-editable, --strict still treats the skip itself as fatal (pypa/pip-audit#763),
# and evertold-backend is always installed editable under uv. So this audits a requirements
# list exported from uv.lock instead of the live environment — real dependencies only, --strict
# still means what it says.
#
# --strict also fails on any requirement PyPI cannot resolve, so everything not from the
# registry is left out by name: the project itself (--no-emit-project) and genekit, the
# first-party git dependency (--no-emit-package). Their own dependencies are still exported
# and audited. A new git/path dependency must be added here; backend/tests/test_ci_workflow.py
# (test_audit_export_omits_every_package_pypi_cannot_resolve) fails until it is.
audit:
    cd backend && uv export --format requirements.txt --no-hashes --no-emit-project --no-emit-package genekit 2>/dev/null > /tmp/evertold-pip-audit-reqs.txt
    cd backend && uv run pip-audit --strict -r /tmp/evertold-pip-audit-reqs.txt --progress-spinner off; status=$?; rm -f /tmp/evertold-pip-audit-reqs.txt; exit $status
    cd frontend && npm audit --audit-level=high

# --- Verification tiers ------------------------------------------------------------------
# Three tiers, sized by what can actually finish where they run. `~/.claude/hooks/
# implement_guard.py` denies backgrounding while an /implement-plan checkpoint is in flight and
# tells the caller to raise `timeout` instead — and 600000 ms is the Bash tool's hard maximum.
# So an agent-run gate has a hard 10-minute ceiling per command; a human at a terminal has
# none. Measured 2026-09-05 on the 16-core Windows dev box: lint-api ~1s, test-api 118.59s,
# lint-web 1m13s, test-web 36s, build-web ~20s, audit ~45s (the 3m24s figure here previously
# predated T1's Alembic-replay fixture fix; 118.59s is the corrected clean baseline).
# test-e2e and test-matrix re-measured 2026-09-05 after per-worker-instance isolation (T3):
# test-e2e 15m18s -> 5.1-5.3m (was 2 workers, now 6), test-matrix 8m12s -> 3.4m. Both stay in
# _OVER_CEILING below — one comfortable run on this box is not evidence for every box.
# The full analysis is docs/TEST-PERFORMANCE.md §T2/§T3; backend/tests/test_ci_workflow.py keeps
# these three definitions from drifting back over the ceiling.
#
# The device-matrix leg of the full tier is `test-matrix-fast` (two 200%-font-scale profiles,
# 78 tests), not `test-matrix` (all five, 195 tests) — see T5. The five-profile run is the
# nightly `device-matrix` job in e2e.yml and is not duplicated on a developer's machine; the
# two profiles kept locally are the only two with a recorded catch (docs/UX-AUDIT.md findings
# 2 and 4). The reasoning per profile lives on `test-matrix-fast` above.
#
# The backend leg is `test-api-fast` (measured 2026-09-08: 65.93s-72.78s, 3317 tests + 1
# skipped), not `test-api` (unfiltered, all 3462 collected — not re-timed here, since the
# unfiltered `-n auto` run is the one that reproduced the MSYS/xdist flake below; see §T4 for
# its last clean timing): `test-api-fast` deselects the `ops` marker
# (§T4), the tests that shell out to bash/powershell/docker compose to verify scripts/, ops/
# and docker-compose*.yml. That takes check-fast's backend leg well under half its prior time
# on this box — a real saving, though one comfortable run here is not evidence for every box.
# The larger win is that `test-api-fast` cannot hit the MSYS/xdist `bash -n` timeout flake that
# `test-api` reproduced live on this box on 2026-09-08 (see §T4). `check-full` and CI still run
# the full, unfiltered suite via `test-api`. `just test-api-ops` (144 tests, ~105s serial) is
# the deselected set, run on its own or from a plan's `## Verification` block.

# The per-change gate: both stacks' lint and unit tests, no browser. ~5m15s, comfortably inside
# the 600s ceiling, so this is what /implement-plan Step 4 and the qa-boundary-tester handoff
# run (CLAUDE.md §Workflow). Same four recipes ci.yml runs on every push, in the same order:
# lint before tests, so formatting drift fails in seconds instead of after four minutes.
check-fast: lint-api test-api-fast lint-web test-web lint-worker test-worker

# Same recipe names as every other repo (check-fast, lint, test, fmt). `check` is NOT the fast tier
# here: it is the 25-minute check-full alias that docs and test_ci_workflow.py pin.
lint: lint-api lint-web

# Unit tests of both stacks, minus the `ops` set (see test-api-fast); CI runs the unfiltered suite.
test: test-api-fast test-web

# Auto-fix lint and formatting in both stacks
fmt: fix-api fix-web

# Playwright, narrowed to the specs a change actually touches:
#   just check-e2e-smoke e2e/revoke.spec.ts e2e/auth.spec.ts
# This is what every `## Verification` block under plans/complete/ was hand-rolling as a bare
# `npx playwright test <specs>`. The difference is that the two projects are pinned here exactly
# as `test-e2e` pins them: bare `npx playwright test` runs all seven projects, so an audit spec
# (ux-rules / a11y / perf) handed to it silently fans out across the five device-matrix profiles
# too — 3.5x the work for the same assertions, and the contention `test-e2e`'s comment above
# describes. Budget ~3s per test per project plus ~20s for build-web, and keep the list short
# enough to stay under 600s: roughly three functional specs, or one audit spec.
#
# At least one spec is required (`+specs`, not `*specs`) on purpose — with no argument Playwright
# runs the whole suite, which is the 15-minute command this tier exists to avoid. Arguments reach
# Playwright verbatim, so `-g` filters and other flags work too; note that an extra `--project=`
# *adds* a project rather than replacing the two below.
#
# `E2E_WORKERS=2` because every worker now boots its own uvicorn (`frontend/e2e/instances.ts`)
# and Playwright starts them sequentially — the full worker count's startup would dominate a
# two-spec run. The full count is what `test-e2e` and `test-matrix` get.
check-e2e-smoke +specs: build-web
    cd frontend && E2E_WORKERS=2 npx playwright test --project=desktop-chromium --project=mobile-iphone "$@"

# The whole gate, ~25 minutes: everything in check-fast plus both Playwright halves and the
# dependency audit. This is the human's pre-push gate — it cannot complete inside
# /implement-plan's 600s ceiling and must not be attempted from there.
#
# One deliberate difference from what `check` used to mean: the device-matrix leg is
# `test-matrix-fast` (the two 200%-font-scale profiles) rather than `test-matrix` (all five).
# That is the only place local coverage is narrower than the server's, and it is narrower on
# purpose — e2e.yml's nightly `device-matrix` job still runs the full five, so the three
# dropped profiles (`ipad`, `laptop-small`, `android-pixel`, none of which has ever produced a
# distinct finding — see `test-matrix-fast`) are still checked every night, just not twice.
# Everything else here is exactly what ci.yml (per push) and e2e.yml (nightly) enforce.
#
# The human's pre-push gate: check-fast + both Playwright halves + audit (~25 min)
check-full: lint-api test-api lint-web test-web lint-worker test-worker test-e2e test-matrix-fast audit

# The historical name, kept as an alias: docs/DEVELOPMENT.md, docs/UX-AUDIT.md and several completed plans
# say `just check`, and backend/tests/test_ci_workflow.py pins the name. An alias keeps all of
# them true without changing a single assertion or one minute of coverage.
check: check-full
