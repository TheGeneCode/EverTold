#!/usr/bin/env bash
# Quickstart smoke: proves that a stranger following docs/QUICKSTART.md from a fresh clone
# reaches a working Steward, a claimed Journaler and a working password reset.
#
# It reads the docs rather than duplicating them: the .env lines come from the
# `quickstart-env` marker block in docs/QUICKSTART.md, and the password-reset command is
# extracted from docs/USER-GUIDE.md and run (nearly) verbatim. Change a doc and this test
# follows it; break a doc and this test fails.
#
# It tests the WORKING TREE, not a commit: tracked plus untracked-not-ignored files are copied
# into a scratch folder, which is what a clone would see (never .env, never data/).
#
# Requires Docker with Compose v2 and port 8081 free. Runs under Git Bash on Windows (Docker
# Desktop) and on Linux CI. CI: .github/workflows/compose-smoke.yml.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/smoke.sh
. "$ROOT/scripts/lib/smoke.sh"
QS="$ROOT/docs/QUICKSTART.md"
UG="$ROOT/docs/USER-GUIDE.md"
BASE=http://localhost:8081

# A stranger has none of these set; a developer's shell might. COMPOSE_FILE would suppress
# the auto-merged docker-compose.override.yml (the 8081 port), COMPOSE_PROFILES could start
# extra services, EVERTOLD_DEV_BIND would override the .env interpolation.
unset COMPOSE_FILE COMPOSE_PROFILES EVERTOLD_DEV_BIND

# Preflight: the trial publishes 8081 (docker-compose.override.yml). If something already
# answers there, every request below would hit it instead of the trial stack.
if curl -fsS -o /dev/null "$BASE/api/health" 2>/dev/null; then
    echo "SMOKE FAIL: something already answers on port 8081 — stop your dev stack (docker compose down) first" >&2
    exit 1
fi

SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/evertold-quickstart.XXXXXX")"
WORK="$SCRATCH/evertold"

cleanup() {
    local status=$?
    set +e
    # Compose refuses to load the project without .env (env_file), and nothing was started
    # before it exists, so its absence means there is nothing to tear down.
    if [ -f "$WORK/.env" ]; then
        cd "$WORK" || true
        if [ "$status" -ne 0 ]; then
            smoke_dump_logs docker compose
        fi
        # Stop first so the app cannot write into data/ while it is being wiped.
        docker compose stop || true
        # On Linux the entrypoint chowns data/ to uid 10001 and the runner user cannot delete
        # its contents. The image starts as root (no USER line in the Dockerfile; only
        # scripts/entrypoint.sh drops privileges), so overriding the entrypoint wipes it as
        # root. Skipped when data/ was never created (e.g. the build failed): `run` would
        # otherwise try to build the image again. MSYS_NO_PATHCONV keeps Git Bash from
        # rewriting the /data paths into Windows paths.
        if [ -d "$WORK/data" ]; then
            MSYS_NO_PATHCONV=1 docker compose run --rm --no-deps --entrypoint sh app \
                -c 'rm -rf /data/* /data/.[!.]*' || true
        fi
        docker compose down -v --remove-orphans || true
        cd "$ROOT" || true
    fi
    rm -rf "$SCRATCH" || true
    exit "$status"
}
trap cleanup EXIT

# Clone-equivalent copy of the working tree. GNU tar (Git Bash's /usr/bin/tar on Windows);
# --ignore-failed-read tolerates a tracked file deleted in the working tree.
(cd "$ROOT" && git ls-files -co --exclude-standard -z | tar --null --ignore-failed-read -T - -cf -) |
    (mkdir -p "$WORK" && cd "$WORK" && tar -xf -)
if [ -e "$WORK/.env" ] || [ -e "$WORK/data" ]; then
    echo "SMOKE FAIL: the copy is not clean" >&2
    exit 1
fi

# The doc's commands are bare `docker compose ...`; docker-compose.yml pins `name: evertold`,
# and COMPOSE_PROJECT_NAME outranks it, so the trial can never touch a developer's own stack.
export COMPOSE_PROJECT_NAME=evertold-quickstart
cd "$WORK"

# --- Step 2: make your settings file ------------------------------------------------------
cp .env.example .env

# The KEY=VALUE lines inside the quickstart-env marker block (CRLF-tolerant).
ENV_LINES=()
while IFS= read -r env_line; do
    ENV_LINES+=("$env_line")
done < <(awk '
    { sub(/\r$/, "") }
    /<!-- quickstart-env:start -->/ { inside = 1; next }
    /<!-- quickstart-env:end -->/ { inside = 0; next }
    inside && /^[A-Z][A-Z0-9_]*=/ { print }
' "$QS")
if [ "${#ENV_LINES[@]}" -lt 2 ]; then
    echo "SMOKE FAIL: found ${#ENV_LINES[@]} KEY=VALUE lines between the quickstart-env:start and quickstart-env:end markers in docs/QUICKSTART.md (need at least 2)" >&2
    exit 1
fi

# Replace `KEY=...` in .env, appending if absent. awk with ENVIRON, not sed or `awk -v`:
# values contain `/` and `:`, and -v would interpret backslashes.
for env_line in "${ENV_LINES[@]}"; do
    K="${env_line%%=*}" L="$env_line" awk '
        index($0, ENVIRON["K"] "=") == 1 { print ENVIRON["L"]; done = 1; next }
        { print }
        END { if (!done) print ENVIRON["L"] }
    ' .env >.env.tmp
    mv .env.tmp .env
    if ! grep -qxF "$env_line" .env; then
        echo "SMOKE FAIL: could not apply '$env_line' to .env" >&2
        exit 1
    fi
done

# --- Step 3: start it ---------------------------------------------------------------------
docker compose up -d --build

health_body=$(smoke_wait_healthy "$BASE")
echo "$health_body"
smoke_assert_wal "$health_body"

# --- Step 4: find your setup code ---------------------------------------------------------
# The doc's own filter, then the code itself. Format (auth/setup_code.py): three groups of
# four from A-Z/2-9 joined by hyphens, no spaces. grep -o rather than a whole-line sed: the
# log line continues with a non-ASCII em dash, which a locale-sensitive `.*` may not match.
CODE=""
for _ in $(seq 1 15); do
    line=$(docker compose logs app 2>/dev/null | grep -i "setup code" | tail -1) || true
    CODE=$(printf '%s\n' "$line" | grep -oE 'Setup code: [A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}' |
        sed 's/^Setup code: //' | tail -1) || true
    [ -n "$CODE" ] && break
    sleep 2
done
if [ -z "$CODE" ]; then
    echo "SMOKE FAIL: no 'Setup code: XXXX-XXXX-XXXX' line in the app log after 30 s (last match: '${line:-}')" >&2
    exit 1
fi

# --- Step 5: become the Steward -----------------------------------------------------------
# `od -N` reads exactly 12 bytes, so nothing upstream of `tr` is killed by SIGPIPE.
PW1="$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"
curl -fsS -o /dev/null -c "$SCRATCH/steward.jar" -X POST "$BASE/api/auth/bootstrap" \
    -H 'Content-Type: application/json' \
    -d "{\"setup_code\":\"$CODE\",\"display_name\":\"Quickstart Steward\",\"password\":\"$PW1\"}" || {
    echo "SMOKE FAIL: bootstrap with the logged setup code failed" >&2
    exit 1
}

# --- Step 6: add a Journaler and open their link ------------------------------------------
# The URL-prefix check proves the EVERTOLD_PUBLIC_BASE_URL edit took effect.
smoke_claim_roundtrip "$BASE" "$SCRATCH/steward.jar" "$SCRATCH" "http://localhost:8081"

# --- User Guide: "Locked out of the Steward account" --------------------------------------
RESET_START='docker compose exec -u evertold app python -c "'
reset_block=$(awk -v start="$RESET_START" '
    { sub(/\r$/, "") }
    !found && index($0, start) == 1 { found = 1; inside = 1 }
    inside { print; if ($0 == "\"") exit }
' "$UG")
if [ -z "$reset_block" ]; then
    echo "SMOKE FAIL: password-reset block not found in docs/USER-GUIDE.md" >&2
    exit 1
fi
if [ "${reset_block##*$'\n'}" != '"' ]; then
    echo "SMOKE FAIL: password-reset block in docs/USER-GUIDE.md has no closing \" line" >&2
    exit 1
fi
# Fail on a renamed placeholder here rather than as a confusing login failure later.
for placeholder in "'Sam'" "YOUR_NEW_PASSWORD"; do
    case "$reset_block" in
        *"$placeholder"*) ;;
        *)
            echo "SMOKE FAIL: password-reset block in docs/USER-GUIDE.md no longer contains $placeholder" >&2
            exit 1
            ;;
    esac
done

PW2="$(od -An -N12 -tx1 /dev/urandom | tr -d ' \n')"
old_name="'Sam'"
new_name="'Quickstart Steward'"
reset_block="${reset_block//"$old_name"/"$new_name"}"
reset_block="${reset_block//YOUR_NEW_PASSWORD/"$PW2"}"
# -T: no TTY exists under a script or in CI, and `exec` without it fails with "the input
# device is not a TTY". Everything else in the command stays exactly as the doc prints it.
reset_block="${reset_block/"docker compose exec "/"docker compose exec -T "}"
bash -c "$reset_block" || {
    echo "SMOKE FAIL: the User Guide's password-reset command failed" >&2
    exit 1
}

login_status() {
    curl -sS -o /dev/null -w '%{http_code}' -X POST "$BASE/api/auth/login" \
        -H 'Content-Type: application/json' \
        -d "{\"display_name\":\"Quickstart Steward\",\"password\":\"$1\"}"
}
new_status=$(login_status "$PW2")
if [ "$new_status" != "200" ]; then
    echo "SMOKE FAIL: login with the reset password returned $new_status, not 200" >&2
    exit 1
fi
old_status=$(login_status "$PW1")
if [ "$old_status" != "401" ]; then
    echo "SMOKE FAIL: login with the old password returned $old_status, not 401" >&2
    exit 1
fi

echo "QUICKSTART SMOKE OK"
