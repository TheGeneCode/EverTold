## Phase Context
Phase 1 of 5. Nothing exists yet. This phase adds the persisted link — `telling_group_id` on
`prompt` and `entry` — makes an answer inherit its question's group, puts the field on the wire,
adds the writer-only `also_asked_names` to `PromptOut`, and carries the field through export and
import. No caller can create a group yet (phase 2), so behaviour is unchanged for every family.
Strategy: `plans/multi-journaler-collaboration/strategy-multi-journaler-collaboration.md`.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` —
it resumes from its checkpoint.

# Plan: Shared questions — schema and serialisation

## Context
A shared question is N ordinary prompts in N journals that share one `telling_group_id`; each
answer copies that id, so readers can find the other tellings among entries they may already
read. This phase lands the column, the inheritance rule, and the serialisation that later
phases build on.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Latest migration (down_revision) | `backend/alembic/versions/a4c8e2f1b950_add_person_resync_rev.py` |
| Prompt / Entry models | `backend/src/evertold/models/prompt.py`, `backend/src/evertold/models/entry.py` |
| Answer creation | `backend/src/evertold/journals/service.py::create_entry` (~line 198), `create_conflict_copy` (~line 622) |
| Writer-only batched serialiser to copy | `backend/src/evertold/api/entry_out.py::entries_out` |
| Prompt schema | `backend/src/evertold/api/schemas/prompts.py::PromptOut` (+ `for_reader`) |
| Entry schema | `backend/src/evertold/api/schemas/entries.py::EntryOut` |
| Prompt serialisation call sites | `backend/src/evertold/api/sync.py` (pull ~line 67, push ack ~line 102), `backend/src/evertold/api/prompts.py` (`todays_prompt`, `draw_prompt`), `backend/src/evertold/api/viewer.py::ask_question` |
| Own-journal set | `evertold.journals.visibility.journals_written_by` |
| Export / import | `backend/src/evertold/export/canonical.py::entry_record`, `prompt_record`; `backend/src/evertold/importer/apply.py::_entry_row` (~line 320) and the prompt row builder (~line 355) |
| Test factories | `backend/tests/factories.py` (`make_person`, `make_journal`, `make_grant`, `make_prompt`, `make_entry`) |

## Approach
One nullable, indexed `String(36)` column on each table, no group table: a group has no
attributes, and a bare id keeps every write local to the row being created. The entry's value
is never client-supplied — `create_entry` copies it from the answered prompt, and since
`answered_prompt_id` is create-only (absent from `_PATCHABLE_FIELDS`) the two can never drift.
`also_asked_names` follows `EntryOut.audience_ids`' fail-closed pattern: default `None`, filled
only by a batched helper for callers who write the prompt's journal, so the Journaler's mirror
row is never overwritten with `None` by a response that forgot it. Rejected: a SQLAlchemy
self-referential `selectin` relationship for sibling prompts — a non-FK self-join with
`foreign()`/`remote()` on the same column recurses through `selectin` and is harder to reason
about than one explicit query.

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Migration
**Model:** sonnet — additive columns, modelled on the latest migration.
New file `backend/alembic/versions/c2e7a4d91f30_add_telling_group_id.py`:
- Docstring: "add telling_group_id to prompt and entry" + one paragraph: links the prompts of
  one shared question and the entries that answer them; nullable, so reversible with no loss
  except the links themselves.
- `revision = "c2e7a4d91f30"`, `down_revision = "a4c8e2f1b950"`, same typed header lines as the
  reference migration.
- `upgrade()`: `op.add_column("prompt", sa.Column("telling_group_id", sa.String(36), nullable=True))`,
  `op.create_index("ix_prompt_telling_group_id", "prompt", ["telling_group_id"])`; the same two
  calls for `"entry"` / `"ix_entry_telling_group_id"`.
- `downgrade()`: for each table, `with op.batch_alter_table(<table>) as batch:
  batch.drop_index(<ix name>); batch.drop_column("telling_group_id")`.
Confirm `uv run alembic heads` shows `c2e7a4d91f30` as the single head.

### Step 2 — Models and inheritance
**Model:** sonnet — two columns and two one-line copies with clear precedent.
- `backend/src/evertold/models/prompt.py::Prompt`: add after `about_entry_id`:
  `telling_group_id: Mapped[str | None] = mapped_column(String(36), index=True)` with a comment:
  "One shared question asked of several Journalers: every prompt it created carries the same
  id. Write-once, set only at creation (`prompts/composition.py`). Not a FK — a group has no row
  of its own."
- `backend/src/evertold/models/entry.py::Entry`: add after `answered_prompt_id`:
  `telling_group_id: Mapped[str | None] = mapped_column(String(36), index=True)` with a comment:
  "Copied from the answered prompt at creation, never accepted from a client and never patched
  (`journals/service.py::_PATCHABLE_FIELDS` excludes it, as it excludes `answered_prompt_id`).
  Entries sharing it are tellings of one memory; readers find them only among entries
  `visible_entry_filter` already lets them read."
  The model-level `index=True` must produce the same index names as Step 1
  (`ix_prompt_telling_group_id`, `ix_entry_telling_group_id`) — SQLAlchemy's default naming does;
  `tests/test_migrations.py` (model-vs-migration drift) catches a mismatch.
- `backend/src/evertold/journals/service.py::create_entry`: in the `Entry(...)` constructor add
  `telling_group_id=answered_prompt.telling_group_id if answered_prompt is not None else None,`.
- `create_conflict_copy`: add `telling_group_id=entry.telling_group_id,` next to
  `answered_prompt_id=entry.answered_prompt_id`. (The client excludes flagged conflict copies
  from tellings; carrying the id means the link survives if the copy is the version kept.)

### Step 3 — `also_asked_names`, `prompts_out`, and the wire fields
**Model:** opus — a writer-only field with a silent-failure invariant across five call sites.
Invariant: every response that a Journaler's client writes into its prompt mirror must carry
`also_asked_names` computed for that prompt, or the next write replaces the mirror row and the
"was asked this too" line silently vanishes. Non-writers (Viewers, askers) always get `None`.

1. `backend/src/evertold/api/schemas/entries.py::EntryOut`: add `telling_group_id: str | None = None`
   after `answered_prompt_text`, comment: "Shared-question link; see models/entry.py. Safe for
   every reader: an opaque id that names no entry, journal, or person."
2. `backend/src/evertold/api/schemas/prompts.py::PromptOut`: add after `about_entry_id`:
   `telling_group_id: str | None = None` and
   `also_asked_names: list[str] | None = None` with a comment mirroring `EntryOut.audience_ids`:
   "Display names of the other Journalers this same question went to, for the journal's writer
   only. `None` = not disclosed to you. Filled only by `api/prompt_out.py::prompts_out`; any path
   calling `model_validate` directly fails closed."
   Extend `for_reader(cls, prompt, *, sees_facts: bool, also_asked: list[str] | None = None)`:
   after the existing logic, when `sees_facts` is true return
   `out.model_copy(update={"also_asked_names": also_asked})`; when false, leave it `None`
   (never pass `also_asked` through for a non-writer).
3. New `backend/src/evertold/prompts/tellings.py`:
   ```python
   """Shared questions: one question asked of several Journalers, answered as linked tellings."""
   from collections import defaultdict
   from collections.abc import Sequence
   import sqlalchemy as sa
   from sqlalchemy.orm import Session
   from evertold.models import Journal, Person, Prompt

   def also_asked_names(session: Session, prompts: Sequence[Prompt]) -> dict[str, list[str]]:
       """Map prompt id -> sorted display names of the *other* Journalers in its group.

       One query for the whole batch, none when no prompt is in a group. A sibling that was
       withdrawn (`deleted_at`) or whose journal is retired is left out. Prompts outside any
       group are absent from the result (callers treat absent as "nobody else").
       """
   ```
   Body: collect `groups = {p.telling_group_id for p in prompts if p.telling_group_id}`; return
   `{}` if empty; one `session.execute(sa.select(Prompt.id, Prompt.telling_group_id,
   Person.display_name).join(Journal, Journal.id == Prompt.journal_id).join(Person, Person.id ==
   Journal.journaler_person_id).where(Prompt.telling_group_id.in_(groups),
   Prompt.deleted_at.is_(None), Journal.retired_at.is_(None)))`; bucket rows by group; for each
   input prompt with a group return `sorted(name for pid, name in bucket if pid != prompt.id)`.
   Confirm `Journal`, `Person`, `Prompt` are exported from `evertold.models` (they are imported
   that way in `api/admin/prompts.py` and `prompts/composition.py`).
4. New `backend/src/evertold/api/prompt_out.py`, modelled on `api/entry_out.py`:
   ```python
   def prompts_out(session: Session, prompts: Sequence[Prompt], *, own: frozenset[str]) -> list[PromptOut]:
       """Serialise prompts, filling `also_asked_names` only for those in a journal in `own`."""
   ```
   Compute `names = also_asked_names(session, [p for p in prompts if p.journal_id in own])`
   (skip the query entirely when that list is empty), then
   `[PromptOut.for_reader(p, sees_facts=p.journal_id in own, also_asked=names.get(p.id, []) if p.journal_id in own else None) for p in prompts]`.
   A writer's prompt outside any group gets `[]`, never `None`.
   Add `def prompt_out(session, prompt, *, own) -> PromptOut: return prompts_out(session, [prompt], own=own)[0]`.
5. Rewire every Journaler-reachable prompt response:
   - `api/sync.py` pull: `prompts=prompts_out(db, page.prompts, own=own)`.
   - `api/sync.py` push ack: build `prompt_payloads = {o.id: o for o in prompts_out(db, [outcome.prompt for outcome in outcomes if outcome.prompt], own=own)}` once (same shape as `entry_payloads`) and look up by id instead of calling `for_reader` inline.
   - `api/prompts.py::todays_prompt` and `draw_prompt`: replace `PromptOut.model_validate(prompt)`
     with `prompt_out(db, prompt, own=frozenset({journal_id}))` (the route has already passed
     `_require_journaler`).
   - `api/viewer.py::ask_question`: `prompt_out(db, prompt, own=journals_written_by(db, current.person.id))`.
   Admin routes (`api/admin/prompts.py`) keep `model_validate` — Steward screens are not mirrored,
   and `None` there is the documented default.

### Step 4 — Export and import
**Model:** sonnet — two dict keys each side, with an existing backward-compat precedent.
- `backend/src/evertold/export/canonical.py`: add `"telling_group_id": entry.telling_group_id,`
  to `entry_record` (after `answered_prompt_id`) and `"telling_group_id": prompt.telling_group_id,`
  to `prompt_record` (after `about_entry_id`). `FORMAT_VERSION` stays 2: the key is additive and
  optional on read.
- `backend/src/evertold/importer/apply.py`: in `_entry_row` and the prompt row builder add
  `"telling_group_id": record.get("telling_group_id"),` with the comment "`.get`: archives taken
  before shared questions have no key, and no link is the truthful import." The id is copied
  verbatim (it names no row, so `importer/binding.py` needs no remap entry).
- If `importer/reader.py` or `importer/plan.py` validates record keys against an allowlist,
  add `telling_group_id` there as optional; if it does not, change nothing else.

### Step 5 — Tests
**Model:** sonnet — straightforward cases from the table below.
New `backend/tests/test_tellings_schema.py` for rows 1–7; add rows 8–9 to
`backend/tests/test_import_roundtrip.py` (or `test_export_canonical.py` if that is where entry
keys are asserted). Use `tests/factories.py`; set `telling_group_id` directly on
`make_prompt(...)` rows (add a `telling_group_id: str | None = None` kwarg to `make_prompt`
if it does not accept arbitrary columns).

## Tests
| Test name | Setup | Expected |
|---|---|---|
| `test_answer_inherits_group` | Prompt with `telling_group_id="g1"`; `create_entry(..., answered_prompt_id=prompt.id)` | entry.telling_group_id == "g1" |
| `test_answer_without_group_has_none` | Plain prompt, and no prompt at all | entry.telling_group_id is None in both |
| `test_conflict_copy_keeps_group` | Entry with group; `create_conflict_copy` | copy.telling_group_id == original's |
| `test_also_asked_names_excludes_self_withdrawn_retired` | Group "g" over 4 journals: self, live sibling "Bob", trashed sibling, sibling in retired journal | names for self == ["Bob"] |
| `test_also_asked_names_no_groups_no_query` | Prompts without groups | returns `{}` |
| `test_pull_also_asked_writer_only` | Grandma + Grandpa journals, shared group; Viewer Ruth granted on Grandma's journal, public prompt; pull as Grandma and as Ruth | Grandma's prompt row has `also_asked_names == ["Grandpa"]`; Ruth's copy has `None`; both carry `telling_group_id` |
| `test_todays_prompt_carries_also_asked` | Grandma's grouped prompt offered; `GET /api/journals/{id}/prompts/today` as Grandma | `also_asked_names == ["Grandpa"]` |
| `test_export_carries_telling_group_id` | Grouped prompt + answer; canonical export | both records have the key with the value |
| `test_import_archive_without_key` | Archive records with `telling_group_id` key removed | import succeeds, columns are None |

## Verification
- `just check-fast`
- `cd backend && uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head`
  against a scratch data dir (or rely on `tests/test_migrations.py` if it already round-trips
  every revision — check it first and only run the manual command if it does not).
