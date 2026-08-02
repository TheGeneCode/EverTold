set windows-shell := ["sh", "-c"]

# List available recipes
default:
    @just --list

# Install backend and frontend deps
setup:
    cd backend && uv sync
    cd frontend && npm install

# Run the API with auto-reload (dev). Claim links point at the Vite dev server (:5173),
# not the API's own port, since that's where the SPA's /join route actually lives.
dev-api:
    cd backend && EVERTOLD_PUBLIC_BASE_URL=http://localhost:5173 uv run uvicorn evertold.main:app --reload --port 8000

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

# Run the SPA dev server (Vite, proxies /api to :8000)
dev-web:
    cd frontend && npm run dev

# Frontend unit tests
test-web:
    cd frontend && npm run test:unit -- --run

# Frontend lint + format check + typecheck
lint-web:
    cd frontend && npm run lint && npm run check

# Auto-fix formatting in the frontend
fix-web:
    cd frontend && npm run format

# Regenerate the PWA icons from static/icons/icon.svg (output is committed)
icons:
    cd frontend && npm run icons

# Build the SPA to frontend/build
build-web:
    cd frontend && npm run build

# Build everything that has a build step (the backend has none; the image is `docker compose build`)
build: build-web

# Build the SPA and serve it from FastAPI (production shape, no Vite)
serve-prod: build-web
    cd backend && EVERTOLD_STATIC_DIR=../frontend/build uv run uvicorn evertold.main:app --port 8000

# Playwright e2e against the built app (desktop + iPhone projects)
test-e2e: build-web
    cd frontend && npx playwright test

# Compose smoke test (requires Docker; runs on the NAS, not the Windows dev box)
smoke:
    bash scripts/compose-smoke.sh

# Pre-commit gate (extended in later phases)
check: lint-api test-api lint-web test-web test-e2e
