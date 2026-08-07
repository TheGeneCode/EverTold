#!/usr/bin/env bash
# Compose smoke test: build + up + assert /api/health reports WAL + down.
# Requires Docker; run on the NAS or any Docker host (not the Windows dev box).
set -euo pipefail
cd "$(dirname "$0")/.."

cleanup() { docker compose down --remove-orphans; }
trap cleanup EXIT

cp -n .env.example .env 2>/dev/null || true

# Deliberately the bare (dev) invocation — auto-merges docker-compose.override.yml so the
# published port below is reachable. Production is tunnel-only and is verified instead by
# scripts/restore-drill.sh and the runbooks in docs/ops/.
docker compose build
docker compose up -d

for _ in $(seq 1 30); do
    if body=$(curl -fsS http://localhost:8081/api/health 2>/dev/null); then
        echo "$body"
        echo "$body" | grep -q '"journal_mode":"wal"' && { echo "SMOKE OK"; exit 0; }
        echo "SMOKE FAIL: WAL not active" >&2; exit 1
    fi
    sleep 2
done
echo "SMOKE FAIL: app never became healthy" >&2
exit 1
