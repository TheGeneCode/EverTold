## Notes for future plans (from phase 4)

- **Context keys are `steward` and `steward_phone`, not `help_name`/`help_tel`.** The phase-2
  templates read those names under `StrictUndefined`, so any new builder must supply them —
  easiest via `mail/context.py::_footer_context`, which also mints `unsubscribe_url`.
- **Never put `action_url` in a context dict.** `render.py::_ACTION_URLS` derives it per kind
  and overwrites whatever is there. Supply the id it reads instead (`prompt_id`, `entry_id`,
  `claim_url`; digest's is `feed_url()` and needs no key).
- **`unsubscribe_url` is built at send time**, inside `_footer_context`, from
  `ensure_unsubscribe_token` + `links.unsubscribe_url(token, job.kind)` — *not* at enqueue
  time as phase 3's note suggested. Job payloads carry ids only (link mail excepted).
- **`_digest_context` is the stub to fill**, and `test_mail_worker.py::
  test_worker_defers_a_digest_to_phase_five` pins its current `NotImplementedError`. That test
  must be replaced, not deleted, when the digest becomes real.
- **A builder returning `None` is a suppression** (job settled `sent`); **raising is a
  failure** (backoff, then dead-letter). Phase 4 deliberately let an invalid `journal.timezone`
  raise, because a corrupt row belongs in the Steward's dead-letter queue. Never-send-empty for
  the digest is a `None`, not a raise.
- **`mail/producers.py` is the only module that calls `queue.enqueue`.** Keep the digest's
  producer there, with its `dedupe_key`, so "one message per X, ever" stays a database fact.
- **`people/service.py::help_contact(session)`** is now the single source for the footer's
  Steward name + phone (oldest by `created_at`); `api/auth.py` was refactored onto it.
- **The `mailbox` fixture lives in `backend/tests/conftest.py`** — do not redefine it. Without
  it `enqueue()` is a no-op and a producer test passes by asserting nothing happened.
- **`enqueue` inside a background sweep does not roll back the work that preceded it**
  (`service.offer_next` has already committed). Phase 4's tick therefore loses the *nudge*, not
  the question, when the queue fails; a digest sweep should decide the same tradeoff explicitly.

# Plan: Email & Notifications — Phase 5: Weekly Digest

## Phase Context

Phase 5 of 7. Phase 4 wired the two event-driven producers (nudge, answered notice). This phase adds
the only *scheduled* one: a weekly digest of what a Viewer can newly read, assembled through
`visible_entry_filter`, never sent empty, and fired once per person per ISO week on an
instance-wide clock.

Run this after `email-notifications-phase-04.md` is complete and all its tests pass. Strategy index:
`plans/11 - email-notifications/strategy-email-notifications.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Queue + `dedupe_key` idempotency | `backend/src/evertold/mail/queue.py::enqueue` |
| Send-time context assembly + suppression contract | `backend/src/evertold/mail/context.py` (phase 4; `_digest_context` is the `NotImplementedError` stub this phase fills) |
| Digest templates + subject function | `backend/src/evertold/mail/templates/digest.{html,txt}.j2`, `mail/copy.py::digest_subject` (phase 2) |
| The one no-leak predicate | `backend/src/evertold/journals/visibility.py::visible_entry_filter` |
| The `Journal` second-query trap this must copy | `backend/src/evertold/notifications/service.py::list_for` (its docstring explains the auto-correlation failure) |
| Entry timestamps (`created_at`, `updated_at`, `deleted_at` from `SyncMixin`) | `backend/src/evertold/models/base.py:72`, `backend/src/evertold/models/entry.py` |
| Sweep-job shape: own session, per-item `try`, never lets an exception escape | `backend/src/evertold/jobs/cadence.py::run_cadence_tick`, `backend/src/evertold/main.py::_cadence_job` |
| Shared `BackgroundScheduler` set up in phase 1 | `backend/src/evertold/main.py::_lifespan` |
| Settings bounds style | `backend/src/evertold/config.py` |
| Injected-clock test style | `backend/tests/test_cadence_tick.py` |
| Visibility fixtures to mirror | `backend/tests/test_visibility.py`, `backend/tests/test_export_visibility.py` |

## Approach

**No new column tracks "last digest sent".** The `dedupe_key` is
`f"digest:{person_id}:{iso_year}-W{iso_week:02d}"`, so one digest per person per ISO week is a
UNIQUE-index fact. That also removes the usual scheduler fragility: the job may run every hour, may
run twice, may be missed for six hours after a container restart, and the outcome is identical.

**The clock is "at or after this week's moment", not "at this exact hour".** The job computes the
scheduled instant for the current ISO week in `EVERTOLD_INSTANCE_TIMEZONE` and proceeds whenever
local time has passed it. A NAS that was asleep at 8am on Sunday still sends the digest at 11am,
instead of skipping the week — which is the failure mode an exact-hour match produces and nobody
notices for a month.

**"New" means `updated_at` in the window, with `status == published`.** There is no `published_at`
column. `created_at` would miss the case that matters most for a slow writer — an entry drafted
three weeks ago and published on Friday — because a Viewer cannot see a draft at all, so publishing
is the moment it became new *to them*. `updated_at` is bumped on publish, which makes it the honest
proxy. The cost is that a revised old memory reappears; that is a warm outcome, not a bug. Record
both the choice and `published_at` as the future fix in the module docstring.

**Assembly runs twice: once to decide whether to enqueue, once to render.** `assemble()` is called
by the scheduler to apply the never-empty rule, and again by `_digest_context` at send time so the
list reflects visibility *now*. If everything in it has since gone private, send-time assembly
returns empty and the job is suppressed — the never-empty rule holds at both ends.

Considered and rejected: a `person.last_digest_at` column (a second source of truth that drifts from
the queue, and a migration for something the dedupe key already answers); an APScheduler `cron`
trigger at the configured hour (moves the clock into the scheduler where tests cannot inject a `now`,
and reintroduces the missed-window problem); per-journal digests (a Viewer reading three journals
would get three emails).

## Implementation Steps

### Step 1 — Settings

**Model:** sonnet — additive and bounded, guarded by `test_config.py`.

Add to `Settings` in `backend/src/evertold/config.py`:

```python
    # The weekly digest runs on one household clock: `Person` has no timezone, and a Viewer
    # reading two journals in two zones would otherwise get two digests on two schedules.
    instance_timezone: str = "UTC"
    digest_enabled: bool = True
    # Python's convention: Monday is 0, Sunday is 6.
    digest_weekday: int = Field(default=6, ge=0, le=6)
    digest_hour: int = Field(default=8, ge=0, le=23)
    # A digest lists at most this many, newest first. A cap, not pagination: the point is a
    # readable email, and "everything since Sunday" past 25 items is a wall, not a welcome.
    digest_max_items: int = Field(default=25, ge=1, le=200)
    # How often the digest sweep wakes. It gates itself on the instance clock and dedupes per
    # ISO week, so a tighter interval only costs a cheap query and a looser one only delays
    # a late catch-up.
    digest_tick_minutes: int = Field(default=60, ge=1, le=1440)
```

Add a validator that `instance_timezone` resolves — `ZoneInfo(value)` inside a
`field_validator("instance_timezone")`, re-raising as `ValueError` with the plain message
"EVERTOLD_INSTANCE_TIMEZONE is not a known timezone name." A typo'd zone must fail at boot, not at
8am on Sunday inside a background thread.

### Step 2 — Digest assembly

**Model:** opus — the no-leak boundary again, plus the `Journal` auto-correlation trap that produces
a *silently over-broad* result rather than an error.

Create `backend/src/evertold/mail/digest.py`:

```python
"""What one person can newly read, assembled fresh every time it is asked.

Two rules, and the second one is the reason this module exists rather than a query inline in the
job:

* **Visibility is `visible_entry_filter`, never a re-derivation.** A revoked grant, a narrowed
  audience, a trashed entry, a private override and a draft are all handled by composing the one
  predicate. Nothing here knows what those words mean.
* **Never send an empty digest.** `assemble` returning an empty list means *no mail*, checked both
  when the job is queued and again when it is rendered.

On "new": there is no `published_at` column, so the window is over `updated_at` with
`status == published`. `created_at` would miss an entry drafted three weeks ago and published on
Friday — and since a Viewer cannot see a draft at all, publishing is the moment it became new to
them. The cost is that a revised old memory reappears in a digest, which reads as warmth rather
than as a bug. A real `published_at` is the tidier fix if this ever matters.
"""


@dataclass(frozen=True)
class DigestItem:
    entry_id: str
    title: str | None
    journal_id: str
    journaler_display_name: str
    updated_at: datetime


def assemble(
    session: Session,
    person_id: str,
    *,
    since: datetime,
    until: datetime,
    limit: int | None = None,
) -> list[DigestItem]:
```

- Query:

```python
    query = (
        sa.select(Entry)
        .where(
            visible_entry_filter(person_id),
            Entry.status == EntryStatus.published,
            Entry.deleted_at.is_(None),
            Entry.updated_at > since,
            Entry.updated_at <= until,
        )
        .order_by(Entry.updated_at.desc(), Entry.id.desc())
        .limit(limit or get_settings().digest_max_items)
    )
```

  Half-open window (`>` since, `<=` until) so consecutive weeks neither double-count nor drop an
  entry landing exactly on the boundary.

- Resolve `Journal` in a **second query** keyed by the returned `journal_id`s — never a join.
  `visible_entry_filter`'s subqueries reference `Journal` internally, and adding it to this
  query's FROM makes SQLAlchemy auto-correlate them to the outer copy, which quietly *widens* the
  audience-membership check instead of erroring. Copy the comment from
  `notifications/service.py::list_for`, which documents the same trap.

- Drop any item whose journal has `journaler_person_id == person_id`: a Journaler who also reads a
  sibling's journal must not be digested their own writing. Do it in the post-pass rather than the
  SQL, where it would need the `Journal` join this query deliberately avoids.

```python
def window_for(now_local: datetime, *, weekday: int, hour: int) -> tuple[datetime, datetime]:
    """(since, until) for the ISO week containing `now_local`.

    `until` is this week's scheduled moment — weekday at hour, in the caller's local zone —
    and `since` is seven days before it. Returns aware datetimes in `now_local`'s zone; the
    caller converts to UTC before querying.
    """


def week_key(moment_local: datetime) -> str:
    """`"2026-W32"` from `isocalendar()`. The dedupe key's week half.

    Uses the ISO year, not `.year`: the last days of December can fall in week 1 of the
    following ISO year, and using the calendar year there would collide two different weeks
    onto one key and silently drop a digest.
    """
```

### Step 3 — The digest sweep

**Model:** opus — a background sweep over every person doing timezone arithmetic; both halves fail
silently when wrong.

Create `backend/src/evertold/jobs/digest.py`:

```python
def run_digest_tick(session: Session, *, now: datetime | None = None) -> int:
    """One sweep. Returns how many digests were newly queued.

    Safe to run every hour, twice in a row, or six hours late after a restart: the ISO-week
    `dedupe_key` makes a repeat a lookup, and the clock check is "local time has passed this
    week's moment", not "local time is exactly that hour". A NAS asleep at 8am on Sunday still
    sends its digest at 11am rather than skipping the week — which is the failure an exact-hour
    match produces and nobody notices for a month.
    """
```

- `now = now or utcnow()`; assert it is aware. `now_local = now.astimezone(ZoneInfo(settings.instance_timezone))`.
- `since_local, until_local = window_for(now_local, weekday=..., hour=...)`; return `0` when
  `now_local < until_local` (this week's moment has not arrived).
- `key = week_key(now_local)`.
- Candidate recipients: `select(Person).where(Person.email.is_not(None), Person.notify_digest.is_(True))`.
  Also skip a person with no `Grant` rows — they can read nobody's journal, so `assemble` would
  return empty anyway and the query saves the work.
- For each, inside its own `try/except Exception: session.rollback(); logger.exception(...); continue`
  — one person's failure must not starve the sweep, exactly as `run_cadence_tick` protects one
  journal from another:
  - `items = assemble(session, person.id, since=since_local.astimezone(UTC), until=until_local.astimezone(UTC))`
  - `if not items: continue` — **the never-empty rule.**
  - `enqueue(session, person_id=person.id, kind="digest", dedupe_key=f"digest:{person.id}:{key}",
    payload={"since": iso, "until": iso, "week": key})`. The payload carries the window, not the
    entries: Step 4 re-assembles at send time.
- Final `logger.info("Digest sweep queued %d digest(s) for %s", queued, key)`.

Modify `backend/src/evertold/main.py`: add a module-level `_digest_job()` mirroring `_cadence_job`
exactly, and inside `_lifespan` add to the shared scheduler when
`settings.mail_enabled and settings.digest_enabled`:

```python
        scheduler.add_job(
            _digest_job,
            "interval",
            minutes=settings.digest_tick_minutes,
            id="digest",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
```

No `next_run_time` — same reason as the email worker: a restart must not fire a sweep before an
operator can intervene.

### Step 4 — Send-time context

**Model:** opus — where the never-empty rule and the no-leak rule both have to hold a second time.

Replace `_digest_context` in `backend/src/evertold/mail/context.py`:

```python
def _digest_context(session: Session, job: EmailJob, person: Person) -> dict[str, Any] | None:
    """Re-assemble the digest at send time.

    Not a replay of what the sweep found: an entry made private between Sunday's sweep and
    Sunday's send must not appear, and if *everything* in the window has gone, the mail is
    suppressed rather than sent empty. The never-empty rule holds at both ends.
    """
    since = datetime.fromisoformat(job.payload["since"])
    until = datetime.fromisoformat(job.payload["until"])
    items = assemble(session, person.id, since=since, until=until)
    if not items:
        return None
    ...
```

Context shape matching phase 2's template: `{"display_name", "count": len(items), "journaler":
items[0].journaler_display_name, "items": [{"title", "url": entry_url(...), "journaler",
"written_on"}], "action_url": feed_url(), "unsubscribe_url", "help_name", "help_tel"}`.

`written_on` is formatted in the instance timezone (`"%-d %B %Y"` is not portable on Windows — use
`f"{dt.day} {dt:%B %Y}"`), because a UTC date shown to a family in Auckland is off by a day for
half the day.

Register `KIND_DIGEST` in `render.py::_SUBJECTS` with `lambda ctx: copy.digest_subject(ctx["count"])`.

### Step 5 — `.env.example` and docs

**Model:** haiku — documentation only.

```
# The one household clock the weekly digest runs on. An IANA name; a typo is refused at boot
# rather than at 8am on Sunday inside a background thread.
EVERTOLD_INSTANCE_TIMEZONE=UTC

# Turn the weekly digest off without touching the rest of email.
EVERTOLD_DIGEST_ENABLED=1

# When it goes out, in the instance timezone. Monday is 0, Sunday is 6.
EVERTOLD_DIGEST_WEEKDAY=6
EVERTOLD_DIGEST_HOUR=8

# Most entries one digest will list. A cap for readability, not pagination.
EVERTOLD_DIGEST_MAX_ITEMS=25

# How often the digest sweep wakes. It fires once per person per ISO week whenever local time
# has passed that week's moment, so a NAS asleep at 8am still sends later the same day.
EVERTOLD_DIGEST_TICK_MINUTES=60
```

Add a `_disable_digest_sweep` note to the existing `_disable_email_worker` fixture docstring in
`backend/tests/conftest.py` — `EVERTOLD_MAIL_ENABLED=false` already gates both jobs, so no new
fixture is needed; state that so nobody adds a redundant one.

In `docs/ARCHITECTURE.md`, add the digest to the notifications/visibility section: assembled through
`visible_entry_filter`, never empty, one per person per ISO week on the instance clock.

## Tests

New `backend/tests/test_mail_digest.py` (assembly + window math) and
`backend/tests/test_digest_tick.py` (the sweep). Fixtures: `db_session`, the shared `mailbox`
fixture moved to `conftest.py` in phase 4. Factories: `make_person`, `make_journal`, `make_audience`,
`make_grant`, `make_entry`, `share_entry`.

| Test | Setup | Expected |
|---|---|---|
| `test_window_is_the_seven_days_before_the_moment` | `now_local` = Wed 2026-08-05 10:00, weekday 6, hour 8 | `until` = Sun 2026-08-02 08:00, `since` = Sun 2026-07-26 08:00 |
| `test_window_is_half_open` | Entry at exactly `since`, another at exactly `until` | The `since` one is excluded, the `until` one included |
| `test_week_key_uses_the_iso_year` | 2026-12-31 (ISO week 1 of 2027) | `"2027-W01"`, not `"2026-W01"` |
| `test_assemble_returns_only_visible_entries` | Viewer with a grant + audience membership; one standing entry, one private, one in a journal they hold no grant on | Only the standing one |
| `test_assemble_excludes_drafts` | Published + draft in the window | Only the published one |
| `test_assemble_excludes_trashed_entries` | `deleted_at` set | Excluded |
| `test_assemble_excludes_the_readers_own_journal` | A Journaler who also holds a grant on a sibling's journal | Only the sibling's entry |
| `test_assemble_respects_a_revoked_grant` | Grant deleted after the entry was published | Empty |
| `test_assemble_includes_a_directly_shared_entry` | `share_entry` to the person, no audience membership | Included |
| `test_assemble_orders_newest_first` | Three entries | Descending `updated_at` |
| `test_assemble_caps_at_the_limit` | 40 entries, `digest_max_items = 25` | 25 items, the newest 25 |
| `test_assemble_returns_empty_outside_the_window` | Entry updated two weeks ago | Empty |
| `test_assemble_counts_a_late_publish_as_new` | Entry created 3 weeks ago, published (updated) inside the window | Included — the case `created_at` would miss |
| `test_tick_queues_nothing_before_the_weekly_moment` | `now` = Sunday 07:00 local | Returns 0; no jobs |
| `test_tick_queues_after_the_moment` | `now` = Sunday 09:00 local, one visible entry | 1 job, `dedupe_key == f"digest:{person.id}:2026-W__"` |
| `test_tick_catches_up_when_late` | `now` = Sunday 23:00 local | Still queues |
| `test_tick_is_once_per_iso_week` | Run three times across Sunday and Monday | Exactly one job |
| `test_tick_queues_the_next_week_separately` | Run this Sunday and next Sunday | Two jobs, different keys |
| `test_tick_never_queues_an_empty_digest` | Viewer with a grant but no entries in the window | 0 jobs |
| `test_tick_skips_people_without_an_address` | `email=None` | 0 jobs |
| `test_tick_skips_people_with_the_toggle_off` | `notify_digest=False` | 0 jobs |
| `test_tick_skips_people_with_no_grants` | Address set, no `Grant` rows | 0 jobs |
| `test_tick_survives_one_bad_person` | Two recipients; monkeypatch `assemble` to raise for the first | Second still queued |
| `test_tick_honours_the_instance_timezone` | `EVERTOLD_INSTANCE_TIMEZONE=Pacific/Auckland`; `now` = Sat 2026-08-01 21:00 UTC (Sunday 09:00 local) | Queues — the UTC weekday is Saturday |
| `test_tick_rejects_a_naive_now` | `run_digest_tick(session, now=datetime(2026, 8, 2, 9))` | Raises |
| `test_bad_instance_timezone_is_refused_at_boot` | `EVERTOLD_INSTANCE_TIMEZONE=Mars/Olympus` | `ValidationError` from `Settings()` |
| `test_digest_context_suppresses_when_everything_went_private` | Queue a digest, then set every listed entry to `private`; run the email tick | No file written; job `status == sent` |
| `test_digest_context_reflects_a_new_entry_added_after_queueing` | Publish a second visible entry between sweep and send | Rendered mail lists both — assembly is fresh, not replayed |
| `test_digest_email_lists_each_entry_link` | `mailbox` on; two entries; tick both jobs | Written `html` contains `/read/<id>` for both; subject is `"2 new stories from your family"` |

## Verification

```powershell
uv run --directory backend pytest tests/test_mail_digest.py tests/test_digest_tick.py tests/test_mail_context.py tests/test_config.py -x -q
uv run --directory backend pytest -q -n auto
uv run --directory backend ruff check src tests
```

Manual smoke with `EVERTOLD_MAIL_ENABLED=1 EVERTOLD_DEV_MAILBOX=1 EVERTOLD_DIGEST_HOUR=<an hour
already past>`: run `run_digest_tick` then `run_email_tick`, confirm exactly one file per Viewer,
confirm a second `run_digest_tick` adds nothing, and confirm a Viewer with nothing visible gets no
file at all.
