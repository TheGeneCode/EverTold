# Plan: Data model & API core — Phase 4: Auth core + visibility predicate

## Phase Context

Phase 4 of 6. Phases 1–3 delivered migrated final-shape tables with sync stamping and a
flag-gated dev Steward. This phase adds the session-cookie auth dependency
(cookie → hashed-token `device_session` lookup → current person) and **the** visibility
predicate, tested as a truth table. Run after `data-model-api-core-phase-03.md` is green.
Sized for one `/implement-plan` session; re-run `/implement-plan` to resume if interrupted.

## Context

The visibility predicate is the security boundary of the whole product — search, feeds,
export, and notifications all filter through it later (ARCHITECTURE §Visibility
resolution: "implement it once, test it hard"). The auth dependency is deliberately
minimal: session **lookup** only; session/link creation, sliding renewal, and
`last_seen_at` touching are MVP phase 3.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The rule being implemented | `docs/ARCHITECTURE.md` §Visibility resolution |
| Token hashing (created in plan phase 3) | `from evertold.auth.tokens import hash_token` |
| Models | `from evertold.models import AudienceMember, DeviceSession, Entry, EntryShare, Grant, Journal, Person, EntryStatus, Visibility` |
| DB dependency | `from evertold.db import get_session` |
| Test client + migrations | `backend/tests/conftest.py` (`client`, `db_session`, `run_migrations`) |

## Approach

`get_current_person` is a FastAPI dependency: read the `evertold_session` cookie, sha256 it,
look up an unrevoked `DeviceSession`, join its `Person`; any miss is a uniform 401. It
returns a frozen `CurrentPerson` (person + session) so downstream code has both identity
and device. The predicate is a pure function `visible_entry_filter(person_id) ->
ColumnElement[bool]` built from EXISTS subqueries — composable into any `select(Entry)`
(list, get, later search/sync/export). Author-access and audience rules are encoded
exactly as the doc states; "Steward cannot read private" and "drafts are author-only" fall
out structurally because only the journaler branch reaches drafts/private — and the truth
table pins that.

## Implementation Steps

### Step 1 — `auth/deps.py` (+ cookie name in config)
**Model:** opus — authentication boundary.

`backend/src/evertold/config.py`: add `session_cookie_name: str = "evertold_session"`.

Create `backend/src/evertold/auth/deps.py` (`auth/__init__.py` and `auth/tokens.py`
already exist from plan phase 3):

```python
@dataclass(frozen=True)
class CurrentPerson:
    person: Person
    session: DeviceSession

    @property
    def is_steward(self) -> bool:
        return self.person.is_steward
```

```python
def get_current_person(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> CurrentPerson:
```

Behavior: `raw = request.cookies.get(get_settings().session_cookie_name)`; missing → 401.
Query `DeviceSession` where `token_hash == hash_token(raw)` and `revoked_at.is_(None)`;
miss → 401. Load the `Person` (plain `db.get(Person, ds.person_id)`); return
`CurrentPerson(person, ds)`. Both failure modes raise the **same**
`HTTPException(status_code=401, detail="Not signed in")` — no oracle distinguishing
"unknown cookie" from "revoked". No `last_seen_at` write (MVP phase 3 owns renewal).
Export the alias used by routers:
`CurrentPersonDep = Annotated[CurrentPerson, Depends(get_current_person)]`.

### Step 2 — `journals/visibility.py`
**Model:** opus — the product's core security predicate.

Create `backend/src/evertold/journals/__init__.py` (empty) and
`backend/src/evertold/journals/visibility.py` with one public function:

```python
def visible_entry_filter(person_id: str) -> ColumnElement[bool]:
    """The one visibility predicate (ARCHITECTURE §Visibility resolution).

    Composable into any select(Entry). Covers WHO may see an entry;
    lifecycle filtering (trash) is the caller's concern.
    """
```

Build and return `sa.or_(is_journaler, viewer_can_see)` where:

```python
is_journaler = (
    sa.select(Journal.id)
    .where(Journal.id == Entry.journal_id, Journal.journaler_person_id == person_id)
    .exists()
)

has_grant = (
    sa.select(Grant.journal_id)
    .where(Grant.journal_id == Entry.journal_id, Grant.person_id == person_id)
    .exists()
)

in_default_audience = (
    sa.select(AudienceMember.audience_id)
    .select_from(Journal)
    .join(AudienceMember, AudienceMember.audience_id == Journal.default_audience_id)
    .where(Journal.id == Entry.journal_id, AudienceMember.person_id == person_id)
    .exists()
)

shared_directly = (
    sa.select(EntryShare.id)
    .where(EntryShare.entry_id == Entry.id, EntryShare.person_id == person_id)
    .exists()
)

shared_via_audience = (
    sa.select(EntryShare.id)
    .join(AudienceMember, AudienceMember.audience_id == EntryShare.audience_id)
    .where(EntryShare.entry_id == Entry.id, AudienceMember.person_id == person_id)
    .exists()
)

viewer_can_see = sa.and_(
    has_grant,
    Entry.status == EntryStatus.published,
    sa.or_(
        sa.and_(Entry.visibility == Visibility.standing, in_default_audience),
        sa.and_(Entry.visibility == Visibility.custom,
                sa.or_(shared_directly, shared_via_audience)),
    ),
)
```

Structural consequences to state in the docstring: `private` has no viewer branch, so only
the journaler ever sees private entries — a Steward (global flag or `grant.role=steward`)
gets no special-casing and therefore **cannot** read private or drafts; drafts require the
journaler branch; a journal with `default_audience_id IS NULL` makes `standing` entries
journaler-only (the join simply matches nothing). Grant `role` does not affect reads —
viewer and steward grants read alike.

### Step 3 — `tests/factories.py`
**Model:** sonnet — mechanical builders, exercised by every later test.

Create `backend/tests/factories.py` — thin, explicit builders over a `Session` (no
factory-lib dependency), all returning committed ORM objects:

- `make_person(session, *, name="P", steward=False) -> Person`
- `make_journal(session, journaler, *, title="J") -> Journal`
- `make_audience(session, journal, members, *, name="A", default=False) -> Audience` —
  inserts `AudienceMember` rows; when `default=True` sets
  `journal.default_audience_id = audience.id` and commits.
- `make_grant(session, journal, person, *, role=GrantRole.viewer) -> Grant`
- `make_entry(session, journal, *, status=EntryStatus.published, visibility=Visibility.standing, title=None, body="hello") -> Entry`
- `share_entry(session, entry, *, audience=None, person=None) -> EntryShare`
- `login_as(client, session, person, *, token=None) -> str` — creates a `DeviceSession`
  with `hash_token(token or f"tok-{person.id}")`, sets
  `client.cookies.set(get_settings().session_cookie_name, raw_token)`, returns the raw
  token. (Used by phases 5–6; add now so auth tests use the real path.)

### Step 4 — `tests/test_auth.py`
**Model:** sonnet — specified below.

New fixture need: tests want a `client` **and** a session against the same database. Add a
`client_env` composition to conftest only if necessary — preferred: use the existing
`client` fixture and open a session with `evertold.db.get_engine()`'s factory via a small
conftest fixture `app_db(client)` that yields a session bound to the already-configured
engine (document that it must be requested *with* `client`).

| Test | Setup | Expected |
|---|---|---|
| `test_no_cookie_is_401` | `client.get("/api/journals")` — no cookie (endpoint exists in phase 5; for this phase mount a tiny throwaway test route? **No** — instead test the dependency directly per the next rows, and defer endpoint-level 401s to phase 5) | — |
| `test_dependency_no_cookie_401` | call `get_current_person` via a minimal FastAPI test app defined inside the test module mounting a route that returns `current.person.display_name` | 401 |
| `test_dependency_unknown_token_401` | cookie set to `"nope"` | 401 |
| `test_dependency_revoked_session_401` | `login_as`, then set `revoked_at=utcnow()` + commit | 401 |
| `test_dependency_happy_path` | `login_as(person)` | 200, returns person's display_name; response identity matches |
| `test_dev_seed_token_authenticates` | `EVERTOLD_DEV_SEED=1` client (monkeypatch env before `_app_client`) ; cookie = default dev token | 200 via the same minimal route |

The minimal route trick: define `app.include_router` on the real `create_app()` instance
returned by the fixture is not possible post-creation cleanly — simplest correct approach:
add the route module-locally by creating the TestClient against a locally-built
`FastAPI()` app that includes `get_session`/`get_current_person` overridden onto the same
test database (use `app.dependency_overrides[get_session]`). Keep it self-contained in
`test_auth.py`; phase 5's real endpoints then cover the integrated path.

### Step 5 — `tests/test_visibility.py` — the truth table
**Model:** opus — the highest-value test in the feature; wrong-but-green here is the worst outcome.

Fixture graph (one `world` fixture built with factories on `db_session`):

- People: `journaler`, `steward_grantee` (`is_steward=True` + grant role steward),
  `default_member` (grant + in default audience), `custom_member` (grant + in the custom
  audience used by shares), `direct_person` (grant + direct EntryShare),
  `grantee_only` (grant, in no audience), `outsider` (no grant, but member of the default
  audience — membership without grant must NOT leak), `stranger` (nothing).
- Journal by `journaler` with default audience `family = {default_member}` and a second
  audience `close = {custom_member}`.
- Entries (all in that journal): `standing_pub`, `private_pub`, `custom_pub` (shared to
  audience `close` and directly to `direct_person`), `standing_draft`, plus
  `custom_pub_empty` (visibility=custom, zero share rows).

One parametrized test executes
`select(Entry.id).where(Entry.id == entry.id, visible_entry_filter(person.id))` per cell:

| person \ entry | standing_pub | private_pub | custom_pub | standing_draft | custom_pub_empty |
|---|---|---|---|---|---|
| journaler | ✓ | ✓ | ✓ | ✓ | ✓ |
| steward_grantee | ✗ (not in default audience) | **✗** | ✗ | ✗ | ✗ |
| default_member | ✓ | ✗ | ✗ | ✗ | ✗ |
| custom_member | ✗ | ✗ | ✓ | ✗ | ✗ |
| direct_person | ✗ | ✗ | ✓ | ✗ | ✗ |
| grantee_only | ✗ | ✗ | ✗ | ✗ | ✗ |
| outsider | ✗ | ✗ | ✗ | ✗ | ✗ |
| stranger | ✗ | ✗ | ✗ | ✗ | ✗ |

Implement as `@pytest.mark.parametrize` over `(person_key, entry_key, expected)` triples
generated from exactly this table (40 cells), plus two extra cases:
`test_steward_in_default_audience_sees_standing_but_never_private` (add steward to the
default audience → standing ✓, private still ✗) and
`test_null_default_audience_hides_standing_from_everyone_but_journaler` (second journal
with `default_audience_id=None`).

### Step 6 — Register nothing new in the app
**Model:** haiku — doc-only step.

No router changes this phase (endpoints are phase 5). Append a short entry to
`docs/plan-notes.md` under a new `## From data-model-api-core phases 1–4` heading: the
circular-FK rule, the naive-datetime rejection, "all reads must compose
`visible_entry_filter` — never re-derive visibility", and "401s are uniform; unauthorized
entry reads will be 404 (phase 5)".

## Tests

Step 4 table (6) + Step 5 truth table (42 executed cases). Whole suite green.

## Verification

```powershell
cd backend; uv run pytest -q          # all green, 0 warnings
cd backend; uv run ruff check src tests; uv run ruff format --check src tests
```
