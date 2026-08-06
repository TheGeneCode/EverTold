## Notes for future plans (from phase 3)

- **`ensure_unsubscribe_token` is race-safe** (`mail/prefs.py`) — it mints via a conditional
  `UPDATE ... WHERE unsubscribe_token IS NULL`, not a read-then-write, so two concurrent callers
  for the same person (a nudge job and an answered job landing in the same tick, say) are
  guaranteed to agree on one persisted token. No extra locking needed at the call site.
- **`may_send(person, kind)` only enforces a toggle for kinds registered in `TOGGLE_BY_KIND`**
  (`nudge`/`digest`/`answered`). Any other kind — including a typo — is treated as always-sendable,
  the same as `link`. If this phase (or a later one) adds a new per-person-toggleable email kind,
  it must be added to `TOGGLE_BY_KIND` explicitly or its toggle will be silently ignored.
- **Build `unsubscribe_url` at enqueue time, not send time**: call
  `mail.prefs.ensure_unsubscribe_token` then `mail.links.unsubscribe_url(raw_token, kind)`, and put
  the finished URL string in the job payload under `unsubscribe_url` — `build_message` reads it
  straight off `job.payload`, it does not derive it.

# Plan: Email & Notifications — Phase 4: Nudges & Answered Notices

## Phase Context

Phase 4 of 7. Phases 1–3 built a queue that retries and dead-letters, templates that render, and
per-person toggles checked at send time — but nothing has ever put a job on the queue. This phase
adds the producers and the two hooks that call them: the cadence tick enqueues a Journaler nudge
when it surfaces a fresh question, and `notifications.record_answer` enqueues a Viewer's
"your question was answered" notice. It also moves render-context assembly out of the job payload
and into `mail/context.py`, so an entry that went private between enqueue and send is suppressed
by the same `visible_entry_filter` every other read path uses.

Run this after `email-notifications-phase-02.md` and `email-notifications-phase-03.md` are complete
and all their tests pass. Strategy index:
`plans/11 - email-notifications/strategy-email-notifications.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Queue + suppression semantics | `backend/src/evertold/mail/queue.py::enqueue`, `worker.py::build_message` (phases 1, 3) |
| Renderer, kinds, `RenderedEmail` | `backend/src/evertold/mail/render.py` (phase 2) |
| Deep-link builders | `backend/src/evertold/mail/links.py::nudge_url, entry_url, feed_url, unsubscribe_url` |
| Send-time gate + token | `backend/src/evertold/mail/prefs.py::may_send, ensure_unsubscribe_token` (phase 3) |
| Nudge hook site — the one place a question is newly offered | `backend/src/evertold/jobs/cadence.py::run_cadence_tick`, inside the `offer_due` branch after `service.offer_next` returns non-None |
| Answered hook site + the re-resolve rule this phase copies | `backend/src/evertold/notifications/service.py::record_answer` (its module docstring already names phase 11 as the reader of these rows) |
| The one no-leak predicate | `backend/src/evertold/journals/visibility.py::visible_entry_filter` |
| Journal timezone for the nudge's weekday | `Journal.timezone`; `evertold.mail.copy.weekday_name` (phase 2) |
| Injected-clock test style | `backend/tests/test_cadence_tick.py` |
| Visibility test patterns to mirror | `backend/tests/test_visibility.py`, `backend/tests/test_notifications.py` |
| Factories | `backend/tests/factories.py` (`make_person`, `make_journal`, `make_audience`, `make_grant`, `make_entry`, `make_prompt`, `share_entry`) |

## Approach

**A job payload carries ids, never prose.** `enqueue_nudge` stores `{"prompt_id": ..., "journal_id":
...}`; `enqueue_answered` stores `{"entry_id": ..., "prompt_id": ...}`. The words are assembled at
send time by `mail/context.py::build_context`, which re-reads every referenced row and returns
`None` when the mail should no longer go. That is the same rule `notifications/service.py` is built
on, stated in its module docstring: a row records that something happened; it is never itself
permission to deliver it. Freezing rendered prose at enqueue time would mean an entry made private
at 9:01 still being quoted in an email sent at 9:05.

This changes phase 1/2's `build_message`, which read `subject`/`text`/`html` straight out of
`job.payload`. That was always scaffolding; the seam moves one layer down and the two worker tests
that passed a pre-rendered payload get rewritten here.

**The answered notice reuses `visible_entry_filter` rather than re-deriving anything.** The
suppression check is literally "does a `select(Entry).where(Entry.id == entry_id,
visible_entry_filter(person_id))` return a row" — so a revoked grant, a narrowed audience, a
trashed entry and a draft are all handled without this module knowing they exist.

**Enqueue-time `may_send` is an optimisation, not the gate.** Producers call it to avoid writing
rows that will only be suppressed, but the authoritative check stays in `build_message`. Both must
exist; say so in a comment, because a future reader will otherwise delete one of them.

Considered and rejected: enqueuing a nudge from the APScheduler job rather than from
`run_cadence_tick` (the tick is the only place that knows a question was *newly* offered, and the
job is a thin wrapper around it); a "quiet window" delay before the answered notice (the worker's
5-minute tick already provides one, and a configurable delay is a knob nobody would tune).

## Implementation Steps

### Step 1 — Context assembly and suppression

**Model:** opus — this is the no-leak boundary. A suppression check written as a post-filter, or one
that trusts the payload instead of re-reading, leaks an entry that was made private.

Create `backend/src/evertold/mail/context.py`:

```python
"""What a queued job actually says — decided now, not when it was queued.

Every builder here re-reads the rows the job points at and may return `None`, which the worker
reads as "don't send this, and don't treat that as a failure". A job is a note that something
happened; whether it may still be delivered is this module's decision, made at send time.

That is the same rule `notifications/service.py` states for in-app rows, and it is why the
answered-notice builder composes `visible_entry_filter` rather than re-deriving visibility: a
grant revoked, an audience narrowed, an entry trashed or returned to draft each make the mail
silently stop being sendable, with nothing to clean up and no cache to invalidate.
"""


def build_context(session: Session, job: EmailJob, person: Person) -> dict[str, Any] | None:
    """Dispatch on `job.kind`. Unknown kinds raise `UnknownEmailKindError` (the worker
    dead-letters them, visibly, rather than dropping them silently)."""
```

Per-kind builders, all `-> dict[str, Any] | None`:

- `_nudge_context(session, job, person)` — loads `Prompt` by `job.payload["prompt_id"]`. Suppress
  (`None`) when: the prompt is gone; its state is no longer `offered` (they already answered it, or
  it was retired or snoozed — nudging about a question that is no longer in front of them is worse
  than silence); the journal is gone; or `person.id != journal.journaler_person_id` (a nudge is only
  ever for the journal's own writer). Otherwise returns
  `{"display_name", "question", "weekday", "action_url": nudge_url(prompt.id), "unsubscribe_url",
  "help_name", "help_tel"}`, with `weekday = copy.weekday_name(prompt.offered_at, journal.timezone)`.
  **`prompt.offered_at` must be timezone-aware here** — it comes back through `UTCDateTime`, which
  attaches UTC; assert it rather than assuming, because a naive value would silently pick the wrong
  weekday for anyone east of UTC.
- `_answered_context(session, job, person)` — the visibility gate:

```python
    entry = session.execute(
        sa.select(Entry).where(
            Entry.id == job.payload["entry_id"],
            visible_entry_filter(person.id),
        )
    ).scalar_one_or_none()
    if entry is None:
        return None
```

  Then loads the `Journal` in a **second query** — not a join. `visible_entry_filter`'s own
  subqueries reference `Journal` internally, and adding it to this query's FROM makes SQLAlchemy
  auto-correlate them to the outer copy and break the audience-membership check. This is the exact
  trap `notifications/service.py::list_for` and `prompts/service.py::list_asks` both document; copy
  the comment. Returns `{"display_name", "journaler", "question", "entry_title",
  "action_url": entry_url(entry.id), "unsubscribe_url", "help_name", "help_tel"}`. The asked
  question comes from `Prompt` by `job.payload["prompt_id"]`, falling back to an empty string if the
  prompt is gone — a missing question is not a reason to withhold the answer.
- `_link_context(session, job, person)` — reads `purpose`, `claim_url` and `journaler` straight from
  the payload (a link mail is composed by the Steward's action, has no rows to re-resolve, and must
  not be suppressed by any toggle). Returns no `unsubscribe_url`.
- `_digest_context` — raise `NotImplementedError` with a comment pointing at phase 5.

Add a module-private `_help_lines(session) -> tuple[str, str | None]` returning the Steward's
display name and `phone`, for the UX-PRINCIPLES §14 footer. Pick the **oldest** Steward by
`created_at` when there are several, so the footer does not change between mails.

### Step 2 — Rewire the worker through the context builder

**Model:** opus — the seam where suppression either works or silently does not.

Modify `backend/src/evertold/mail/worker.py::build_message`:

```python
    person = session.get(Person, job.person_id)
    if person is None or not person.email:
        return None
    if not may_send(person, job.kind):
        logger.info("Suppressing %s job %s: not permitted for %s", job.kind, job.id, person.id)
        return None
    context = build_context(session, job, person)
    if context is None:
        # The thing this job was about is no longer something this person may be told. Not a
        # failure — `run_email_tick` marks it sent and moves on.
        logger.info("Suppressing %s job %s: no longer deliverable", job.kind, job.id)
        return None
    rendered = render(job.kind, context)
```

The `List-Unsubscribe` header now reads `context.get("unsubscribe_url")` rather than the payload.

### Step 3 — Producers

**Model:** sonnet — three well-specified functions over an API that already exists, each with a
named test.

Create `backend/src/evertold/mail/producers.py`:

```python
"""The three places a message enters the queue.

Every producer is safe to call unconditionally and safe to call twice: `enqueue` is a no-op with
no transport configured, and each producer supplies a `dedupe_key` that makes a repeat a lookup
rather than a second email. Callers therefore never guard these — a guard at the call site is a
guard that gets forgotten at the next call site.
"""


def enqueue_nudge(session: Session, *, journal: Journal, prompt: Prompt) -> EmailJob | None:
    """"Mary, your Tuesday question is ready." One per offered question, ever."""
```

- Loads the journal's Journaler. Returns `None` early when `not may_send(person, "nudge")` —
  comment that this is an optimisation to avoid writing rows that will only be suppressed, and that
  `build_message` remains the authoritative check because a toggle can flip between now and the
  send.
- `dedupe_key=f"nudge:{prompt.id}"` — a prompt belongs to exactly one journal and therefore to
  exactly one Journaler, so the person id would be redundant. The UNIQUE index makes "one nudge per
  question" a database fact.
- `payload={"prompt_id": prompt.id, "journal_id": journal.id}`; `due_at` omitted (defaults to now).

```python
def enqueue_answered(session: Session, *, entry: Entry, notification: Notification) -> EmailJob | None:
    """"Mary answered your question." Sent to the asker, if they may still read it."""
```

- Recipient is `notification.person_id`; `dedupe_key=f"answered:{entry.id}:{notification.person_id}"`,
  mirroring the uniqueness `record_answer` already enforces on the in-app row.
- `payload={"entry_id": entry.id, "prompt_id": notification.payload["prompt_id"]}`.
- Deliberately does **not** check visibility — same reasoning as `record_answer`'s docstring, and
  `_answered_context` checks it at send time where the answer can still change.

```python
def enqueue_link_delivery(
    session: Session, *, person: Person, issued: IssuedLink, journaler_display_name: str
) -> EmailJob | None:
    """Mail a claim or invite link. Phase 6's admin route is the only caller."""
```

- `dedupe_key=f"link:{issued.token.id}"` — one delivery per issued link. Re-issuing mints a new
  `LinkToken`, so "re-send" naturally produces a new key and a new mail, while a double-clicked
  button does not.
- `payload={"purpose": issued.token.purpose.value, "claim_url": issued.url, "journaler":
  journaler_display_name}`. This is the one payload that carries prose, and Step 1's
  `_link_context` explains why: there is nothing to re-resolve, and the raw token exists only here.
- No `may_send` check: link mail is transactional (`TOGGLE_BY_KIND` has no entry for `"link"`).

### Step 4 — Hook the cadence tick

**Model:** opus — this runs inside the per-journal `try` in a background sweep; a mistake either
kills a journal's question or silently sends none of the mail.

Modify `backend/src/evertold/jobs/cadence.py::run_cadence_tick`. Inside the existing
`if offer_due(...)` branch, after `offered = service.offer_next(...)` returns non-`None`:

```python
                    if offered is not None:
                        offered_count += 1
                        logger.info("Cadence offered prompt %s for journal %s", offered.id, journal.id)
                        # Enqueue only — the send happens on the email worker's own tick. The
                        # nudge sits INSIDE this journal's try/except deliberately: a queue
                        # failure must roll back with the rest of this journal's work and let
                        # the sweep carry on, exactly as an offer failure does.
                        enqueue_nudge(session, journal=journal, prompt=offered)
```

Two things the docstring must gain: the tick now has an email side effect, and it stays idempotent
because `dedupe_key` is per prompt — a repeated tick that finds the same offered question at step 2
never reaches this line anyway, and would be a no-op if it did.

### Step 5 — Hook the answered notice

**Model:** sonnet — a three-line addition at an obvious site, covered by named tests.

Modify `backend/src/evertold/notifications/service.py::record_answer`. After
`session.commit()` and the existing `logger.info`, before `return notification`:

```python
    # The email counterpart of the row just written. Enqueue only, and unconditional: the
    # producer no-ops without a transport, dedupes per (entry, person), and the visibility
    # re-check that makes this row safe to *read* is applied again before it is *sent*.
    enqueue_answered(session, entry=entry, notification=notification)
```

Import at module level. Extend the module docstring's existing "Email delivery (phase 11) will read
these same rows" sentence to say it now does, and name `mail/context.py` as where the send-time
visibility re-check lives.

### Step 6 — Register the new kinds end to end

**Model:** haiku — mechanical wiring across three known files.

- `backend/src/evertold/mail/render.py`: confirm `KIND_NUDGE`, `KIND_ANSWERED`, `KIND_LINK` are in
  `_SUBJECTS`; add `KIND_DIGEST` only in phase 5.
- `backend/src/evertold/mail/__init__.py`: re-export `enqueue_nudge`, `enqueue_answered`,
  `enqueue_link_delivery`, and `build_context`; extend `__all__`.
- `docs/ARCHITECTURE.md`: in the Cadence bullet (~line 302), change "(phase 11) sends the optional
  nudge email" to state that it enqueues one, and add one line to the Visibility section noting that
  email composition re-applies `visible_entry_filter` at send time.

## Tests

New `backend/tests/test_mail_producers.py` and `backend/tests/test_mail_context.py`. Extend
`backend/tests/test_cadence_tick.py` and `backend/tests/test_notifications.py`. Fixtures:
`db_session` from `backend/tests/conftest.py`; the `mailbox` fixture introduced in phase 1's
`test_mail_queue.py` (move it into `conftest.py` in this phase so four test modules can share it —
note that as part of Step 6 if it has not moved already). Factories from
`backend/tests/factories.py`.

| Test | Setup | Expected |
|---|---|---|
| `test_nudge_is_enqueued_when_a_question_is_offered` | Daily journal, Journaler with an address, reservoir prompt; run `run_cadence_tick` | One `email_job` with `kind="nudge"`, `dedupe_key == f"nudge:{prompt.id}"` |
| `test_nudge_is_not_enqueued_twice_for_one_question` | Same, tick twice | Still one job |
| `test_nudge_is_skipped_without_an_address` | Journaler `email=None` | No job; the question is still offered |
| `test_nudge_is_skipped_when_the_toggle_is_off` | `notify_nudges=False` | No job |
| `test_nudge_failure_does_not_abort_the_sweep` | Two daily journals; monkeypatch `enqueue_nudge` to raise on the first | Second journal still gets its question; tick returns without raising |
| `test_cadence_tick_works_with_mail_disabled` | `EVERTOLD_MAIL_ENABLED=0` | Question offered; zero `email_job` rows |
| `test_nudge_context_names_the_journal_weekday` | `offered_at = 2026-08-04T23:30Z`, journal timezone `Pacific/Auckland` | Context `weekday == "Wednesday"` |
| `test_nudge_context_uses_utc_when_the_journal_is_utc` | Same instant, timezone `UTC` | `"Tuesday"` |
| `test_nudge_context_suppressed_when_already_answered` | Prompt state moved to `answered` | `build_context` returns `None` |
| `test_nudge_context_suppressed_for_the_wrong_person` | Job's `person_id` is a Viewer | `None` |
| `test_answered_is_enqueued_on_record_answer` | Viewer asks; Journaler publishes an answering entry | One `kind="answered"` job addressed to the asker |
| `test_answered_is_not_enqueued_for_the_journaler_own_prompt` | Prompt authored by the Journaler | No job (mirrors `record_answer`'s existing no-op) |
| `test_answered_is_enqueued_once_per_entry_and_person` | `record_answer` called twice | One job |
| `test_answered_context_suppressed_when_the_entry_is_private` | Entry visibility set to `private` after enqueue | `build_context` returns `None` |
| `test_answered_context_suppressed_when_the_grant_is_revoked` | Grant deleted after enqueue | `None` |
| `test_answered_context_suppressed_when_the_entry_is_trashed` | `deleted_at` set | `None` |
| `test_answered_context_suppressed_for_a_draft` | Entry returned to draft | `None` |
| `test_answered_context_survives_a_missing_prompt` | Prompt row deleted, entry still visible | Context returned with an empty `question` |
| `test_answered_context_names_the_journaler` | Standard visible entry | `context["journaler"]` is the journal's `journaler_display_name` |
| `test_worker_suppression_marks_the_job_sent_not_dead` | A private-entry `answered` job; `mailbox` on; run the tick | No file written; job `status == sent`; **not** `dead` |
| `test_worker_still_sends_a_visible_answer` | Same but the entry stays shared | One file; its `html` links `/read/<entry_id>` |
| `test_link_delivery_is_enqueued_with_the_url` | `issue_link` then `enqueue_link_delivery` | Job payload carries the `/join#<token>` URL; `dedupe_key == f"link:{token.id}"` |
| `test_link_delivery_ignores_every_toggle` | All three toggles off | Job enqueued and, after a tick, sent |
| `test_link_delivery_re_send_is_a_new_job` | Re-issue the link, enqueue again | Two jobs, different `dedupe_key` |

Rewrite the two phase-1/2 worker tests that fed a pre-rendered payload
(`test_worker_sends_and_marks_sent`, `test_worker_renders_from_the_job_kind`) to build a real
`nudge` job through `enqueue_nudge` instead. Note this explicitly in the implementation so it does
not look like a regression.

## Verification

```powershell
uv run --directory backend pytest tests/test_mail_producers.py tests/test_mail_context.py tests/test_cadence_tick.py tests/test_notifications.py tests/test_mail_worker.py tests/test_visibility.py -x -q
uv run --directory backend pytest -q -n auto
uv run --directory backend ruff check src tests
```

Manual smoke with `EVERTOLD_MAIL_ENABLED=1 EVERTOLD_DEV_MAILBOX=1`: set a journal to daily cadence,
call `run_cadence_tick`, then `run_email_tick`, and confirm exactly one file appears in
`data/dev-mail/` whose `html` contains `/write?prompt=` and whose subject names the journal's
weekday.
