#!/usr/bin/env bash
# Compose smoke test: build + up + assert /api/health reports WAL, then a claim-link
# round-trip so a post-update smoke proves the thing an elder actually does, not just that
# the process is alive — and down.
# Requires Docker; runs on the NAS or any Docker host (Docker Desktop included).
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=lib/smoke.sh
. scripts/lib/smoke.sh

SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/evertold-smoke.XXXXXX")"
# The cookie EVERTOLD_DEV_SEED wires up a live Steward session for (see .env.example);
# admin calls below authenticate with it directly rather than logging in. Fresh per run: the
# app refuses to seed without a private token (BACKLOG #46). `od -N` reads exactly 16 bytes,
# so nothing upstream of `tr` is killed by SIGPIPE under pipefail.
DEV_TOKEN="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
DEV_STEWARD_COOKIE="evertold_session=${DEV_TOKEN}"

cleanup() {
    local status=$?
    if [ "$status" -ne 0 ]; then
        smoke_dump_logs docker compose -f docker-compose.yml -f docker-compose.override.yml -f "$SCRATCH/dev-seed.yml"
    fi
    docker compose -f docker-compose.yml -f docker-compose.override.yml -f "$SCRATCH/dev-seed.yml" down --remove-orphans
    rm -rf "$SCRATCH"
    return "$status"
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

BASE=http://localhost:8081
health_body=$(smoke_wait_healthy "$BASE")
echo "$health_body"
smoke_assert_wal "$health_body"

# Claim-link round-trip: the thing an elder actually does, not just "the process is alive".
smoke_claim_roundtrip "$BASE" "$DEV_STEWARD_COOKIE" "$SCRATCH"

echo "SMOKE OK"
