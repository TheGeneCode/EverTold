#!/bin/sh
set -e

# Apply migrations before serving (baseline is empty + reversible; phase 12 adds
# the pre-migration SQLite backup required for non-empty migrations).
uv run --no-sync alembic upgrade head

exec uv run --no-sync uvicorn evertold.main:app --host 0.0.0.0 --port 8000
