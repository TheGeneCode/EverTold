# Plan: Viewer Experience — Phase 1: Viewer read surface

## Phase Context

Phase 1 of 7. Phases 1–7 of the MVP established the visibility predicate, the entry/prompt
schema, offline sync, and the prompt personalization engine; a Viewer can already *reach*
`GET /api/entries/{id}` and already receives every entry they may see through `/api/sync/pull`.
This phase gives those payloads the two pieces of context a Viewer's screens need and cannot
derive locally — **the question that sparked an entry**, and **whose journal it is** — and
pins the visibility predicate down with a regression suite that walks every Viewer read path.

Run this after reading `plans/viewer-experience/strategy-viewer-experience.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

A Viewer reading "Mary wrote about her wedding" needs to see the question Mary was answering
("What do you remember about your wedding day?") as context, and needs Mary's name to render
the feed line at all. Neither is derivable on the client: prompts pull **Journaler-only**
(`sync/service.py:pull`), and the client has no person directory. Both are one-line
denormalisations onto payloads the Viewer already receives, which is strictly cheaper and
safer than shipping prompt rows or a person list to Viewers.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The single visibility predicate | `backend/src/evertold/journals/visibility.py::visible_entry_filter` |
| Entry read/list service (already predicate-composed) | `backend/src/evertold/journals/service.py::get_entry`, `::list_entries` |
| Entry model (note: `answered_prompt_id` is a plain `String(36)`, **not** an FK) | `backend/src/evertold/models/entry.py:60` |
| Journal model (`journaler_person_id` **is** a real FK to `person.id`) | `backend/src/evertold/models/journal.py:28` |
| Wire schemas | `backend/src/evertold/api/schemas.py::EntryOut` (L308), `::JournalOut` (L329) |
| Test family builders | `backend/tests/factories.py::make_person/make_journal/make_grant/make_audience/make_entry/make_prompt/share_entry/login_as` |
| Existing predicate tests to extend, not duplicate | `backend/tests/test_visibility.py`, `backend/tests/test_visibility_property.py` |
| Client wire mirrors | `frontend/src/lib/api/entries.ts::Entry`, `frontend/src/lib/api/journals.ts::Journal` |

## Approach

Add two **viewonly relationships** with matching read-only properties on the ORM models, and
surface them as fields on the existing `EntryOut` / `JournalOut` schemas. A relationship is
the right tool here because `EntryOut.model_validate(entry)` is called from ten places
(`api/entries.py`, `api/sync.py`) — a relationship makes every one of them carry the new field
with zero call-site churn, and `lazy="selectin"` batches the load per query rather than
issuing N+1.

`Entry.answered_prompt_id` deliberately carries no ForeignKey (the entry↔prompt cycle was
broken on the entry side; see the comment at `models/entry.py:57`), so its relationship needs
an explicit `primaryjoin` with a `foreign()` annotation. `Journal.journaler_person_id` is a
real FK, so its relationship is ordinary.

Rejected: a service-level batch resolver returning `dict[str, str]` alongside the rows. It
would have meant threading an extra argument through `list_entries`, `get_entry`, `pull`, and
every `model_validate` call site — more code, more places to forget.

## Implementation Steps

### Step 1 — Entry gains its sparking question
**Model:** opus — a non-FK `primaryjoin` with `foreign()` is exactly the kind of ORM wiring that fails silently (returns `None` forever) rather than erroring.

`backend/src/evertold/models/entry.py`. Add to the imports:

```python
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.orm import foreign
```

Add to `class Entry`, immediately after the `answered_prompt_id` column (keeping its existing
comment in place):

```python
    # Read-only join over a deliberately-unconstrained column. `answered_prompt_id` carries no
    # ForeignKey (the entry -> prompt -> entry cycle is broken on this side), so the join
    # condition and the `foreign()` annotation have to be spelled out: without `foreign()`
    # SQLAlchemy cannot tell which side is the many, and the mapper fails at configure time.
    # `viewonly` because the entry service owns this link and writes it as a plain string;
    # `selectin` so a list of 200 entries costs one extra query, not 200.
    answered_prompt: Mapped["Prompt | None"] = relationship(
        "Prompt",
        primaryjoin=lambda: foreign(Entry.answered_prompt_id) == Prompt.id,
        viewonly=True,
        lazy="selectin",
    )

    @property
    def answered_prompt_text(self) -> str | None:
        """The finished question this entry answers, for a reader who has no prompt rows.

        Prompts pull Journaler-only, so a Viewer never mirrors the reservoir question that
        sparked an entry — denormalising the one string onto the entry payload is what lets
        the reading view show it as context. `rendered_text`, never `template_text`: nobody
        should be shown a raw `{hometown}`.
        """
        return self.answered_prompt.rendered_text if self.answered_prompt is not None else None
```

Import `Prompt` for the annotation. To avoid a circular import at module load, use a
`TYPE_CHECKING` import plus the string-form relationship target already used above:

```python
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from evertold.models.prompt import Prompt
```

and make the `primaryjoin` lambda resolve `Prompt` from the registry instead of the module:

```python
        primaryjoin=lambda: foreign(Entry.answered_prompt_id) == Base.registry._class_registry["Prompt"].id,
```

**Prefer the simpler form if it configures cleanly**: `models/__init__.py` imports both
modules, so by the time the mapper is configured `Prompt` is resolvable by name. Try the
plain string `primaryjoin="foreign(Entry.answered_prompt_id) == Prompt.id"` first — a string
`primaryjoin` is evaluated lazily against the class registry and needs no import at all:

```python
    answered_prompt: Mapped["Prompt | None"] = relationship(
        "Prompt",
        primaryjoin="foreign(Entry.answered_prompt_id) == Prompt.id",
        viewonly=True,
        lazy="selectin",
    )
```

Use that form. `test_models.py::test_answered_prompt_relationship_configures` (Step 5) is the
verifier: `sa.orm.configure_mappers()` raises loudly if the join is unresolvable.

### Step 2 — Journal gains its writer's name
**Model:** sonnet — an ordinary FK-backed relationship, fully specified, and Step 5's test names it.

`backend/src/evertold/models/journal.py`. Add `relationship` to the `sqlalchemy.orm` import,
and add to `class Journal` after the `created_at` column:

```python
    # Real FK, so no primaryjoin needed. Read-only: people are administered through
    # `people/service.py`, never through a journal.
    journaler: Mapped["Person"] = relationship("Person", viewonly=True, lazy="selectin")

    @property
    def journaler_display_name(self) -> str:
        """Whose journal this is, in the words a Viewer's feed says out loud.

        A Viewer holds no person directory — `/api/people` is Steward-only — so the name has
        to arrive with the journal or the feed cannot render a single line.
        """
        return self.journaler.display_name
```

with the same `TYPE_CHECKING` import for `Person` (from `evertold.models.people`).

### Step 3 — Surface both on the wire
**Model:** sonnet — two field additions plus docstrings; `test_entries_api.py` already asserts the payload shape and will catch a typo.

`backend/src/evertold/api/schemas.py`:

- In `class EntryOut` (L308), after `answered_prompt_id`:
  ```python
      # The finished question this entry answers, denormalised for readers who hold no prompt
      # rows (every Viewer). Null when the entry answers nothing. See models/entry.py.
      answered_prompt_text: str | None
  ```
- In `class JournalOut` (L329), after `title`:
  ```python
      # Whose journal this is. A Viewer has no person directory, so the name travels with the
      # journal rather than requiring a Steward-only lookup they would be refused.
      journaler_display_name: str
  ```

Both are populated by `from_attributes` reading the properties added in Steps 1–2 — no
serializer changes anywhere.

### Step 4 — Mirror the wire shape on the client
**Model:** haiku — two interface fields plus doc comments, fully specified; `npm run check` (TS strict) is the verifier.

- `frontend/src/lib/api/entries.ts`: add to `interface Entry`, after `answered_prompt_id`:
  ```ts
  	/**
  	 * The finished question this entry answers, or null. Denormalised by the server because a
  	 * Viewer mirrors no prompt rows — this is the only way the reading view can show the
  	 * question as context.
  	 */
  	answered_prompt_text: string | null;
  ```
- `frontend/src/lib/api/journals.ts`: add to `interface Journal`, after `title`:
  ```ts
  	/** Whose journal this is. Travels with the journal because Viewers hold no person directory. */
  	journaler_display_name: string;
  ```
- Fix every object literal that constructs an `Entry` or `Journal` and now fails `npm run check`:
  `frontend/src/lib/sync/test-helpers.ts`, `frontend/src/lib/sync/prompts.ts` (the
  `MirrorPrompt` literal is unaffected), and any `*.test.ts` fixture. Add
  `answered_prompt_text: null` / `journaler_display_name: 'Mary'` as appropriate. Run
  `npm run check` and fix exactly what it names — do not guess the list.

### Step 5 — Model wiring tests
**Model:** sonnet — small but the assertions must be precise about *what* would silently break.

New file `backend/tests/test_viewer_read_models.py`:

```python
"""The two denormalisations a Viewer's screens depend on, and the mapper wiring behind them."""
```

Tests as named in the Tests table below. `configure_mappers()` is imported from
`sqlalchemy.orm`.

### Step 6 — Visibility regression suite through the Viewer read paths
**Model:** opus — this is the security surface of the whole phase; each case must assert the *absence* of a leak, not merely a status code.

New file `backend/tests/test_viewer_read_api.py`. Build the family once in a module-level
helper (not a fixture that hides the graph):

```python
def _family(session):
    """Mary writes; Ruth is in the standing audience; Sam is a granted Steward; Eve is a stranger."""
```

using `make_person`, `make_journal`, `make_audience(..., default=True)`, `make_grant`,
`make_entry`, `make_prompt`, `share_entry`, and `login_as` from `backend/tests/factories.py`.
Cases as named in the Tests table.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_viewer_read_models.py::test_mappers_configure` | `sqlalchemy.orm.configure_mappers()` | Does not raise — the non-FK `primaryjoin` on `Entry.answered_prompt` resolves |
| `…::test_answered_prompt_text_resolves` | Entry with `answered_prompt_id` set to a prompt whose `rendered_text` differs from `template_text` | `entry.answered_prompt_text == prompt.rendered_text` (never the template) |
| `…::test_answered_prompt_text_is_none_without_a_prompt` | Entry with `answered_prompt_id is None` | `entry.answered_prompt_text is None` |
| `…::test_answered_prompt_text_survives_a_dangling_id` | Entry whose `answered_prompt_id` names a row that does not exist (legal — no FK) | `entry.answered_prompt_text is None`, no exception |
| `…::test_journaler_display_name` | Journal owned by a person named "Mary" | `journal.journaler_display_name == "Mary"` |
| `test_viewer_read_api.py::test_viewer_reads_a_shared_entry_with_its_question` | Ruth `GET /api/entries/{id}` on a published standing entry that answered a prompt | 200; `answered_prompt_text` is the rendered question |
| `…::test_viewer_cannot_read_a_private_entry` | Mary publishes `visibility=private`; Ruth `GET /api/entries/{id}` | 404, and the body contains neither the entry body nor the prompt text |
| `…::test_viewer_cannot_read_a_draft` | Mary's entry is `draft`; Ruth reads it | 404 |
| `…::test_viewer_cannot_read_a_trashed_entry` | Mary trashes a published entry; Ruth reads it | 404 (Mary still gets 200 — the 30-day window) |
| `…::test_steward_cannot_read_a_private_entry` | Sam holds a `steward` grant; Mary's entry is `private` | 404 — there is no steward branch in the predicate |
| `…::test_revoked_grant_hides_the_entry_mid_session` | Ruth reads OK, then her `Grant` row is deleted, then she reads again on the **same** client/session | first 200, second 404 — the predicate is evaluated per request, not per session |
| `…::test_custom_share_to_ruth_only` | `visibility=custom` shared directly with Ruth; Eve holds a grant but no share | Ruth 200, Eve 404 |
| `…::test_list_entries_matches_get_for_a_viewer` | Ruth `GET /api/journals/{id}/entries` | Returns exactly the ids that `GET /api/entries/{id}` answers 200 for — no path is looser than another |
| `…::test_journals_listing_names_the_journaler` | Ruth `GET /api/journals` | One journal, `journaler_display_name == "Mary"`; her own (nonexistent) journal is absent |
| `…::test_stranger_sees_no_journals` | Eve holds no grant; `GET /api/journals` | `[]`, and `GET /api/journals/{maryId}/entries` is 404, not 403 (no existence oracle) |

Shared fixtures: `backend/tests/conftest.py` (`session`, `client`); builders in
`backend/tests/factories.py`.

## Verification

```bash
cd backend && uv run pytest tests/test_viewer_read_models.py tests/test_viewer_read_api.py -x -q
cd backend && uv run pytest -n auto          # nothing else may regress: EntryOut/JournalOut are in every payload
cd backend && uv run ruff check src tests

cd frontend && npm run check                 # TS strict: catches every literal missing the new fields
cd frontend && npm run lint
cd frontend && npm run test:unit -- --run
```

Manual smoke: with `EVERTOLD_DEV_SEED=1`, `curl -s localhost:8000/api/journals | jq '.[0].journaler_display_name'`
returns a name, not `null`.
