# Plan: Prompt Engine — Phase 3: Cadence math + scheduler + REST

## Notes for future plans (from Phase 2)

- **Journaler-guarded service functions take `person_id`.** `answer_prompt`, `skip_prompt`,
  `snooze_prompt`, `return_to_pile`, `compose_custom`, `reorder_custom`, `retire_prompt`, and
  `shuffle_current` are `(session, person_id, journal_id, …)`. The system functions
  (`offer_next`, `draw_reservoir`, `current_offered`, `list_pile`, `wake_due_snoozes`) take no
  `person_id` — the cadence tick calls those, with no person in scope.
- **`shuffle_current` may return `None`.** When nothing genuinely different is drawable it
  returns the current question to the pile and offers nothing — the REST "a different question"
  endpoint (and phase-6 UI) must treat `None` as "no other question right now", not an error.
- **`offer_next` has two exclusion namespaces:** `exclude_ids` (Prompt ids, for the pile steps)
  and `exclude_reservoir_ids` (ReservoirPrompt ids, for the draw). They are different id spaces;
  don't cross them. `shuffle_current` already wires both — most callers pass neither.
- **State transitions are permissive, not a strict state machine.** `answer_prompt` /
  `skip_prompt` / `return_to_pile` guard only their own target (for idempotency); they do **not**
  reject an out-of-order transition (e.g. skip-after-answer). Don't rely on the service to
  enforce ordering — the cadence tick's "keep an unanswered offered question" rule lives in the
  tick, not in a transition guard. If a strict FROM-state machine is ever wanted, decide it
  explicitly (it was deliberately deferred here to avoid rejecting valid offline replays).
- **The `db_session` test fixture does not seed the reservoir** (the boot loader only runs for
  the app fixture); prompt tests build reservoir rows with `make_reservoir_prompt`. Endpoint
  tests using the `client` fixture DO get the seeded reservoir.

## Phase Context

Phase 3 of 7. Phase 2 provides the prompt service (`offer_next`, `shuffle_current`,
`current_offered`, transitions, `wake_due_snoozes`). This phase adds the DST-correct cadence
math, the `BackgroundScheduler` that ticks it, and the journaler-facing REST endpoints that
surface "Today's question" and let the elder pull a question on demand — plus the Steward
endpoint that sets a journal's cadence. Run after `prompt-system-phase-02.md` is green. See
`strategy-prompt-system.md`; key decision: a tick **keeps** an existing unanswered offered
question. Sized for one `/implement-plan` session; re-run on interrupt.

## Context

Cadence is what makes the app show up for an elder without them asking. It must be correct
across timezones and DST (a "day" can be 23 or 25 hours), safe to run repeatedly (a tick every
15 minutes must not double-offer), and always overridable by the on-demand "give me a
question" / "a different question" actions, which count as offers.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Prompt service | `backend/src/evertold/prompts/service.py` (`offer_next`, `shuffle_current`, `current_offered`, `wake_due_snoozes`) |
| Journal + cadence enum | `backend/src/evertold/models/journal.py` (`Journal`, `Cadence`) |
| Lifespan (seed already wired) | `backend/src/evertold/main.py` `_lifespan` |
| Session scope for the tick | `backend/src/evertold/db.py` `session_scope()` |
| Settings pattern | `backend/src/evertold/config.py` (`Field(..., ge=, le=)` bounds) |
| Journaler REST wiring | `backend/src/evertold/api/journals.py`, `api/prompts` (new), `auth/deps.py` `CurrentPersonDep` |
| Steward REST wiring | `backend/src/evertold/api/admin.py` (router-level `get_current_steward`) |

## Approach

Keep the *decision* (is an offer due?) a pure function so it is unit-testable without a clock
or a DB; keep the *effect* (draw + persist) in the job. `offer_due` works in **journal-local
calendar days** via `zoneinfo.ZoneInfo`, not raw durations, so "daily" means "a new local
day", which is both the intuitive elder semantics and where DST actually bites. Reference time
is `max(offered_at)` across the journal's prompts, so on-demand draws correctly reset the
cadence clock. The scheduler is APScheduler 3.x `BackgroundScheduler` (thread-based, sync
sessions) started/stopped in the lifespan.

## Implementation Steps

### Step 1 — Dependencies
**Model:** haiku — dependency + config edits, fully specified.
- `backend/pyproject.toml` `dependencies`: add `"apscheduler>=3.10,<4"` and `"tzdata>=2024.1"`.
- `backend/src/evertold/config.py` `Settings`: add
  `cadence_enabled: bool = True` and
  `cadence_tick_minutes: int = Field(default=15, ge=1, le=1440)`.
- Run `cd backend && uv sync` so `uv.lock` updates.

### Step 2 — Pure cadence math
**Model:** opus — timezone/DST correctness is the primary risk and the named test target.
Create `backend/src/evertold/prompts/cadence.py`:

```python
"""Pure cadence math: is a fresh question due for this journal now? Timezone/DST correct."""

from datetime import datetime
from zoneinfo import ZoneInfo

from evertold.models import Cadence


def _local_date(when: datetime, tz: str):
    return when.astimezone(ZoneInfo(tz)).date()


def offer_due(
    cadence: Cadence,
    cadence_n: int | None,
    timezone: str,
    last_offered_at: datetime | None,
    now: datetime,
) -> bool:
    """Whether a new question should be offered as of `now` (aware UTC).

    Journal-local calendar days, not durations: a "day" under DST is 23 or 25 hours, and an
    elder's "daily" means a new day on their wall clock. `last_offered_at is None` (never
    offered) is always due for an active cadence.
    """
    if cadence is Cadence.off:
        return False
    if last_offered_at is None:
        return True
    last = _local_date(last_offered_at, timezone)
    today = _local_date(now, timezone)
    elapsed_days = (today - last).days
    if cadence is Cadence.daily:
        return elapsed_days >= 1
    if cadence is Cadence.weekly:
        return elapsed_days >= 7
    if cadence is Cadence.every_n_days:
        return elapsed_days >= max(1, cadence_n or 1)
    return False
```

### Step 3 — The cadence tick job
**Model:** opus — iterates journals, must be idempotent and keep an unanswered question.
Create `backend/src/evertold/jobs/cadence.py`:

```python
def run_cadence_tick(session: Session, *, now: datetime | None = None) -> int:
    """One sweep across all journals. Returns the number of journals newly offered a question.

    For each journal with cadence != off:
      1. wake_due_snoozes(session, journal.id)
      2. if current_offered(session, journal.id) is not None: skip  # keep the unanswered one
      3. elif offer_due(cadence, cadence_n, timezone, last_offered_at, now): offer_next(...)
    last_offered_at = max(Prompt.offered_at) for the journal (None if never).
    Each journal is independent; a failure on one is logged and does not abort the sweep.
    """
```
`now` defaults to `utcnow()`; injectable so tests drive it. Commit per journal.

### Step 4 — Scheduler wiring in the lifespan
**Model:** opus — thread lifecycle inside the ASGI lifespan; a leaked scheduler breaks tests.
Edit `backend/src/evertold/main.py` `_lifespan`:
```python
scheduler: BackgroundScheduler | None = None
settings = get_settings()
if settings.cadence_enabled:
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(
        _cadence_job,               # module-level fn: opens its own db.session_scope()
        "interval",
        minutes=settings.cadence_tick_minutes,
        id="cadence",
        replace_existing=True,
        max_instances=1,            # never overlap ticks
        coalesce=True,              # a missed wake collapses to one run
        next_run_time=utcnow(),     # run once at startup so a fresh boot surfaces a question
    )
    scheduler.start()
try:
    yield
finally:
    if scheduler is not None:
        scheduler.shutdown(wait=False)
```
`_cadence_job()` is a module-level function (not a closure) that does
`with db.session_scope() as session: run_cadence_tick(session)` inside a try/except that logs.
Default `EVERTOLD_CADENCE_ENABLED=False` in the **test** settings/conftest so the suite never
spins a real thread (the tick is tested by calling `run_cadence_tick` directly).

### Step 5 — Journaler prompt endpoints
**Model:** opus — new router; visibility/guard correctness matters.
Create `backend/src/evertold/api/prompts.py` (router, no prefix, `CurrentPersonDep`):
- `GET /journals/{journal_id}/prompts/today` → `PromptOut | null` — `current_offered`,
  journaler-guarded (reuse `service._require_journaler`).
- `POST /journals/{journal_id}/prompts/draw` body `{shuffle: bool}` → `PromptOut` — if
  `shuffle` call `shuffle_current`, else `offer_next` when no current, else return current.
  Online-only draw from the reservoir; the created prompt syncs down normally. 404/`NotFound`
  when there is nothing to offer (empty reservoir) with plain-language copy.
Register the router in `api/__init__.py` alongside the others.

### Step 6 — Steward cadence + schemas
**Model:** sonnet — a single guarded PATCH plus Pydantic shapes, modelled on existing admin routes.
- `backend/src/evertold/api/schemas.py`: add
  - `PromptOut` (from_attributes) — id, journal_id, source, template_text, rendered_text,
    category, state, snooze_until, offered_at, position, about_entry_id, reservoir_prompt_id,
    created_at, updated_at, deleted_at, rev.
  - `DrawIn { shuffle: bool = False }`.
  - `CadenceUpdate { cadence: Cadence; cadence_n: int | None = None; timezone: str = "UTC" }`
    with a `model_validator`: `every_n_days` requires `cadence_n >= 1`; validate `timezone`
    parses as `ZoneInfo` (else `ValueError` → 422).
- `backend/src/evertold/api/admin.py`: add
  `PATCH /admin/journals/{journal_id}/cadence` → set `cadence`/`cadence_n`/`timezone` on the
  journal via a `journals.service.set_cadence(...)` helper (add it there, mirroring
  `set_default_audience`), returning `JournalOut`.

## Tests

New `backend/tests/test_cadence.py` (pure math), `backend/tests/test_cadence_tick.py` (job),
`backend/tests/test_prompt_api.py` (endpoints, `TestClient` + `login_as`).

| Test | Setup | Expected result |
|---|---|---|
| `test_daily_due_next_local_day` | last offered 23:00, now 00:30 next day, tz America/New_York | due |
| `test_daily_not_due_same_day` | last offered 08:00, now 20:00 same local day | not due |
| `test_weekly_needs_seven_days` | last offered 6 vs 7 local days ago | not due at 6, due at 7 |
| `test_every_n_days` | n=3, 2 vs 3 days elapsed | not due, then due |
| `test_dst_spring_forward` | last offered day before US spring-forward, now next local day | daily due (23-hour day still one calendar day) |
| `test_dst_fall_back` | across fall-back (25-hour day) | daily due exactly once for the new local day |
| `test_off_never_due` | cadence off | never due |
| `test_never_offered_is_due` | `last_offered_at=None`, daily | due |
| `test_tick_keeps_unanswered` | journal with a current offered prompt, tick | no new offer; count 0 |
| `test_tick_offers_when_due_and_empty` | daily, none offered, due | one new offered prompt; second immediate tick → still one (idempotent) |
| `test_today_endpoint` | offered prompt, GET today | 200 with that prompt; 404-safe null when none |
| `test_draw_shuffle_returns_old` | offered prompt, POST draw `{shuffle:true}` | new prompt differs; old back in pile (via service) |
| `test_set_cadence_steward_only` | journaler calls PATCH cadence | 403; Steward succeeds |
| `test_set_cadence_bad_timezone` | `timezone="Mars/Phobos"` | 422 |

## Verification

```
cd backend && uv sync
cd backend && uv run pytest tests/test_cadence.py tests/test_cadence_tick.py tests/test_prompt_api.py -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
```
Manual: `EVERTOLD_DEV_SEED=1 just dev-api`, confirm the log shows one cadence run at startup and
no thread error on Ctrl-C shutdown.
