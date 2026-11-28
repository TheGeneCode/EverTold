#!/usr/bin/env bash
# Compose smoke test: build + up + assert /api/health reports WAL, then a claim-link
# round-trip so a post-update smoke proves the thing an elder actually does, not just that
# the process is alive — and down.
# Requires Docker; run on the NAS or any Docker host (not the Windows dev box).
set -euo pipefail
cd "$(dirname "$0")/.."

SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/evertold-smoke.XXXXXX")"
# The cookie EVERTOLD_DEV_SEED wires up a live Steward session for (see .env.example);
# admin calls below authenticate with it directly rather than logging in. Fresh per run: the
# app refuses to seed without a private token (BACKLOG #46). `od -N` reads exactly 16 bytes,
# so nothing upstream of `tr` is killed by SIGPIPE under pipefail.
DEV_TOKEN="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
DEV_STEWARD_COOKIE="evertold_session=${DEV_TOKEN}"

cleanup() {
    docker compose -f docker-compose.yml -f docker-compose.override.yml -f "$SCRATCH/dev-seed.yml" down --remove-orphans
    rm -rf "$SCRATCH"
}
trap cleanup EXIT

cp -n .env.example .env 2>/dev/null || true

# A scoped override rather than editing .env: EVERTOLD_DEV_SEED must never be a developer's
# ambient .env setting (it mints a live Steward session credential), so it only ever
# applies to this one compose invocation. Any explicit -f suppresses Compose's auto-merge of
# docker-compose.override.yml, so it is re-added here explicitly to keep the published port.
# Unquoted heredoc: DEV_TOKEN is the only expansion in it.
cat >"$SCRATCH/dev-seed.yml" <<YAML
services:
  app:
    environment:
      EVERTOLD_DEV_SEED: "1"
      EVERTOLD_DEV_SESSION_TOKEN: "${DEV_TOKEN}"
      # Plain http://localhost:8081: a Secure session cookie would be set on claim but then
      # withheld by curl (and any well-behaved client) on the plain /api/auth/me request after.
      EVERTOLD_COOKIE_SECURE: "0"
YAML
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.override.yml -f "$SCRATCH/dev-seed.yml")

"${COMPOSE[@]}" build
"${COMPOSE[@]}" up -d

health_body=""
for _ in $(seq 1 30); do
    if health_body=$(curl -fsS http://localhost:8081/api/health 2>/dev/null); then
        echo "$health_body"
        break
    fi
    sleep 2
done
if [ -z "$health_body" ]; then
    echo "SMOKE FAIL: app never became healthy" >&2
    exit 1
fi
if ! echo "$health_body" | grep -q '"journal_mode":"wal"'; then
    echo "SMOKE FAIL: WAL not active" >&2
    exit 1
fi

# --- Claim-link round-trip: the thing an elder actually does, not just "the process is alive"

person_body=$(curl -fsS -b "$DEV_STEWARD_COOKIE" -X POST http://localhost:8081/api/admin/people/journaler \
    -H 'Content-Type: application/json' \
    -d '{"display_name":"Smoke Test Journaler"}')
person_id=$(echo "$person_body" | grep -o '"id"[[:space:]]*:[[:space:]]*"[^"]*"' | head -1 | sed -E 's/.*"([^"]*)"$/\1/')
if [ -z "$person_id" ]; then
    echo "SMOKE FAIL: could not create a journaler ($person_body)" >&2
    exit 1
fi

link_body=$(curl -fsS -b "$DEV_STEWARD_COOKIE" -X POST "http://localhost:8081/api/admin/people/${person_id}/links" \
    -H 'Content-Type: application/json' \
    -d '{"purpose":"claim"}')
claim_url=$(echo "$link_body" | grep -o '"url"[[:space:]]*:[[:space:]]*"[^"]*"' | head -1 | sed -E 's/.*"([^"]*)"$/\1/')
token="${claim_url#*#}"
if [ -z "$token" ] || [ "$token" = "$claim_url" ]; then
    echo "SMOKE FAIL: could not issue a claim link ($link_body)" >&2
    exit 1
fi

# A fresh jar: claiming must work from a brand-new device with no prior cookies, and the
# Set-Cookie assertion below must see the cookie this call sets, not a leftover from admin.
CLAIM_JAR="$SCRATCH/claim-cookie-jar"
claim_headers=$(curl -fsSi -c "$CLAIM_JAR" -X POST http://localhost:8081/api/auth/claim \
    -H 'Content-Type: application/json' \
    -d "{\"token\":\"${token}\"}")
if ! echo "$claim_headers" | grep -qi '^HTTP/[0-9.]* 200'; then
    echo "SMOKE FAIL: claim did not return 200:" >&2
    echo "$claim_headers" >&2
    exit 1
fi
set_cookie_line=$(echo "$claim_headers" | grep -i '^set-cookie:' | grep -i 'evertold_session' || true)
if [ -z "$set_cookie_line" ]; then
    echo "SMOKE FAIL: claim response set no evertold_session cookie" >&2
    exit 1
fi
if ! echo "$set_cookie_line" | grep -qi 'httponly'; then
    echo "SMOKE FAIL: session cookie is missing HttpOnly: $set_cookie_line" >&2
    exit 1
fi
if ! echo "$set_cookie_line" | grep -qi 'samesite=lax'; then
    echo "SMOKE FAIL: session cookie is missing SameSite=Lax: $set_cookie_line" >&2
    exit 1
fi

me_body=$(curl -fsS -b "$CLAIM_JAR" http://localhost:8081/api/auth/me)
if ! echo "$me_body" | grep -q '"display_name"[[:space:]]*:[[:space:]]*"Smoke Test Journaler"'; then
    echo "SMOKE FAIL: /api/auth/me did not return the claimed identity ($me_body)" >&2
    exit 1
fi

# Single-use is a safety invariant; a smoke test that never checks it would not notice it
# breaking. No -f: a 400 here is the expected, asserted-below outcome, not a curl failure.
reclaim_status=$(curl -sS -o /dev/null -w '%{http_code}' -X POST http://localhost:8081/api/auth/claim \
    -H 'Content-Type: application/json' \
    -d "{\"token\":\"${token}\"}")
if [ "$reclaim_status" != "400" ]; then
    echo "SMOKE FAIL: re-claiming an already-used token returned $reclaim_status, not 400" >&2
    exit 1
fi

echo "SMOKE OK"
