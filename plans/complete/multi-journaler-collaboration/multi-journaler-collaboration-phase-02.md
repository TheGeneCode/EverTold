## Phase Context
Phase 2 of 5. Phase 1 added `telling_group_id` on `prompt`/`entry` (answers inherit it in
`create_entry`), `PromptOut.telling_group_id` / writer-only `also_asked_names`, and
`prompts/tellings.py::also_asked_names`. This phase lets callers actually create a group: a
Viewer's ask (REST and outbox) may carry a client-minted group id, guarded so nobody can join
somebody else's group, and the Steward gets one atomic `POST /api/admin/shared-questions`.
Strategy: `plans/multi-journaler-collaboration/strategy-multi-journaler-collaboration.md`.
Run after `multi-journaler-collaboration-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

# Plan: Shared questions — composing them (backend)

## Context
One shared question = one prompt per recipient journal, all carrying one `telling_group_id`.
A Viewer's client sends one outbox `create` op per recipient (offline-capable, as a single ask
is today); the Steward's admin screen is online and gets one transactional endpoint.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Viewer compose door | `backend/src/evertold/prompts/composition.py::compose_viewer_prompt` (~line 139), `compose_question` (~line 220) |
| Steward compose | `backend/src/evertold/prompts/composition.py::compose_custom` (~line 70), `_next_custom_position`, `_provenance`, `journal_context`, `render`, `is_fanout` |
| Errors | `evertold.journals.service.ConflictStateError`, `NotFoundError` (already imported in composition.py) |
| Reader guard | `evertold.prompts.guards._require_reader`; `evertold.journals.service._require_journaler` |
| Id minting | `evertold.models.base.new_id` |
| Facade re-exports | `backend/src/evertold/prompts/service.py` (`__all__`; `tests/test_prompts_facade.py` guards it) |
| Outbox create op | `backend/src/evertold/sync/push.py::_apply_prompt_op` (~line 276), `OpPayloadError` |
| REST ask | `backend/src/evertold/api/viewer.py::ask_question`; `api/schemas/prompts.py::ViewerAskIn` (~line 100) |
| Admin compose route + guard pattern | `backend/src/evertold/api/admin/prompts.py::compose_journal_prompt`; `evertold.people.service.get_journal` (raises `PersonNotFoundError`) |
| Shared text validator | `api/schemas/prompts.py::_strip_required_text` |
| Schema exports | `backend/src/evertold/api/schemas/__init__.py` (import list + `__all__`) |
| Phase 1 helper | `backend/src/evertold/api/prompt_out.py::prompts_out` |
| Tests to extend | `backend/tests/test_viewer_asks.py`, `backend/tests/test_sync_viewer_prompts.py`, `backend/tests/test_admin_prompts.py`; factories in `backend/tests/factories.py` |

## Approach
The group id on the Viewer path is client-supplied, so it is the one new trust boundary:
`require_joinable_group` admits a group id only when every prompt already in it was authored by
the caller and none is in the target journal. A stranger's group therefore reads exactly like an
unreadable id (NotFound, no oracle), and the ordered ops of one push build the group up one
recipient at a time. A shared question cannot also be a follow-up (`about_entry_id` names one
journal's entry). The Steward path extracts a no-commit builder from `compose_custom` so the
single-journal and shared paths share render/position/provenance (zero duplication), and mints
the group server-side inside one commit. Rejected: one REST call creating N prompts for Viewers
— it would make the shared ask the only online-only ask.

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — The group guard and the Viewer compose door
**Model:** opus — a security guard on a client-supplied value; ordering against existing guards matters.
1. Append to `backend/src/evertold/prompts/tellings.py`:
   ```python
   from evertold.journals.service import ConflictStateError, NotFoundError

   MAX_SHARED_RECIPIENTS = 12

   def require_joinable_group(
       session: Session, person_id: str, journal_id: str, group_id: str
   ) -> None:
       """Refuse a group id this caller may not add a question to.

       Admitted: a group nobody has used yet, or one whose every prompt (trashed included) the
       caller authored — that is how the ordered ops of one shared ask build it up. Refused:
       * any prompt in the group authored by somebody else -> NotFoundError, worded exactly like
         an unreadable journal, so a group id seen on a public prompt is useless to anyone but
         its asker;
       * a prompt in the group already in `journal_id` -> ConflictStateError: one shared
         question reaches each Journaler once.
       """
   ```
   Body: `rows = session.execute(sa.select(Prompt.author_person_id, Prompt.journal_id).where(Prompt.telling_group_id == group_id)).all()`;
   if any `author != person_id` → `raise NotFoundError("We couldn't save that question.")`;
   if any `jid == journal_id` → `raise ConflictStateError("That question is already waiting for them.")`.
   Check foreign authorship **before** the same-journal check so a stranger never learns which
   journals a group reaches. If `prompts/tellings.py` importing `journals.service` creates an
   import cycle, import the two error classes from wherever `prompts/composition.py` gets them
   (it imports them from `evertold.journals.service` today).
2. `backend/src/evertold/prompts/composition.py::compose_viewer_prompt`: add keyword
   `telling_group_id: str | None = None`. After `_require_reader(...)` and `clean_question_text`:
   ```python
   if telling_group_id is not None:
       if about_entry_id is not None:
           raise ConflictStateError("A question about one story goes to the person who wrote it.")
       require_joinable_group(session, person_id, journal_id, telling_group_id)
   ```
   Pass `telling_group_id=telling_group_id` into the `Prompt(...)` constructor. Add one bullet to
   the docstring: "A shared question carries `telling_group_id`; `prompts/tellings.py::require_joinable_group` decides who may reuse one."
3. `compose_question`: add the same keyword and forward it.
4. `backend/src/evertold/prompts/service.py`: nothing to re-export for this step unless the
   facade test demands every public composition symbol (then add nothing — `require_joinable_group`
   lives in `tellings.py`, not composition).

### Step 2 — REST and outbox carry the group id
**Model:** sonnet — mirrors existing payload parsing.
- `api/schemas/prompts.py::ViewerAskIn`: add `telling_group_id: UUID | None = None`
  (`from uuid import UUID`), comment: "Client-minted, shared by every recipient of one shared
  question. Validated as a UUID here; who may reuse it is `require_joinable_group`'s call."
- `api/viewer.py::ask_question`: pass
  `telling_group_id=None if payload.telling_group_id is None else str(payload.telling_group_id)`.
- `sync/push.py::_apply_prompt_op` create branch, after the visibility parse:
  ```python
  raw_group = op.payload.get("telling_group_id")
  telling_group_id: str | None = None
  if raw_group is not None:
      if not isinstance(raw_group, str):
          return OpOutcome("rejected", detail="We couldn't read that question.")
      try:
          telling_group_id = str(uuid.UUID(raw_group))
      except ValueError:
          return OpOutcome("rejected", detail="We couldn't read that question.")
  ```
  (`import uuid` at module top) and pass `telling_group_id=telling_group_id` to
  `compose_question`. `NotFoundError`/`ConflictStateError` from the guard are already in
  `_REJECTABLE`, so a refused op is rejected alone, not the whole push.

### Step 3 — Steward builder and `compose_shared`
**Model:** sonnet — an extract-function refactor plus a loop, with the existing function as the spec.
In `backend/src/evertold/prompts/composition.py`:
- Extract from `compose_custom` a private
  `_build_custom_prompt(session: Session, journal_id: str, *, text: str, author_person_id: str, prompt_id: str | None = None, telling_group_id: str | None = None) -> Prompt`
  holding the render, `_next_custom_position`, `Prompt(...)` construction (now also
  `telling_group_id=telling_group_id`) and `session.add`. No guard, no commit, no notification.
  `compose_custom` keeps its guard, fan-out refusal, commit, log line, and
  `notifications.record_question` and calls the builder. Behaviour of `compose_custom` must not
  change (its existing tests are the backstop).
- Add:
  ```python
  def compose_shared(
      session: Session, journals: Sequence[Journal], *, text: str, author_person_id: str
  ) -> list[Prompt]:
      """One Steward question into several Journalers' piles, linked as one shared question.

      All-or-nothing: one commit, so a family never ends up with the question in two of three
      piles. Each copy renders against its own journal's facts, so `{name}` reads correctly in
      each. Fan-out is refused — a preview is per journal, and four journals' siblings in one
      unpreviewed action is the surprise the preview exists to prevent.
      """
  ```
  Body: if `len({j.id for j in journals}) < 2` → `ConflictStateError("Choose at least two people to ask.")`;
  if `is_fanout(text)` → `ConflictStateError("That question asks about each person — ask it on each journal's own page.")`;
  for each journal `_require_journaler(session, journal.journaler_person_id, journal.id)` (the
  same guard-satisfying pattern `api/admin/prompts.py` uses); `group_id = new_id()`; build one
  prompt per journal with `telling_group_id=group_id`; `session.commit()`; one `logger.info`
  ("Composed shared question %s into %d journals"); then `notifications.record_question` for
  each prompt; return the list in input order. Imports: `from collections.abc import Sequence`,
  `from evertold.models import Journal`, `from evertold.models.base import new_id`.
- `prompts/service.py`: import and add `compose_shared` to `__all__`.

### Step 4 — Admin route
**Model:** sonnet — new route modelled on `compose_journal_prompt`.
- `api/schemas/prompts.py`: add
  ```python
  class SharedQuestionIn(BaseModel):
      """One question for several journals at once (Steward). Same 1–280 rule as every composer."""
      text: str = Field(min_length=1, max_length=280)
      journal_ids: list[str] = Field(min_length=2, max_length=MAX_SHARED_RECIPIENTS)
      _strip = field_validator("text")(_strip_required_text)

      @field_validator("journal_ids")
      @classmethod
      def _distinct(cls, value: list[str]) -> list[str]:
          if len(set(value)) != len(value):
              raise ValueError("Each person can only be asked once.")
          return value

  class SharedQuestionOut(BaseModel):
      prompts: list[PromptOut]
  ```
  (`from evertold.prompts.tellings import MAX_SHARED_RECIPIENTS`). Export both from
  `api/schemas/__init__.py`.
- `api/admin/prompts.py`: add
  `@router.post("/shared-questions", status_code=status.HTTP_201_CREATED)` →
  `def compose_shared_question(payload: SharedQuestionIn, current: StewardDep, db: DbDep) -> SharedQuestionOut`.
  Resolve each id with `service.get_journal(db, jid)`; if `journal.retired_at is not None` raise
  `service.PersonNotFoundError("We couldn't find that journal.")` (same wording as unknown).
  Call `prompts_service.compose_shared(db, journals, text=payload.text, author_person_id=current.person.id)`,
  log like the neighbouring route, return
  `SharedQuestionOut(prompts=[PromptOut.model_validate(p) for p in prompts])`.
  Path deliberately not under `/prompts/...` so it can never collide with a per-prompt
  `/prompts/{prompt_id}` route.

### Step 5 — Tests
**Model:** sonnet — cases from the table.
Pure guard cases go in a new `backend/tests/test_tellings_guard.py` (session only, no client).
One endpoint test per branch in the existing files named in the reference table.

## Tests
| Test name | Setup | Expected |
|---|---|---|
| `test_guard_fresh_group_admitted` | No prompt has "g" | no raise |
| `test_guard_own_group_other_journal_admitted` | Ruth's prompt in Grandma's journal with "g"; Ruth joins for Grandpa's journal | no raise |
| `test_guard_foreign_group_not_found` | Bob authored a prompt with "g"; Ruth tries | `NotFoundError` |
| `test_guard_foreign_checked_before_duplicate` | Bob's prompt with "g" is in Grandma's journal; Ruth tries Grandma's journal | `NotFoundError`, not `ConflictStateError` |
| `test_guard_same_journal_twice_conflict` | Ruth's "g" prompt in Grandma's journal; Ruth tries Grandma again | `ConflictStateError` |
| `test_guard_counts_trashed_prompts` | Bob's "g" prompt soft-deleted; Ruth tries | `NotFoundError` |
| `test_rest_ask_with_group_and_about_entry_refused` | `POST /api/journals/{id}/asks` with both | 409 (or the repo's ConflictStateError status) |
| `test_rest_ask_bad_uuid_422` | `telling_group_id: "nope"` | 422 |
| `test_push_two_creates_build_group` | One push, two prompt `create` ops, same uuid, Grandma + Grandpa journals (Ruth granted on both) | both applied; both rows share the group; Grandma's ack has `also_asked_names` None (Ruth isn't the writer) |
| `test_push_foreign_group_rejected_alone` | Push: one op joining Bob's group + one plain ask | first `rejected`, second `applied` |
| `test_push_non_string_group_rejected` | `telling_group_id: 5` | `rejected` |
| `test_admin_shared_question_creates_linked_prompts` | Steward, two journals | 201; two prompts, one shared group, author = Steward, each `rendered_text` from its own journal |
| `test_admin_shared_question_fanout_refused` | text `"A memory of {each sibling}"` | refusal copy, no rows written |
| `test_admin_shared_question_duplicate_ids_422` | same id twice | 422 |
| `test_admin_shared_question_retired_journal_404` | one journal retired | 404, no rows written |
| `test_compose_custom_unchanged` | existing `test_admin_prompts.py` suite | still green |

## Verification
- `just check-fast`
