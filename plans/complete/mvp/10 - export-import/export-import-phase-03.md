# Plan: Export & Import — Phase 3: Scope, manifest, deterministic zip

## Phase Context

Phase 3 of 8. Phases 1–2 established canonical records and the readable `journal.md`.
This phase decides *what goes in* an archive (through `visible_entry_filter`, never around it),
describes it in `manifest.json`, and writes the zip deterministically so two exports of
unchanged data are byte-identical.
Run this after `export-import-phase-02.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/10 - export-import/strategy-export-import.md` for the archive format and the
member order.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| **The** visibility predicate | `backend/src/evertold/journals/visibility.py` — `visible_entry_filter(person_id)` |
| Selection semantics already tested | `backend/src/evertold/journals/service.py:381` — `list_entries`, for how `occurred_from`/`occurred_to` treat undated entries (excluded once either bound is given) |
| Prompt scoping rule | `backend/src/evertold/sync/service.py:113-127` — journaler-or-author; facts are journaler-only (`:128-136`) |
| Domain errors | `backend/src/evertold/journals/service.py:47` — `NotFoundError`, `ForbiddenError` (already mapped in `main.py:39`) |
| Records + encoder | `evertold.export.canonical` (phase 1) |
| Readable journal | `evertold.export.markdown` — `MarkdownEntry`, `reading_order_key`, `render_journal_md` (phase 2) |
| Instance identity | `evertold.instance` — `get_instance_id()` (phase 1) |
| Test fixtures | `backend/tests/conftest.py` — `db_session`; `backend/tests/factories.py` |

## Approach

`scope.py` is the security boundary of the whole export half: a frozen `ExportScope` describes
what was asked for, and `resolve()` turns it into concrete rows by composing
`visible_entry_filter` — the same predicate list, get, search and sync compose. Prompts and
facts are scoped by copying the *sync pull* rules verbatim rather than inventing export-only
ones, because an archive that contains more than a pull would be a leak with a different name.

`archive.py` exists because `ZipFile.writestr(name, data)` stamps the current clock into every
local file header, which alone would make two identical exports differ. Passing an explicit
`ZipInfo` with a fixed `date_time`, `external_attr` and `create_system`, in a fixed member
order, with no archive comment, makes the output a pure function of its input. The zip is
written to a `NamedTemporaryFile` rather than a `BytesIO` so phase 4 can stream it without
holding a whole archive in memory per concurrent request.

## Implementation Steps

### Step 1 — `backend/src/evertold/export/manifest.py`
**Model:** sonnet — a well-specified constants-and-one-builder module.

New file.

```python
"""What an archive says about itself, and the member names it is allowed to contain."""

FORMAT_VERSION = 1

MEMBER_MANIFEST = "manifest.json"
MEMBER_JOURNAL_MD = "journal.md"

#: Data members in FK-safe insert order. `PRAGMA foreign_keys=ON` (db.py:25) makes this order
#: load-bearing on import, so the writer and the reader share one list rather than two that
#: can drift: people before grants, life facts before the prompts that cite them, entries
#: before the prompts that are *about* them, shares last.
DATA_MEMBERS: tuple[str, ...] = (
    "data/journal.json",
    "data/people.json",
    "data/grants.json",
    "data/audiences.json",
    "data/audience_members.json",
    "data/life_facts.json",
    "data/entries.json",
    "data/prompts.json",
    "data/entry_shares.json",
)

ALL_MEMBERS: tuple[str, ...] = (MEMBER_MANIFEST, MEMBER_JOURNAL_MD, *DATA_MEMBERS)
```

Plus `build_manifest(*, journal, journaler_display_name, generated_by, role, scope, counts, includes_drafts, includes_trash, generated_at) -> Record` producing exactly:

```json
{
  "format_version": 1,
  "generated_at": "<iso_utc>",
  "instance_id": "<get_instance_id()>",
  "generated_by": {"person_id": "…", "display_name": "…", "role": "journaler|steward|viewer"},
  "journal": {"id": "…", "title": "…", "journaler_display_name": "…", "timezone": "…"},
  "scope": {"kind": "journal|selection|entry", "entry_ids": [...] | null,
            "occurred_from": "YYYY-MM-DD" | null, "occurred_to": "YYYY-MM-DD" | null,
            "era_label": "…" | null},
  "counts": {"<member basename>": N, …},
  "includes_drafts": true,
  "includes_trash": true
}
```

`counts` keys are the nine data-member basenames without `data/` or `.json`, so a reader can
check a file's length against the manifest without string surgery.

### Step 2 — `backend/src/evertold/export/scope.py`
**Model:** opus — this is the export half's security boundary; a mistake here is a data leak, not a bug.

New file.

```python
"""What an archive contains, decided in exactly one place.

Every collection is scoped by composing the rule that already governs the equivalent read:
entries through `visible_entry_filter`, prompts through the sync pull's journaler-or-author
rule, facts through its journaler-only rule. Export deliberately owns no permission logic of
its own — an archive that contained more than a pull would be a leak with a nicer name.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class ScopeKind(StrEnum):
    journal = "journal"
    selection = "selection"
    entry = "entry"


@dataclass(frozen=True)
class ExportScope:
    kind: ScopeKind
    journal_id: str
    entry_ids: tuple[str, ...] = ()
    occurred_from: date | None = None
    occurred_to: date | None = None
    era_label: str | None = None


@dataclass(frozen=True)
class ScopedRows:
    journal: Journal
    journaler_display_name: str
    entries: list[Entry]
    entry_shares: list[EntryShare]
    prompts: list[Prompt]
    life_facts: list[LifeFact]
    audiences: list[Audience]
    audience_members: list[AudienceMember]
    people: list[Person]
    grants: list[Grant]
    questions: dict[str, str]   # entry_id -> rendered question, for journal.md
    is_owner: bool              # journaler or steward: drafts and trash are included


def resolve(session: Session, person_id: str, scope: ExportScope) -> ScopedRows: ...
```

`resolve` in order:

1. `session.get(Journal, scope.journal_id)`; `None` → `NotFoundError("We couldn't find that journal.")`.
2. `is_journaler = journal.journaler_person_id == person_id`;
   `is_owner = is_journaler or person.is_steward`. Neither owner nor grant-holder →
   `NotFoundError` with the same copy (no oracle — same reasoning as `list_entries`).
3. **Entries** — `select(Entry).where(Entry.journal_id == ..., visible_entry_filter(person_id))`,
   narrowed by scope:
   - `entry` — `Entry.id == scope.entry_ids[0]`; empty result → `NotFoundError("We couldn't find that memory.")`
   - `selection` — `Entry.id.in_(entry_ids)` when given; plus `occurred_start >= from` /
     `<= to` (each bound also requiring `occurred_start.is_not(None)`, matching `list_entries`);
     plus `Entry.era_label == era_label` when given
   - `journal` — no extra narrowing

   Then `.order_by(Entry.id)`. **No `deleted_at` filter and no `status` filter** — the
   predicate already withholds drafts and trash from a Viewer, and an owner is entitled to
   both. That is the whole reason there is no owner branch here.
4. **Entry shares** — `EntryShare.entry_id.in_(entry_ids_found)`, ordered by id.
5. **Prompts** — every prompt whose id appears in `entry.answered_prompt_id`, plus (when the
   caller is the journaler or a steward) every prompt in the journal; for anyone else, only
   prompts where `Prompt.author_person_id == person_id`. Copied from
   `sync/service.py:113-127`. Ordered by id.
6. **Life facts** — journal's facts when `is_owner`, else empty. Ordered by id.
7. **Audiences / members** — audiences of this journal; members of those audiences. Both
   ordered by id / `(audience_id, person_id)`.
8. **Grants** — grants on this journal, ordered by `(journal_id, person_id)`.
9. **People** — the union of every person id referenced above (journaler, grant holders,
   audience members, share targets, prompt authors, `suggested_by_person_id`), fetched in one
   `id.in_(...)` query, ordered by id. A referenced person that no longer exists is skipped
   with a `logger.warning`, never a crash.
10. **`questions`** — `{entry.id: prompt.rendered_text}` for every entry whose
    `answered_prompt_id` names a prompt **in this journal** (the same journal-scoping
    `Entry.answered_prompt` applies, for the same defence-in-depth reason).

### Step 3 — `backend/src/evertold/export/archive.py`
**Model:** opus — the byte-identity contract; a wrong `ZipInfo` field fails silently as "flaky diff".

New file.

```python
"""The deterministic zip writer.

`ZipFile.writestr(name, data)` stamps the current clock into each local header, so two exports
of identical data would differ in bytes for no reason a family could understand. Every member
therefore carries an explicit `ZipInfo` with a fixed timestamp and mode, members are written in
one fixed order, and the archive carries no comment.
"""

import zipfile
from pathlib import Path

#: The DOS epoch. Any fixed value works; 1980-01-01 is the lowest a zip can express, so no
#: tool renders it as a plausible-but-wrong real date.
FIXED_DATE_TIME = (1980, 1, 1, 0, 0, 0)
_UNIX_MODE_644 = 0o644 << 16
_CREATE_SYSTEM_UNIX = 3


def write_archive(target: Path, members: list[tuple[str, bytes]]) -> Path:
    """Write `members` (name, bytes) to `target` in the given order, deterministically."""
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name, payload in members:
            info = zipfile.ZipInfo(filename=name, date_time=FIXED_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = _UNIX_MODE_644
            info.create_system = _CREATE_SYSTEM_UNIX
            zf.writestr(info, payload)
    return target
```

`compresslevel=6` is pinned explicitly: the default has changed between CPython releases, and
an unpinned level makes byte-identity depend on the interpreter build.

### Step 4 — `backend/src/evertold/export/service.py`
**Model:** opus — orchestration that must keep member order, counts and the manifest in agreement.

New file. `build_archive(session, person_id, scope, *, generated_at=None) -> Path`:

1. `rows = scope.resolve(session, person_id, scope)`.
2. Build the nine data members via `canonical.dump_json([record(r) for r in sorted_rows])`.
   `data/journal.json` is a **single object**, not an array — it describes one journal.
3. Build `journal.md` from `sorted(rows.entries, key=reading_order_key)` mapped to
   `MarkdownEntry(entry, rows.questions.get(entry.id))`.
4. Build the manifest last, with `counts` computed from the lists actually serialized,
   `includes_drafts` / `includes_trash` = `rows.is_owner`, and
   `generated_at = generated_at or utcnow()` (injectable so tests can pin it).
5. `write_archive(Path(NamedTemporaryFile(delete=False, suffix=".zip").name), members)` in
   `ALL_MEMBERS` order and return the path. The caller owns deleting it.

Also `archive_filename(rows, scope, generated_at) -> str`:
`f"evertold-{slug}-{generated_at:%Y-%m-%d}.zip"` where `slug` is the journaler's display name
lowercased, non-alphanumerics collapsed to `-`, trimmed to 40 chars, falling back to
`"journal"` when nothing survives. Never derived from a title a person typed without that
scrub — the value lands in a `Content-Disposition` header in phase 4.

### Step 5 — `backend/src/evertold/export/__init__.py`
**Model:** haiku — re-export the public surface.

Export `ExportScope`, `ScopeKind`, `build_archive`, `archive_filename`, `FORMAT_VERSION`,
`ALL_MEMBERS`.

### Step 6 — `backend/tests/test_export_scope.py`
**Model:** opus — permission scoping; the interesting cases are what must be *absent*.

New file, `db_session` + `factories`.

### Step 7 — `backend/tests/test_export_archive.py` and `backend/tests/test_export_service.py`
**Model:** opus — determinism is the phase's headline property and it fails silently when wrong.

Two new files.

### Step 8 — Update `docs/ARCHITECTURE.md` §Export/import
**Model:** haiku — a documented decision change, fully specified.

Replace the §Export/import bullets (lines 352–362) with the format v1 member list, the
per-collection (not per-record) JSON decision and why, the determinism rules, the
scope/permission rule, and a pointer to `plans/10 - export-import/strategy-export-import.md`.
Keep the print-view and future-book sentence as-is.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_scope_journal_includes_drafts_and_trash_for_journaler` | Journal with a published, a draft and a trashed entry; resolve as the journaler | All three present; `is_owner` is `True` |
| `test_scope_journal_excludes_drafts_and_trash_for_viewer` | Same journal; a viewer with a grant + standing-audience membership | Only the published entry; `is_owner` is `False` |
| `test_scope_viewer_gets_no_life_facts` | Journal with two facts; resolve as a viewer | `life_facts == []` |
| `test_scope_viewer_gets_only_own_prompts` | Two prompts: one reservoir-drawn, one authored by the viewer | Only the viewer-authored one (plus any prompt an included entry answers) |
| `test_scope_journaler_gets_every_prompt` | Same fixture, resolve as the journaler | Both prompts |
| `test_scope_selection_by_year_range` | Entries dated 1955, 1972, 1990, plus one undated | `occurred_from=1970-01-01`, `occurred_to=1980-01-01` → only 1972; the undated one is excluded |
| `test_scope_selection_by_era_label` | Two entries, one with `era_label="the war years"` | Only that one |
| `test_scope_selection_by_entry_ids` | Three entries, two ids given | Exactly those two |
| `test_scope_single_entry` | One entry id, `ScopeKind.entry` | One entry; `entry_shares` covers only it |
| `test_scope_single_entry_not_visible_raises` | A private entry, resolved as a viewer | `NotFoundError` |
| `test_scope_stranger_cannot_resolve` | A person with no grant and no journal | `NotFoundError`, same copy as a missing journal |
| `test_scope_people_covers_every_reference` | Journal with a grant holder, an audience member, a direct share target and a prompt author, all distinct | Every one of them appears in `people`, deduplicated, id-ordered |
| `test_scope_survives_a_dangling_person_reference` | Delete a person row referenced only by a prompt author id | Resolve succeeds; that person is simply absent |
| `test_write_archive_is_byte_identical` | Same members written twice to two temp paths | Identical file bytes |
| `test_write_archive_pins_timestamps` | Read back with `ZipFile.infolist()` | Every `date_time == (1980,1,1,0,0,0)`, every `create_system == 3` |
| `test_write_archive_preserves_member_order` | Members in `ALL_MEMBERS` order | `namelist()` equals that order |
| `test_build_archive_member_set` | Whole-journal export | `namelist()` equals `ALL_MEMBERS` exactly |
| `test_build_archive_is_deterministic` | Export twice with the same pinned `generated_at` | Byte-identical files |
| `test_build_archive_counts_match_files` | Journal with 3 entries, 2 prompts, 1 fact | `manifest["counts"]` equals the length of each corresponding array |
| `test_build_archive_manifest_scope_echo` | Selection scope with both date bounds | `manifest["scope"]` echoes kind, bounds and `entry_ids` |
| `test_build_archive_journal_member_is_an_object` | Any export | `json.loads(data/journal.json)` is a `dict`, the other eight are `list` |
| `test_archive_filename_scrubs` | Journaler named `Ruth / O'Neill "Nan"` | Filename matches `^evertold-[a-z0-9-]+-\d{4}-\d{2}-\d{2}\.zip$` |
| `test_archive_filename_falls_back` | Journaler named `"…"` | Contains `evertold-journal-` |

## Verification

```
cd backend && uv run pytest tests/test_export_scope.py tests/test_export_archive.py tests/test_export_service.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
cd backend && uv run pytest -x -q
```
