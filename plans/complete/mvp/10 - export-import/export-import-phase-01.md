# Plan: Export & Import — Phase 1: Instance identity + canonical records

## Phase Context

Phase 1 of 8. Nothing exists yet; this is the foundation both halves stand on.
This phase adds the instance identifier the manifest and the conflict rule need, and the
canonical JSON layer: one deterministic encoder plus one serializer per exported collection,
with the rule that secrets never leave the database asserted by a test.
Run this first. Sized for one `/implement-plan` session; if a limit interrupts the run,
just re-run `/implement-plan` — it resumes from its checkpoint file.

See `plans/10 - export-import/strategy-export-import.md` for the archive format, the stack
decisions, and the full infrastructure table.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Settings + `data_dir` | `backend/src/evertold/config.py` — `get_settings()`, `Settings.data_dir` |
| UUIDv7 ids | `backend/src/evertold/models/base.py` — `new_id()` |
| Aware-UTC contract | `backend/src/evertold/models/base.py` — `UTCDateTime` returns aware UTC on read |
| Models to serialize | `backend/src/evertold/models/` — `Entry`, `EntryShare`, `Prompt`, `LifeFact`, `Journal`, `Grant`, `Audience`, `AudienceMember`, `Person` |
| Test fixtures | `backend/tests/conftest.py` — `db_session`; `backend/tests/factories.py` — `make_person`, `make_journal`, `make_entry`, `make_prompt`, `make_life_fact`, `make_audience`, `make_grant`, `share_entry` |

## Approach

Two small modules, both pure enough to test without HTTP. `instance.py` gives the install a
stable identity through a file on the data volume rather than a column, because a column would
cost a migration for one string. `export/canonical.py` owns the *only* place that decides how a
domain row becomes JSON: a `dump_json` encoder pinned to sorted keys, fixed indent and
non-escaped unicode, and one `*_record` function per collection listing its fields explicitly.
Explicit field lists — not `__table__.columns` reflection — are the point: reflection would
silently start exporting `password_hash` the day someone adds a column, whereas an explicit list
makes the omission visible in review and testable by name.

## Implementation Steps

### Step 1 — `backend/src/evertold/instance.py`
**Model:** opus — first-read file creation with a concurrency and a trust boundary.

New file. One public function.

```python
"""This install's stable identity, used by the export manifest and the import conflict rule.

A file on the data volume rather than a column: the identifier says *which install* produced
an archive, the data volume is the thing being identified, and a column would cost a migration
for one string that never changes.
"""

import logging
from pathlib import Path

from evertold.config import get_settings
from evertold.models.base import new_id

logger = logging.getLogger(__name__)

INSTANCE_ID_FILENAME = "instance_id"

#: A UUID string and nothing else. A file this small that is not a UUID is a corrupted or
#: hand-edited file, and silently trusting it would let a stray byte become an archive's
#: identity — which the import conflict rule then compares against.
_MAX_INSTANCE_ID_LEN = 64


def instance_id_path() -> Path:
    return get_settings().data_dir / INSTANCE_ID_FILENAME


def get_instance_id() -> str:
    """This install's identifier, created on first read.

    Not cached: `get_settings` is `lru_cache`d and the test suite repoints `data_dir` between
    tests, so a module-level cache would hand one test's identity to the next.
    """
    path = instance_id_path()
    try:
        existing = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        existing = ""
    if existing and len(existing) <= _MAX_INSTANCE_ID_LEN:
        return existing

    if existing:
        logger.warning("Ignoring an unreadable %s; minting a new instance id", path)
    minted = new_id()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write-then-replace so a crash mid-write cannot leave a half-written identity behind.
    tmp = path.with_suffix(".tmp")
    tmp.write_text(minted, encoding="utf-8")
    tmp.replace(path)
    logger.info("Minted instance id %s", minted)
    return minted
```

### Step 2 — `backend/src/evertold/export/__init__.py`
**Model:** haiku — a one-line docstring module.

New empty package marker with a module docstring:
`"""Export: turning a journal into an archive a family can keep, read and re-import."""`

### Step 3 — `backend/src/evertold/export/canonical.py` — the encoder
**Model:** opus — the byte-identity contract lives here, and datetime encoding is a known silent-failure area.

New file. Encoder half first:

```python
"""Canonical JSON: the one place a domain row becomes bytes in an archive.

Two rules make byte-identity a real property rather than an aspiration: keys are sorted and
the indent is fixed, so two runs over equal data produce equal bytes; and `ensure_ascii=False`
keeps a family's own accents and names legible when they open the file, instead of `\\u00e9`.

Every record function lists its fields **explicitly**. Reflecting over `__table__.columns`
would be shorter and would silently begin exporting `password_hash` the day somebody adds a
column to `person`. An archive is a file that gets emailed and left on laptops; what it
contains is a decision, not a consequence.
"""

import json
from datetime import UTC, date, datetime
from typing import Any

from evertold.models import (
    Audience,
    AudienceMember,
    Entry,
    EntryShare,
    Grant,
    Journal,
    LifeFact,
    Person,
    Prompt,
)

JsonValue = str | int | float | bool | None | list[Any] | dict[str, Any]
Record = dict[str, JsonValue]


def iso_utc(value: datetime | None) -> str | None:
    """An aware UTC datetime as a round-trippable ISO string.

    `UTCDateTime` guarantees reads are aware UTC, but a caller constructing a record from a
    freshly built (not yet flushed) object can hand over anything, so normalise rather than
    assume: `astimezone(UTC)` on an aware value is a no-op, and a naive value would otherwise
    encode a time that is silently in some other zone.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("naive datetime rejected; archives store aware UTC")
    return value.astimezone(UTC).isoformat()


def iso_date(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


def dump_json(payload: JsonValue) -> bytes:
    """Canonical UTF-8 bytes for one archive member, newline-terminated."""
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=2)
    return (text + "\n").encode("utf-8")
```

### Step 4 — `backend/src/evertold/export/canonical.py` — the record serializers
**Model:** sonnet — nine mechanical field-by-field functions modelled on `api/schemas.py`'s `*Out` shapes, backed by the phase tests.

Append to the same file. One function per collection; enum values are serialized with
`.value` so the archive holds `"published"`, never `"EntryStatus.published"`.

```python
def journal_record(journal: Journal) -> Record: ...
    # id, journaler_person_id, title, default_audience_id,
    # cadence (.value), cadence_n, timezone, created_at (iso_utc)

def person_record(person: Person) -> Record: ...
    # id, display_name, is_steward, email, email_verified_at (iso_utc),
    # phone, created_at (iso_utc)
    # NEVER: password_hash. See module docstring.

def grant_record(grant: Grant) -> Record: ...
    # journal_id, person_id, role (.value)

def audience_record(audience: Audience) -> Record: ...
    # id, journal_id, name

def audience_member_record(member: AudienceMember) -> Record: ...
    # audience_id, person_id

def entry_record(entry: Entry) -> Record: ...
    # id, journal_id, title, body, status (.value), visibility (.value),
    # occurred_precision (.value), occurred_start (iso_date), occurred_end (iso_date),
    # era_label, answered_prompt_id, conflict_of_entry_id,
    # rev, created_at (iso_utc), updated_at (iso_utc), deleted_at (iso_utc)
    # NOT answered_prompt_text: it is derived from the prompt join, and storing derived
    # state in a canonical record makes import non-idempotent. journal.md carries the
    # human-facing question instead.

def entry_share_record(share: EntryShare) -> Record: ...
    # id, entry_id, audience_id, person_id

def prompt_record(prompt: Prompt) -> Record: ...
    # id, journal_id, author_person_id, source (.value), template_text, rendered_text,
    # category, parent_prompt_id, about_entry_id, reservoir_prompt_id, source_fact_id,
    # render_context, state (.value), snooze_until (iso_utc), offered_at (iso_utc),
    # position, rev, created_at (iso_utc), updated_at (iso_utc), deleted_at (iso_utc)

def life_fact_record(fact: LifeFact) -> Record: ...
    # id, journal_id, kind (.value), relation (.value or None), role, name,
    # birth_year, death_year, start_year, end_year, details, status (.value),
    # suggested_by_person_id, rev, created_at (iso_utc), updated_at (iso_utc),
    # deleted_at (iso_utc)
```

Each function is a plain `return {...}` dict literal with a one-line docstring. `relation` and
every other nullable enum needs `None if x is None else x.value`.

Also export the field-name tuples used by the importer and by the identity comparison in
phase 6, so both halves read one list:

```python
#: Fields the importer writes for each collection, in the archive's own key order. Phase 6's
#: "identical" check compares a record against these keys minus the two below.
CONTENT_EXCLUDED = frozenset({"rev", "updated_at"})
```

### Step 5 — `backend/tests/test_instance_id.py`
**Model:** haiku — four short tests fully specified by the Tests table.

New file, uses the `db_session` fixture only for its `EVERTOLD_DATA_DIR` monkeypatching, or
sets `EVERTOLD_DATA_DIR` directly with `tmp_path` + `get_settings.cache_clear()`.

### Step 6 — `backend/tests/test_export_canonical.py`
**Model:** opus — the secrets-exclusion test is a security assertion, and the datetime cases are the silent-failure surface.

New file, `db_session` + `factories`. See the Tests table.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_instance_id_is_created_on_first_read` | Fresh `tmp_path` data dir, no file | Returns a 36-char UUID; `data/instance_id` now exists holding exactly that string |
| `test_instance_id_is_stable_across_calls` | Call `get_instance_id()` twice | Same value both times; the file is not rewritten |
| `test_instance_id_survives_whitespace` | Write `" abc-123 \n"` to the file | Returns `"abc-123"` |
| `test_instance_id_replaces_a_corrupt_file` | Write 500 bytes of junk to the file | Returns a fresh UUID and the file now holds it (a corrupt identity must not become an archive's identity) |
| `test_dump_json_is_byte_stable` | Same nested dict built twice with keys inserted in different orders | Identical bytes, ending in `b"\n"` |
| `test_dump_json_keeps_unicode_readable` | `{"name": "Zoë"}` | Bytes contain `"Zoë"` UTF-8-encoded, not `ë`-style escapes |
| `test_iso_utc_rejects_naive` | `iso_utc(datetime(2026, 1, 1))` | Raises `ValueError` |
| `test_iso_utc_normalises_to_utc` | An aware datetime in `+05:00` | String ends `+00:00` and names the equivalent UTC instant |
| `test_person_record_never_carries_a_password` | `make_steward(...)` (has `password_hash`) | `"password_hash" not in person_record(steward)`; assert the exact key set equals the documented seven |
| `test_entry_record_field_set` | `make_entry(...)` | Key set equals the documented sixteen; `status`/`visibility`/`occurred_precision` are plain strings; `occurred_start` is `"YYYY-MM-DD"` |
| `test_entry_record_omits_derived_prompt_text` | Entry with `answered_prompt_id` set to a real prompt | `"answered_prompt_text" not in entry_record(entry)` |
| `test_prompt_record_keeps_render_context` | `make_prompt(...)` with a non-empty `render_context` | The dict round-trips through `dump_json` unchanged |
| `test_life_fact_record_nullable_enum` | Fact with `relation=None` | `record["relation"] is None`, not `"None"` |
| `test_every_record_is_json_dumpable` | One of each of the nine records | `dump_json(record)` succeeds for all nine (catches a stray enum or `datetime` that missed its converter) |

## Verification

```
cd backend && uv run pytest tests/test_instance_id.py tests/test_export_canonical.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
cd backend && uv run pytest -x -q          # nothing regressed
```
