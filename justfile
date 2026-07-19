set windows-shell := ["sh", "-c"]

# List available recipes
default:
    @just --list

# Install backend deps
setup:
    cd backend && uv sync

# Run the API with auto-reload (dev)
dev-api:
    cd backend && uv run uvicorn evertold.main:app --reload --port 8000

# Backend tests
test-api:
    cd backend && uv run pytest -x -q

# Backend lint + format check
lint-api:
    cd backend && uv run ruff check src tests && uv run ruff format --check src tests

# Auto-fix lint + reformat backend
fix-api:
    cd backend && uv run ruff check --fix src tests && uv run ruff format src tests

# Apply migrations to the local DB
migrate:
    cd backend && uv run alembic upgrade head

# New migration: just revision "message"
revision message:
    cd backend && uv run alembic revision -m "{{message}}"

# Pre-commit gate (extended in later phases)
check: lint-api test-api
