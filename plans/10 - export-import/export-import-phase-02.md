# Plan: Export & Import — Phase 2: Fuzzy date words + `journal.md`

## Phase Context

Phase 2 of 8. Phase 1 established the instance identifier and the canonical JSON layer.
This phase adds the human half of the archive: memory dates rendered as prose, and the
`journal.md` a family can read straight out of the zip without any software at all.
Run this after `export-import-phase-01.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/10 - export-import/strategy-export-import.md` for the archive format and the
full infrastructure table.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Date precision values | `backend/src/evertold/models/entry.py` — `OccurredPrecision` (`exact`/`year`/`range`/`era`/`unknown`) |
| Entry status / visibility | `backend/src/evertold/models/entry.py` — `EntryStatus`, `Visibility` |
| The denormalised question | `backend/src/evertold/models/entry.py:92` — `Entry.answered_prompt_text` (the `rendered_text`, never `template_text`) |
| Client-side counterpart | `frontend/src/lib/journaler/entryDisplay.ts:60` — `memoryDateSummary` (a terse *card label*; this module deliberately produces prose instead) |
| Copy tone | `docs/UX-PRINCIPLES.md` — plain language, never blaming the writer for an undated memory |
| Test fixtures | `backend/tests/factories.py` — `make_entry`, `make_prompt`, `make_journal`, `make_person` |

## Approach

`dates.py` is pure and takes four scalars, not an `Entry`, so it can be table-tested
exhaustively and reused by the print view's copy later. It is deliberately **not** a port of
`memoryDateSummary`: that function makes a compact badge for a card ("1972"), whereas a line
in a readable journal wants a sentence ("Around 1972"). Two audiences, two functions, and no
conformance fixture pretending they should agree.

`markdown.py` renders the whole document from already-loaded rows — it issues no queries, so
the scope decision in phase 3 stays the single place that decides what a caller may see. Entry
order is memory-date-then-written ascending: oldest first, undated at the end, which is how a
life reads. Bodies are emitted verbatim inside the document; the file is Markdown, and a body
containing `#` or `*` is a family's own typing, not markup to be escaped into noise.

## Implementation Steps

### Step 1 — `backend/src/evertold/export/dates.py`
**Model:** sonnet — one well-specified pure function with an exhaustive test table.

New file.

```python
"""When a memory happened, in the words a person would actually say.

`journal.md` is meant to be pleasant to read straight out of the zip, so a date here is a
phrase ("Around 1972", "Sometime between 1955 and 1961"), not the terse badge that fits on a
card — that is `frontend/src/lib/journaler/entryDisplay.ts`'s `memoryDateSummary`, and the two
are deliberately different rather than accidentally divergent.

An undated memory reads "Date not recorded", never "Unknown" or "Missing": fuzzy dating is a
supported way to use this app (UX-PRINCIPLES), not an omission to point at.
"""

from datetime import date

from evertold.models import OccurredPrecision

_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

NO_DATE = "Date not recorded"


def long_date(value: date) -> str:
    """`3 May 1968`. Hand-built rather than `strftime`, whose output is locale-dependent —
    an archive must read the same on the NAS and on a family member's laptop."""
    return f"{value.day} {_MONTHS[value.month - 1]} {value.year}"


def memory_date_words(
    precision: OccurredPrecision,
    occurred_start: date | None,
    occurred_end: date | None,
    era_label: str | None,
) -> str:
    """The memory's date as a phrase. Falls back to `NO_DATE` whenever the fields a
    precision needs are absent, so a half-filled row never renders as `Around None`."""
```

Mapping, in order:

| Precision | Fields present | Output |
|---|---|---|
| `era` | `era_label` non-blank | `f"During {era_label}"` |
| `exact` | `occurred_start` | `f"On {long_date(occurred_start)}"` |
| `year` | `occurred_start` | `f"Around {occurred_start.year}"` |
| `range` | both, `start.year != end.year` | `f"Sometime between {start.year} and {end.year}"` |
| `range` | both, same year | `f"Around {start.year}"` |
| anything else | — | `NO_DATE` |

### Step 2 — `backend/src/evertold/export/markdown.py`
**Model:** opus — the ordering rule and the drafts/trash flagging are product decisions carried in code.

New file. One dataclass and one public function; no database access.

```python
"""`journal.md`: the archive member a family can read with no software at all.

Rendered from rows the caller has already been allowed to see — this module runs no queries,
so `export/scope.py` stays the single place that decides what an archive contains.
"""

import logging
from dataclasses import dataclass
from datetime import date, datetime

from evertold.export.dates import memory_date_words
from evertold.models import Entry, EntryStatus, Journal

logger = logging.getLogger(__name__)

_UNTITLED = "Untitled"


@dataclass(frozen=True)
class MarkdownEntry:
    """One entry plus the question that sparked it, if any.

    `question` is passed in rather than read off `Entry.answered_prompt_text` so the renderer
    stays query-free: resolving that property fires a lazy join, which inside a loop over 400
    entries is 400 queries the caller cannot see.
    """

    entry: Entry
    question: str | None


def reading_order_key(entry: Entry) -> tuple[int, date, datetime, str]:
    """Memory-date then written, oldest first, undated last.

    The `created_at` and `id` legs are not decoration: `created_at` is second-resolution, and
    two memories dated to the same year and written in the same second must still order
    identically on every run or the archive stops being byte-stable.
    """
    undated = entry.occurred_start is None
    return (
        1 if undated else 0,
        entry.occurred_start or date.min,
        entry.created_at,
        entry.id,
    )


def render_journal_md(
    journal: Journal,
    journaler_display_name: str,
    entries: list[MarkdownEntry],
) -> str:
    """The whole document, newline-terminated."""
```

Document shape (exactly this, so the golden test can be literal):

```markdown
# {journal.title}

The memories of {journaler_display_name}.

{N} memories.

---

## {title or "Untitled"}

*{memory date words}*

> {question}            <- only when question is not None; blank line after

{body}

{flag line}             <- only when the entry is a draft or in the trash

---
```

Rules:
- Sections are joined by `\n\n---\n\n`; the document ends with a single `\n`.
- The flag line is `_Unfinished draft — not shared with anyone._` for
  `status == EntryStatus.draft`, and `_In the trash._` for `deleted_at is not None`. Both
  appear when both are true, trash line last.
- A multi-line `question` is quoted line by line (`> ` prefixed to each), so a follow-up
  someone typed with a line break does not break out of the blockquote.
- `body` is emitted verbatim. Trailing whitespace on each line is stripped (trailing spaces
  are invisible Markdown line breaks and would make two visually identical bodies differ).

### Step 3 — `backend/tests/test_export_dates.py`
**Model:** haiku — a parametrized table transcribed from the Tests table.

New file. Pure, no fixtures.

### Step 4 — `backend/tests/test_export_markdown.py`
**Model:** opus — the golden-document test is the readability contract, and ordering is the byte-stability contract.

New file, `db_session` + `factories`.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_memory_date_words_table` (parametrized) | Every row of the mapping table above, plus `era` with `era_label=""`, `exact` with `occurred_start=None`, `range` with `occurred_end=None`, `unknown` with a start set | Exact expected string; the four malformed rows all give `NO_DATE` |
| `test_long_date_is_locale_independent` | `date(1968, 5, 3)` | `"3 May 1968"` regardless of the process locale |
| `test_reading_order_puts_oldest_first` | Entries dated 1990, 1955, 1972 | Sorted order is 1955, 1972, 1990 |
| `test_reading_order_puts_undated_last` | Two dated entries plus one with `occurred_start=None` | The undated one sorts last |
| `test_reading_order_is_total` | Two entries, same `occurred_start`, same `created_at`, different ids | Order is by id and is identical across two sorts |
| `test_journal_md_golden` | Journal "Grandma's stories", journaler "Ruth", one published entry titled "The dance hall" dated `year` 1955 answering "Where did you meet Grandad?" | Output equals the literal expected document, character for character |
| `test_journal_md_flags_a_draft` | One draft entry | Contains `_Unfinished draft — not shared with anyone._` |
| `test_journal_md_flags_trash` | One entry with `deleted_at` set | Contains `_In the trash._`, after the draft line when both apply |
| `test_journal_md_untitled_entry` | Entry with `title=None` | Heading is `## Untitled` |
| `test_journal_md_no_question` | Entry with `question=None` | No `>` blockquote line at all |
| `test_journal_md_multiline_question` | `question="Where?\nAnd when?"` | Both lines are `> `-prefixed |
| `test_journal_md_body_is_verbatim` | Body containing `# not a heading` and `*stars*` | Present unchanged; no escaping |
| `test_journal_md_strips_trailing_spaces` | Body line ending in three spaces | Rendered line has no trailing whitespace |
| `test_journal_md_is_stable` | Render the same input twice | Identical strings |

## Verification

```
cd backend && uv run pytest tests/test_export_dates.py tests/test_export_markdown.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
cd backend && uv run pytest -x -q
```
