# Plan: A Question Is Waiting — Phase 2: The `asked` email

## Notes for future plans (from phase 1)

- Phase 1 landed with a few line numbers shifted from what's cited above: `record_answer`'s
  `enqueue_answered(...)` call is now at `notifications/service.py:119` (not 97-101), and
  `record_question` runs from line 123 to its final `return notification` at line 170 — add
  `enqueue_asked(...)` right before that final `return`, mirroring `record_answer`'s placement
  right before its own `return notification`. Re-check line numbers against the file rather
  than trusting the table above; only this one entry is known stale.
- `notifications/service.py` already defines `_WAITING_STATES = (PromptState.pile,
  PromptState.offered, PromptState.snoozed)` at module scope (used by `_asked_views`'s
  read-time re-check). If this phase's send-time suppression needs "is the question still
  waiting" (mirroring `_nudge_context`'s "only while still on offer"), reuse this constant
  rather than redefining the state tuple in `mail/context.py`.
- `NotificationView` and `NotificationOut` already carry `prompt_text` and
  `asker_display_name` for `asked` rows — the email template can source its copy from the
  same fields the bell uses rather than re-deriving them.

## Phase Context

Phase 2 of 3. Phase 1 records an `asked` notification and serves it, but only in the app. A
Journaler who does not open the app that week still never learns a question is waiting — which
is the half of the loop `docs/FUTURE-IDEAS.md` item 3 actually cares about, because the elder
who most needs telling is the one who does not open the app.

This phase adds a fourth email kind, `asked`, with its own `person.notify_asked` toggle. Not a
widening of `nudge`: that toggle means "your scheduled question is ready", and unsubscribing
from the cadence robot must not silently mute a granddaughter.

Run this after `question-waiting-phase-01.md` is complete and all its tests pass.
Strategy index: `plans/question-waiting/strategy-question-waiting.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Additive boolean-with-server-default migration; the reasoning for defaulting **true** | `backend/alembic/versions/b8e2f5a71c04_add_person_notify_prefs.py` |
| Current alembic head to chain from | `b8e2f5a71c04` — **unless** `plans/multi-role-people/` phase 1 has landed, in which case chain from its `add_person_default_surface` revision. Check with `uv run alembic heads`. |
| Single source of truth for kind → column | `backend/src/evertold/mail/prefs.py:26` (`TOGGLE_BY_KIND`) |
| Producer shape: dedupe key, "optimisation, not the gate" | `backend/src/evertold/mail/producers.py:26` (`enqueue_nudge`) |
| Send-time suppression modelled on "only while still on offer" | `backend/src/evertold/mail/context.py:67` (`_nudge_context`) |
| The three render registries a kind must appear in | `backend/src/evertold/mail/render.py:62-81` |
| Template pair to model | `backend/src/evertold/mail/templates/nudge.{html,txt}.j2` |
| Deep-link builders | `backend/src/evertold/mail/links.py` |
| Where `record_answer` calls its producer (the position `record_question` copies) | `backend/src/evertold/notifications/service.py:97-101` |
| Every prefs surface that must gain `asked` | `api/schemas.py` lines 110/118/152/253/543-ish, `api/unsubscribe.py:44`, `frontend/src/lib/api/prefs.ts`, `frontend/src/lib/api/admin.ts`, `frontend/src/lib/components/SettingsSheet.svelte:72`, `frontend/src/routes/admin/people/[id]/+page.svelte:145` |
| Test fixtures for mail | `backend/tests/conftest.py::mailbox` (request it *before* `db_session`) |
| Existing mail coverage to model | `backend/tests/test_mail_producers.py`, `test_mail_context.py`, `test_mail_render.py`, `test_mail_prefs.py` |

## Approach

`TOGGLE_BY_KIND` is the single source of truth for kind → column, and `all_preferences` and
`may_send` both read it — so adding one entry propagates the toggle through `AdminPersonOut`
(via `**all_preferences(person)`), `may_send`, and the unsubscribe route's flip, with no
per-site edits. What does *not* propagate is the explicit field lists: the four Pydantic prefs
schemas and the `unsubscribe.py` `Literal` each name the three kinds by hand, and so do the two
frontend surfaces. Those are the six mechanical edits in step 5.

The default is **true**, for the reason `b8e2f5a71c04`'s docstring already gives: `person.email`
is null for nearly everybody, so a default-on toggle changes nothing until an address exists,
while default-off makes "the Steward added her address and nothing happened" the common case.

`_asked_context` suppresses at send time on exactly the conditions `list_for`'s prompt branch
reads at read time — still live, still waiting, and the recipient still the journal's writer.
That symmetry is deliberate: an elder who answers a question at 9:01 must not receive mail at
9:05 telling them one is waiting, and `mail/context.py`'s module docstring already states this
is where that decision belongs.

The action URL reuses the write-with-a-question route. `links.nudge_url` already builds
`/write?prompt=<id>`, which is exactly "answer this question", so the builder is renamed to
`answer_url` and `nudge_url` delegates to it — one URL shape, not two that can drift.

Considered and rejected: reusing `KIND_NUDGE`'s templates with an `is_from_family` flag (two
promises in one message; the subject line alone cannot serve both); sending immediately rather
than through the queue (the queue is what makes a send retryable, dedupable and visible in
`/admin/email`).

## Implementation Steps

### Step 1 — Migration and column

**Model:** opus — SQLite `ADD COLUMN NOT NULL` requires a server default, `test_migrations.py`
compares model metadata against the migration, and the head to chain from depends on whether
another feature has landed first.

1. Run `uv run alembic heads` and chain from whatever it reports.
2. Create `backend/alembic/versions/<rev>_add_person_notify_asked.py`:

```python
"""add person notify asked

A fourth per-kind email toggle: "somebody asked you a question".

Default true, for the same reason the other three are: `person.email` is null for nearly
everybody, so a default-on toggle changes nothing until an address exists, while default-off
would make "the Steward added her address and nothing happened" the common case.

Deliberately its own toggle rather than a widening of `notify_nudges`. That one means "your
scheduled question is ready" — the app's own cadence robot. Folding a family member's question
into it would mean unsubscribing from the robot silently mutes a granddaughter, which is the
opposite of what an elder means when they turn the schedule off.

Revision ID: <rev>
Revises: <current head>
Create Date: <generated>

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "<rev>"
down_revision: str | Sequence[str] | None = "<current head>"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "person", sa.Column("notify_asked", sa.Boolean(), nullable=False, server_default=sa.true())
    )


def downgrade() -> None:
    op.drop_column("person", "notify_asked")
```

3. `backend/src/evertold/models/people.py` — add after `notify_answers` (line 43):

```python
    notify_asked: Mapped[bool] = mapped_column(
        nullable=False, default=True, server_default=sa.true()
    )
```

### Step 2 — Register the kind

**Model:** sonnet — four small registry entries plus one link-builder refactor; every one is
named below and `test_mail_render.py` covers the registries.

1. `backend/src/evertold/mail/prefs.py`, `TOGGLE_BY_KIND` (line 26) — add:

```python
    "asked": "notify_asked",
```

and update `all_preferences`' docstring to name the fourth key.

2. `backend/src/evertold/mail/links.py` — replace `nudge_url` with:

```python
def answer_url(prompt_id: str) -> str:
    """Straight into the answer editor with the question already loaded.

    `/write?prompt=<id>` is the route the SPA already reads (see the journaler write page).
    A signed-out device lands on the claim-refresh page instead.
    """
    return f"{_base()}/write?prompt={quote(prompt_id, safe='')}"


def nudge_url(prompt_id: str) -> str:
    """The cadence nudge's destination — the same editor `answer_url` opens.

    Kept as its own name because `render.py`'s `_ACTION_URLS` is keyed by kind and reads
    better that way; delegating rather than duplicating so the two can never drift.
    """
    return answer_url(prompt_id)
```

3. `backend/src/evertold/mail/copy.py` — add after the `ANSWERED_*` block (line 49):

```python
def asked_subject(asker: str) -> str:
    return f"{asker} has a question for you"


ASKED_BODY = "{asker} would love to hear about this."
ASKED_ACTION = "Answer this question"
ASKED_CLOSING = "There's no rush, and there's no wrong answer."
```

4. `backend/src/evertold/mail/render.py` — add `KIND_ASKED = "asked"` beside the other three
   (line 39) and one entry in each of the three registries:

```python
    KIND_ASKED: lambda c: links.answer_url(c["prompt_id"]),      # _ACTION_URLS
    KIND_ASKED: lambda c: copy.ASKED_ACTION,                     # _ACTION_TEXTS
    KIND_ASKED: lambda c: copy.asked_subject(c["asker"]),        # _SUBJECTS
```

### Step 3 — Templates

**Model:** haiku — a template pair transcribed from `nudge.{html,txt}.j2` with the copy
constants from step 2; `test_mail_render.py` renders both.

Create `backend/src/evertold/mail/templates/asked.txt.j2`:

```jinja
{% extends "base.txt.j2" %}
{% block body %}
{{ copy.nudge_greeting(display_name) }}

{{ copy.ASKED_BODY.format(asker=asker) }}

{{ question }}

{{ copy.ASKED_CLOSING }}
{% endblock %}
```

and `backend/src/evertold/mail/templates/asked.html.j2`:

```jinja
{% extends "base.html.j2" %}
{% block preheader %}{{ copy.ASKED_BODY.format(asker=asker) }}{% endblock %}
{% block body %}
<p>{{ copy.nudge_greeting(display_name) }}</p>
<p>{{ copy.ASKED_BODY.format(asker=asker) }}</p>
<blockquote style="margin:24px 0; padding:0 0 0 16px; border-left:4px solid #d6d3d1; font-size:21px;">{{ question }}</blockquote>
<p>{{ copy.ASKED_CLOSING }}</p>
{% endblock %}
```

`copy.nudge_greeting` is reused deliberately — "Hello Mary," is the same greeting whoever is
writing, and a second identical function is a second thing to keep in step.

### Step 4 — Producer and context builder

**Model:** opus — the send-time suppression is a correctness boundary (an elder who has
already answered must not be told a question is waiting), and the `dedupe_key` is what makes
"one email per question" a database fact rather than a caller's intention.

1. `backend/src/evertold/mail/producers.py` — add after `enqueue_answered` (line 71):

```python
def enqueue_asked(session: Session, *, prompt: Prompt, journal: Journal) -> EmailJob | None:
    """ "Ruth has a question for you." Sent to the journal's writer, once per question, ever.

    The `dedupe_key` is the prompt id alone, the same shape `enqueue_nudge` uses and for the
    same reason: a prompt belongs to exactly one journal and therefore to exactly one
    Journaler, so a person id would be redundant. The UNIQUE index on `email_job.dedupe_key`
    is what makes "one email per question" a database fact.

    Prefixed `asked:` rather than reusing `nudge:`: the same prompt can legitimately produce
    both — a family question that later gets offered by the cadence — and they are two
    different things to say.
    """
    person = session.get(Person, journal.journaler_person_id)
    if person is None or not may_send(person, KIND_ASKED):
        # Same optimisation-not-gate rule as `enqueue_nudge`: `worker.build_message` re-checks
        # `may_send` at send time and that check is the authoritative one.
        return None
    return queue.enqueue(
        session,
        person_id=person.id,
        kind=KIND_ASKED,
        payload={"prompt_id": prompt.id, "journal_id": journal.id},
        dedupe_key=f"asked:{prompt.id}",
    )
```

Add `KIND_ASKED` to the `from evertold.mail.render import ...` line.

2. `backend/src/evertold/notifications/service.py` — at the end of `record_question` (added in
   phase 1), directly before `return notification`:

```python
    # The email counterpart of the row just written, in the same position and on the same
    # terms as `record_answer`'s: enqueue only, unconditional, deduped per prompt, and
    # re-checked by `mail/context.py::_asked_context` before it is ever sent.
    enqueue_asked(session, prompt=prompt, journal=journal)
```

with `enqueue_asked` added to the existing `from evertold.mail.producers import ...` line.

3. `backend/src/evertold/mail/context.py` — add after `_answered_context` (line 154):

```python
def _asked_context(session: Session, job: EmailJob, person: Person) -> dict[str, Any] | None:
    """ "Ruth has a question for you" — only while the question is still waiting.

    The mirror of `_nudge_context`'s rule, and of `notifications/service.py::_asked_views`'
    read-time check: a question the elder has already answered, skipped or retired must not
    produce mail telling them one is waiting. Telling somebody about work they have already
    done is worse than silence.

    `prompt.journal_id`, not `payload["journal_id"]`: the payload's copy is there for a human
    reading the queue, the row is what decides — the same rule `_nudge_context` states.
    """
    prompt = session.get(Prompt, job.payload["prompt_id"])
    if prompt is None or prompt.deleted_at is not None:
        return None
    if prompt.state not in (PromptState.pile, PromptState.offered, PromptState.snoozed):
        return None
    journal = session.get(Journal, prompt.journal_id)
    if journal is None or person.id != journal.journaler_person_id:
        # This mail is only ever for the journal's own writer.
        return None
    asker = session.get(Person, prompt.author_person_id) if prompt.author_person_id else None
    if asker is None:
        # A question with no author is a reservoir draw; nothing to attribute and nobody
        # waiting on an answer. Suppress rather than send an unattributed message.
        return None

    context = _footer_context(session, job, person)
    context.update(
        {
            "asker": asker.display_name,
            "question": prompt.rendered_text,
            "prompt_id": prompt.id,
        }
    )
    return context
```

Register it in `_BUILDERS` (line 218): `KIND_ASKED: _asked_context,`, and add `KIND_ASKED` to
the `from evertold.mail.render import (...)` block.

`PromptState` and `Prompt` are already imported in this module.

### Step 5 — Every prefs surface

**Model:** haiku — six mechanical edits, each naming an existing three-item list to make four.
`test_mail_prefs.py` and `npm run check` are the verifiers.

1. `backend/src/evertold/api/schemas.py` — add `asked: bool` to `NotificationPrefsOut`
   (line ~110) and `AdminPersonOut` (line ~152); add `asked: bool | None = None` to
   `NotificationPrefsPatch` (line ~118) and `AdminContactPatch` (line ~253).
2. `backend/src/evertold/api/unsubscribe.py:44` — widen the `Literal` to
   `Literal["nudge", "digest", "answered", "asked", "all"]`.
3. `frontend/src/lib/api/prefs.ts` — add `asked: boolean;` to `NotificationPrefs` and `'asked'`
   to the `Pick<...>` union on line 17.
4. `frontend/src/lib/api/admin.ts` — add `asked: boolean;` to `AdminPerson`.
5. `frontend/src/lib/strings.ts` — add to `admin:` and to whichever object
   `SettingsSheet.svelte` reads its toggle labels from:

```ts
		notifyAsked: 'When someone asks me a question',
```

6. `frontend/src/lib/components/SettingsSheet.svelte:72` — widen the `toggleNotify` kind union
   to include `'asked'` and add the fourth checkbox beside the existing three (line ~238),
   following that block's exact markup.
7. `frontend/src/routes/admin/people/[id]/+page.svelte:145` — widen `toggleNotify`'s union and
   add the fourth checkbox after `person-notify-answered`, `data-testid="person-notify-asked"`.

### Step 6 — Tests

**Model:** haiku — every case, its setup and its expectation is in the table below.

Create `backend/tests/test_mail_asked.py`; extend `backend/tests/test_mail_prefs.py`,
`test_mail_render.py` and `test_unsubscribe_api.py` with the fourth-kind cases.

## Tests

Backend fixtures: `backend/tests/conftest.py` — request `mailbox` **before** `db_session` in
each test's parameter list, or `enqueue` is a no-op and the test passes by asserting nothing.

| Test name | Setup | Expected result |
|---|---|---|
| `test_asking_queues_one_email` | Journaler with an address, Viewer asks a question | Exactly one `EmailJob`, `kind == "asked"`, `dedupe_key == f"asked:{prompt.id}"` |
| `test_asking_twice_queues_one_email` | `record_question` twice on the same prompt | Still one job |
| `test_asked_and_nudge_coexist_for_one_prompt` | A family question that is later offered by the cadence | Two jobs, `asked:<id>` and `nudge:<id>`, neither suppressing the other |
| `test_no_email_without_an_address` | Journaler with `email is None` | No job; the in-app notification row still written |
| `test_no_email_when_the_toggle_is_off` | `notify_asked = False` | No job |
| `test_toggle_defaults_true` | Fresh `Person` | `notify_asked is True`; `all_preferences` has four keys |
| `test_context_suppresses_an_answered_question` | Job queued, then the prompt → `answered` | `build_context` returns `None`; the worker records no failure |
| `test_context_suppresses_a_skipped_question` | Prompt → `skipped` | `None` |
| `test_context_suppresses_a_retired_question` | Prompt soft-deleted | `None` |
| `test_context_survives_a_snooze` | Prompt → `snoozed` | Context built — the elder pushed it back, they did not dismiss it |
| `test_context_suppresses_for_a_non_journaler_recipient` | Job's person is not the journal's writer | `None` |
| `test_context_suppresses_an_unattributed_question` | `author_person_id is None` | `None` |
| `test_rendered_email_names_the_asker_and_quotes_the_question` | Ruth asks "What was the wedding like?" | Subject is "Ruth has a question for you"; both parts contain the question text; the HTML part escapes it |
| `test_action_url_opens_the_editor` | — | `action_url` is `<base>/write?prompt=<id>` |
| `test_unsubscribe_asked_flips_only_that_toggle` | Person with all four on | `?kind=asked` → `notify_asked` False, the other three unchanged |
| `test_unsubscribe_all_covers_asked` | — | All four False |
| `test_admin_person_out_carries_asked` | — | `GET /api/admin/people` rows have `asked: true` |
| `test_admin_contact_patch_sets_asked` | — | `PATCH .../contact {"asked": false}` → persisted, other toggles untouched |
| `test_me_notifications_patch_sets_asked` | — | `PATCH /api/me/notifications {"asked": false}` → persisted |
| `test_migration_matches_metadata` (existing) | — | Passes after the new column |
| `settings sheet toggles the asked preference` (vitest) | `SettingsSheet` with prefs loaded | Ticking the fourth checkbox PATCHes `{asked: false}` |

## Verification

```powershell
cd backend; uv run alembic upgrade head
cd backend; uv run alembic downgrade -1; uv run alembic upgrade head
cd backend; uv run pytest tests/test_mail_asked.py tests/test_migrations.py -x -q
cd backend; uv run pytest tests/test_mail_prefs.py tests/test_mail_render.py tests/test_mail_context.py tests/test_mail_producers.py tests/test_mail_worker.py tests/test_unsubscribe_api.py tests/test_me_notifications_api.py tests/test_admin_api.py -q
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test e2e/email-digest.spec.ts e2e/question-waiting.spec.ts
```

Also update `README.md`'s notification-kinds list and `.env.example` if it enumerates the email
kinds — **Model:** haiku for that edit.
