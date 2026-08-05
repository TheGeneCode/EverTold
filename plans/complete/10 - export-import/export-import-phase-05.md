# Plan: Export & Import — Phase 5: Import reader + hostile-zip defence

## Phase Context

Phase 5 of 8. Phases 1–4 delivered the whole export half, so a real archive now exists to read.
This phase is the import half's front door and its only trust boundary: a reader that turns
uploaded bytes into validated in-memory records, and rejects everything else with a clear
message and nothing written.
Run this after `export-import-phase-04.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/10 - export-import/strategy-export-import.md` for the archive format and member list.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Member names + version | `evertold.export.manifest` — `FORMAT_VERSION`, `ALL_MEMBERS`, `DATA_MEMBERS`, `MEMBER_MANIFEST`, `MEMBER_JOURNAL_MD` |
| A real archive to test against | `evertold.export.build_archive` (phase 3) |
| Error-to-HTTP mapping | `backend/src/evertold/main.py:39-48` — `_ERROR_MAP`; new exceptions register here with plain-language fallbacks |
| Plain-language copy rule | `docs/UX-PRINCIPLES.md` §14 — a rejection tells the Steward what to do next, never a stack trace |
| Test fixtures | `backend/tests/conftest.py` — `db_session`; `backend/tests/factories.py` |

## Approach

The reader **never extracts to disk** — not to a temp dir, not with a sanitised path. It opens
the zip, checks each member name against `ALL_MEMBERS` as an exact-match allowlist, and reads
bounded bytes from the ones it recognises. Path traversal is then structurally impossible
rather than defended against: a member called `../../etc/passwd` is not on the allowlist, so it
is never opened, and there is no filesystem write for a crafted name to aim at. That is a
stronger guarantee than any normalisation routine, and it is the reason the tests assert the
*rejection*, not a sanitised path.

Everything is validated before a single row is looked at, in a fixed order — archive size,
member count, member names, declared uncompressed sizes, format version, then per-member JSON
shape — so the first failure is always the most understandable one. Every failure raises
`ArchiveError` with copy a Steward can act on.

## Implementation Steps

### Step 1 — `backend/src/evertold/importer/__init__.py`
**Model:** haiku — package marker with a docstring.

`"""Import: putting an archive back into an instance, deliberately and reversibly."""`

### Step 2 — `backend/src/evertold/importer/reader.py` — limits and the error type
**Model:** opus — this is the trust boundary; each limit is a denial-of-service or disclosure decision.

New file, first half.

```python
"""Reading an uploaded archive safely.

Nothing is ever extracted to disk. Member names are matched against an exact allowlist and
only recognised members are opened, so a crafted name like `../../etc/passwd` is not
sanitised — it is simply never a file this code asks for, and there is no write for it to
aim at. Sizes are checked against the zip directory *and* enforced again while reading, because
a zip's declared `file_size` is attacker-controlled metadata, not a fact.
"""

import io
import json
import logging
import zipfile
from dataclasses import dataclass
from typing import Any

from evertold.export.manifest import (
    ALL_MEMBERS, DATA_MEMBERS, FORMAT_VERSION, MEMBER_JOURNAL_MD, MEMBER_MANIFEST,
)

logger = logging.getLogger(__name__)

#: A whole-journal archive at family scale is well under a megabyte of plain text. 64 MB is
#: room for an implausibly prolific lifetime and still small enough to hold while checking.
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
#: The decompression ceiling. A zip bomb declares a small compressed size and expands without
#: bound, so the read loop stops at this total regardless of what the directory claimed.
MAX_TOTAL_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_MEMBER_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
#: The format has exactly eleven members. Anything with more is not this format, and counting
#: before opening keeps a directory of a million entries from costing anything.
MAX_MEMBERS = len(ALL_MEMBERS)


class ArchiveError(Exception):
    """An archive this instance will not read. The message is shown to the Steward."""
```

Register `(ArchiveError, 400, "We couldn't read that file.")` in `main.py`'s `_ERROR_MAP`.

### Step 3 — `backend/src/evertold/importer/reader.py` — the reader
**Model:** opus — ordering of the checks is the whole design.

Same file, second half.

```python
@dataclass(frozen=True)
class Archive:
    """A validated archive, in memory. Structure is guaranteed; meaning is phase 6's job."""

    manifest: dict[str, Any]
    journal_md: str
    journal: dict[str, Any]
    people: list[dict[str, Any]]
    grants: list[dict[str, Any]]
    audiences: list[dict[str, Any]]
    audience_members: list[dict[str, Any]]
    life_facts: list[dict[str, Any]]
    entries: list[dict[str, Any]]
    prompts: list[dict[str, Any]]
    entry_shares: list[dict[str, Any]]

    @property
    def instance_id(self) -> str: ...
    @property
    def journal_id(self) -> str: ...


def read_archive(payload: bytes) -> Archive: ...
```

`read_archive` in exactly this order, each failure its own message:

1. `len(payload) > MAX_ARCHIVE_BYTES` → `"That file is too big to import (the limit is 64 MB)."`
2. `zipfile.ZipFile(io.BytesIO(payload))`; `BadZipFile` / `LargeZipFile` →
   `"That doesn't look like an Evertold archive — it isn't a zip file."`
3. `zf.testzip()` is **not** called (it decompresses everything; the read loop below does the
   bounded equivalent). Instead: `len(infolist) > MAX_MEMBERS` →
   `"That archive has more files in it than an Evertold archive should."`
4. `set(zf.namelist()) != set(ALL_MEMBERS)` → name the difference:
   missing → `f"That archive is missing {name}."`;
   unexpected → `f"That archive contains a file we don't recognise: {name!r}."`
   Truncate the reported name to 100 chars — it is attacker-controlled text heading for a log
   and a screen.
5. Any `info.file_size > MAX_MEMBER_UNCOMPRESSED_BYTES` or the sum
   `> MAX_TOTAL_UNCOMPRESSED_BYTES` → `"That archive is too big to import."`
6. Read each member through a bounded helper:
   ```python
   def _read_member(zf, name, budget: int) -> bytes:
       with zf.open(name) as handle:
           data = handle.read(budget + 1)
       if len(data) > budget:
           raise ArchiveError("That archive is too big to import.")
       return data
   ```
   `budget` is the remaining total allowance, decremented member by member. This is what
   actually stops a bomb — step 5 only checks what the directory *claims*.
7. `manifest.json` → `json.loads`; `JSONDecodeError` or non-dict →
   `"That archive's manifest.json is damaged."`
8. `manifest["format_version"]` missing or `!= FORMAT_VERSION` →
   `f"That archive was made by a different version of Evertold (format {v}, this instance reads {FORMAT_VERSION})."`
   Checked **before** any data member is parsed, so a future format never gets half-read.
9. `manifest["instance_id"]` and `manifest["journal"]["id"]` must be non-empty strings →
   `"That archive doesn't say which journal it came from."`
10. `journal.md` decoded as UTF-8 with `errors="strict"`; failure →
    `"That archive's journal.md isn't readable text."`
11. Each data member → `json.loads`. `data/journal.json` must be a `dict`; the other eight must
    be `list`s of `dict`s with a non-empty string `id` (or, for `grants` and
    `audience_members`, their composite key fields). Anything else →
    `f"That archive's {name} is damaged."`
12. Return `Archive(...)`. Nothing has been written anywhere.

Add one more guard used by phase 7:

```python
def key_of(member: str, record: dict[str, Any]) -> str:
    """The identity of a record within its collection: `id`, or the composite key for the two
    join tables that have none."""
```

### Step 4 — `backend/tests/test_import_reader.py` — happy path + shape errors
**Model:** opus — the security tests; a passing-but-wrong assertion here is the worst outcome in the phase.

New file. Two helpers at the top:

```python
def good_archive(db_session) -> bytes:
    """A real export of a small seeded journal — the reader is tested against the writer,
    never against a hand-built fixture that could drift from what export actually emits."""

def repack(payload: bytes, *, drop=(), add=None, replace=None) -> bytes:
    """Rebuild a zip with members dropped, added or replaced. Deliberately uses plain
    `writestr` (not the deterministic writer) — a hostile archive would not be polite."""
```

### Step 5 — `backend/tests/test_import_reader.py` — hostile cases
**Model:** opus — same file, but call it out: these are the traversal/bomb/oversize cases.

Includes an explicit assertion that no file is written: wrap each hostile case in a check that
`tmp_path` and `tempfile.gettempdir()` gain no new entries.

### Step 6 — Register `ArchiveError` in `main.py`
**Model:** haiku — one tuple in `_ERROR_MAP`.

`(ArchiveError, 400, "We couldn't read that file.")`, imported from `evertold.importer.reader`.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_reads_a_real_export` | `good_archive` from a journal with 2 entries, 1 prompt, 1 fact | `Archive` with matching list lengths; `instance_id` and `journal_id` populated |
| `test_rejects_non_zip` | `b"not a zip at all"` | `ArchiveError`, message mentions "zip" |
| `test_rejects_empty_bytes` | `b""` | `ArchiveError`, not `IndexError` |
| `test_rejects_oversized_upload` | `b"x" * (MAX_ARCHIVE_BYTES + 1)` | `ArchiveError` mentioning 64 MB; raised before any zip parsing |
| `test_rejects_traversal_member_name` | `repack(good, add=("../../etc/passwd", b"pwned"))` | `ArchiveError` naming the unrecognised file; nothing written anywhere on disk |
| `test_rejects_absolute_member_name` | `add=("/etc/passwd", b"pwned")` | Same |
| `test_rejects_windows_traversal_name` | `add=("..\\..\\windows\\system32\\x", b"pwned")` | Same |
| `test_rejects_symlink_member` | A member whose `external_attr` marks it a symlink | Rejected by the allowlist before its attributes matter |
| `test_rejects_extra_member` | `add=("data/notes.json", b"[]")` | `ArchiveError` naming `data/notes.json` |
| `test_rejects_missing_member` | `drop=("data/prompts.json",)` | `ArchiveError` naming the missing member |
| `test_truncates_a_hostile_member_name_in_the_message` | Member name 5000 chars long | Message ≤ ~150 chars |
| `test_rejects_too_many_members` | 200 members | `ArchiveError`; the message does not enumerate them |
| `test_rejects_declared_oversize_member` | A `ZipInfo` whose `file_size` exceeds the member cap | `ArchiveError` |
| `test_rejects_a_zip_bomb` | `replace=("data/entries.json", b"\0" * (300 * 1024 * 1024))` compressed (a few hundred KB on disk, well over the total cap inflated) | `ArchiveError`; peak memory bounded — the read stops at the budget rather than materialising 300 MB |
| `test_rejects_wrong_format_version` | manifest `format_version: 2` | `ArchiveError` naming both versions; raised before any data member is parsed (assert with a deliberately corrupt `data/entries.json` also present) |
| `test_rejects_missing_format_version` | manifest without the key | `ArchiveError` |
| `test_rejects_damaged_manifest` | `replace=("manifest.json", b"{oh no")` | `ArchiveError` mentioning manifest.json |
| `test_rejects_manifest_that_is_a_list` | `replace=("manifest.json", b"[]")` | `ArchiveError` |
| `test_rejects_damaged_data_member` | `replace=("data/entries.json", b"{{{")` | `ArchiveError` naming `data/entries.json` |
| `test_rejects_wrong_shaped_data_member` | `data/entries.json` = `{"a": 1}` (object, not array) | `ArchiveError` |
| `test_rejects_record_without_an_id` | `data/entries.json` = `[{"body": "x"}]` | `ArchiveError` |
| `test_rejects_non_utf8_journal_md` | `replace=("journal.md", b"\xff\xfe\x00")` | `ArchiveError` mentioning readable text |
| `test_journal_member_must_be_an_object` | `data/journal.json` = `[]` | `ArchiveError` |
| `test_nothing_is_written_on_any_rejection` (parametrized over every hostile case) | Snapshot `tmp_path` and the temp dir before | No new files after |

## Verification

```
cd backend && uv run pytest tests/test_import_reader.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
cd backend && uv run pytest -x -q
```
