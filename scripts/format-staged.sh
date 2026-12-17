#!/usr/bin/env bash
# Git pre-commit hook: auto-format staged files before they're committed.
#
# CI's lint jobs run `ruff format --check` / `prettier --check` before tests, so any
# formatting drift fails the whole run in seconds without a single test executing. This
# hook closes that gap locally by running the same formatters (`just fix-api` / `fix-web`)
# and re-staging whatever they touch, so a commit can't introduce drift CI would reject.
# Called by .githooks/pre-commit (enabled via `just install-hooks`, also run by
# `just setup`); no longer copied into .git/hooks.
set -euo pipefail

readarray -d '' -t staged_backend < <(git diff --cached --name-only -z --diff-filter=ACM -- 'backend/src/*.py' 'backend/tests/*.py' 'backend/alembic/*.py')
readarray -d '' -t staged_frontend < <(git diff --cached --name-only -z --diff-filter=ACM -- 'frontend/*' ':!frontend/build/*' ':!frontend/node_modules/*')

if [ "${#staged_backend[@]}" -gt 0 ]; then
    just fix-api >/dev/null
    git add -- "${staged_backend[@]}"
fi

if [ "${#staged_frontend[@]}" -gt 0 ]; then
    just fix-web >/dev/null
    git add -- "${staged_frontend[@]}"
fi
