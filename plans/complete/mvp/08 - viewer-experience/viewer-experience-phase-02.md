# Plan: Viewer Experience — Phase 2: Viewer asks (API)

## Phase Context

Phase 2 of 7. Phase 1 gave entry and journal payloads the context a Viewer's screens need
(`answered_prompt_text`, `journaler_display_name`) and pinned the visibility predicate down
across every Viewer read path. This phase opens the **write** direction: a Viewer can ask a
follow-up about a specific entry, or contribute a question from anywhere, and can see the
state of everything they have asked — including the rule that an answer they may not read
simply never reaches them.

Run this after `viewer-experience-phase-01.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

Today every prompt write is `_require_journaler`-gated (`prompts/service.py:560`), so a Viewer
has no way to ask anything. The schema is already ready — `PromptSource.followup`,
`prompt.about_entry_id` (a real FK), and `prompt.author_person_id` all exist — and
`docs/ARCHITECTURE.md` §Prompts pipeline already draws the two arrows this phase implements:
`custom prompt (Viewer/Journaler/Steward) → pile` and `follow-up (Viewer, on an entry) → pile
(linked to entry)`.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Journaler compose (the shape to mirror, **not** to fork) | `backend/src/evertold/prompts/service.py::compose_custom` (L532) |
| Pile position rule | `backend/src/evertold/prompts/service.py::_next_custom_position` (L516) |
| Render pipeline + provenance | `…/prompts/service.py::journal_context`, `::_provenance`; `…/prompts/template.py::render`, `::is_fanout` |
| Grant check + error vocabulary | `backend/src/evertold/journals/service.py::_has_grant` (L76), `::NotFoundError`, `::ForbiddenError`, `::ConflictStateError` |
| Visible-entry lookup for the `about_entry_id` guard | `backend/src/evertold/journals/service.py::get_entry` (L220) |
| The predicate, for resolving whether an answer is readable | `backend/src/evertold/journals/visibility.py::visible_entry_filter` |
| Existing composer input schema + strip validator | `backend/src/evertold/api/schemas.py::PromptComposeIn` (L388), `::_strip_required_text` (L375) |
| Router wiring | `backend/src/evertold/api/__init__.py` |
| Error → status mapping (already covers all four domain errors) | `backend/src/evertold/main.py::_ERROR_MAP` (L40) |
| Client wire mirror for prompts | `frontend/src/lib/api/prompts.ts::Prompt` |
| Journaler-side label that anticipated this phase | `frontend/src/lib/journaler/promptDisplay.ts::promptSourceLabel` (its docstring names `author_person_id` as phase 8 work) |

## Approach

Add one guard (`_require_reader`) and one compose function (`compose_viewer_prompt`) to
`prompts/service.py`, then a thin `compose_question` dispatcher that both the REST route and
(in phase 4) the sync push path call — so "who may ask, and what a question becomes" is
decided in exactly one place.

`_require_reader` is the read-side twin of `_require_journaler`: journaler **or** grant-holder
passes, anyone else gets the same `NotFoundError` (never a 403), because a 403 on a real
journal id and a 404 on a fake one is an existence oracle a stranger could enumerate.

The `source` is derived, never taken from the client: `about_entry_id` present → `followup`,
absent → `custom`. A `followup` must name an entry the asker can currently *see*, resolved
through `journals.service.get_entry` (which composes the predicate) — so a Viewer cannot
attach a question to an entry they merely guessed the id of, and cannot use the guard as an
existence oracle either.

`GET /api/asks` is the asker's view of their own questions. Its one interesting rule is that
the answering entry is resolved **through `visible_entry_filter`**: a question answered by a
private entry reports `answered: false` forever, with no id, no title, and no hint that an
answer exists. That is the requirement's "if the answer's visibility excludes the asker, they
simply never hear more" — implemented as a property of the query rather than as a check
somebody has to remember.

Fan-out (`{each sibling}`) is refused for Viewers with plain-language copy. A Viewer has no
preview (they cannot read life facts), and queueing four questions from one unpreviewed box
is exactly the surprise `compose_fanout`'s preview exists to prevent.

## Implementation Steps

### Step 1 — Prompt gains its author's name
**Model:** sonnet — an ordinary nullable FK relationship, modelled directly on Phase 1 Step 2.

`backend/src/evertold/models/prompt.py`. Add `relationship` to the `sqlalchemy.orm` import and
a `TYPE_CHECKING` import of `Person` from `evertold.models.people`. After the
`author_person_id` column:

```python
    # Read-only, `selectin`-batched: the Journaler's pile renders "From Ruth" on every custom
    # and follow-up question, so the join happens on every pile read.
    author: Mapped["Person | None"] = relationship("Person", viewonly=True, lazy="selectin")

    @property
    def author_display_name(self) -> str | None:
        """Who asked this, or None for a reservoir question nobody wrote.

        The Journaler is shown this ("From Ruth: …") so a question from family reads as a
        person reaching out rather than as the app producing more work.
        """
        return self.author.display_name if self.author is not None else None
```

### Step 2 — The reader guard and the Viewer compose
**Model:** opus — the guard is a security boundary (404-vs-403 oracle) and the `about_entry_id` check is the anti-leak rule of the whole phase.

`backend/src/evertold/prompts/service.py`. Add imports:

```python
from evertold.journals.service import _has_grant, get_entry
from evertold.models import PromptSource  # already imported
```

Add after `_require_prompt`:

```python
def _require_reader(session: Session, person_id: str, journal_id: str) -> Journal:
    """Guard that the caller may *read* this journal — the read-side twin of `_require_journaler`.

    Journaler or grant-holder passes; anyone else gets NotFound, never Forbidden. A 403 on a
    real journal id next to a 404 on a fake one is an existence oracle, exactly the reasoning
    in `_require_journaler`'s docstring — a stranger must not be able to enumerate journals by
    asking questions of them.

    Grant *role* is deliberately not checked, matching `visible_entry_filter`: a Steward's
    grant reads like a Viewer's, and a Steward composing into a pile is an established path
    (`/api/admin/...`) rather than something to forbid here.
    """
    journal = session.get(Journal, journal_id)
    if journal is None:
        raise NotFoundError("We couldn't find that journal.")
    if journal.journaler_person_id != person_id and not _has_grant(session, journal_id, person_id):
        raise NotFoundError("We couldn't find that journal.")
    return journal
```

Then, after `compose_custom`:

```python
def compose_viewer_prompt(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    text: str,
    about_entry_id: str | None = None,
    prompt_id: str | None = None,
) -> Prompt:
    """A question a family member asks — free-standing, or a follow-up on one entry.

    The Viewer counterpart to `compose_custom`, sharing its render/position/provenance rules so
    a question from Ruth sits in the same pile, in the same order, rendered by the same engine
    as one the Journaler wrote. Three things differ, and only three:

    * **The guard is `_require_reader`, not `_require_journaler`.** Asking is what a grant is
      *for*; writing entries is not.
    * **`source` is derived, never trusted.** `about_entry_id` present -> `followup`, absent ->
      `custom`. A client cannot declare itself a follow-up without naming an entry.
    * **A follow-up's entry must be one the asker can currently see**, resolved through
      `journals.service.get_entry` so the visibility predicate decides. An entry in another
      journal, a private one, a draft, or a trashed one is the same NotFound as a nonexistent
      id — otherwise this endpoint would be an existence oracle for entries.

    The text renders against the *journal's* facts (`journal_context`), so a `{name}` a Viewer
    happens to type still resolves even though Viewers cannot read life facts and get no
    preview. As in `compose_custom`, a degraded render is stored rather than refused: the
    words were deliberately typed and must never be thrown away.

    Fan-out is refused. A Viewer has no preview, and turning one unpreviewed box into four
    questions in an elder's pile is precisely the surprise the preview exists to prevent.
    """
    _require_reader(session, person_id, journal_id)
    if is_fanout(text):
        raise ConflictStateError(
            "That question asks about each person — ask about one at a time."
        )
    if about_entry_id is not None:
        entry = get_entry(session, person_id, about_entry_id)
        if entry.journal_id != journal_id:
            # Same outcome as an unreadable entry on purpose: telling a caller "that entry is
            # real but lives elsewhere" leaks which ids exist.
            raise NotFoundError("We couldn't find that entry.")
    result = render(text, journal_context(session, journal_id))
    position = _next_custom_position(session, journal_id)
    prompt = Prompt(
        **({"id": prompt_id} if prompt_id is not None else {}),
        journal_id=journal_id,
        author_person_id=person_id,
        source=PromptSource.followup if about_entry_id is not None else PromptSource.custom,
        state=PromptState.pile,
        about_entry_id=about_entry_id,
        template_text=text,
        rendered_text=result.text,
        render_context=_provenance(result, era=None),
        position=position,
    )
    session.add(prompt)
    session.commit()
    logger.info(
        "Composed %s prompt %s in journal %s by %s",
        prompt.source,
        prompt.id,
        journal_id,
        person_id,
    )
    return prompt


def compose_question(
    session: Session,
    person_id: str,
    journal_id: str,
    *,
    text: str,
    about_entry_id: str | None = None,
    prompt_id: str | None = None,
) -> Prompt:
    """The one door every self-composed question goes through — REST and sync push alike.

    Journaler and Viewer land in the same place because `compose_viewer_prompt`'s guard admits
    both; this alias exists so phase 4's sync `create` op has a single call site and cannot
    drift from what the REST route does. `compose_custom` stays separate: it is the *Steward*
    path, where the author is somebody other than the caller.
    """
    return compose_viewer_prompt(
        session,
        person_id,
        journal_id,
        text=text,
        about_entry_id=about_entry_id,
        prompt_id=prompt_id,
    )
```

### Step 3 — The asker's own view of what they asked
**Model:** opus — the answer resolution is the no-leak rule; a plain `session.get(Entry, …)` here would be the bug.

Add to `backend/src/evertold/prompts/service.py`:

```python
@dataclass(frozen=True)
class Ask:
    """One question the caller asked, and the answer if they may read it."""

    prompt: Prompt
    journal_title: str
    journaler_display_name: str
    answer_entry_id: str | None
    answer_entry_title: str | None


def list_asks(session: Session, person_id: str) -> list[Ask]:
    """Every live question this person asked, newest first, with its answer *if visible*.

    The answer is looked up through `visible_entry_filter`, never by id alone. A follow-up
    answered by a `private` entry, by an entry shared with somebody else, or in a journal whose
    grant has since been revoked reports `answer_entry_id is None` — the asker is told nothing,
    not even that an answer exists. That is the phase-8 requirement "if the answer's visibility
    excludes the asker, they simply never hear more", expressed as a property of this query
    rather than as a check a future caller has to remember.

    Trashed and `template` prompts are excluded, matching `list_pile`/`list_all_prompts`.
    """
    prompts = list(
        session.execute(
            sa.select(Prompt)
            .where(
                Prompt.author_person_id == person_id,
                Prompt.deleted_at.is_(None),
                Prompt.state != PromptState.template,
            )
            .order_by(Prompt.created_at.desc(), Prompt.id.desc())
        ).scalars()
    )
    if not prompts:
        return []

    journals = {
        journal.id: journal
        for journal in session.execute(
            sa.select(Journal).where(Journal.id.in_({p.journal_id for p in prompts}))
        ).scalars()
    }
    # One predicate-filtered lookup for the whole page rather than one per prompt.
    answers = {
        entry.answered_prompt_id: entry
        for entry in session.execute(
            sa.select(Entry).where(
                Entry.answered_prompt_id.in_([p.id for p in prompts]),
                visible_entry_filter(person_id),
            )
        ).scalars()
    }
    return [
        Ask(
            prompt=prompt,
            journal_title=journals[prompt.journal_id].title,
            journaler_display_name=journals[prompt.journal_id].journaler_display_name,
            answer_entry_id=answers[prompt.id].id if prompt.id in answers else None,
            answer_entry_title=answers[prompt.id].title if prompt.id in answers else None,
        )
        for prompt in prompts
        if prompt.journal_id in journals
    ]
```

Add the needed imports: `Entry` from `evertold.models`, and
`from evertold.journals.visibility import visible_entry_filter`.

### Step 4 — Wire schemas
**Model:** sonnet — mechanical, but `ViewerAskIn`'s bounds must match `PromptComposeIn` exactly or the client's 280-char box lies.

`backend/src/evertold/api/schemas.py`:

- Add to `class PromptOut`, after `category`:
  ```python
      # Who asked. Null for a reservoir draw. The Journaler's pile renders "From Ruth: …" from
      # this, which is what makes a family question read as a person rather than as more work.
      author_person_id: str | None
      author_display_name: str | None
  ```
- New input schema, placed next to `PromptComposeIn`:
  ```python
  class ViewerAskIn(BaseModel):
      """A question a family member is asking. Same 1–280 bound as every other composer input.

      `about_entry_id` is what makes it a follow-up; the server derives `source` from its
      presence rather than accepting a claimed one, and validates that the entry is one the
      asker may actually see.
      """

      text: str = Field(min_length=1, max_length=280)
      about_entry_id: str | None = None

      _strip = field_validator("text")(_strip_required_text)
  ```
- New output schema:
  ```python
  class AskOut(BaseModel):
      """One question the caller asked, as they see it.

      `answered` is false whenever the answer is not readable by this caller — including when
      an answer exists but its visibility excludes them. There is deliberately no third state
      for "answered privately": that would be the leak itself.
      """

      id: str
      journal_id: str
      journal_title: str
      journaler_display_name: str
      rendered_text: str
      source: PromptSource
      state: PromptState
      about_entry_id: str | None
      answered: bool
      answer_entry_id: str | None
      answer_entry_title: str | None
      created_at: datetime

      @classmethod
      def from_ask(cls, ask: "Ask") -> "AskOut":
          return cls(
              id=ask.prompt.id,
              journal_id=ask.prompt.journal_id,
              journal_title=ask.journal_title,
              journaler_display_name=ask.journaler_display_name,
              rendered_text=ask.prompt.rendered_text,
              source=ask.prompt.source,
              state=ask.prompt.state,
              about_entry_id=ask.prompt.about_entry_id,
              answered=ask.answer_entry_id is not None,
              answer_entry_id=ask.answer_entry_id,
              answer_entry_title=ask.answer_entry_title,
              created_at=ask.prompt.created_at,
          )
  ```
  Import `Ask` under `TYPE_CHECKING` from `evertold.prompts.service` to avoid a cycle, or type
  the parameter loosely — follow whichever pattern `FanoutComposeOut.from_prompts` already uses
  in this file.

### Step 5 — The Viewer router
**Model:** opus — route guards and status codes; a wrong guard here is the whole phase's security surface.

New file `backend/src/evertold/api/viewer.py`:

```python
"""Viewer-facing endpoints: asking questions, and seeing what became of them.

Deliberately a separate router from `prompts.py`, which is Journaler-only by its own docstring
("Journaler-facing prompt endpoints"). Mixing a grant-guarded route into a module whose every
other route is `_require_journaler`-guarded is how a guard eventually gets copied from the
wrong neighbour.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from evertold.api.schemas import AskOut, PromptOut, ViewerAskIn
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.prompts import service

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


@router.post("/journals/{journal_id}/asks", status_code=status.HTTP_201_CREATED)
def ask_question(
    journal_id: str, payload: ViewerAskIn, current: CurrentPersonDep, db: DbDep
) -> PromptOut:
    """Ask the Journaler something — free-standing, or about one entry.

    Grant-guarded, not journaler-guarded: asking is what a grant is for. The service derives
    `source` from `about_entry_id` and refuses an entry the asker cannot see, so nothing about
    which entries exist can be learned from the response.
    """
    prompt = service.compose_question(
        db,
        current.person.id,
        journal_id,
        text=payload.text,
        about_entry_id=payload.about_entry_id,
    )
    return PromptOut.model_validate(prompt)


@router.get("/asks")
def list_asks(current: CurrentPersonDep, db: DbDep) -> list[AskOut]:
    """Questions the caller asked, newest first, with the answer only when they may read it."""
    return [AskOut.from_ask(ask) for ask in service.list_asks(db, current.person.id)]
```

Wire it in `backend/src/evertold/api/__init__.py`: import `viewer_router` and
`api_router.include_router(viewer_router)` **after** `prompts_router` (so the more specific
`/journals/{id}/prompts/...` routes are registered first; `/journals/{id}/asks` cannot collide
with them, but keeping the order stable makes the file readable).

### Step 6 — Client wire mirrors
**Model:** haiku — interface fields plus two thin `request()` wrappers, fully specified; `npm run check` is the verifier.

- `frontend/src/lib/api/prompts.ts`: add `author_person_id: string | null` and
  `author_display_name: string | null` to `interface Prompt`, with a doc comment naming the
  "From Ruth" use. Fix the `MirrorPrompt` literal in `frontend/src/lib/sync/prompts.ts`
  (`composePrompt`) and every test fixture `npm run check` names.
- New file `frontend/src/lib/api/asks.ts`:
  ```ts
  import { request } from '$lib/api/client';
  import type { Prompt } from '$lib/api/prompts';

  /** Mirrors `AskOut` in backend/src/evertold/api/schemas.py. */
  export interface Ask { /* every field of AskOut, same names and nullability */ }

  /** Ask the Journaler something. `aboutEntryId` is what makes it a follow-up. */
  export function askQuestion(
  	journalId: string,
  	text: string,
  	aboutEntryId: string | null = null
  ): Promise<Prompt> {
  	return request<Prompt>(`/journals/${journalId}/asks`, {
  		method: 'POST',
  		body: { text, about_entry_id: aboutEntryId }
  	});
  }

  /** What became of everything the caller asked. Answers appear only when readable. */
  export function listAsks(fetchFn?: typeof fetch): Promise<Ask[]> {
  	return request<Ask[]>('/asks', { fetchFn });
  }
  ```

## Tests

New file `backend/tests/test_viewer_asks.py`. Shared fixtures: `backend/tests/conftest.py`;
builders from `backend/tests/factories.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_viewer_asks_a_free_standing_question` | Ruth (grant) `POST /api/journals/{id}/asks {"text": "What was your first job?"}` | 201; `source == "custom"`, `state == "pile"`, `about_entry_id is None`, `author_person_id == ruth.id`, `author_display_name == "Ruth"` |
| `test_viewer_asks_a_followup_about_a_visible_entry` | Ruth asks with `about_entry_id` = a published standing entry | 201; `source == "followup"`, `about_entry_id` echoed |
| `test_followup_about_a_private_entry_is_not_found` | Mary's entry is `private`; Ruth names it | 404, no prompt row created, response body mentions nothing about the entry |
| `test_followup_about_another_journals_entry_is_not_found` | Entry Ruth *can* see, but in a different journal than the URL's | 404, no prompt row created |
| `test_followup_about_a_trashed_entry_is_not_found` | Mary trashes a published entry, then Ruth names it | 404 |
| `test_stranger_cannot_ask` | Eve holds no grant | 404 (**not** 403 — no existence oracle) |
| `test_journaler_can_use_the_same_route` | Mary asks in her own journal | 201; lands in her own pile as `custom` |
| `test_fanout_template_is_refused` | Ruth posts `"Tell me about {each sibling}"` | 409, plain-language copy, no rows created |
| `test_whitespace_only_question_is_rejected` | Ruth posts `{"text": "   "}` | 422 (the `_strip_required_text` validator), no row |
| `test_ask_lands_at_the_bottom_of_the_custom_pile` | An existing custom prompt at position 0; Ruth asks | new prompt `position == 1`; `list_pile` returns it after the existing one |
| `test_ask_renders_against_journal_facts` | Journal has a `role='self'` fact named "Mary"; Ruth asks `"What did {name} do then?"` | `rendered_text` contains "Mary"; `template_text` keeps the token |
| `test_asks_listing_shows_waiting` | Ruth asked; nothing answered | `GET /api/asks` → one item, `answered is False`, `answer_entry_id is None` |
| `test_asks_listing_shows_a_visible_answer` | Mary creates an entry with `answered_prompt_id` = Ruth's prompt, publishes it `standing` | `answered is True`, `answer_entry_id` set, `answer_entry_title` set |
| `test_asks_listing_hides_a_private_answer` | Same, but the answering entry is `private` | `answered is False`, `answer_entry_id is None`, **and the response JSON contains neither the entry id nor its title anywhere** |
| `test_asks_listing_hides_a_draft_answer` | Answering entry left as `draft` | `answered is False` |
| `test_asks_listing_hides_the_answer_after_a_grant_is_revoked` | Answer published and visible, then Ruth's `Grant` deleted | `answered is False` on the next call |
| `test_asks_listing_excludes_other_peoples_questions` | Eve also holds a grant and asks something | Ruth's `/api/asks` contains only Ruth's |
| `test_asks_listing_excludes_retired_questions` | Mary retires Ruth's question | absent from `/api/asks` |

## Verification

```bash
cd backend && uv run pytest tests/test_viewer_asks.py -x -q
cd backend && uv run pytest -n auto          # PromptOut is in the sync payload — nothing may regress
cd backend && uv run ruff check src tests

cd frontend && npm run check && npm run lint && npm run test:unit -- --run
```

Manual smoke (with `EVERTOLD_DEV_SEED=1`): open `http://localhost:8000/docs`, confirm
`POST /api/journals/{journal_id}/asks` and `GET /api/asks` appear with the `ViewerAskIn` /
`AskOut` schemas.
