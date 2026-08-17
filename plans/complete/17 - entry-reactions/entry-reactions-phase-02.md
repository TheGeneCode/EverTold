# Plan: Reactions — Phase 2: The REST surface

## Notes for future plans

- **`reaction_id` collisions raise a raw `sqlalchemy.exc.IntegrityError`, not a domain error.**
  `set_reaction`'s client-minted-id path only de-dupes against the (entry, person, emoji)
  triple, never against the global `id` primary key — two unrelated triples sharing a
  client-minted id hit the DB unique constraint directly. Real-world risk is effectively zero
  (ids are UUIDs), but this router's error-mapping table (`NotFoundError`/`ForbiddenError`/
  `InvalidEmojiError`/`TooManyReactionsError` → 4xx) has no entry for it, so an unlucky
  collision would currently surface as an unhandled 500. Either add a mapping for it here or
  accept the residual risk explicitly.
- **`TooManyReactionsError` can now be raised on a *restore*, not just a fresh insert** (phase 1
  fixed a bug where restoring a tombstoned reaction skipped the `MAX_PER_PERSON` cap). No
  action needed here — it's the same exception type this phase's error table already maps to
  409 — just don't assume the cap only applies to brand-new rows if extending this later.
- **`is_emoji` accepts concatenated *unrelated* pictographs** (e.g. `"❤️😊👍"`) as "one emoji" —
  it only requires ≥1 pictograph codepoint and ≤8 codepoints total, not that a multi-codepoint
  string forms one real Unicode sequence (ZWJ/flag/keycap/skin-tone). Flagged during phase 1 QA
  as a product judgment call, not fixed (arguably in-contract per the current docstring). Worth
  deciding whether the REST/UI layer should further restrict input if this turns out to matter.

## Phase Context

Phase 2 of 7. Phase 1 built the `Reaction` model, the emoji gate and
`reactions/service.py`, but nothing outside Python can reach any of it. This phase adds the
two endpoints and the response schema, so reactions have the same REST parity every other
entity has (`api/entries.py`, `api/prompts.py`, `api/facts.py`) and so the visibility
guarantees can be tested through HTTP, where a leak would actually happen.

`ReactionOut` is also the shape phases 3 and 4 put on the sync wire, so getting it right here
is what makes the sync phases mechanical.

Run after `entry-reactions-phase-01.md`. Strategy index:
`plans/entry-reactions/strategy-entry-reactions.md`. Sized for one `/implement-plan` session;
if a limit interrupts the run, just re-run `/implement-plan` — it resumes from its checkpoint.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| A grant-guarded (not journaler-guarded) router, with a docstring saying why it is separate | `backend/src/evertold/api/viewer.py:1-23` |
| Router registration | `backend/src/evertold/api/__init__.py` |
| Response schema built from an ORM row incl. properties | `backend/src/evertold/api/schemas.py:527` (`PromptOut`, which carries `author_display_name`) |
| Request schema with field constraints | `backend/src/evertold/api/schemas.py:589` (`ViewerAskIn`) |
| How service errors become HTTP status codes | `backend/src/evertold/api/entries.py`, `backend/src/evertold/api/prompts.py` |
| The service this router is a thin wrapper over | `backend/src/evertold/reactions/service.py` (phase 1) |
| Existing leak-test shape | `backend/tests/test_viewer_asks.py`, `backend/tests/test_entries_api_errors.py` |

## Approach

One write endpoint, not two. `POST /entries/{entry_id}/reactions` takes `{emoji, on}` and
dispatches to `set_reaction` or `clear_reaction` — the exact shape phase 3's single `set` sync
op carries, so the REST path and the outbox path are the same door with the same payload rather
than two spellings of one intent. A `DELETE` with the emoji in the path was considered and
rejected: percent-encoding a ZWJ sequence into a URL segment is a needless place for a proxy or
a service worker to mangle a heart.

Error mapping follows the existing routers exactly: `NotFoundError` → 404, `ForbiddenError` →
403, `InvalidEmojiError` → 422, `TooManyReactionsError` → 409. The service already refuses a
stranger with `NotFoundError` rather than `ForbiddenError`, so the router needs no special care
to avoid leaking which entries exist — it just must not add a branch that reintroduces it.

## Implementation Steps

### Step 1 — The schemas

**Model:** sonnet — a well-specified pair of Pydantic models on a named existing pattern, with
`npm run check` and the API tests as the backstop.

Modify `backend/src/evertold/api/schemas.py`. Add after `ViewerAskIn` (line 589):

```python
class ReactionIn(BaseModel):
    """One reaction intent: this emoji, on or off.

    One request shape for both directions rather than a POST and a DELETE, so the REST path and
    the sync outbox's single `set` op carry the identical payload (see
    `plans/entry-reactions/strategy-entry-reactions.md` — the one-verb decision is what makes
    the client's outbox coalescing correct).
    """

    # Length is a cheap outer bound; `reactions.emoji.is_emoji` is the real gate.
    emoji: str = Field(min_length=1, max_length=64)
    on: bool = True


class ReactionOut(BaseModel):
    """One reaction, ready to render as a sentence.

    `label` is the whole reason this schema is not just the columns: a Journaler is never shown
    a bare emoji, so "a heart" travels with the ❤️ and the client — which has no Unicode name
    table and may be offline — renders "⟨name⟩ sent a heart ❤️" from what it was given.
    `label` is null for a sequence nobody can name; the copy layer says "something".
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    entry_id: str
    person_id: str
    person_display_name: str | None
    emoji: str
    label: str | None
    rev: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
```

Use whatever `model_config` / `ConfigDict` spelling the neighbouring `PromptOut` uses — do not
introduce a second style in the same file.

### Step 2 — The router

**Model:** sonnet — a new file modelled directly on `api/viewer.py`, thin wiring only.

Create `backend/src/evertold/api/reactions.py`:

```python
"""Reactions on entries: leaving one, taking one back, and reading what a memory collected.

Grant-guarded, not journaler-guarded — like `viewer.py` and for the same reason: reacting is
what a grant is for. The service composes `visible_entry_filter` and refuses an unreachable
entry with `NotFoundError`, so nothing about which entries exist can be learned from a
response here. Keep it that way: do not add a branch that distinguishes "no such entry" from
"not yours".
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from evertold.api.schemas import ReactionIn, ReactionOut
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session
from evertold.journals import service as journals
from evertold.reactions import service

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


@router.post("/entries/{entry_id}/reactions")
def set_reaction(
    entry_id: str, payload: ReactionIn, current: CurrentPersonDep, db: DbDep
) -> ReactionOut | None:
    """Leave this emoji on the memory, or take it back when `on` is false.

    Returns null for a clear that had nothing to clear — the caller's intent is already true,
    which is not an error.
    """
    try:
        if payload.on:
            reaction = service.set_reaction(db, current.person.id, entry_id, payload.emoji)
        else:
            cleared = service.clear_reaction(db, current.person.id, entry_id, payload.emoji)
            if cleared is None:
                return None
            reaction = cleared
    except journals.NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except journals.ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except service.InvalidEmojiError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except service.TooManyReactionsError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ReactionOut.model_validate(reaction)


@router.get("/entries/{entry_id}/reactions")
def list_reactions(entry_id: str, current: CurrentPersonDep, db: DbDep) -> list[ReactionOut]:
    """Every live reaction on one memory, oldest first, for anyone who may read that memory."""
    try:
        rows = service.list_for_entry(db, current.person.id, entry_id)
    except journals.NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return [ReactionOut.model_validate(row) for row in rows]
```

Check how `api/entries.py` maps these same two service errors before writing the `except`
blocks — if it uses a shared helper rather than inline `HTTPException`s, use that helper here
instead of the code above.

Register the router in `backend/src/evertold/api/__init__.py` beside `viewer`, with the same
prefix and tag convention the other authenticated routers use.

### Step 3 — The wire type

**Model:** haiku — a TypeScript interface transcribed field-for-field from `ReactionOut`, plus
two thin `request` wrappers on the pattern of `frontend/src/lib/api/asks.ts`.

Create `frontend/src/lib/api/reactions.ts`:

```ts
import { request } from '$lib/api/client';

/** Mirrors `ReactionOut` in backend/src/evertold/api/schemas.py. */
export interface Reaction {
	id: string;
	entry_id: string;
	person_id: string;
	person_display_name: string | null;
	emoji: string;
	/**
	 * What the emoji is called, in words — "a heart". Server-derived and carried on the wire
	 * because the client has no Unicode name table and must render the sentence offline.
	 * Null for a sequence nobody can name; the copy layer says "something".
	 */
	label: string | null;
	rev: number;
	created_at: string;
	updated_at: string;
	deleted_at: string | null;
}

/** Leave an emoji on a memory, or take it back. Null means there was nothing to take back. */
export function setReaction(entryId: string, emoji: string, on = true): Promise<Reaction | null> {
	return request<Reaction | null>(`/entries/${entryId}/reactions`, {
		method: 'POST',
		body: { emoji, on }
	});
}

/** Every live reaction on one memory, oldest first. */
export function listReactions(entryId: string, fetchFn?: typeof fetch): Promise<Reaction[]> {
	return request<Reaction[]>(`/entries/${entryId}/reactions`, { fetchFn });
}
```

### Step 4 — Tests

**Model:** haiku — full transcription from the table below against the existing API-test
fixtures.

Create `backend/tests/test_reactions_api.py`.

## Tests

Fixtures: `backend/tests/conftest.py` (the authenticated-client fixtures the other `*_api.py`
modules use); factories from `backend/tests/factories.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_post_reaction_creates_it` | Viewer V granted on A, entry E visible | 200; body has `emoji`, `label == "a heart"`, `person_display_name` |
| `test_post_reaction_is_idempotent` | Same POST twice | Both 200, same `id`, same `rev` |
| `test_post_off_clears_it` | POST `on: true` then `on: false` | Second returns the row with `deleted_at` set |
| `test_post_off_with_nothing_to_clear` | POST `on: false` first | 200 with a null body |
| `test_post_off_then_on_restores` | on → off → on | Same `id`, `deleted_at` null |
| `test_post_text_is_422` | `emoji: "lovely story"` | 422; no row |
| `test_post_emoji_plus_text_is_422` | `emoji: "❤️ lovely"` | 422 — the case that matters |
| `test_post_thirteenth_is_409` | 12 distinct emoji then a 13th | 409; 12 live rows |
| `test_journaler_reacting_to_own_entry_is_403` | The writer POSTs on their own E | 403 |
| `test_stranger_reacting_is_404` | Person with no grant | 404, and the body says nothing about the entry |
| `test_private_entry_is_404` | E `visibility=private`, V granted | 404 |
| `test_draft_entry_is_404` | E `status=draft` | 404 |
| `test_unauthenticated_is_401` | No session cookie | 401 |
| `test_get_reactions_lists_live_only` | Two sent, one cleared | One row |
| `test_get_reactions_ordered_oldest_first` | Three from two people | Ordered by `created_at`, `id` |
| `test_journaler_can_get_own_entry_reactions` | Writer GETs their own E | 200 with the rows — reading is allowed where reacting is not |
| `test_get_reactions_for_unreachable_entry_is_404` | No grant | 404 |
| `test_get_reactions_after_grant_revoked_is_404` | V reacts, Steward revokes V's grant, V GETs | 404 — the boundary is re-evaluated, never cached |
| `test_label_is_null_for_unnameable` | POST `👨‍👩‍👧` | 200, `label` null |
| `test_openapi_snapshot` (existing, if present) | — | Regenerate the snapshot if `backend/tests/snapshots/` holds an OpenAPI fixture |

## Verification

```powershell
cd backend; uv run pytest tests/test_reactions_api.py -x -q
cd backend; uv run pytest tests/test_reactions_service.py tests/test_entries_api.py tests/test_visibility.py tests/test_viewer_asks.py -q
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check
```

If `backend/tests/snapshots/` contains an OpenAPI or route-list snapshot, the two new routes
will fail it until it is regenerated — regenerate it and read the diff rather than accepting it
blind.
