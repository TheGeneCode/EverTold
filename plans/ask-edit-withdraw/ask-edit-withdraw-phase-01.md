# Plan: Ask edit/withdraw — server rules and sync verbs

## Phase Context
Phase 1 of 2 (index: `plans/ask-edit-withdraw/strategy-ask-edit-withdraw.md`). Nothing prior.
This phase adds the server half: two new prompt sync verbs (`update`, `withdraw`) that let a
question's author reword it or take it back until it is answered, plus the "answer wins" change
to `create_entry` so an offline answer to a withdrawn question is never refused. It also closes
a pre-existing gap the user approved fixing here: the sync `create` op never enforced the
1–280-character question rule that the REST route does. No UI.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan` and it resumes
from its checkpoint.

## Context
A Viewer who asked a question cannot fix a typo or take it back today. The rule the user wants:
the asker may edit or delete their own question **until it is answered**, then it is locked.
Asks are written through the offline outbox (`sync/prompts.ts::askQuestion` → a `create`
prompt op), so the new writes are outbox verbs too, validated and applied by
`sync/service.py::_apply_prompt_op`.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Prompt op dispatcher | `backend/src/evertold/sync/service.py::_apply_prompt_op` (L560-635), `_PROMPT_ACTIONS` (L362) |
| Wire verb vocabulary | `backend/src/evertold/sync/ops.py::SyncAction` |
| Fan-out refusal + render | `backend/src/evertold/prompts/composition.py::compose_viewer_prompt` (L143-165) |
| REST's text rule to match | `backend/src/evertold/api/schemas/prompts.py::ViewerAskIn` (`max_length=280`, `_strip_required_text`) |
| Reader guard | `from evertold.prompts.guards import _require_reader` |
| Provenance for `render_context` | `from evertold.prompts.render import _provenance` |
| Tombstone / untombstone | `from evertold.sync.revision import restore, soft_delete` (before_flush stamps `rev`) |
| Domain errors (both in `_REJECTABLE`) | `from evertold.journals.service import ConflictStateError, NotFoundError` |
| Entry create answer link | `backend/src/evertold/journals/service.py::create_entry` (L197-291) |
| Facade + its pinning test | `backend/src/evertold/prompts/service.py`, `backend/tests/test_prompts_facade.py` |
| Test factories | `backend/tests/factories.py`: `make_person`, `make_journal`, `make_grant`, `make_prompt(author_person_id=..., state=...)`, `login_as` |
| Sync test fixture | `backend/tests/test_sync_viewer_prompts.py::shared` (Mary writes, Ruth + Eve hold grants), `_op`, `_push`, `_pull`, `_ask_op` |
| Two-session / race precedent | `from evertold.db import session_scope`; `db_session` fixture is file-backed WAL (`tests/conftest.py`) |

## Approach
A new sibling module `prompts/authoring.py` holds the asker's writes, next to `actions.py`
(the Journaler's writes). The guard is author-based (`author_person_id == caller`, plus a live
grant via `_require_reader`), not `_require_prompt`, which is the Journaler's door. The lock is a
single predicate `is_locked(prompt) := state == answered`. Each write re-checks it inside
SQLite's write lock (`_commit_unless_answered`), so an answer that lands between the guard
read and the write cannot be overwritten. Remove/undo is one desired-state verb
(`withdraw {withdrawn: bool}`) because the client outbox coalesces same-action ops in place (the
reaction `set` precedent). Rejected alternatives: a REST PATCH/DELETE (a second door beside the
outbox; asks are offline-first); a `withdraw`/`restore` verb pair (misorders under coalescing);
reusing `retire` for the asker (it would mix the Journaler's any-state retire with the asker's
locked one behind one verb).

## Implementation Steps
**Model profile:** 1 opus · 5 sonnet · 0 haiku

### Step 1 — `clean_question_text` + `render_asked_text` in composition.py
**Model:** sonnet — extraction plus one new pure function, with a test backstop.
File: `C:\Users\localuser\dev\evertold\backend\src\evertold\prompts\composition.py`.

Both helpers live here, not in `authoring.py`: `authoring` imports `composition`, never the
reverse (`test_prompts_facade.py` pins the one-way layering), and `compose_viewer_prompt` needs
both.

- Extend the existing import on L26 so it also imports `RenderResult` from
  `evertold.prompts.template`.
- Add a module constant and a pure function near the top, after `logger`:
```python
#: Matches `ViewerAskIn.text` (api/schemas/prompts.py) and PromptComposer.svelte's MAX_LENGTH.
QUESTION_MAX_LENGTH = 280


def clean_question_text(text: str) -> str:
    """A self-composed question's words, stripped, or a refusal.

    The REST route gets this rule from `ViewerAskIn`; the sync `create` and `update` ops carry a
    free-form payload that no schema validates, so without this a 5,000-character or
    whitespace-only question could reach an elder's pile through the outbox. The length check
    is on the raw string, matching `ViewerAskIn`'s `max_length`, which Pydantic applies before
    the strip validator.

    `ConflictStateError`, not a new type: every sync-rejectable domain error is in
    `sync/service.py::_REJECTABLE`, and a bad text must reject exactly one op, not the batch.
    """
    if len(text) > QUESTION_MAX_LENGTH:
        raise ConflictStateError("That question is too long — try saying it in fewer words.")
    cleaned = text.strip()
    if not cleaned:
        raise ConflictStateError("A question needs some words in it.")
    return cleaned
```
- In `compose_viewer_prompt`, straight after `_require_reader(session, person_id, journal_id)`
  (L143), add `text = clean_question_text(text)`. It runs **after** the guard, so a stranger
  still gets NotFound rather than learning that the journal exists from a text error. This
  closes the pre-existing gap: the sync `create` op (Viewer asks and a Journaler's own
  `composePrompt`, both through `compose_question`) never enforced the 280 limit. The REST route
  is unaffected, because `ViewerAskIn` has already stripped and bounded the text by then.
- Update `compose_viewer_prompt`'s docstring bullets with one line: the text is cleaned
  (`clean_question_text`) on this door, so the outbox path obeys the same 1–280 rule as REST.
- Add this public function above `compose_viewer_prompt`:
```python
def render_asked_text(session: Session, journal_id: str, text: str) -> RenderResult:
    """How a family member's question will read in the pile, or a refusal if it fans out.

    Shared by `compose_viewer_prompt` and `authoring.edit_own_question`, so a reworded question
    obeys the rules the original did: no fan-out (a Viewer has no preview), and a degraded
    render is stored rather than refused.
    """
    if is_fanout(text):
        raise ConflictStateError("That question asks about each person — ask about one at a time.")
    return render(text, journal_context(session, journal_id))
```
- In `compose_viewer_prompt`, replace the two lines `if is_fanout(text): raise ...` (L144-145)
  with `result = render_asked_text(session, journal_id, text)` and delete the later
  `result = render(text, journal_context(session, journal_id))` (L152). Error order is
  unchanged: fan-out refusal first, then the `about_entry_id` check.
- Keep the `is_fanout`/`render` imports (still used by `preview_fanout`/`compose_fanout`).
- Then run `rg -n '"text"' backend/tests/test_sync_prompts.py backend/tests/test_sync_viewer_prompts.py backend/tests/test_sync_public_prompts.py`
  and check that no existing sync `create` test pushes whitespace-only or >280-character text
  expecting `applied`. Fix any that do.

### Step 2 — New module `prompts/authoring.py`
**Model:** opus — concurrency invariant (lock re-check under SQLite's write lock) and the
offered→pile rule. This step stands alone.
Create `C:\Users\localuser\dev\evertold\backend\src\evertold\prompts\authoring.py`:

Imports (exactly):
```python
import logging

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.service import ConflictStateError, NotFoundError
from evertold.models import Prompt, PromptState
from evertold.prompts.composition import clean_question_text, render_asked_text
from evertold.prompts.guards import _require_reader
from evertold.prompts.render import _provenance
from evertold.sync.revision import restore, soft_delete
```
Module docstring: the asker's own changes to a question they asked (reword, take back), only
until it is answered. Author-guarded, unlike `actions.py`, which is the Journaler's door. A
Journaler who authored their own question passes as its author. No hard deletes: withdrawing is
`soft_delete` (30-day trash).

Constants:
```python
logger = logging.getLogger(__name__)

_LOCKED = "This question has been answered, so it can't be changed now."
_NOT_FOUND = "We couldn't find that question."
```

Functions (signatures exact):

1. `def is_locked(prompt: Prompt) -> bool:` returns `prompt.state is PromptState.answered`.
   Docstring: the one lock predicate. Its client twin is `frontend/src/lib/viewer/asks.ts::
   canChangeAsk` (phase 2). "Lock once offered" was considered and rejected with the user.
2. Text cleaning is **not** defined here. It is imported from `composition.py`
   (`clean_question_text`, Step 1), so the ask and the reword share one 1–280 rule.
3. `def _require_own_question(session: Session, person_id: str, prompt_id: str) -> Prompt:`
   `prompt = session.get(Prompt, prompt_id)`. If `prompt is None`, or
   `prompt.author_person_id != person_id`, or `prompt.state is PromptState.template` → raise
   `NotFoundError(_NOT_FOUND)`. Not-yours and nonexistent must be indistinguishable (id oracle).
   Then `_require_reader(session, person_id, prompt.journal_id)`, so a revoked grant raises
   NotFound. Return `prompt`.
4. `def _commit_unless_answered(session: Session, prompt: Prompt) -> None:`
```python
    session.flush()
    state = session.execute(sa.select(Prompt.state).where(Prompt.id == prompt.id)).scalar_one()
    if state == PromptState.answered:
        session.rollback()
        raise ConflictStateError(_LOCKED)
    session.commit()
```
   The docstring must explain the invariant. `db.py` uses pysqlite's legacy transaction control,
   which only BEGINs ahead of DML, so the guard's `session.get` ran with no transaction open.
   An answer (`journals.service.create_entry` flipping `state`) committed after that read would
   be silently overwritten. `flush()` issues the UPDATE (and `sync.revision.next_rev`'s counter
   UPDATE), which BEGINs and takes SQLite's single write lock. From then on no other writer can
   commit until this transaction ends, and a **column** select (not an entity select, which
   would return the identity-map copy) sees every commit that landed first. If another writer
   commits inside that window, SQLite raises SQLITE_BUSY_SNAPSHOT as an `OperationalError`; the
   push fails, the client retries, and the retry is refused cleanly. That is safe.
5. `def edit_own_question(session: Session, person_id: str, prompt_id: str, *, text: str) -> Prompt:`
   - `prompt = _require_own_question(...)`
   - `prompt.deleted_at is not None` → `ConflictStateError("This question was removed — bring it back first.")`
   - `is_locked(prompt)` → `ConflictStateError(_LOCKED)`
   - `cleaned = clean_question_text(text)`
   - `if cleaned == prompt.template_text: return prompt`. A replayed or no-op edit must not
     burn a `rev` or push a change to every client.
   - `result = render_asked_text(session, prompt.journal_id, cleaned)`
   - set `prompt.template_text = cleaned`, `prompt.rendered_text = result.text`,
     `prompt.render_context = _provenance(result, era=None)`
   - `_commit_unless_answered(session, prompt)`;
     `logger.info("Asker %s reworded prompt %s", person_id, prompt.id)`; return `prompt`.
6. `def set_own_question_withdrawn(session: Session, person_id: str, prompt_id: str, *, withdrawn: bool) -> Prompt:`
   - `prompt = _require_own_question(...)`
   - `if (prompt.deleted_at is not None) == withdrawn: return prompt`. Already in the desired
     state (a replay, or a coalesced tap-untap). This runs **before** the lock check, so
     re-sending `withdrawn=True` for a question that was withdrawn and then answered is a
     harmless no-op rather than a rejection.
   - `is_locked(prompt)` → `ConflictStateError(_LOCKED)`
   - if `withdrawn`: if `prompt.state is PromptState.offered`, set `prompt.state = PromptState.pile`
     and `prompt.offered_at = None` (comment: otherwise Undo would restore a second live
     `offered` prompt next to the one the cadence drew meanwhile — the invariant
     `lifecycle._journal_offer_lock` protects); then `soft_delete(prompt)`.
   - else: `restore(prompt)`.
   - `_commit_unless_answered(session, prompt)`;
     `logger.info("Asker %s %s prompt %s", person_id, "withdrew" if withdrawn else "restored", prompt.id)`;
     return `prompt`.

Import direction: authoring → composition, guards, render. None of those may import authoring.

### Step 3 — Facade, sync verbs, wire vocabulary
**Model:** sonnet — wiring onto a named pattern.
- `C:\Users\localuser\dev\evertold\backend\src\evertold\prompts\service.py`: add
  `from evertold.prompts.authoring import edit_own_question, is_locked, set_own_question_withdrawn`;
  add `clean_question_text` and `render_asked_text` to the `composition` import. Add all five names to `__all__`,
  alphabetically. In the module docstring, "six siblings" becomes "seven", and add the bullet
  `* prompts/authoring.py — the asker's own reword / withdraw, until answered`.
- `C:\Users\localuser\dev\evertold\backend\tests\test_prompts_facade.py`: add `authoring` to the
  imports and `SUBMODULES`, and
  `"authoring": frozenset({"composition", "guards", "render"})` to `_ALLOWED_INTERNAL_IMPORTS`.
  If `test_shared_guards_are_the_same_function_object_everywhere` or
  `test_shared_render_helpers_…` enumerate modules, add `authoring` there too. Fix the "six
  layered siblings" comment.
- `C:\Users\localuser\dev\evertold\backend\src\evertold\sync\ops.py`: add `"withdraw"` to `SyncAction`
  after `"retire"`. Change the comment's prompt line to
  `prompt: create, update, withdraw, skip, snooze, reorder, answer, retire`, and add
  `(update {text} and withdraw {withdrawn} are the asker's; withdraw is one desired-state verb
  for the same reason reaction set is)`.
- `C:\Users\localuser\dev\evertold\backend\tests\test_schemas_package.py` (L224 set): add `"withdraw"`.
- `C:\Users\localuser\dev\evertold\backend\src\evertold\sync\service.py`:
  - `_PROMPT_ACTIONS = frozenset({"create", "update", "withdraw", "skip", "snooze", "reorder", "answer", "retire"})`.
  - Rewrite the comment above it (L359-361). A Viewer may push `create`, `update` and
    `withdraw`: `update`/`withdraw` go through `authoring._require_own_question` (author + live
    grant), and every other verb goes through `_require_prompt` → `_require_journaler`, which
    still turns a Viewer into NotFound → `rejected`.
  - In `_apply_prompt_op`, insert before `if op.action == "skip":` (changing that `if` to `elif`):
```python
    if op.action == "update":
        text = op.payload.get("text")
        if not isinstance(text, str):
            raise OpPayloadError("We couldn't read that question.")
        result = prompts_service.edit_own_question(session, person_id, op.entity_id, text=text)
    elif op.action == "withdraw":
        withdrawn = op.payload.get("withdrawn")
        if not isinstance(withdrawn, bool):
            raise OpPayloadError("We couldn't read that change.")
        result = prompts_service.set_own_question_withdrawn(
            session, person_id, op.entity_id, withdrawn=withdrawn
        )
    elif op.action == "skip":
```
  The existing `prompt is None → NotFoundError` read above stays and covers both. File is at
  913 lines; this adds about 15.

### Step 4 — Answer wins over a trashed prompt in `create_entry`
**Model:** sonnet — small, specified change with a test flip.
- `C:\Users\localuser\dev\evertold\backend\src\evertold\journals\service.py::create_entry`: delete
  L235-236 (`if answered_prompt.deleted_at is not None: raise ConflictStateError(...)`). Keep the
  journal-mismatch check. Rewrite the docstring sentence that says the prompt "must also not be
  trashed" to explain the new rule. The prompt **may** be trashed: its asker can withdraw it
  while the Journaler is answering offline (`prompts/authoring.py`), and `sync/engine.ts`
  acks every rejected op, so refusing the entry would strand a memory on one device. The
  answer wins: the entry is created with its link, and the trashed prompt is marked `answered`
  (which also locks it against the asker's Undo). Every listing already filters `deleted_at`,
  so the combination stays invisible.
- `C:\Users\localuser\dev\evertold\backend\tests\test_sync_prompts.py`: rename
  `test_answer_via_entry_create_on_retired_prompt_is_rejected` (L636) →
  `test_answer_via_entry_create_on_retired_prompt_keeps_the_answer`. Update its docstring. Assert
  `result["status"] == "applied"`, `GET /api/entries/{entry_id}` → 200 with the body, and after
  refresh `prompt.deleted_at is not None` and `prompt.state == PromptState.answered`.
- Then run `rg -n "restore it first|deleted_at" backend/tests/test_entr* backend/tests/test_journal*`
  and flip any other test that pins the removed rejection for `answered_prompt_id`.

### Step 5 — Tests
**Model:** sonnet — from the Tests table below. `QA mode: race` for the qa-boundary-tester
handoff; the highest-risk area is `_commit_unless_answered`.
- New `C:\Users\localuser\dev\evertold\backend\tests\test_prompt_authoring.py`: pure cells with no
  fixture, then service tests on `db_session`.
- Append to `C:\Users\localuser\dev\evertold\backend\tests\test_sync_viewer_prompts.py` the two
  gap-closure `create` tests next to the existing create-op tests. Then, under a
  `# --- asker edits` banner, reusing `shared`, `_op`, `_push`, `_pull`, `_ask_op`. One test per
  branch only (CLAUDE.md test layering). Boundary cells live on `clean_question_text`.

### Step 6 — Glossary
**Model:** sonnet — two-line doc edit.
`C:\Users\localuser\dev\evertold\GLOSSARY.md`, right after the **Ask** entry:
`- **Withdrawn question** — an Ask its author took back before it was answered: soft-deleted
  (30-day trash), restorable by that author with Undo while still unanswered. An Ask is
  **locked** once answered: neither its wording nor its withdrawal can change. In code:
  prompt sync verbs update and withdraw, prompts/authoring.py.`

## Tests
Shared fixtures: `backend/tests/factories.py`; `shared` in `test_sync_viewer_prompts.py`.

| Test | Setup | Expected |
|---|---|---|
| `test_clean_question_text_accepts` (parametrize; import from `evertold.prompts.composition`) | `"Where?"`, `"  Where?  "`, `"a"*280` | returns stripped text |
| `test_clean_question_text_rejects` (parametrize) | `""`, `"   "`, `"a"*281`, `" " + "a"*280` | `ConflictStateError` |
| `test_viewer_create_op_over_280_chars_is_rejected` (sync, gap closure) | Ruth pushes `_ask_op` with `"a"*281`, plus a valid ask in the same batch | first `rejected` and no row created; second `applied` |
| `test_viewer_create_op_stores_stripped_text` (sync, gap closure) | `_ask_op` with `"  Where?  "` | `applied`; `result["prompt"]["template_text"] == "Where?"` |
| `test_is_locked_only_when_answered` (parametrize over `PromptState`) | bare `Prompt(state=s)` | `True` only for `answered` |
| `test_edit_own_question_rewords_and_rerenders` | viewer with grant, own pile ask | `template_text`/`rendered_text` updated, `rev` increased |
| `test_edit_same_text_is_a_no_op` | edit to identical text | `rev` unchanged |
| `test_edit_allowed_while_offered` | own ask in `offered` | applied (pins the lock point) |
| `test_edit_answered_question_is_locked` | own ask in `answered` | `ConflictStateError`, text unchanged |
| `test_edit_fanout_text_refused` | new text `"Tell me about {each child}"` | `ConflictStateError` |
| `test_edit_someone_elses_question_not_found` | Eve edits Ruth's ask | `NotFoundError` |
| `test_edit_after_grant_revoked_not_found` | revoke Ruth's grant (pattern: `test_revoked_grant_blocks_a_new_ask`) | `NotFoundError` |
| `test_edit_withdrawn_question_refused` | withdraw first | `ConflictStateError` |
| `test_withdraw_then_again_is_idempotent` | withdraw twice | `deleted_at` set once, second call leaves it and `rev` unchanged |
| `test_withdraw_offered_returns_it_to_the_pile` | own ask `offered`, `offered_at` set | `state == pile`, `offered_at is None`, `deleted_at` set |
| `test_undo_restores` | withdraw, then `withdrawn=False` | `deleted_at is None` |
| `test_undo_after_answer_wins_is_locked` | withdraw; journaler `create_entry(answered_prompt_id=…)`; then undo | entry exists; undo → `ConflictStateError`; prompt stays trashed + answered |
| `test_commit_unless_answered_refuses_a_concurrent_answer` | `db_session` loads own ask; `with session_scope() as other:` set `state=answered`, commit; back in `db_session` change `template_text`, call `authoring._commit_unless_answered` | `ConflictStateError`; a fresh `session_scope()` read shows the original text |
| `test_viewer_update_op_applies` (sync) | Ruth pushes `update {text}` on her ask | `applied`, `result["prompt"]["rendered_text"]` new |
| `test_viewer_update_op_on_answered_is_rejected` (sync) | ask set `answered` | `rejected`, `"answered"` in `detail` |
| `test_update_op_non_string_text_rejected` (sync) | `{"text": 5}` in same batch as a valid op | first `rejected`, second `applied` |
| `test_viewer_withdraw_op_tombstones_to_author` (sync) | push `withdraw {withdrawn: true}`, then `_pull` | `applied`; id in `prompt_tombstones` |
| `test_withdraw_op_non_bool_rejected` (sync) | `{"withdrawn": "yes"}` | `rejected` |
| `test_other_viewer_cannot_withdraw` (sync) | Eve pushes withdraw on Ruth's ask | `rejected`, row untouched |
| `test_answer_via_entry_create_on_retired_prompt_keeps_the_answer` (modified, `test_sync_prompts.py`) | see Step 4 | `applied`, entry 200, prompt trashed + answered |

## Verification
- `just check-fast` (runs once, in `/implement-plan` Step 5b, after the QA handoff).
- No `scripts/`, `ops/`, compose or deploy change, so no `just test-api-ops`.
