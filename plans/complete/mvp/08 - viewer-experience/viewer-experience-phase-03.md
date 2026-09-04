# Plan: Viewer Experience — Phase 3: Notifications

## Phase Context

Phase 3 of 7. Phase 2 let a Viewer ask questions and see their state on demand. This phase
closes the loop the other way: when a question someone asked is answered by an entry they may
read, they are told — once, in-app, with a link. And when the answer's visibility excludes
them, they are told nothing at all, ever, by construction.

Run this after `viewer-experience-phase-02.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

The `notification` table already exists in the v1 schema
(`backend/alembic/versions/1312f37a0f4b_v1_schema.py:187`) and its model is already exported
(`backend/src/evertold/models/misc.py::Notification`), but nothing has ever written a row.
`docs/ARCHITECTURE.md` §Prompts pipeline states the rule this phase implements: `answered →
Entry (answered_prompt_id) → notify asker (if entry visible to them)`.

**No migration is needed.** This phase is a new service module, two hook calls, and three
routes.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The notification row (already migrated) | `backend/src/evertold/models/misc.py::Notification` (L71) |
| The predicate — the whole point of this phase | `backend/src/evertold/journals/visibility.py::visible_entry_filter` |
| Where an entry becomes readable | `backend/src/evertold/journals/service.py::publish_entry` (L257), `::set_visibility` (L303) |
| The atomic answer link (prompt → answered in the entry's own commit) | `backend/src/evertold/journals/service.py::create_entry` (L162) |
| The explicit answer verb (belt-and-braces replay path) | `backend/src/evertold/prompts/service.py::answer_prompt` (L455) |
| Router to extend | `backend/src/evertold/api/viewer.py` (created in phase 2) |
| Timestamps | `backend/src/evertold/models/base.py::utcnow` (always tz-aware; `UTCDateTime` rejects naive) |
| Test builders | `backend/tests/factories.py` |

## Approach

**Write rows eagerly; gate every read on the predicate.** A notification row is created at the
moment an entry could become readable — `publish_entry` and `set_visibility` — but
`list_for()` re-resolves the referenced entry through `visible_entry_filter` on every single
read. That combination is what makes the no-leak rule structural rather than remembered: a
revoked grant, a narrowed audience, or a trashed answer makes an already-written row silently
stop being served, with no cleanup job and no cache to invalidate.

Pure derivation (no rows at all) was considered and rejected: `read_at` would have nowhere to
live, and phase 11's email digest needs a durable "this was already announced" record so a
nightly job cannot mail the same answer twice.

Row creation is **idempotent on `(person_id, kind, payload.entry_id)`** — publishing twice,
widening visibility after publishing, or replaying a sync op must not produce two bells for
one answer. SQLite JSON is queried with `sa.func.json_extract(Notification.payload, "$.entry_id")`;
the payload is a small dict, so this is cheap at family scale and avoids a schema change.

The Journaler is never notified about their own answer, and a Journaler answering a question
they wrote themselves produces nothing — the asker and the answerer being the same person is
the ordinary reservoir case.

## Implementation Steps

### Step 1 — The notifications service
**Model:** opus — the read-side predicate join is the security boundary; the idempotency key must be exactly right or double-bells ship.

New package `backend/src/evertold/notifications/` with an empty `__init__.py` and
`service.py`:

```python
"""In-app notifications: what a family member is told, and what they are never told.

One rule holds this module together: **rows are written eagerly, but every read re-resolves
the referenced entry through `visible_entry_filter`.** A row is a record that something
happened; it is never itself permission to see it. A grant revoked after the row was written,
an audience narrowed, an answer moved to the trash — each makes the notification silently stop
being served, with no cleanup pass to forget and no cache to invalidate.

Email delivery (phase 11) will read these same rows; that is why they are stored rather than
derived on the fly, and why `read_at` lives here.
"""

import logging
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.journals.visibility import visible_entry_filter
from evertold.models import Entry, Journal, Notification, Prompt, utcnow

logger = logging.getLogger(__name__)

#: A question this person asked has been answered by an entry they may read.
KIND_ANSWERED = "answered"


@dataclass(frozen=True)
class NotificationView:
    """One notification, joined to the entry it points at — after the visibility check."""

    notification: Notification
    entry_id: str
    entry_title: str | None
    journal_id: str
    journaler_display_name: str


def record_answer(session: Session, entry: Entry) -> Notification | None:
    """Note that `entry` answers somebody's question, if it answers anybody's.

    Called wherever an entry can *become* readable — publish, and a visibility change — rather
    than at create time, because an entry starts life as a draft that nobody but the Journaler
    can see. Safe to call on every publish: it is a no-op when there is nothing to record.

    Returns None (and writes nothing) when:

    * the entry answers no prompt;
    * the prompt has no author (a reservoir draw — nobody is waiting on it);
    * the author is the journal's own Journaler (they are the one who just wrote it);
    * a row for this person, kind, and entry already exists.

    Deliberately does **not** check whether the entry is visible to the author. Visibility is
    re-evaluated on every read by `list_for`, so a row written for an answer that is private
    today and shared tomorrow starts being served the moment it becomes readable — and one
    that is shared today and revoked tomorrow stops. Checking here as well would only add a
    second, staler copy of a decision this module has already decided to make at read time.

    Commits, matching every other service in this codebase.
    """
    if entry.answered_prompt_id is None:
        return None
    prompt = session.get(Prompt, entry.answered_prompt_id)
    if prompt is None or prompt.author_person_id is None:
        return None
    journal = session.get(Journal, entry.journal_id)
    if journal is None or prompt.author_person_id == journal.journaler_person_id:
        return None

    existing = session.execute(
        sa.select(Notification.id).where(
            Notification.person_id == prompt.author_person_id,
            Notification.kind == KIND_ANSWERED,
            sa.func.json_extract(Notification.payload, "$.entry_id") == entry.id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return None

    notification = Notification(
        person_id=prompt.author_person_id,
        kind=KIND_ANSWERED,
        payload={"entry_id": entry.id, "prompt_id": prompt.id, "journal_id": entry.journal_id},
    )
    session.add(notification)
    session.commit()
    logger.info(
        "Notified %s that entry %s answers prompt %s",
        prompt.author_person_id,
        entry.id,
        prompt.id,
    )
    return notification


def list_for(
    session: Session, person_id: str, *, unread_only: bool = False
) -> list[NotificationView]:
    """This person's notifications, newest first — **only** those still readable.

    The join to `Entry` carries `visible_entry_filter(person_id)`, so a row whose entry has
    since gone private, been trashed, or fallen outside a revoked grant simply does not come
    back. It is not filtered out afterwards and it is not deleted; it stops matching. That is
    the phase-8 requirement "if the answer's visibility excludes the asker, they simply never
    hear more", implemented as a property of this query.
    """
    query = (
        sa.select(Notification, Entry, Journal)
        .join(Entry, Entry.id == sa.func.json_extract(Notification.payload, "$.entry_id"))
        .join(Journal, Journal.id == Entry.journal_id)
        .where(Notification.person_id == person_id, visible_entry_filter(person_id))
        .order_by(Notification.created_at.desc(), Notification.id.desc())
    )
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    return [
        NotificationView(
            notification=notification,
            entry_id=entry.id,
            entry_title=entry.title,
            journal_id=journal.id,
            journaler_display_name=journal.journaler_display_name,
        )
        for notification, entry, journal in session.execute(query).all()
    ]


def unread_count(session: Session, person_id: str) -> int:
    """How many the bell should show. Same visibility rule as `list_for`, by construction."""
    return len(list_for(session, person_id, unread_only=True))


def mark_read(session: Session, person_id: str, notification_id: str) -> None:
    """Mark one notification read. Idempotent, and a no-op for somebody else's row.

    Scoped by `person_id` in the WHERE clause rather than by a fetch-then-check: an id that
    belongs to another person must be indistinguishable from one that does not exist.
    """
    notification = session.execute(
        sa.select(Notification).where(
            Notification.id == notification_id, Notification.person_id == person_id
        )
    ).scalar_one_or_none()
    if notification is not None and notification.read_at is None:
        notification.read_at = utcnow()
        session.commit()


def mark_all_read(session: Session, person_id: str) -> int:
    """Mark every *currently visible* notification read. Returns how many changed.

    Deliberately goes through `list_for` rather than a bulk UPDATE over `person_id`: marking a
    row read is an assertion that the person saw it, and they cannot have seen one that the
    visibility rule is withholding.
    """
    views = [view for view in list_for(session, person_id) if view.notification.read_at is None]
    now = utcnow()
    for view in views:
        view.notification.read_at = now
    if views:
        session.commit()
    return len(views)
```

### Step 2 — Hook the two doors an entry becomes readable through
**Model:** opus — a hook in the wrong place (or inside the wrong transaction) is a silent miss; `create_entry` must deliberately *not* get one.

`backend/src/evertold/journals/service.py`. Import at module level would be circular
(`notifications.service` imports nothing from `journals.service`, so a plain top-level import
is fine — verify; if it is not, import inside the function and say why in a comment):

```python
from evertold.notifications import service as notifications
```

- In `publish_entry`, after `session.commit()` and the existing `logger.info`:
  ```python
      # Publishing is the first moment an entry can be read by anyone but its writer, so it is
      # where an answered question turns into a bell. `record_answer` is a no-op when the entry
      # answers nothing, or answers a question the Journaler wrote themselves.
      notifications.record_answer(session, entry)
  ```
- In `set_visibility`, after `session.commit()` and the existing `logger.info`:
  ```python
      # Widening visibility can make an already-published answer readable by the asker for the
      # first time. `record_answer` is idempotent on (person, kind, entry), so narrowing and
      # re-widening cannot produce a second bell.
      notifications.record_answer(session, entry)
  ```
- **Do not** hook `create_entry`. Entries always start as drafts (`create_entry`'s own
  docstring), so a notification there would announce something nobody can read. Add a one-line
  comment in `create_entry` saying so, next to the `answered_prompt` handling, so the omission
  reads as deliberate rather than forgotten.

### Step 3 — Notification routes
**Model:** sonnet — thin wiring over a service that already owns every rule; Step 5's tests name each route.

Extend `backend/src/evertold/api/viewer.py`:

```python
@router.get("/notifications")
def list_notifications(current: CurrentPersonDep, db: DbDep) -> list[NotificationOut]:
    """What the bell shows. Only notifications whose entry the caller may still read."""
    return [
        NotificationOut.from_view(view)
        for view in notifications.list_for(db, current.person.id)
    ]


@router.post("/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
def read_notification(notification_id: str, current: CurrentPersonDep, db: DbDep) -> None:
    """Mark one read. Always 204: an unknown id and somebody else's id are the same non-answer."""
    notifications.mark_read(db, current.person.id, notification_id)


@router.post("/notifications/read-all")
def read_all_notifications(current: CurrentPersonDep, db: DbDep) -> dict[str, int]:
    """Clear the bell. Returns how many were actually marked."""
    return {"marked": notifications.mark_all_read(db, current.person.id)}
```

Add `NotificationOut` to `backend/src/evertold/api/schemas.py`:

```python
class NotificationOut(BaseModel):
    """One notification, already joined to the entry it points at (and already visibility-checked).

    Carries the entry's title and the Journaler's name so the bell reads as a sentence —
    "Mary answered your question" — without a second request the client would have to make
    while a menu is already open.
    """

    id: str
    kind: str
    entry_id: str
    entry_title: str | None
    journal_id: str
    journaler_display_name: str
    prompt_id: str | None
    created_at: datetime
    read_at: datetime | None

    @classmethod
    def from_view(cls, view: "NotificationView") -> "NotificationOut":
        payload = view.notification.payload
        return cls(
            id=view.notification.id,
            kind=view.notification.kind,
            entry_id=view.entry_id,
            entry_title=view.entry_title,
            journal_id=view.journal_id,
            journaler_display_name=view.journaler_display_name,
            prompt_id=payload.get("prompt_id"),
            created_at=view.notification.created_at,
            read_at=view.notification.read_at,
        )
```

### Step 4 — Client wire mirror
**Model:** haiku — one interface and three `request()` wrappers, fully specified.

New file `frontend/src/lib/api/notifications.ts`:

```ts
import { request } from '$lib/api/client';

/** Mirrors `NotificationOut` in backend/src/evertold/api/schemas.py. */
export interface Notification {
	id: string;
	kind: string;
	entry_id: string;
	entry_title: string | null;
	journal_id: string;
	journaler_display_name: string;
	prompt_id: string | null;
	created_at: string;
	read_at: string | null;
}

/**
 * The bell's contents. Online-only by design: a notification is a claim that something is
 * readable *right now*, and the server re-checks that on every call — caching the list would
 * be caching a permission decision.
 */
export function listNotifications(fetchFn?: typeof fetch): Promise<Notification[]> {
	return request<Notification[]>('/notifications', { fetchFn });
}

export function markNotificationRead(id: string): Promise<void> {
	return request<void>(`/notifications/${id}/read`, { method: 'POST' });
}

export function markAllNotificationsRead(): Promise<{ marked: number }> {
	return request<{ marked: number }>('/notifications/read-all', { method: 'POST' });
}
```

### Step 5 — Tests
**Model:** opus — the no-leak and idempotency cases are the reason this phase exists; each must assert absence, not just a count.

New file `backend/tests/test_notifications.py`, built from `backend/tests/factories.py`.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_answered_followup_notifies_the_asker` | Ruth asks; Mary creates an entry with `answered_prompt_id`, publishes `standing` | Ruth's `GET /api/notifications` → 1 item, `kind == "answered"`, `entry_id` correct, `journaler_display_name == "Mary"` |
| `test_private_answer_never_reaches_the_asker` | Same, but published `private` | `GET /api/notifications` → `[]`, **and the response body contains neither the entry id nor its title**; the `notification` row may exist in the DB (assert it does, to prove the read gate is what is doing the work) |
| `test_custom_share_excluding_the_asker_is_silent` | Answer published `custom`, shared with Eve only | Ruth `[]`, Eve — who did not ask — also `[]` |
| `test_widening_visibility_later_delivers_it` | Answer published `private`, then `PUT /entries/{id}/visibility {"visibility": "standing"}` | Ruth's list goes from `[]` to 1 item |
| `test_narrowing_visibility_later_withdraws_it` | Answer published `standing` (Ruth sees 1), then set to `private` | Ruth's list returns to `[]` |
| `test_revoked_grant_withdraws_it` | Visible answer, then Ruth's `Grant` row deleted | Ruth's list `[]` |
| `test_trashing_the_answer_withdraws_it` | Visible answer, then Mary trashes it | Ruth `[]` (Mary still sees the entry — the 30-day window) |
| `test_double_publish_produces_one_notification` | Publish the answering entry twice | exactly one `Notification` row for Ruth |
| `test_narrow_then_rewiden_produces_one_notification` | standing → private → standing | exactly one row; the bell shows 1, not 2 |
| `test_journaler_answering_their_own_question_notifies_nobody` | Mary composes a custom question in her own journal and answers it | zero `Notification` rows |
| `test_reservoir_answer_notifies_nobody` | Entry answers a drawn reservoir prompt (`author_person_id is None`) | zero rows |
| `test_draft_answer_notifies_nobody_yet` | Entry created with `answered_prompt_id` but never published | zero rows (and `record_answer` is not reached — `create_entry` has no hook) |
| `test_mark_read` | One visible notification | `POST /notifications/{id}/read` → 204; the item's `read_at` is set; unread count 0 |
| `test_mark_read_on_someone_elses_id_is_a_no_op` | Eve calls read on Ruth's notification id | 204; Ruth's row still unread (no 403, no 404 — no oracle) |
| `test_mark_all_read_skips_invisible_rows` | Ruth has one visible + one whose entry went private | `read-all` → `{"marked": 1}`; the invisible row's `read_at` stays null |
| `test_notifications_are_per_person` | Ruth and Eve each asked and each was answered | each sees only their own |

## Verification

```bash
cd backend && uv run pytest tests/test_notifications.py -x -q
cd backend && uv run pytest -n auto          # publish/set_visibility now call a new hook
cd backend && uv run ruff check src tests

cd frontend && npm run check && npm run lint
```

Manual smoke (`EVERTOLD_DEV_SEED=1`): `curl -s localhost:8000/api/notifications` returns `[]`
for a fresh Viewer session rather than a 500 — proving the `json_extract` join runs on SQLite
as written.
