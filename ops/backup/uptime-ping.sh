#!/bin/sh
# Dead-man's switch. Polls the app's health endpoint and, only on success, pings the
# monitoring URL. Silence — whether because the app is broken, the container is gone, or the
# whole NAS is off — is what triggers the alert. That is why the ping is conditional and why
# nothing here reports a failure: an outage cannot be relied upon to report itself.
set -eu

[ -n "${UPTIME_PING_URL:-}" ] || exit 0 # unset means the feature is off, not broken

if curl -fsS --max-time 10 http://app:8000/api/health >/dev/null 2>&1; then
    curl -fsS --max-time 10 --retry 3 "$UPTIME_PING_URL" >/dev/null || true
else
    # Tell the monitor explicitly that we are alive but unhealthy, when it supports /fail.
    curl -fsS --max-time 10 "$UPTIME_PING_URL/fail" >/dev/null 2>&1 || true
    echo "uptime-ping: app is unhealthy" >&2
fi
