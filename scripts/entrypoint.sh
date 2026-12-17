#!/bin/sh
set -e

# Starts as root only to repair /data ownership, then re-execs itself as the unprivileged
# app user (BACKLOG #43). Invariants:
#   - The uid is the contract. Changing it means a one-time chown of every deployed ./data,
#     which the next start does automatically.
#   - Nothing writes to /data before the chown. Litestream, the backup sidecar, host-side
#     restores and older root `compose exec` calls can all leave root-owned files there.
#   - --no-new-privs blocks setuid escalation afterwards.
#   - The healthcheck (`python -c urllib...` in docker-compose.yml) runs as root through
#     exec. It is read-only, so it is left alone.
#   - Ad-hoc `docker compose exec app ...` must pass `-u evertold`, or it creates root files.
APP_UID=10001
APP_GID=10001
if [ "$(id -u)" = "0" ]; then
    # Repair, don't assume. Only drifted files are touched, so a normal boot is a quick
    # scan, not a rewrite.
    mkdir -p "${EVERTOLD_DATA_DIR:-/data}"
    find "${EVERTOLD_DATA_DIR:-/data}" -xdev \( ! -user "$APP_UID" -o ! -group "$APP_GID" \) \
        -exec chown "$APP_UID:$APP_GID" {} +
    exec setpriv --reuid="$APP_UID" --regid="$APP_GID" --clear-groups --no-new-privs \
        -- sh "$0" "$@"
fi

# Gated migration: takes a verified online backup of the SQLite file and refuses to migrate
# if it cannot (evertold/ops/migrate.py). `set -e` above turns that refusal into a container
# that will not start — which is the point. Do NOT replace this with `alembic upgrade head`.
python -m evertold.ops.migrate

# --no-proxy-headers: evertold/auth/ratelimit.py::client_ip is the one place that decides
# whether a forwarded header is believed (EVERTOLD_TRUSTED_PROXY). Without the flag, uvicorn
# rewrites the client address itself whenever someone sets FORWARDED_ALLOW_IPS.
# --workers 1: explicit so WEB_CONCURRENCY cannot raise it. The rate limiter and the
# APScheduler jobs live in process memory; two workers would mean two limiters and every
# email sent twice.
exec uvicorn evertold.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers --workers 1
