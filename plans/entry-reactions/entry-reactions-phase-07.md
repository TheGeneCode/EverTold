# Plan: Reactions — Phase 7: Export & import

## Notes for future plans

- **The Journaler-facing sentence wording ("Jill sent a heart ❤️ and a hug 🫂", null-label →
  "something", missing name → "Someone") is canonically defined in
  `frontend/src/lib/reactions/sentences.ts`** (phase 6 as `journaler/reactionSentences.ts`, moved
  there by phase 8; TypeScript, client-side only —
  there is no server-side equivalent yet). If this phase's `journal.md` rendering wants the same
  human sentence rather than a bare `emoji · label` line, re-derive the grouping/join/degrade
  rules from that module rather than inventing a second wording independently — the two would
  drift the first time either changes, and the archive is exactly the artifact §13's
  truth-telling rule and the "Journaler is never shown a bare emoji" design decision (phase 6's
  own Phase Context) apply hardest to, since it may be the only copy of a memory left.
- **`HOME_LIMIT` (`reactions/sentences.ts`, currently 3) is a Home-screen display cap only** — it
  exists so Home's one primary action (Write) stays above the fold, not because older reactions
  stop mattering. `reactions.json` / `journal.md` must include every live reaction, uncapped —
  CLAUDE.md's "export must always work: a family must be able to walk away with a complete
  archive" invariant is unconditional and does not inherit Home's display budget.

## Phase Context

Phase 7 of 8. Reactions now exist, sync and render. They are not in the archive — so a family
that walks away walks away without the record of who was moved by which memory, and a
re-imported archive would silently drop every heart.

This phase adds `data/reactions.json`, renders the sentences into `journal.md`, and teaches the
importer to read them back so the round-trip test stays honest.

Depends only on phase 1 (the model and the service). It can be run last, or slotted in any time
after phase 1 — it shares no file with phases 3–6 or 8.

Strategy index: `plans/entry-reactions/strategy-entry-reactions.md`. Sized for one
`/implement-plan` session; if a limit interrupts the run, just re-run `/implement-plan` — it
resumes from its checkpoint.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| "Every record function lists its fields explicitly", and why | `backend/src/evertold/export/canonical.py:1-11` |
| The record to model on | `backend/src/evertold/export/canonical.py:135` (`entry_share_record`) |
| What an archive contains, and the one deliberate Steward carve-out | `backend/src/evertold/export/scope.py:1-13` |
| Member list | `backend/src/evertold/export/manifest.py:19-27` |
| Where members become bytes | `backend/src/evertold/export/service.py:85-95` |
| Query-free renderer, and why `question` is passed in rather than read off the row | `backend/src/evertold/export/markdown.py:19-30` |
| The four parallel registries a new member must join | `backend/src/evertold/importer/plan.py:141-183` |
| Row builders and appliers | `backend/src/evertold/importer/apply.py:283` (`_entry_row`), `:427` (`_apply_entry_shares`) |
| Person id remapping | `backend/src/evertold/importer/apply.py:87` (`_remap_person`) |
| Existing coverage | `backend/tests/test_export_canonical.py`, `test_export_scope.py`, `test_export_markdown.py`, `test_import_roundtrip.py` |

## Approach

`reaction_record` lists its fields explicitly like every other record, including `label`. That
looks like the derived-state mistake `entry_record`'s docstring warns against — and it is the
opposite, for a stated reason: the archive is a file a family opens in ten years with no
software at all, and "❤️" alone in a JSON file is the same puzzle the whole feature refuses to
hand a Journaler. `label` is written into the archive as documentation, and the importer
**ignores it on the way back in** (it is recomputed from `emoji`), so import stays idempotent.
That exception is recorded in the record function's own docstring, not left to be rediscovered.

One scoping subtlety that is easy to miss and breaks the round-trip: `scope.resolve` builds
`people` from grants, audiences and prompt authors. A person who reacted and whose grant was
later revoked is in none of those, so their `person_id` would be a dangling reference in
`reactions.json`. `resolve` must union reaction authors into the people set — the same reason
prompt authors are already unioned in.

`journal.md` gets the reactions as pre-rendered sentence lines on `MarkdownEntry`, passed in by
the caller. The renderer stays query-free, which is the property its module docstring exists to
protect.

## Implementation Steps

### Step 1 — The canonical record

**Model:** sonnet — one function on a named pattern, verified by the canonical test module; the
one judgment call (writing a derived `label`) is argued in the docstring below.

Modify `backend/src/evertold/export/canonical.py`. Add `Reaction` to the model import and, after
`prompt_record`:

```python
def reaction_record(reaction: Reaction) -> Record:
    """One reaction, including its English `label`.

    `label` is derived, and `entry_record`'s docstring rightly refuses to write derived state
    into a canonical record. This is the deliberate exception, for the same reason the feature
    exists at all: an archive is a file a family opens years later with no software, and a bare
    "❤️" in a JSON column is exactly the puzzle a Journaler is never handed on screen. It is
    written as documentation and **ignored on import** — `importer/apply.py` rebuilds the row
    from `emoji` alone — so idempotency is unaffected. Do not add it to any comparison key.
    """
    return {
        "id": reaction.id,
        "entry_id": reaction.entry_id,
        "person_id": reaction.person_id,
        "emoji": reaction.emoji,
        "label": reaction.label,
        "rev": reaction.rev,
        "created_at": iso_utc(reaction.created_at),
        "updated_at": iso_utc(reaction.updated_at),
        "deleted_at": iso_utc(reaction.deleted_at),
    }
```

Extend `CONTENT_EXCLUDED`'s neighbours if the importer's "identical" check needs `label`
excluded — see step 4; decide it there and keep the two consistent.

### Step 2 — Scope and archive members

**Model:** opus — `scope.resolve` is where the archive's contents are decided, and the people-set
union is a dangling-FK bug that no happy-path test would catch.

1. `backend/src/evertold/export/scope.py`:
   - import `Reaction`;
   - `ScopedRows` gains `reactions: list[Reaction]`;
   - in `resolve`, after the entries are settled, select live-and-tombstoned reactions whose
     `entry_id` is in the scoped entry ids, ordered by `created_at, id` for byte stability;
   - **union the reactors into the people set**, with this comment:

```python
    # Reactors join the people set explicitly. `people` is otherwise built from grants,
    # audiences and prompt authors — and a family member who reacted and whose grant was later
    # revoked appears in none of the three, which would leave `reactions.json` naming a
    # `person_id` that `people.json` does not contain. Same reasoning that already unions
    # prompt authors.
```

2. `backend/src/evertold/export/manifest.py` — add `"data/reactions.json"` to the member list,
   in the position that keeps the list's existing grouping sensible (after
   `"data/entry_shares.json"`).

3. `backend/src/evertold/export/service.py` — add
   `"data/reactions.json": dump_json([reaction_record(r) for r in rows.reactions]),` to
   `_write_scoped_archive`'s member dict, and import `reaction_record`.

### Step 3 — journal.md

**Model:** sonnet — an additive block in a small pure renderer with a snapshot-style test.

Modify `backend/src/evertold/export/markdown.py`:

1. `MarkdownEntry` gains:

```python
    #: Pre-rendered "Jill sent a heart ❤️" lines, in the order they should read. Passed in
    #: rather than derived here for the same reason `question` is: this module runs no queries,
    #: and resolving `Reaction.person` inside a loop over 400 entries is 400 queries the caller
    #: cannot see.
    reactions: tuple[str, ...] = ()
```

2. `_entry_section` appends, after the body and before `_flag_lines`:

```python
    if item.reactions:
        blocks.append(
            "\n".join(f"- {line}" for line in item.reactions)
        )
```

3. The caller in `backend/src/evertold/export/service.py` builds those lines. Put the sentence
   assembly in one place — a small helper in `export/markdown.py` or beside the caller — mirroring
   `frontend/src/lib/reactions/sentences.ts` (`journaler/reactionSentences.ts` until phase 8 moves
   it): group by person, oldest first within a
   person, newest person first, `"{name} sent {label} {emoji}"`, `"something"` for a null label,
   joined with commas and a final "and". Only **live** reactions go into `journal.md`; a
   withdrawn reaction stays in `reactions.json` (the data record) but not in the document a
   family reads.

Add a line to the archive's README/manifest description if one enumerates the members.

### Step 4 — The importer

**Model:** opus — four parallel registries that must agree, plus the `label`-is-ignored rule
that keeps import idempotent; a mismatch here shows up as a round-trip diff, not a crash.

1. `backend/src/evertold/importer/plan.py` — add `"data/reactions.json"` to all four registries
   (model map → `Reaction`, record map → `reaction_record`, collection-name map →
   `"reactions"`), and to `_REV_MEMBERS` (a reaction carries `rev`, like entries, prompts and
   facts).

2. `backend/src/evertold/importer/apply.py`:

```python
def _reaction_row(record: dict[str, Any], id_map: dict[str, str]) -> dict[str, Any]:
    """One archive reaction as a `Reaction` kwargs dict.

    `label` is deliberately dropped: it is documentation written *into* the archive (see
    `export/canonical.py::reaction_record`) and is recomputed from `emoji` by the model's own
    property. Reading it back would make the import non-idempotent the day the wording improves.
    """
    return {
        "id": record["id"],
        "entry_id": record["entry_id"],
        "person_id": _remap_person(record["person_id"], id_map),
        "emoji": record["emoji"],
        "created_at": _parse_dt(record["created_at"]),
        "updated_at": _parse_dt(record["updated_at"]),
        "deleted_at": _parse_dt(record["deleted_at"]),
    }
```

   and `_apply_reactions`, modelled line-for-line on `_apply_entry_shares` — including its
   disposition check — then wired into `apply_plan` **after** `_apply_entries` (the FK requires
   the entry to exist) and after `_apply_people` (the remapped `person_id` requires the person).

3. If the plan's "identical" comparison compares whole records, ensure `label` is excluded the
   same way `rev`/`updated_at` are via `CONTENT_EXCLUDED` — otherwise a re-import after the
   curated-name table improves would report every reaction as changed. Add `"label"` to
   `CONTENT_EXCLUDED` in `export/canonical.py` and say why in the comment above it.

### Step 5 — Docs and the parking lot

**Model:** haiku — three prose edits, each fully specified.

1. `docs/FUTURE-IDEAS.md` — **already done at planning time**: item 6 is now a comments-only,
   explicitly low-priority entry pointing at `plans/entry-reactions/`, with its number retained
   so `plans/V2-TIER-1.md`'s by-number references stay valid. Only update the path reference
   once this feature is archived into `plans/complete/`.

2. `README.md` — add reactions to whatever feature list it carries, in one sentence.

3. `GLOSSARY.md` — add **Reaction** to the Journal-objects section: "An emoji one family member
   left on one entry. A Journaler is always shown it as a sentence ('Jill sent a heart ❤️'),
   never as a bare emoji. Not a comment — this app has none."

### Step 6 — Tests

**Model:** haiku — transcription from the table; the export and import test modules already
have their fixtures.

Create `backend/tests/test_export_reactions.py` and extend `backend/tests/test_import_roundtrip.py`.

## Tests

Fixtures: `backend/tests/conftest.py`; factories from `backend/tests/factories.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_reaction_record_fields` | One reaction | Exactly the nine documented keys, `label == "a heart"` |
| `test_reaction_record_is_byte_stable` | Same rows, two runs | Identical bytes |
| `test_archive_contains_reactions_json` | Journal export | `data/reactions.json` present and in the manifest |
| `test_scope_includes_tombstoned_reactions` | One live, one withdrawn | Both in `reactions.json` |
| `test_scope_includes_a_revoked_reactors_person_row` | V reacts, grant revoked, export | V appears in `people.json` — the dangling-FK case |
| `test_entry_scope_only_takes_that_entrys_reactions` | Two entries with reactions, single-entry export | Only the one entry's |
| `test_journal_md_reads_as_sentences` | Jill ❤️ + 🫂, Jack 🚲 | Lines read "Jill sent a heart ❤️ and a hug 🫂" and "Jack sent a bicycle 🚲"; **no bare emoji line** |
| `test_journal_md_omits_withdrawn_reactions` | One withdrawn | Absent from the document, present in the JSON |
| `test_journal_md_unnamed_emoji` | `label` null | Line reads "sent something 👨‍👩‍👧" |
| `test_journal_md_has_no_section_when_none` | Entry with no reactions | No stray heading or bullet |
| `test_import_restores_reactions` | Export then import into a clean db | Rows restored with the same ids and emoji |
| `test_import_ignores_label` | Hand-edit `label` in the archive before import | Row's `label` property is recomputed, not the edited text |
| `test_import_remaps_a_reactor` | Import where the reactor matches an existing person | `person_id` is the local id |
| `test_import_is_idempotent` | Import the same archive twice | No duplicates, no "changed" dispositions |
| `test_roundtrip_with_reactions` (extend existing) | Full export → import → export | Byte-identical archives |
| existing export/import suites | — | All still pass |

## Verification

```powershell
cd backend; uv run pytest tests/test_export_reactions.py -x -q
cd backend; uv run pytest -k "export or import" -q
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test
```

Manual: run a full journal export from the Steward UI, open `journal.md` in a plain text editor,
and confirm the reaction lines read as English sentences — the archive is the artifact this
whole invariant is ultimately for.
