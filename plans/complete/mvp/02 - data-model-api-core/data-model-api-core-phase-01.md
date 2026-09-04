# Plan: Data model & API core — Phase 1: ORM models

## Phase Context

Phase 1 of 6. The walking skeleton established FastAPI + SQLite/WAL + Alembic plumbing
(`evertold.db`, empty baseline migration). This phase adds the complete v1 SQLAlchemy model
package — every table from `docs/ARCHITECTURE.md` §Data model — with the sync-convention
columns declared (stamping logic comes in phase 2, the migration in phase 3).
Run this first; see `strategy-data-model-api-core.md` for shared decisions.
Sized for one `/implement-plan` session; if a limit interrupts the run, re-run
`/implement-plan` — it resumes from its checkpoint.

## Context

Every later MVP phase reads or writes these tables; getting them to final shape now means
later phases migrate data, not remodel it. The columns below transcribe ARCHITECTURE.md
exactly — do not add or rename columns without updating that doc.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Column-level source of truth | `docs/ARCHITECTURE.md` §Data model (v1) |
| Engine/session plumbing (do not touch this phase) | `backend/src/evertold/db.py` |
| Settings pattern | `backend/src/evertold/config.py` |
| Test client fixtures | `backend/tests/conftest.py` |
| Shared decisions (UUIDv7 pkg, UTCDateTime, circular-FK rule, enums) | `plans/data-model-api-core/strategy-data-model-api-core.md` §Stack decisions |

## Approach

One `models/` package, split by domain (people / journal / entry / prompt / misc) per the
project's separable-domains rule. `base.py` owns the three cross-cutting pieces: aware-UTC
enforcement (`UTCDateTime`), UUIDv7 ids (`new_id()` via the `uuid6` package), and the
`SyncMixin` declaring `rev`/`updated_at`/`deleted_at`/`created_at` for the three syncable
tables (entry, prompt, life_fact — exactly the tables ARCHITECTURE.md marks with `rev`).
Two circular references (`journal.default_audience_id`, `entry.answered_prompt_id`) are
plain String columns without FK constraints so `metadata.create_all` stays acyclic (SQLite
cannot ALTER-ADD constraints); integrity for those two moves to the service layer. All
enums are `StrEnum` + `sa.Enum(native_enum=False, validate_strings=True)`.

## Implementation Steps

### Step 1 — Dependency + `models/base.py`
**Model:** opus — UTC/naive datetime handling is a silent-failure invariant.

Run `cd backend; uv add "uuid6>=2024.7.10"`.

Create `backend/src/evertold/models/base.py`:

- `class Base(DeclarativeBase): pass`
- `def utcnow() -> datetime:` → `datetime.now(UTC)`.
- `def new_id() -> str:` → `str(uuid6.uuid7())` (import `uuid6`). Docstring: UUIDv7 —
  time-ordered, client-generatable offline; clients will generate compatible ids in
  MVP phase 5.
- `class UTCDateTime(TypeDecorator[datetime]):` `impl = sa.DateTime`, `cache_ok = True`.
  - `process_bind_param(value, dialect)`: `None` passes through; a **naive datetime raises
    `ValueError("naive datetime rejected; pass an aware UTC datetime")`**; aware values are
    converted with `.astimezone(UTC)` and returned **naive** (`.replace(tzinfo=None)`) for
    SQLite storage.
  - `process_result_value(value, dialect)`: `None` passes through; otherwise
    `value.replace(tzinfo=UTC)`.
- `class SyncMixin:` (plain mixin class, used by Entry/Prompt/LifeFact):
  - `id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)`
  - `rev: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, index=True)`
    — 0 means "not yet stamped"; the phase-2 flush listener assigns the real value.
  - `created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)`
  - `updated_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)`
  - `deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, default=None)`
- `class RevCounter(Base):` `__tablename__ = "rev_counter"`;
  `id: Mapped[int] = mapped_column(primary_key=True)` with
  `__table_args__ = (CheckConstraint("id = 1", name="rev_counter_singleton"),)`;
  `value: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)`.

### Step 2 — `models/people.py`
**Model:** sonnet — fully specified declarations, `create_all` + ruff backstop.

Create `backend/src/evertold/models/people.py`. All ids:
`mapped_column(String(36), primary_key=True, default=new_id)` (non-sync tables declare id
directly, not via SyncMixin).

- `class Person(Base)` — `__tablename__ = "person"`:
  `id`; `display_name: Mapped[str]` (`String`, nullable=False);
  `is_steward: Mapped[bool]` (nullable=False, default=False);
  `email: Mapped[str | None]`; `email_verified_at: Mapped[datetime | None]` (UTCDateTime);
  `created_at: Mapped[datetime]` (UTCDateTime, nullable=False, default=utcnow).
- `class DeviceSession(Base)` — `__tablename__ = "device_session"`:
  `id`; `person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False, index=True)`;
  `token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)`;
  `label: Mapped[str]` (nullable=False); `created_at` (default=utcnow);
  `last_seen_at: Mapped[datetime]` (UTCDateTime, nullable=False, default=utcnow);
  `revoked_at: Mapped[datetime | None]`.
- `class LinkPurpose(StrEnum)`: `claim`, `invite`.
- `class LinkToken(Base)` — `__tablename__ = "link_token"`:
  `id`; `person_id` FK person.id nullable=False; `token_hash` (String(64), unique, nullable=False);
  `purpose: Mapped[LinkPurpose]` (`sa.Enum(LinkPurpose, native_enum=False, validate_strings=True)`, nullable=False);
  `grant_payload: Mapped[dict] = mapped_column(sa.JSON, nullable=False, default=dict)`;
  `expires_at: Mapped[datetime]` (UTCDateTime, nullable=False); `used_at: Mapped[datetime | None]`;
  `created_by: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False)`;
  `created_at` (default=utcnow).

### Step 3 — `models/journal.py` + `models/entry.py`
**Model:** opus — carries the circular-FK and share-XOR decisions.

`backend/src/evertold/models/journal.py`:

- `class Cadence(StrEnum)`: `off`, `daily`, `every_n_days`, `weekly`.
- `class GrantRole(StrEnum)`: `viewer`, `steward`.
- `class Journal(Base)` — `__tablename__ = "journal"`:
  `id`; `journaler_person_id` FK person.id, nullable=False, index=True;
  `title: Mapped[str]` nullable=False;
  `default_audience_id: Mapped[str | None] = mapped_column(String(36))` — **deliberately no
  ForeignKey**: journal↔audience is circular, SQLite can't add constraints post-create and
  the cycle breaks `create_all`; the service layer validates it (comment this in code);
  `cadence: Mapped[Cadence]` (native_enum=False, nullable=False, default=Cadence.off);
  `cadence_n: Mapped[int | None]`; `timezone: Mapped[str]` (nullable=False, default="UTC");
  `created_at` (default=utcnow).
- `class Grant(Base)` — `__tablename__ = "grant"` (not reserved in SQLite):
  `journal_id: Mapped[str] = mapped_column(ForeignKey("journal.id"), primary_key=True)`;
  `person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), primary_key=True)`;
  `role: Mapped[GrantRole]` (native_enum=False, nullable=False).
- `class Audience(Base)` — `__tablename__ = "audience"`:
  `id`; `journal_id` FK journal.id, nullable=False, index=True; `name: Mapped[str]` nullable=False.
- `class AudienceMember(Base)` — `__tablename__ = "audience_member"`:
  `audience_id` FK audience.id, primary_key; `person_id` FK person.id, primary_key.

`backend/src/evertold/models/entry.py`:

- `class EntryStatus(StrEnum)`: `draft`, `published`.
- `class Visibility(StrEnum)`: `standing`, `private`, `custom`.
- `class OccurredPrecision(StrEnum)`: `exact`, `year`, `range`, `era`, `unknown`.
- `class Entry(SyncMixin, Base)` — `__tablename__ = "entry"`:
  `journal_id` FK journal.id, nullable=False, index=True;
  `title: Mapped[str | None]`; `body: Mapped[str] = mapped_column(Text, nullable=False, default="")`
  (plain text v1 per ARCHITECTURE);
  `status: Mapped[EntryStatus]` (native_enum=False, nullable=False, default=EntryStatus.draft);
  `visibility: Mapped[Visibility]` (native_enum=False, nullable=False, default=Visibility.standing);
  `occurred_precision: Mapped[OccurredPrecision]` (native_enum=False, nullable=False, default=OccurredPrecision.unknown);
  `occurred_start: Mapped[date | None] = mapped_column(sa.Date)`;
  `occurred_end: Mapped[date | None] = mapped_column(sa.Date)`;
  `era_label: Mapped[str | None]`;
  `answered_prompt_id: Mapped[str | None] = mapped_column(String(36))` — **deliberately no
  ForeignKey** (entry↔prompt cycle; same rationale as `default_audience_id`, comment it);
  `conflict_of_entry_id: Mapped[str | None] = mapped_column(ForeignKey("entry.id"))` (self-ref is fine).
- `class EntryShare(Base)` — `__tablename__ = "entry_share"`:
  `id` (String(36), pk, default=new_id) — surrogate pk because a composite pk over nullable
  columns is illegal in SQLite;
  `entry_id` FK entry.id, nullable=False, index=True;
  `audience_id: Mapped[str | None]` FK audience.id; `person_id: Mapped[str | None]` FK person.id;
  `__table_args__ = (CheckConstraint("(audience_id IS NULL) != (person_id IS NULL)", name="entry_share_xor"),)`
  — exactly one target per row, mirroring the doc's `audience_id? XOR person_id?`.

### Step 4 — `models/prompt.py`, `models/misc.py`, `models/__init__.py`
**Model:** sonnet — fully specified declarations.

`backend/src/evertold/models/prompt.py`:

- `class PromptSource(StrEnum)`: `reservoir`, `custom`, `followup`.
- `class PromptState(StrEnum)`: `pile`, `offered`, `answered`, `skipped`, `snoozed`.
- `class Prompt(SyncMixin, Base)` — `__tablename__ = "prompt"`:
  `journal_id` FK journal.id, nullable=False, index=True;
  `author_person_id: Mapped[str | None]` FK person.id;
  `source: Mapped[PromptSource]` (native_enum=False, nullable=False);
  `template_text: Mapped[str]` (Text, nullable=False); `rendered_text: Mapped[str]` (Text, nullable=False);
  `category: Mapped[str | None]`;
  `parent_prompt_id: Mapped[str | None]` FK prompt.id (self-ref, fan-out);
  `about_entry_id: Mapped[str | None]` FK entry.id (follow-ups; real FK — the cycle was
  broken on the entry side);
  `state: Mapped[PromptState]` (native_enum=False, nullable=False, default=PromptState.pile);
  `snooze_until: Mapped[datetime | None]` (UTCDateTime); `offered_at: Mapped[datetime | None]` (UTCDateTime);
  `position: Mapped[int]` (nullable=False, default=0).
- `class ReservoirPrompt(Base)` — `__tablename__ = "reservoir_prompt"` (global seed data,
  not journal-scoped, not synced): `id` (pk, default=new_id); `text: Mapped[str]` (Text, nullable=False);
  `category: Mapped[str]` (nullable=False); `era_min_age: Mapped[int | None]`;
  `era_max_age: Mapped[int | None]`;
  `requires_facts: Mapped[list] = mapped_column(sa.JSON, nullable=False, default=list)`.

`backend/src/evertold/models/misc.py`:

- `class LifeFactKind(StrEnum)`: `person`, `place`, `event`, `freeform`.
- `class Relation(StrEnum)`: `sibling`, `child`, `spouse`, `parent`, `friend`, `pet`, `other`.
- `class LifeFact(SyncMixin, Base)` — `__tablename__ = "life_fact"`:
  `journal_id` FK journal.id, nullable=False, index=True;
  `kind: Mapped[LifeFactKind]` (native_enum=False, nullable=False);
  `relation: Mapped[Relation | None]` (native_enum=False, nullable=True);
  `name: Mapped[str]` (nullable=False);
  `birth_year`, `death_year`, `start_year`, `end_year`: all `Mapped[int | None]`;
  `details: Mapped[dict] = mapped_column(sa.JSON, nullable=False, default=dict)`.
- `class Notification(Base)` — `__tablename__ = "notification"`:
  `id`; `person_id` FK person.id, nullable=False, index=True; `kind: Mapped[str]` nullable=False;
  `payload: Mapped[dict]` (sa.JSON, nullable=False, default=dict); `created_at` (default=utcnow);
  `read_at: Mapped[datetime | None]` (UTCDateTime).
- `class EmailJob(Base)` — `__tablename__ = "email_job"`:
  `id`; `person_id` FK person.id, nullable=False; `kind: Mapped[str]` nullable=False;
  `payload: Mapped[dict]` (sa.JSON, nullable=False, default=dict);
  `due_at: Mapped[datetime]` (UTCDateTime, nullable=False); `sent_at: Mapped[datetime | None]`;
  `error: Mapped[str | None]`.
- `class SyncOp(Base)` — `__tablename__ = "sync_op"`:
  `id: Mapped[str] = mapped_column(String(36), primary_key=True)` — **no default**: the id
  IS the client-generated op uuid (idempotency key), never server-generated (comment this);
  `device_session_id` FK device_session.id, nullable=False;
  `applied_at: Mapped[datetime]` (UTCDateTime, nullable=False, default=utcnow).

`backend/src/evertold/models/__init__.py`: re-export `Base`, `RevCounter`, `SyncMixin`,
`UTCDateTime`, `new_id`, `utcnow`, and every model class and StrEnum from the five modules
(explicit imports, `__all__` list — keeps `from evertold.models import Entry, Visibility`
the single import surface and satisfies F401 via `__all__`).

### Step 5 — `tests/test_models.py` smoke test
**Model:** sonnet — small, fully specified.

Create `backend/tests/test_models.py`. No app/client needed: build an in-memory engine
directly with `sa.create_engine("sqlite://")` **in this test only** (schema-shape testing,
not app behavior — note the plan-notes rule about `build_engine()` applies to app engines;
add a comment saying so), run `Base.metadata.create_all(engine)`, and assert:

| Test | Setup | Expected |
|---|---|---|
| `test_create_all_builds_every_table` | create_all on empty in-memory db | `sa.inspect(engine).get_table_names()` ⊇ the 16 names: person, device_session, link_token, journal, grant, audience, audience_member, entry, entry_share, prompt, reservoir_prompt, life_fact, notification, email_job, sync_op, rev_counter |
| `test_new_id_is_uuid7_and_sortable` | generate 200 ids in a loop | all length 36; `uuid.UUID(x).version == 7`; list equals its sorted copy (time-ordered) |
| `test_utc_datetime_rejects_naive` | Session on in-memory db; `Person(display_name="x", created_at=datetime(2026, 1, 1))` | flush raises `StatementError` wrapping the `ValueError` |
| `test_utc_datetime_round_trips_aware` | insert Person with `created_at=datetime(2026, 1, 1, 12, tzinfo=UTC)`, expire, re-read | value equal and `tzinfo is UTC` |
| `test_entry_share_xor_constraint` | insert EntryShare rows: both targets set / neither set (with valid entry) | both flushes raise `IntegrityError` |

## Tests

The table above (5 tests, `backend/tests/test_models.py`). Existing suite must stay green
untouched. Shared fixtures: none needed this phase (`conftest.py` unchanged).

## Verification

```powershell
cd backend; uv run pytest -q          # all green, 0 warnings
cd backend; uv run ruff check src tests
cd backend; uv run ruff format --check src tests
```
