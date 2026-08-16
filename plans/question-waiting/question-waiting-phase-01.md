# Plan: A Question Is Waiting — Phase 1: The `asked` notification

## Phase Context

Phase 1 of 3. Today `notifications/service.py` knows exactly one kind — `KIND_ANSWERED`,
pointing from an answer back to the person who asked — and `list_for` hard-joins every row to
an `Entry` through `json_extract(payload, '$.entry_id')`. A question has no entry, so the
notification that says "somebody asked you something" cannot exist in that shape.

This phase adds `KIND_ASKED`, writes a row whenever a family member composes a question into
somebody else's pile, and makes the read path kind-aware — a prompt-backed row re-resolves
through the prompt on every read, exactly as an entry-backed row re-resolves through
`visible_entry_filter`. No email and no badge yet.

Run this first. Strategy index: `plans/question-waiting/strategy-question-waiting.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The module rule this phase must not break ("rows are written eagerly, every read re-resolves") | `backend/src/evertold/notifications/service.py:1-14` |
| Guard list + dedupe `select` to mirror | `backend/src/evertold/notifications/service.py:43` (`record_answer`) |
| The read path to make kind-aware, and why `Journal` is a second query | `backend/src/evertold/notifications/service.py:104` (`list_for`) |
| The one door for REST and sync push alike | `backend/src/evertold/prompts/service.py:617` (`compose_viewer_prompt`) |
| The Steward's composing path | `backend/src/evertold/prompts/service.py::compose_custom` |
| Prompt states | `backend/src/evertold/models/prompt.py` (`PromptState.pile / offered / snoozed / answered / skipped / template`) |
| Response shape to reshape | `backend/src/evertold/api/schemas.py:566` (`NotificationOut`) |
| The bell that renders these rows | `frontend/src/lib/components/NotificationBell.svelte` |
| Existing coverage | `backend/tests/test_notifications.py`, `backend/tests/test_me_notifications_api.py`, `backend/tests/test_viewer_asks.py` |

## Approach

An `asked` row carries `{"prompt_id": ..., "journal_id": ...}` and is written by a new
`record_question(session, prompt)` in `notifications/service.py`, called from
`compose_viewer_prompt` and `compose_custom`. Its guards mirror `record_answer`'s one for one:
no author, the author *is* the journal's writer, a fan-out child (`parent_prompt_id` set) or a
`template` row, or a row for this person and prompt already existing — each returns `None` and
writes nothing.

`list_for` splits into two queries merged by `created_at` rather than one union: the entry
branch keeps its `visible_entry_filter` composition untouched (that predicate is the app's
single security boundary and rewriting its query shape to accommodate a second kind is the
change most likely to go quietly wrong), and the prompt branch gets its own rule —
`Prompt.deleted_at IS NULL`, the prompt still in a *waiting* state, and the recipient still
being the journal's own writer. That last leg is what makes a row stop being served after a
Steward moves the journal or a grant changes, with no cleanup pass, which is the whole point of
the module's stated rule.

Because the prompt branch's condition includes "still waiting", the notification self-clears
the moment the elder answers or skips — the same shape `_nudge_context` already uses to decide
a nudge may no longer be sent.

`NotificationView` and `NotificationOut` gain nullable prompt fields and their entry fields
become nullable. The Viewer's bell already exists and a Journaler-who-also-reads
(`plans/multi-role-people/`) will see `asked` rows in it, so the bell learns to render one —
linking to `/questions`, the destination for a question, exactly as `viewer-back-to-own`
already crosses shells.

Considered and rejected: a nullable `entry_id` FK column on `notification` (a migration for
data the JSON payload already holds, and every other kind's payload is untyped for the same
reason); silently dropping non-entry rows from `list_for` (they would vanish from a
Journaler-who-also-reads' bell with no trace, which is the sloppy version of this).

## Implementation Steps

### Step 1 — The kind and the recorder

**Model:** opus — this writes into the module whose single rule is that a row is never itself
permission; a missed guard here notifies the wrong person, and the dedupe `select` uses the
same `json_extract` idiom whose subtlety `record_answer` documents.

Modify `backend/src/evertold/notifications/service.py`.

Add beside `KIND_ANSWERED` (line 29):

```python
#: Somebody in the family has asked this Journaler a question, and it is still waiting.
KIND_ASKED = "asked"

#: The prompt states an `asked` notification is still true for. Answering, skipping, snoozing
#: past it or retiring it are all "the elder has dealt with this", and `list_for` stops
#: serving the row — no cleanup pass, nothing to mark read. `snoozed` counts as waiting: the
#: elder pushed it back, they did not dismiss it.
_WAITING_STATES = (PromptState.pile, PromptState.offered, PromptState.snoozed)
```

Extend the model import to `from evertold.models import Entry, Journal, Notification, Prompt, PromptState, utcnow`.

Add after `record_answer` (line 101):

```python
def record_question(session: Session, prompt: Prompt) -> Notification | None:
    """Note that somebody has asked this journal's writer a question.

    The mirror image of `record_answer`, and guarded the same way. Returns None (and writes
    nothing) when:

    * the prompt has no author (a reservoir draw — nobody asked, the app offered);
    * the author *is* the journal's own Journaler (they wrote their own question);
    * the prompt is a fan-out `template` parent or one of its children (`parent_prompt_id`
      set) — a Steward expanding a collection is one deliberate act, and six rows for it is
      noise an elder cannot act on six ways;
    * a row for this journaler and this prompt already exists.

    Unlike `record_answer`, the *recipient* is the journal's writer rather than the prompt's
    author. Everything else — eager write, re-resolution at read time, commit — is identical.
    """
    if prompt.author_person_id is None or prompt.parent_prompt_id is not None:
        return None
    if prompt.state is PromptState.template:
        return None
    journal = session.get(Journal, prompt.journal_id)
    if journal is None or prompt.author_person_id == journal.journaler_person_id:
        return None

    existing = session.execute(
        sa.select(Notification.id).where(
            Notification.person_id == journal.journaler_person_id,
            Notification.kind == KIND_ASKED,
            sa.func.json_extract(Notification.payload, "$.prompt_id") == prompt.id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return None

    notification = Notification(
        person_id=journal.journaler_person_id,
        kind=KIND_ASKED,
        payload={"prompt_id": prompt.id, "journal_id": prompt.journal_id},
    )
    session.add(notification)
    session.commit()
    logger.info(
        "Notified %s that %s asked question %s",
        journal.journaler_person_id,
        prompt.author_person_id,
        prompt.id,
    )
    return notification
```

The email counterpart is deliberately absent here; `plans/question-waiting/question-waiting-phase-02.md`
adds the `enqueue_asked` call at the end of this function, mirroring `record_answer`'s
`enqueue_answered`.

### Step 2 — Kind-aware reads

**Model:** opus — `list_for` is a permission decision expressed as a query; the second-query
idiom for `Journal` exists because SQLAlchemy auto-correlates the predicate's internal
references, and that footgun is one edit away in this function.

Modify `backend/src/evertold/notifications/service.py`.

Replace `NotificationView` (lines 32-40) with:

```python
@dataclass(frozen=True)
class NotificationView:
    """One notification, joined to whatever it points at — after that thing's own re-check.

    Exactly one of the two groups below is populated, decided by `notification.kind`. They are
    optional rather than two classes because `list_for` returns one ordered stream and the
    bell renders one list; a union would push the branch out to every caller.
    """

    notification: Notification
    journal_id: str
    journaler_display_name: str
    #: `answered` rows only.
    entry_id: str | None = None
    entry_title: str | None = None
    #: `asked` rows only.
    prompt_id: str | None = None
    prompt_text: str | None = None
    asker_display_name: str | None = None
```

Replace `list_for` (lines 104-148) with a dispatcher plus two private builders:

```python
def list_for(
    session: Session, person_id: str, *, unread_only: bool = False
) -> list[NotificationView]:
    """This person's notifications, newest first — **only** those still true.

    Two kinds, two re-checks, one rule: a row is a record that something happened, never
    permission to see it.

    * `answered` rows re-resolve through `visible_entry_filter`, so a revoked grant, a
      narrowed audience or a trashed answer makes the row stop matching.
    * `asked` rows re-resolve through the prompt: still live, still waiting, and this person
      still the journal's writer. Answering or skipping the question therefore clears the
      notification with nothing to mark and nothing to clean up.

    Merged in Python rather than as a SQL union: the two branches have genuinely different
    joins, and `visible_entry_filter`'s subqueries reference `Journal` internally — adding it
    to a combined query's FROM makes SQLAlchemy auto-correlate them to the outer copy and
    silently break the audience-membership leg. That is the same trap the two builders below
    each sidestep by resolving `Journal` separately.
    """
    views = [
        *_answered_views(session, person_id, unread_only=unread_only),
        *_asked_views(session, person_id, unread_only=unread_only),
    ]
    views.sort(
        key=lambda view: (view.notification.created_at, view.notification.id), reverse=True
    )
    return views


def _answered_views(
    session: Session, person_id: str, *, unread_only: bool
) -> list[NotificationView]:
    query = (
        sa.select(Notification, Entry)
        .join(Entry, Entry.id == sa.func.json_extract(Notification.payload, "$.entry_id"))
        .where(
            Notification.person_id == person_id,
            Notification.kind == KIND_ANSWERED,
            visible_entry_filter(person_id),
        )
    )
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    rows = session.execute(query).all()
    if not rows:
        return []

    journals = {
        journal.id: journal
        for journal in session.execute(
            sa.select(Journal).where(Journal.id.in_({entry.journal_id for _, entry in rows}))
        ).scalars()
    }
    return [
        NotificationView(
            notification=notification,
            journal_id=entry.journal_id,
            journaler_display_name=journals[entry.journal_id].journaler_display_name,
            entry_id=entry.id,
            entry_title=entry.title,
        )
        for notification, entry in rows
    ]


def _asked_views(
    session: Session, person_id: str, *, unread_only: bool
) -> list[NotificationView]:
    """Questions still waiting for this person, whose journal it still is.

    The `journaler_person_id == person_id` leg is the permission check: it is what makes the
    row stop being served if this person stops being the journal's writer, without anything
    having to remember to delete it.
    """
    query = (
        sa.select(Notification, Prompt, Journal)
        .join(Prompt, Prompt.id == sa.func.json_extract(Notification.payload, "$.prompt_id"))
        .join(Journal, Journal.id == Prompt.journal_id)
        .where(
            Notification.person_id == person_id,
            Notification.kind == KIND_ASKED,
            Journal.journaler_person_id == person_id,
            Prompt.deleted_at.is_(None),
            Prompt.state.in_(_WAITING_STATES),
        )
    )
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    return [
        NotificationView(
            notification=notification,
            journal_id=journal.id,
            journaler_display_name=journal.journaler_display_name,
            prompt_id=prompt.id,
            prompt_text=prompt.rendered_text,
            # `Prompt.author` is a `selectin`-batched viewonly relationship, so this costs no
            # extra query per row.
            asker_display_name=prompt.author_display_name,
        )
        for notification, prompt, journal in session.execute(query).all()
    ]
```

Unlike `_answered_views`, this branch *can* join `Journal` into its main query: nothing here
composes `visible_entry_filter`, so there are no correlated subqueries for SQLAlchemy to
re-point at the outer copy. Do not "tidy" `_answered_views` to match — that one's second query
is load-bearing.

`unread_count`, `mark_read` and `mark_all_read` need no change: they are already stated over
`list_for`, and `mark_all_read`'s docstring reason ("they cannot have seen one the visibility
rule is withholding") holds identically for the new kind.

### Step 3 — Call it from the composing paths

**Model:** sonnet — two one-line calls, but read the note about *where* they go.

Modify `backend/src/evertold/prompts/service.py`.

Add `from evertold.notifications import service as notifications` to the imports — check for a
circular import first: `notifications/service.py` imports from `journals.visibility`, `models`
and (after phase 2) `mail.producers`, none of which import `prompts.service`, so this is safe.
If ruff or the import graph disagrees, do the import inside the two functions instead and say
why in a comment.

1. In `compose_viewer_prompt`, after `session.commit()` and the `logger.info` (line 680), add:

```python
    # After the commit, not before: the notification is a record that the question exists, and
    # a row pointing at a prompt that rolled back would be a row `list_for` can never resolve.
    notifications.record_question(session, prompt)
```

2. In `compose_custom`, at the same position — after its commit and log. `compose_custom` is
   the Steward's path (`author_person_id` is the Steward, `person_id` is the journaler), and
   `record_question`'s "author is the journal's writer" guard is what keeps a Journaler
   composing their own question silent.

3. Do **not** add it to `compose_fanout`. `record_question` already refuses a child via
   `parent_prompt_id`, but the absence of the call is the primary statement; the guard is the
   backstop.

### Step 4 — Response schema

**Model:** sonnet — a breaking nullability change on an existing response; `npm run check`
and `test_me_notifications_api.py` are the verifiers.

Modify `backend/src/evertold/api/schemas.py`, `NotificationOut` (line 566):

```python
class NotificationOut(BaseModel):
    """One notification, already joined to whatever it points at (and already re-checked).

    Carries the answer's title and the Journaler's name, or the question's text and who asked
    it, so the bell reads as a sentence — "Mary answered your question", "Ruth asked you
    something" — without a second request while a menu is already open.

    The entry fields are nullable because an `asked` notification points at a *prompt*: a
    question has no entry, which is the whole reason it needs telling.
    """

    id: str
    kind: str
    journal_id: str
    journaler_display_name: str
    created_at: datetime
    read_at: datetime | None
    #: `answered` rows only.
    entry_id: str | None = None
    entry_title: str | None = None
    #: Set on both kinds: the question that was answered, or the question that was asked.
    prompt_id: str | None = None
    #: `asked` rows only.
    prompt_text: str | None = None
    asker_display_name: str | None = None

    @classmethod
    def from_view(cls, view: "NotificationView") -> "NotificationOut":
        payload = view.notification.payload
        return cls(
            id=view.notification.id,
            kind=view.notification.kind,
            journal_id=view.journal_id,
            journaler_display_name=view.journaler_display_name,
            created_at=view.notification.created_at,
            read_at=view.notification.read_at,
            entry_id=view.entry_id,
            entry_title=view.entry_title,
            prompt_id=view.prompt_id or payload.get("prompt_id"),
            prompt_text=view.prompt_text,
            asker_display_name=view.asker_display_name,
        )
```

### Step 5 — The bell renders an asked row

**Model:** sonnet — one branch in an existing component, plus a nullability fix the type
checker will otherwise reject.

1. `frontend/src/lib/api/notifications.ts` — update the `Notification` interface to match:

```ts
export interface Notification {
	id: string;
	kind: string;
	journal_id: string;
	journaler_display_name: string;
	created_at: string;
	read_at: string | null;
	/** `answered` rows only — a question has no entry, which is why it needs telling. */
	entry_id: string | null;
	entry_title: string | null;
	prompt_id: string | null;
	/** `asked` rows only. */
	prompt_text: string | null;
	asker_display_name: string | null;
}
```

2. `frontend/src/lib/strings.ts`, inside `viewer:` (beside `bellAnswered`, line 369):

```ts
		bellAsked: (name: string) => `${name} asked you a question`,
```

3. `frontend/src/lib/components/NotificationBell.svelte` — replace the `<li>` body with a
   branch on `item.entry_id`:

```svelte
					<li>
						{#if item.entry_id}
							<a
								class="flex min-h-touch-lg w-full flex-col justify-center rounded-2xl border border-neutral-300 p-4"
								href={resolve('/(viewer)/read/[id]', { id: item.entry_id })}
								onclick={() => openAnswer(item.id)}
								data-testid="bell-item"
							>
								<span class="text-lg">
									{strings.viewer.bellAnswered(item.journaler_display_name)}
								</span>
								{#if item.entry_title}
									<span class="mt-1 text-neutral-700">{item.entry_title}</span>
								{/if}
							</a>
						{:else}
							<!-- An `asked` row. It belongs to somebody who *writes* this journal, so it
								 only ever appears here for a Journaler who also reads (see
								 `plans/multi-role-people/`). `/questions` lives in the other shell —
								 crossing is legitimate and already established by `viewer-back-to-own`. -->
							<a
								class="flex min-h-touch-lg w-full flex-col justify-center rounded-2xl border border-neutral-300 p-4"
								href={resolve('/questions')}
								onclick={() => openAnswer(item.id)}
								data-testid="bell-item"
							>
								<span class="text-lg">
									{strings.viewer.bellAsked(item.asker_display_name ?? '')}
								</span>
								{#if item.prompt_text}
									<span class="mt-1 text-neutral-700">{item.prompt_text}</span>
								{/if}
							</a>
						{/if}
					</li>
```

### Step 6 — Tests

**Model:** haiku — every case, its setup and its expectation is enumerated below; the backend
module is a straight transcription against existing factories.

Create `backend/tests/test_notifications_asked.py`; extend
`backend/tests/test_notifications.py` with the merge/order cases and
`frontend/src/lib/components/` (or the existing bell test module) with the render cases.

## Tests

Backend fixtures: `backend/tests/conftest.py`; factories from `backend/tests/factories.py`
(`make_person`, `make_journal`, `make_grant`, `make_prompt`, `make_entry`).

| Test name | Setup | Expected result |
|---|---|---|
| `test_viewer_question_notifies_the_journaler` | Viewer V granted on journal A; `compose_question(V, A, text=...)` | One `Notification`, `kind == "asked"`, `person_id` is A's journaler, payload `prompt_id` matches |
| `test_journaler_asking_themself_notifies_nobody` | Journaler composes into their own pile | No row |
| `test_steward_composed_question_notifies` | `compose_custom` with `author_person_id` = the Steward | One `asked` row for the journaler |
| `test_reservoir_draw_notifies_nobody` | A prompt with `author_person_id is None` | No row |
| `test_fanout_children_notify_nobody` | `compose_fanout` producing 3 children | No `asked` rows |
| `test_asked_is_deduped_per_prompt` | `record_question` called twice on the same prompt | Exactly one row |
| `test_asked_appears_in_list_for_the_journaler` | As the first case | `GET /api/notifications` as the journaler returns one row with `kind == "asked"`, `prompt_text`, `asker_display_name`, and `entry_id is None` |
| `test_asked_disappears_once_answered` | Question asked, then answered (prompt → `answered`) | `list_for` returns nothing; the `Notification` row still exists |
| `test_asked_disappears_once_skipped` | Prompt → `skipped` | Not served |
| `test_asked_disappears_once_retired` | Prompt soft-deleted (`deleted_at` set) | Not served |
| `test_asked_survives_a_snooze` | Prompt → `snoozed` | **Still** served — the elder pushed it back, they did not dismiss it |
| `test_asked_is_not_served_to_a_non_journaler` | The `Notification` row exists but the journal's `journaler_person_id` is somebody else | Not served — the permission leg |
| `test_asked_never_leaks_to_the_asker` | `GET /api/notifications` as the Viewer who asked | Empty |
| `test_unread_count_includes_asked` | One unanswered `asked` row | `unread_count == 1`; answering the prompt drops it to 0 |
| `test_mark_all_read_covers_both_kinds` | One `answered` and one `asked`, both unread | Returns 2; both `read_at` set |
| `test_both_kinds_merge_newest_first` | An `answered` row created after an `asked` row | `list_for` returns the answered one first |
| `test_answered_notifications_unchanged` (existing `test_notifications.py`) | — | Every case still passes: same visibility rule, same ordering, same `entry_id`/`entry_title` |
| `bell renders an answered row as a link to the entry` (vitest) | `listNotifications` resolves one `answered` row | `bell-item` href is `/read/<id>` |
| `bell renders an asked row as a link to questions` (vitest) | One `asked` row with `asker_display_name: 'Ruth'` | `bell-item` href is `/questions`; the text names Ruth and quotes the question |
| `bell shows a count across both kinds` (vitest) | One of each, both unread | `bell-count` reads `2` |

## Verification

```powershell
cd backend; uv run pytest tests/test_notifications_asked.py tests/test_notifications.py -x -q
cd backend; uv run pytest tests/test_me_notifications_api.py tests/test_viewer_asks.py tests/test_prompt_api.py tests/test_sync_viewer_prompts.py tests/test_visibility.py -q
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test e2e/viewer-family-loop.spec.ts e2e/viewer-no-leak.spec.ts
```

`test_sync_viewer_prompts.py` is in the list because step 3's hook sits inside
`compose_viewer_prompt`, which the sync push path's `create` op also goes through — a question
asked offline and replayed must notify exactly once, not zero times and not twice.
