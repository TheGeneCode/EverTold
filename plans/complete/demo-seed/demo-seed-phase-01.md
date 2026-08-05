# Plan: Demo / Test Environment Seeder — Phase 1: Reset + Cast

## Phase Context

Phase 1 of 3. Nothing precedes it; today the only fixture is the boot-gated
`backend/src/evertold/dev_seed.py`, which stays untouched.
This phase adds `backend/src/evertold/demo_seed/` — a CLI that safely wipes and rebuilds the
local SQLite database, seeds the whole cast of people, journals, audiences, grants, sessions,
claim links and life facts, and prints (plus writes as JSON) a persona table with sign-in URLs.
Entries, prompts and the launcher come in phases 2 and 3.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/demo-seed/strategy-demo-seed.md` for stack decisions and the full architecture tree.

## Context

There is no way to stand up a realistic multi-person Evertold instance for hands-on testing.
`dev_seed.py` produces one person who is their own Journaler, so nothing about *sharing* —
audiences, grants, private vs. standing vs. custom visibility, viewer-authored questions — can
be clicked through. This phase delivers the people half: one command produces a fresh database
with a Steward you can log into and five other people you can sign in as by opening a link.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Journaler + journal + starter audience in one call | `from evertold.people.service import create_journaler` |
| Viewer + grant + audience membership | `from evertold.people.service import create_viewer, grant_viewer, create_audience, set_audience_members, set_default_audience` |
| Journal cadence / timezone | `from evertold.journals.service import set_cadence` |
| Life facts (confirmed, suggested, trashed) | `from evertold.facts.service import upsert_fact, suggest_fact, trash_fact` |
| Claim links | `from evertold.auth.links import issue_link` → `IssuedLink.raw_token` / `.url` |
| Live device sessions | `from evertold.auth.sessions import create_device_session` |
| Steward password | `from evertold.auth.passwords import hash_password` |
| Reservoir content (required before any prompt can be drawn) | `from evertold.prompts.reservoir import load_reservoir` |
| Engine / session | `from evertold import db` → `db.session_scope()`, `db.reset_engine()` |
| Settings (data dir, public base URL) | `from evertold.config import get_settings` |
| Alembic-from-Python pattern to generalise | `backend/tests/conftest.py::run_migrations` (lines 39–52) |
| Models | `from evertold.models import Person, Journal, Audience, Grant, GrantRole, LinkToken, LinkPurpose, DeviceSession, LifeFactKind, LifeFactStatus, Relation, Cadence` |
| Role slot constants | `from evertold.prompts.facts import ROLE_SELF, ROLE_HOMETOWN` |
| Token hashing (for the hand-built historical links) | `from evertold.auth.tokens import hash_token` |

## Approach

The seeder is an ordinary Python package invoked as `python -m evertold.demo_seed`, mirroring
`python -m evertold.search.maintenance`. Every row is written through the existing service layer
so the invariants (default audience set, `rev` stamped by the flush listener, FTS triggers,
grant/audience scoping) hold exactly as they do through the API — direct ORM construction is
reserved for the three states the service layer has no door for (an expired link, an
already-used link, a second live device session). The destructive half is deliberately
conservative: the database file is *renamed* to a `.bak`, never unlinked, and `--reset` refuses
to touch a database that lacks the `.demo-seed` marker the seeder itself writes, so aiming the
script at a real family database fails loudly. Alternatives rejected: driving the HTTP API with
httpx (needs a running server, which defeats seed-then-launch), and hand-rolled ORM inserts
(drift from invariants, no FTS rows).

## Implementation Steps

### Step 1 — `backend/src/evertold/migrations.py` (new) + conftest delegation
**Model:** opus — touches the shared test bootstrap; a mistake here breaks the whole suite.

Create `backend/src/evertold/migrations.py`:

```python
"""Programmatic alembic entry point, shared by the test suite and the demo seeder."""

from pathlib import Path

from alembic.config import Config

from alembic import command


def alembic_config() -> Config:
    """Config rooted at `backend/`, independent of the caller's working directory."""
    backend_dir = Path(__file__).resolve().parents[2]
    cfg = Config(backend_dir / "alembic.ini")
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    return cfg


def upgrade_to_head() -> None:
    """Upgrade the database named by the current settings, exactly as prod boot does.

    Caller must have set EVERTOLD_DATA_DIR and cleared `get_settings.cache_clear()` first:
    `alembic/env.py` reads `get_settings()` to resolve the database URL.
    """
    command.upgrade(alembic_config(), "head")
```

Note the import order: `from alembic.config import Config` then `from alembic import command`,
matching the existing `backend/tests/conftest.py` (ruff's isort resolves `alembic` this way in
this project — do not reorder by hand).

Then in `backend/tests/conftest.py`, replace the body of `run_migrations()` (lines 39–52) with a
delegation, keeping the docstring:

```python
def run_migrations() -> None:
    """Upgrade the current EVERTOLD_DATA_DIR database to head, exactly as prod boot does.

    Tests build their schema the same way `scripts/entrypoint.sh` does rather than via
    `create_all`, which both catches model<->migration drift and gives the suite the
    FTS5 table and triggers (raw SQL that `create_all` cannot produce).
    """
    upgrade_to_head()
```

Add `from evertold.migrations import upgrade_to_head` to the imports and drop the now-unused
`Path`, `Config`, and `command` imports **only if** nothing else in the file uses them (`Path`
is still used by the fixtures — keep it).

### Step 2 — `backend/src/evertold/demo_seed/personas.py` (new)
**Model:** sonnet — a fully specified data module with no branching logic.

Frozen dataclasses plus the cast constants. No database access in this file.

```python
"""The demo cast, as data. No I/O — `people.py` turns these into rows."""

from dataclasses import dataclass, field

DEMO_PASSWORD = "demo-password"
DEMO_MARKER_FILENAME = ".demo-seed"
BACKUP_SUFFIX = ".pre-demo-reset.bak"

STEWARD_NAME = "Demo Steward"
STEWARD_EMAIL = "steward@demo.test"
STEWARD_PHONE = "555-0100"


@dataclass(frozen=True)
class JournalerSpec:
    key: str                      # stable lookup key, e.g. "marjorie"
    display_name: str
    email: str
    journal_title: str
    timezone: str
    cadence: str                  # a `Cadence` value, resolved in people.py
    cadence_n: int | None = None
    extra_audiences: tuple[str, ...] = ()   # beyond the starter audience
    default_audience: str | None = None     # name; None keeps the starter one


@dataclass(frozen=True)
class ViewerSpec:
    key: str
    display_name: str
    email: str
    # journaler key -> audience names to join on that journal
    memberships: dict[str, tuple[str, ...]] = field(default_factory=dict)


JOURNALERS: tuple[JournalerSpec, ...] = (
    JournalerSpec(
        key="marjorie",
        display_name="Marjorie Hale",
        email="marjorie@demo.test",
        journal_title="Marjorie's journal",
        timezone="America/New_York",
        cadence="daily",
        extra_audiences=("Grandchildren", "Just Ruth"),
    ),
    JournalerSpec(
        key="harold",
        display_name="Harold Hale",
        email="harold@demo.test",
        journal_title="Harold's journal",
        timezone="America/New_York",
        cadence="every_n_days",
        cadence_n=3,
    ),
)

VIEWERS: tuple[ViewerSpec, ...] = (
    # In the default audience *and* a narrow one — sees standing plus Just-Ruth entries.
    ViewerSpec("ruth", "Ruth Alvarez", "ruth@demo.test",
               {"marjorie": ("Everyone", "Just Ruth")}),
    # Cross-journal reader: both journals, and in Marjorie's Grandchildren audience.
    ViewerSpec("alan", "Alan Hale", "alan@demo.test",
               {"marjorie": ("Everyone", "Grandchildren"), "harold": ("Family",)}),
    # Deliberately NOT in the default audience: a grant alone must show no standing entries.
    ViewerSpec("dana", "Dana Kim", "dana@demo.test",
               {"marjorie": ("Grandchildren",)}),
    ViewerSpec("sam", "Sam Okafor", "sam@demo.test",
               {"harold": ("Family",)}),
)
```

The starter audience `people.service.create_journaler` creates is named by
`_STARTER_AUDIENCE_NAME` in `backend/src/evertold/people/service.py` — read that constant and
rename the audience to `"Everyone"` (Marjorie) / `"Family"` (Harold) via
`people.service.rename_audience` in Step 4 so the names above resolve. Do **not** hardcode a
guess at the starter name.

Also define the `DemoWorld` result container here:

```python
@dataclass
class DemoWorld:
    """Everything phases 2 and 3 need to look up, keyed by persona key."""

    steward_id: str
    person_ids: dict[str, str]                    # key -> person.id
    journal_ids: dict[str, str]                   # journaler key -> journal.id
    audience_ids: dict[tuple[str, str], str]      # (journaler key, audience name) -> id
    claim_urls: dict[str, str]                    # key -> /join#token
    entry_ids: dict[str, str] = field(default_factory=dict)   # filled in phase 2
    prompt_ids: dict[str, str] = field(default_factory=dict)  # filled in phase 2
```

### Step 3 — `backend/src/evertold/demo_seed/reset.py` (new)
**Model:** opus — the only destructive path in the feature; the marker guard is load-bearing.

```python
"""Wipe-and-rebuild for the local demo database. Never deletes: it renames."""
```

Public surface:

- `demo_marker_path() -> Path` — `get_settings().data_dir / DEMO_MARKER_FILENAME`.
- `class RefusedToResetError(Exception)` — raised with elder-kind plain copy.
- `reset_database(*, force: bool = False) -> Path | None` — returns the backup path, or `None`
  when there was no database to back up. Steps, in order:
  1. `settings = get_settings()`; `data_dir = settings.data_dir`; `db_path = data_dir / "evertold.db"`.
  2. If `db_path.exists()` and not `demo_marker_path().exists()` and not `force`: raise
     `RefusedToResetError` with a message naming `db_path` and telling the caller to pass
     `--force` if they really mean it. **This check must come before any filesystem mutation.**
  3. `db.reset_engine()` — drop any open handle so Windows allows the rename.
  4. If `db_path.exists()`: `backup = db_path.with_name(db_path.name + BACKUP_SUFFIX)`;
     `backup.unlink(missing_ok=True)`; `db_path.replace(backup)`.
  5. `for suffix in ("-wal", "-shm"): db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)`
  6. `data_dir.mkdir(parents=True, exist_ok=True)`.
  7. Return `backup` (or `None`).
- `prepare_schema() -> int` — `upgrade_to_head()`, then
  `with db.session_scope() as session: count = load_reservoir(session)`, then write the marker
  file (`demo_marker_path().write_text("created by evertold.demo_seed\n", encoding="utf-8")`).
  Returns the reservoir row count.

Log at `logger.warning` for the backup and at `logger.info` for the migrate/reservoir counts.

### Step 4 — `backend/src/evertold/demo_seed/people.py` (new)
**Model:** opus — audience/grant scoping is a security boundary; ordering between `issue_link` and the hand-built historical links matters.

`seed_people(session: Session) -> DemoWorld`, in this order:

1. **Steward** — direct ORM (no service exists for creating an additional Steward):
   `Person(display_name=STEWARD_NAME, is_steward=True, email=STEWARD_EMAIL, phone=STEWARD_PHONE, password_hash=hash_password(DEMO_PASSWORD))`, `session.add`, `session.flush()`.
2. **Journalers** — for each `JournalerSpec`: `create_journaler(session, display_name=..., email=..., journal_title=...)`. Then `rename_audience(session, audience_id=<starter>, name="Everyone"|"Family")` (find the starter via `list_audiences(session, journal.id)`, which returns exactly one at this point). Then `create_audience` for each name in `extra_audiences`. Then
   `set_cadence(session, journal_id=journal.id, cadence=Cadence(spec.cadence), cadence_n=spec.cadence_n, timezone=spec.timezone)`.
3. **Viewers** — for each `ViewerSpec`, take the *first* membership entry and call
   `create_viewer(session, display_name=..., email=..., journal_id=<that journal>, audience_ids=[…])`; for every *further* journal in `memberships`, call
   `grant_viewer(session, journal_id=…, person_id=person.id, audience_ids=[…])` then
   `session.commit()`. `create_viewer` only handles one journal, so Alan's second journal must
   go through `grant_viewer` — this is why the loop is split.
4. **Claim links** — for every Journaler and Viewer:
   `issued = issue_link(session, person=person, purpose=LinkPurpose.claim, created_by=steward)`;
   record `issued.url` in `world.claim_urls[key]`. Issue these **before** step 5: `issue_link`
   calls `_invalidate_unused`, which would burn a hand-built outstanding link.
5. **Historical link states** (direct ORM, then one `session.commit()`) so the admin UI has all
   three `link_state` values to render:
   - an already-used link for Ruth: `LinkToken(person_id=ruth.id, token_hash=hash_token("demo-used-link"), purpose=LinkPurpose.claim, grant_payload={}, expires_at=utcnow() + timedelta(days=14), used_at=utcnow() - timedelta(days=2), created_by=steward.id)`
   - an expired link for Dana: same shape with `expires_at=utcnow() - timedelta(days=1)`, `used_at=None`.
6. **Live device sessions** so the Steward's device list is non-empty and revocation is testable:
   `create_device_session(session, marjorie, label="Marjorie's iPad")` and
   `create_device_session(session, ruth, label="Ruth's phone")`. Discard the raw tokens — the
   browser signs in through the claim links, and a printed session token would be a second,
   confusing credential.
7. Return the populated `DemoWorld`.

Every id gathered into `world.person_ids`, `world.journal_ids`, and
`world.audience_ids[(journaler_key, audience_name)]` as it is created.

### Step 5 — `backend/src/evertold/demo_seed/facts.py` (new)
**Model:** sonnet — a straight sequence of `upsert_fact` calls against a documented signature, backed by the Step 8 tests.

`seed_facts(session: Session, world: DemoWorld) -> None`. All calls pass the **Journaler's own**
`person_id` (facts are journaler-only; the Steward would be rejected by `_require_journaler`).

Marjorie's journal — enough to satisfy every template token in `shared/template-cases.json` plus
the collection tokens fan-out needs in phase 2:

| kind | role / relation | name | years |
|---|---|---|---|
| `person` | `role=ROLE_SELF` | Marjorie | `birth_year=1942` |
| `place` | `role=ROLE_HOMETOWN` | Dayton | — |
| `person` | `relation=Relation.spouse` | Harold | `birth_year=1940` |
| `person` | `relation=Relation.sibling` | Alan | `birth_year=1938` |
| `person` | `relation=Relation.sibling` | Ruth | `birth_year=1944` |
| `person` | `relation=Relation.child` | Nina | `birth_year=1968` |
| `person` | `relation=Relation.pet` | Biscuit | — |
| `place` | — | Lake Erie | — |
| `event` | — | The county fair | `start_year=1959, end_year=1959` |
| `freeform` | — | Sunday roast at noon, always | — |

Harold's journal: `ROLE_SELF` Harold (1940), `ROLE_HOMETOWN` Toledo, spouse Marjorie (1942).

Then the two review states:

- `suggest_fact(session, world.person_ids["ruth"], world.journal_ids["marjorie"], kind=LifeFactKind.person, name="Great-aunt Edith", relation=Relation.other, birth_year=1911)` — lands `suggested`, awaiting the Steward's confirm.
- Create one throwaway fact via `upsert_fact` (`kind=LifeFactKind.freeform`, name `"An old note that was wrong"`) and immediately `trash_fact(session, marjorie_id, marjorie_journal_id, fact.id)` so the trash view is non-empty.

### Step 6 — `backend/src/evertold/demo_seed/report.py` (new)
**Model:** sonnet — well-specified formatting plus a JSON dump; the manifest shape is asserted in Step 8.

Two functions over a `DemoWorld`:

- `print_report(world: DemoWorld) -> None` — a plain-text table to stdout:

```
Demo environment ready.

  Steward login   http://localhost:5173/login
                  "Demo Steward" / demo-password

  Sign in as      open the link in a fresh browser profile or private window
  ------------------------------------------------------------------------
  Marjorie Hale   journaler  http://localhost:5173/join#<token>
  Harold Hale     journaler  http://localhost:5173/join#<token>
  Ruth Alvarez    viewer     http://localhost:5173/join#<token>
  Alan Hale       viewer     http://localhost:5173/join#<token>
  Dana Kim        viewer     http://localhost:5173/join#<token>
  Sam Okafor      viewer     http://localhost:5173/join#<token>

  Each claim link is single-use. Re-run the seeder for fresh links.
```

- `write_manifest(world: DemoWorld, path: Path) -> None` — `json.dumps(..., indent=2)` of:

```json
{
  "base_url": "http://localhost:5173",
  "steward": {
    "display_name": "Demo Steward",
    "password": "demo-password",
    "login_url": "http://localhost:5173/login"
  },
  "personas": [
    {
      "key": "marjorie",
      "display_name": "Marjorie Hale",
      "role": "journaler",
      "person_id": "...",
      "journal_ids": ["..."],
      "claim_url": "http://localhost:5173/join#..."
    }
  ]
}
```

`base_url` comes from `get_settings().public_base_url` (the CLI's `--base-url` writes that
setting before anything runs — see Step 7). Create parent directories with
`path.parent.mkdir(parents=True, exist_ok=True)`.

### Step 7 — `backend/src/evertold/demo_seed/__main__.py` + `__init__.py` (new)
**Model:** opus — env/settings-cache ordering is a silent-failure trap (a stale `lru_cache` would seed the wrong database).

`__init__.py` exports the public surface only:

```python
from evertold.demo_seed.personas import DEMO_PASSWORD, DemoWorld
from evertold.demo_seed.reset import RefusedToResetError, prepare_schema, reset_database

__all__ = ["DEMO_PASSWORD", "DemoWorld", "RefusedToResetError", "prepare_schema", "reset_database"]
```

`__main__.py` — `argparse` with:

| Flag | Default | Meaning |
|---|---|---|
| `--reset` / `--no-reset` | reset **on** | Back up and rebuild the database first |
| `--force` | off | Reset even without the `.demo-seed` marker |
| `--json PATH` | none | Also write the manifest to `PATH` |
| `--base-url URL` | `http://localhost:5173` | Origin used to build claim URLs |
| `--bulk N` | `0` | Reserved; wired in phase 2 (accept and ignore for now, documented in `--help`) |

`main() -> None` order — this order is load-bearing:

1. `os.environ["EVERTOLD_PUBLIC_BASE_URL"] = args.base_url`, then `get_settings.cache_clear()`.
   Setting the env var *after* any `get_settings()` call would silently build claim URLs against
   `http://localhost:8000` and every opened link would 404 in the SPA.
2. If `args.reset`: `backup = reset_database(force=args.force)`; print the backup path when not
   `None`. Catch `RefusedToResetError`, print its message to stderr, `sys.exit(1)`.
3. `count = prepare_schema()`; print `Migrated to head` and `Reservoir loaded ({count} prompts)`.
4. `with db.session_scope() as session:` → `world = seed_people(session)`; `seed_facts(session, world)`.
5. `print_report(world)`; if `args.json`: `write_manifest(world, Path(args.json))`.
6. `logging.basicConfig(level=logging.INFO, format="%(message)s")` at the top of `main()` so the
   service layer's `logger.info` lines are visible during a seed.

Guard with `if __name__ == "__main__": main()`.

### Step 8 — `backend/tests/test_demo_seed.py` (new)
**Model:** haiku — bulk test generation directly from the Tests table below, against fixtures that already exist.

Use the existing `db_session` fixture from `backend/tests/conftest.py` (it sets
`EVERTOLD_DATA_DIR` to a `tmp_path`, migrates, and yields a real stamped session). Reservoir
rows are **not** loaded by that fixture, so call `load_reservoir(session)` in any test that needs
them — phase 1 does not.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_seed_people_creates_the_whole_cast` | `seed_people(db_session)` | 7 `Person` rows: 1 steward + 2 journalers + 4 viewers; `Person.is_steward` true for exactly one |
| `test_steward_password_verifies` | seed, load the Steward | `verify_password(steward.password_hash, DEMO_PASSWORD)` is `True` |
| `test_each_journal_has_a_default_audience` | seed | Both `Journal.default_audience_id` are non-null and name an `Audience` whose `journal_id` matches |
| `test_marjorie_has_three_audiences` | seed | `list_audiences(session, marjorie_journal)` returns `Everyone`, `Grandchildren`, `Just Ruth` |
| `test_alan_holds_grants_on_both_journals` | seed | Two `Grant` rows for Alan, one per journal |
| `test_dana_has_a_grant_but_no_default_audience_membership` | seed | Dana has a `Grant` on Marjorie's journal and **no** `AudienceMember` row for its default audience |
| `test_every_non_steward_gets_one_live_claim_link` | seed | 6 `LinkToken` rows with `used_at is None` and `expires_at > utcnow()`; each `claim_urls[key]` starts with the base URL and contains `/join#` |
| `test_link_states_cover_used_and_expired` | seed | `link_state` over Ruth's tokens yields `{"active", "used"}`; over Dana's yields `{"active", "expired"}` |
| `test_device_sessions_exist_for_marjorie_and_ruth` | seed | `list_devices` returns one unrevoked session each |
| `test_seed_facts_creates_confirmed_suggested_and_trashed` | `seed_people` then `seed_facts` | Marjorie's journal has 10 `confirmed` non-deleted facts, exactly 1 `suggested` with `suggested_by_person_id == ruth.id`, and exactly 1 with `deleted_at` set |
| `test_facts_render_a_fanout_template` | seed, then `prompts.service.preview_fanout(session, marjorie_journal, template_text="What do you remember about {each sibling}?")` | `is_fanout` is `True` and the preview lists both Alan and Ruth |
| `test_reset_refuses_without_the_marker` | `tmp_path` data dir containing a hand-made `evertold.db` file and **no** `.demo-seed` marker | `reset_database()` raises `RefusedToResetError`; the file is still present and unmodified |
| `test_reset_backs_up_rather_than_deletes` | data dir with `evertold.db` **and** the marker | Returns the backup path; `evertold.db.pre-demo-reset.bak` exists with the original bytes; `evertold.db` is gone |
| `test_reset_force_overrides_the_marker_guard` | data dir with `evertold.db`, no marker | `reset_database(force=True)` succeeds and backs the file up |
| `test_reset_on_an_empty_data_dir_returns_none` | empty `tmp_path` data dir | Returns `None`, raises nothing |
| `test_prepare_schema_writes_the_marker_and_loads_the_reservoir` | after `reset_database` on an empty dir | Marker file exists; return value equals `len(load_seed_rows())` |
| `test_manifest_shape` | seed, `write_manifest(world, tmp_path / "personas.json")` | Parsed JSON has `base_url`, `steward.password == DEMO_PASSWORD`, and 6 `personas` each with `key`, `role`, `person_id`, `claim_url` |
| `test_seed_is_deterministic_in_names` | seed twice into two separate `tmp_path` databases | The sorted `display_name` lists are identical (ids differ — assert on names, never ids) |

## Verification

```powershell
cd backend; uv run pytest tests/test_demo_seed.py -x -q
cd backend; uv run pytest -x -q
cd backend; uv run ruff check src tests; uv run ruff format --check src tests
```

Manual smoke — run the seeder against the real local dev database and confirm the output:

```powershell
cd backend; uv run python -m evertold.demo_seed --force --json ../.demo/personas.json
```

Expect: a backup line (if a database existed), `Migrated to head`, `Reservoir loaded (N prompts)`,
the persona table, and a readable `.demo/personas.json`. Then start the app and confirm one link
actually signs in:

```powershell
just dev-api     # terminal 1
just dev-web     # terminal 2
```

Open the Steward login at `http://localhost:5173/login` with `"Demo Steward"` / `demo-password`,
and open Marjorie's `/join#…` URL in a private window — it should land on the Journaler home
signed in as Marjorie Hale. (The journal is empty until phase 2.)
