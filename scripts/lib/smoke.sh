# Shared smoke-test helpers. Sourced (never executed) by scripts/compose-smoke.sh and
# scripts/quickstart-smoke.sh. No `set -e` here: the caller owns shell options.
# Every function prints `SMOKE FAIL: ...` to stderr and returns 1 on failure.

# Wait up to ~60 s for /api/health; echoes the body on success.
smoke_wait_healthy() {
    local base="$1" body=""
    for _ in $(seq 1 30); do
        if body=$(curl -fsS "$base/api/health" 2>/dev/null); then
            echo "$body"
            return 0
        fi
        sleep 2
    done
    echo "SMOKE FAIL: app never became healthy" >&2
    return 1
}

# Assert the health body reports SQLite WAL mode.
smoke_assert_wal() {
    if ! echo "$1" | grep -q '"journal_mode":"wal"'; then
        echo "SMOKE FAIL: WAL not active" >&2
        return 1
    fi
}

# Claim-link round-trip: the thing an elder actually does, not just "the process is alive".
# Args: base_url steward_cookie scratch_dir [expected_url_prefix]
# steward_cookie goes to `curl -b` unchanged (a `name=value` string or a jar path).
smoke_claim_roundtrip() {
    local base="$1" steward="$2" scratch="$3" prefix="${4:-}"
    local person_body person_id link_body claim_url token jar claim_headers set_cookie_line me_body reclaim_status

    person_body=$(curl -fsS -b "$steward" -X POST "$base/api/admin/people/journaler" \
        -H 'Content-Type: application/json' \
        -d '{"display_name":"Smoke Test Journaler"}') || {
        echo "SMOKE FAIL: could not create a journaler" >&2
        return 1
    }
    person_id=$(echo "$person_body" | grep -o '"id"[[:space:]]*:[[:space:]]*"[^"]*"' | head -1 | sed -E 's/.*"([^"]*)"$/\1/')
    if [ -z "$person_id" ]; then
        echo "SMOKE FAIL: could not create a journaler ($person_body)" >&2
        return 1
    fi

    link_body=$(curl -fsS -b "$steward" -X POST "$base/api/admin/people/${person_id}/links" \
        -H 'Content-Type: application/json' \
        -d '{"purpose":"claim"}') || {
        echo "SMOKE FAIL: could not issue a claim link" >&2
        return 1
    }
    claim_url=$(echo "$link_body" | grep -o '"url"[[:space:]]*:[[:space:]]*"[^"]*"' | head -1 | sed -E 's/.*"([^"]*)"$/\1/')
    token="${claim_url#*#}"
    if [ -z "$token" ] || [ "$token" = "$claim_url" ]; then
        echo "SMOKE FAIL: could not issue a claim link ($link_body)" >&2
        return 1
    fi
    if [ -n "$prefix" ] && [ "${claim_url#"$prefix"}" = "$claim_url" ]; then
        echo "SMOKE FAIL: claim URL $claim_url does not start with $prefix" >&2
        return 1
    fi

    # A fresh jar: claiming must work from a brand-new device with no prior cookies, and the
    # Set-Cookie assertion below must see the cookie this call sets, not a leftover from admin.
    jar="$scratch/claim-cookie-jar"
    claim_headers=$(curl -fsSi -c "$jar" -X POST "$base/api/auth/claim" \
        -H 'Content-Type: application/json' \
        -d "{\"token\":\"${token}\"}") || {
        echo "SMOKE FAIL: claim request failed" >&2
        return 1
    }
    if ! echo "$claim_headers" | grep -qi '^HTTP/[0-9.]* 200'; then
        echo "SMOKE FAIL: claim did not return 200:" >&2
        echo "$claim_headers" >&2
        return 1
    fi
    set_cookie_line=$(echo "$claim_headers" | grep -i '^set-cookie:' | grep -i 'evertold_session' || true)
    if [ -z "$set_cookie_line" ]; then
        echo "SMOKE FAIL: claim response set no evertold_session cookie" >&2
        return 1
    fi
    if ! echo "$set_cookie_line" | grep -qi 'httponly'; then
        echo "SMOKE FAIL: session cookie is missing HttpOnly: $set_cookie_line" >&2
        return 1
    fi
    if ! echo "$set_cookie_line" | grep -qi 'samesite=lax'; then
        echo "SMOKE FAIL: session cookie is missing SameSite=Lax: $set_cookie_line" >&2
        return 1
    fi

    me_body=$(curl -fsS -b "$jar" "$base/api/auth/me") || {
        echo "SMOKE FAIL: /api/auth/me failed after claim" >&2
        return 1
    }
    if ! echo "$me_body" | grep -q '"display_name"[[:space:]]*:[[:space:]]*"Smoke Test Journaler"'; then
        echo "SMOKE FAIL: /api/auth/me did not return the claimed identity ($me_body)" >&2
        return 1
    fi

    # Single-use is a safety invariant; a smoke test that never checks it would not notice it
    # breaking. No -f: a 400 here is the expected, asserted-below outcome, not a curl failure.
    reclaim_status=$(curl -sS -o /dev/null -w '%{http_code}' -X POST "$base/api/auth/claim" \
        -H 'Content-Type: application/json' \
        -d "{\"token\":\"${token}\"}")
    if [ "$reclaim_status" != "400" ]; then
        echo "SMOKE FAIL: re-claiming an already-used token returned $reclaim_status, not 400" >&2
        return 1
    fi
}

# Dump the app's recent logs to stderr. Args: the compose command, e.g. `docker compose`.
smoke_dump_logs() {
    "$@" logs --tail 200 app >&2 || true
}
