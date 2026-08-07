#!/bin/sh
set -e

# Gated migration: takes a verified online backup of the SQLite file and refuses to migrate
# if it cannot (evertold/ops/migrate.py). `set -e` above turns that refusal into a container
# that will not start — which is the point. Do NOT replace this with `alembic upgrade head`.
uv run --no-sync python -m evertold.ops.migrate

exec uv run --no-sync uvicorn evertold.main:app --host 0.0.0.0 --port 8000
