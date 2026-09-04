# Plan: Walking Skeleton — Phase 1: Backend skeleton

## Phase Context

Phase 1 of 4. Nothing exists yet — this phase establishes the uv-managed FastAPI backend,
SQLite-in-WAL wiring, the `/api/health` slice, the Alembic baseline, and the root justfile.
Run before `walking-skeleton-phase-02.md`. Strategy, stack decisions, and final tree:
`plans/scaffolding/strategy-walking-skeleton.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

Evertold needs a backend that proves the deploy shape: FastAPI + SQLAlchemy 2 + Alembic on
SQLite with WAL active, health-checkable, lint- and test-green from day one. This phase
delivers exactly that plus the task-runner backbone every later phase extends.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Stack contract (versions, WAL, uv) | `docs/ARCHITECTURE.md` stack table |
| Migration safety invariant | `CLAUDE.md` — migrations reversible; baseline is empty so trivially reversible |
| `.env`/env-var comment style | user-global CLAUDE.md — comments on their own line |
| Data dir ignore rules | `.gitignore` (already ignores `data/`, `*.db*`) |

## Approach

`src/` layout package `evertold` under `backend/`, hatchling build backend (handles the
`evertold-backend`→`evertold` name mismatch without config gymnastics). Settings via
pydantic-settings with `EVERTOLD_` prefix so the same code runs dev/test/container. WAL is
enforced by an engine `connect` listener — every connection (app, Alembic, tests) gets
`journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout` — rather than per-callsite pragmas.
The justfile is created here (install: `uv tool install rust-just`) with backend recipes;
phases 2–4 append to it. Rejected: uv_build backend (needs module-name override), `Makefile`
(no make on Windows), app-level `PRAGMA` calls (misses Alembic connections).

## Implementation Steps

### Step 1 — Root justfile + runner install
**Model:** opus — cross-platform shell judgment, everything downstream depends on it.
Run `uv tool install rust-just` (verify `just --version` works in a fresh shell; uv's tool
bin dir is already on PATH via uv's installer — if not, run `uv tool update-shell` and note
it in the report). Create `justfile` at repo root:

```just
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
```

### Step 2 — Backend project definition
**Model:** opus — version/config choices ripple through every later phase.
Create `backend/pyproject.toml`:

```toml
[project]
name = "evertold-backend"
version = "0.1.0"
description = "Evertold backend: JSON API + static SPA server"
requires-python = ">=3.13"
dependencies = [
    "fastapi>=0.115",
    "uvicorn[standard]>=0.35",
    "sqlalchemy>=2.0.41",
    "alembic>=1.16",
    "pydantic-settings>=2.10",
]

[dependency-groups]
dev = [
    "pytest>=8.4",
    "httpx>=0.28",
    "ruff>=0.12",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/evertold"]

[tool.ruff]
line-length = 100
target-version = "py313"

[tool.ruff.lint]
select = ["E", "F", "W", "I", "UP", "B", "SIM"]

[tool.ruff.format]
quote-style = "double"

[tool.pytest.ini_options]
testpaths = ["tests"]
```

Create `backend/.python-version` containing `3.13`. Run `cd backend && uv sync` (uv
downloads 3.13 if absent) and confirm `uv.lock` is created.

### Step 3 — Package init + settings
**Model:** opus — settings caching pattern is a known silent-failure spot in tests.
Create `backend/src/evertold/__init__.py`:

```python
__version__ = "0.1.0"
```

Create `backend/src/evertold/config.py`:

```python
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EVERTOLD_")

    data_dir: Path = Path("data")
    static_dir: Path | None = None

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'evertold.db'}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

`data_dir` defaults to repo-root-relative `data/` (git-ignored); the container overrides it
with `EVERTOLD_DATA_DIR=/data`. `static_dir` stays `None` until phase 3. Tests must call
`get_settings.cache_clear()` after monkeypatching env (conftest handles it, Step 6).

### Step 4 — Engine factory with WAL pragmas
**Model:** opus — the WAL listener is the invariant this whole phase exists to prove; a
mistake here fails silently into `journal_mode=delete`.
Create `backend/src/evertold/db.py`:

```python
from collections.abc import Iterator
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from evertold.config import get_settings


def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


def build_engine() -> Engine:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        settings.database_url,
        connect_args={"check_same_thread": False},
    )
    event.listen(engine, "connect", _set_sqlite_pragmas)
    return engine


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine, _session_factory
    if _engine is None:
        _engine = build_engine()
        _session_factory = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def reset_engine() -> None:
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_session() -> Iterator[Session]:
    get_engine()
    assert _session_factory is not None
    with _session_factory() as session:
        yield session
```

`reset_engine()` exists for tests (fresh engine per tmp data dir). Lazy module-level engine
keeps import side-effect-free so Alembic and pytest can configure env first.

### Step 5 — Health endpoint + app factory
**Model:** sonnet — fully specified single-purpose files with a named test backstop.
Create `backend/src/evertold/api/__init__.py`:

```python
from fastapi import APIRouter

from evertold.api.health import router as health_router

api_router = APIRouter(prefix="/api")
api_router.include_router(health_router)
```

Create `backend/src/evertold/api/health.py`:

```python
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from evertold import __version__
from evertold.db import get_session

router = APIRouter()


class DatabaseHealth(BaseModel):
    connected: bool
    journal_mode: str


class HealthReport(BaseModel):
    status: str
    version: str
    database: DatabaseHealth


@router.get("/health")
def read_health(session: Annotated[Session, Depends(get_session)]) -> HealthReport:
    session.execute(text("SELECT 1"))
    journal_mode = session.execute(text("PRAGMA journal_mode")).scalar_one()
    return HealthReport(
        status="ok",
        version=__version__,
        database=DatabaseHealth(connected=True, journal_mode=journal_mode),
    )
```

Create `backend/src/evertold/main.py`:

```python
from fastapi import FastAPI

from evertold import __version__
from evertold.api import api_router


def create_app() -> FastAPI:
    app = FastAPI(title="Evertold", version=__version__)
    app.include_router(api_router)
    return app


app = create_app()
```

(Phase 3 adds SPA static serving to `create_app`.)

### Step 6 — Alembic baseline
**Model:** opus — env.py wiring must route through settings or container migrations break.
From `backend/`: `uv run alembic init alembic`. Edit `backend/alembic.ini`: leave
`sqlalchemy.url` blank (env.py owns it). Edit `backend/alembic/env.py`: after the imports,
add

```python
from evertold.config import get_settings

config.set_main_option("sqlalchemy.url", get_settings().database_url)
```

and keep `target_metadata = None` (no models yet). Then create the empty reversible
baseline: `uv run alembic revision -m "baseline"` (empty `upgrade()`/`downgrade()` bodies
are exactly what we want). Verify round-trip: `uv run alembic upgrade head` then
`uv run alembic downgrade base` then `upgrade head` again — all succeed against `data/`.

### Step 7 — Tests
**Model:** sonnet — table-specified tests, but the env/cache fixture ordering is subtle.
Create `backend/tests/conftest.py`:

```python
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evertold import db
from evertold.config import get_settings


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    from evertold.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
    db.reset_engine()
    get_settings.cache_clear()
```

Create `backend/tests/test_health.py` implementing the Tests table below.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_health_returns_ok` | `client` fixture; `GET /api/health` | 200; `status == "ok"`; `version == evertold.__version__`; `database.connected is True` |
| `test_wal_mode_active` | same call | `database.journal_mode == "wal"` (proves the connect listener fired) |
| `test_data_dir_and_wal_file_created` | after the health call | `tmp_path/"data"/"evertold.db"` exists (dir auto-created); sqlite file's journal mode is WAL when opened directly via `sqlite3` stdlib and `PRAGMA journal_mode` returns `wal` |
| `test_unknown_api_path_is_404` | `GET /api/nope` | 404 JSON from FastAPI (guards phase-3 fallback from swallowing API 404s) |

Shared fixture: `backend/tests/conftest.py` (`client`).

## Verification

```
cd backend && uv run pytest -x -q          # 4 passed
cd backend && uv run ruff check src tests && uv run ruff format --check src tests   # clean
just check                                  # runs both of the above
just migrate                                # baseline applies; data/evertold.db appears
just dev-api                                # then: curl http://localhost:8000/api/health
                                            # → {"status":"ok",...,"journal_mode":"wal"}
```

Manual smoke: after the curl, confirm `data/evertold.db-wal` exists on disk.
Hand off to qa-boundary-tester per workflow before commit.
