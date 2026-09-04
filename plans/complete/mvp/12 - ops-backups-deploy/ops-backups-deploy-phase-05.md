# Plan: Ops, backups & NAS deployment — Phase 5: Backup status API & Steward admin screen

## Notes for future plans (from Phase 4)

- `data/backup-status/restic.json` and `data/backup-status/litestream.json`'s exact field
  contracts (types, which fields are nullable, and why `litestream.json`'s `finished_at` is
  the replica's newest-file **mtime**, not "now") are documented field-by-field in
  `docs/ops/BACKUPS.md` §7 — read that instead of re-deriving the schema from the shell
  scripts.
- `EVERTOLD_BACKUP_LITESTREAM_STALE_MINUTES` does **not exist yet**. Phase 4's
  `ops/backup/litestream-status.sh` comment refers to it ("the Steward's screen treats a
  generation timestamp older than `EVERTOLD_BACKUP_LITESTREAM_STALE_MINUTES` as a warning")
  as a forward reference to this phase — it must be defined here (in `config.py` and
  `.env.example`, comment on the line above the key per house style), not assumed to
  already be wired up.
- The two backup sidecars run on **Alpine/BusyBox**, not GNU coreutils. Phase 4's own
  `-newermt` (GNU-only `find` flag, silently unsupported by BusyBox — would report every
  healthy replica as stale) had to be caught in manual verification, since `bash -n` only
  catches syntax errors, not missing flags. If this phase adds or touches any shell script
  that runs inside `ops/Dockerfile.backup`'s image, verify flags against the actual BusyBox
  `find`/`date`/`stat` (`docker run --rm evertold-backup <cmd> --help` or its usage output),
  not against GNU-coreutils habits or documentation.
- `docker compose config`'s required-var interpolation errors surface in **file-declaration
  order** within the merged compose file (confirmed empirically, not alphabetical) — so a
  test that pins "the first guard message" must set every other required var and leave only
  the one under test unset, not rely on ordering assumptions.

## Phase Context

Phase 5 of 7. Phase 4 shipped the two backup engines and the JSON status files they write to
`data/backup-status/`.
This phase makes those files visible to the person who can act on them: a
`GET /api/admin/backups/status` endpoint, the staleness logic behind it, and a
`/admin/backups` screen that is quietly green when backups are fine and loudly wrong when
they are not.
Run this after `ops-backups-deploy-phase-04.md` is complete and all its checks pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Stack decisions live in `plans/ops-backups-deploy/strategy-ops-backups-deploy.md`.

## Context

A backup nobody checks is a backup that has been broken for six weeks. The off-site target
is a desktop PC that may be asleep, so "the last snapshot is three days old" is the *expected*
failure mode here, not an exotic one — which makes the staleness warning the single most
load-bearing piece of UI in this whole feature.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Endpoint to model this on (Steward-only router, flat status model) | `backend/src/evertold/api/admin.py` — `email_status()` (L349) |
| Response-model style | `backend/src/evertold/api/schemas.py` — `EmailStatusOut` (L216) |
| Steward auth declared on the router, not per-route | `backend/src/evertold/api/admin.py` — `router = APIRouter(...)` (L70), `get_current_steward` |
| Data dir | `backend/src/evertold/config.py` — `data_dir` (L14) |
| UTC-now helper used everywhere | `backend/src/evertold/models/base.py` — `utcnow()` |
| Pure-presentation split with injectable `now` | `frontend/src/lib/admin/emailHealth.ts` |
| API client module shape | `frontend/src/lib/api/adminEmail.ts` |
| Admin page shape (`$state`, `$effect`, `ApiError` handling) | `frontend/src/routes/admin/email/+page.svelte` |
| Admin nav (add the entry here) | `frontend/src/routes/admin/+layout.svelte` — L27-42 |
| All user-facing copy lives here | `frontend/src/lib/strings.ts` — `admin:` block (L73), `titles:` block (L14) |
| Component test patterns | `frontend/src/lib/admin/emailPage.svelte.test.ts`, `frontend/src/lib/admin/emailHealth.test.ts` |
| Frozen dataclass convention | CLAUDE.md §Python coding standards |

## Approach

A new `evertold.ops` package holds `backup_status.py`: it reads each status JSON, tolerates
every way a file can be wrong (absent, truncated, invalid JSON, a timestamp that will not
parse, a clock that has run backwards), and classifies each target into one of four
staleness states. Classification is a pure function of `(finished_at, ok, now, threshold)`
so it is exhaustively testable without touching a filesystem.

The endpoint returns *both* targets always, even when a status file is missing — a missing
file is the most important thing to display, and an endpoint that omits absent targets would
render an empty, reassuring screen on the worst day. Same reasoning drives the
`overall` field: it is the *worst* of the targets, so the screen can lead with one loud line.

Considered and rejected: a DB table fed by an ingest endpoint the sidecar POSTs to. That
gives the backup container a credential and a network dependency on the app, and it puts the
record of the backup inside the database being backed up.

## Implementation Steps

### Step 1 — Status settings
**Model:** haiku — two bounded fields in the established style.

Modify `backend/src/evertold/config.py`, after the digest block:

```python
    # --- Backups ---------------------------------------------------------------
    # How old the Litestream replica may get before the Steward's screen calls it late.
    # The poller runs every 15 minutes, so 60 tolerates three missed polls without noise.
    backup_litestream_stale_minutes: int = Field(default=60, ge=5, le=10_080)
    # The nightly restic snapshot runs at 03:15. 36 hours tolerates exactly one missed night
    # (a desktop left asleep) before warning, and no more — two missed nights is a real
    # problem and must not read as normal.
    backup_restic_stale_hours: int = Field(default=36, ge=1, le=720)
```

### Step 2 — Status reading and staleness classification
**Model:** opus — every branch here is a "the screen lies about backups" failure; the malformed-file cases are the whole job.

Create `backend/src/evertold/ops/__init__.py` (empty) and
`backend/src/evertold/ops/backup_status.py`:

```python
"""Reading the backup sidecars' status files and deciding how alarmed to be.

The sidecars (ops/backup/, phase 4) write one JSON file per target into
`data/backup-status/`. Files, not a database table: the backup container must never open the
SQLite file Litestream owns, and the record of a backup has no business living inside the
database it is a backup of.

Every way a status file can be wrong is treated as `missing`, never as healthy. That
asymmetry is deliberate — the cost of a false alarm is a Steward checking a screen; the cost
of a false all-clear is a family discovering the gap the day the NAS dies.
"""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path

from evertold.config import get_settings
from evertold.models.base import utcnow

logger = logging.getLogger(__name__)

STATUS_DIRNAME = "backup-status"

LITESTREAM = "litestream"
RESTIC = "restic"
#: Order is display order: continuous replica first, off-site snapshot second.
TARGETS = (LITESTREAM, RESTIC)


class Staleness(StrEnum):
    fresh = "fresh"
    #: Past its threshold but under 2x. One missed night; worth showing, not worth shouting.
    late = "late"
    #: Past 2x its threshold, or the last run reported a failure. Shout.
    stale = "stale"
    #: No file, an unparseable file, or a file with no usable timestamp. Shout loudest —
    #: this is what "the backup job has never run" looks like.
    missing = "missing"


@dataclass(frozen=True)
class TargetStatus:
    target: str
    staleness: Staleness
    ok: bool
    finished_at: datetime | None
    age_seconds: int | None
    threshold_seconds: int
    repository: str | None
    error: str | None


def status_dir() -> Path:
    return get_settings().data_dir / STATUS_DIRNAME


def _parse_timestamp(raw: object) -> datetime | None:
    """Parse the sidecars' `%Y-%m-%dT%H:%M:%SZ`. Returns None for anything else.

    `fromisoformat` in 3.13 accepts the trailing `Z`, but a hand-edited or truncated file can
    hold anything at all, and a ValueError here must degrade to `missing`, never propagate
    into a 500 on the Steward's screen.
    """
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        logger.warning("Unparseable backup timestamp: %r", raw)
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def classify(
    *, finished_at: datetime | None, ok: bool, threshold: timedelta, now: datetime
) -> tuple[Staleness, int | None]:
    """The whole judgement, as a pure function. Returns (staleness, age in seconds).

    A future timestamp yields age 0 rather than a negative number: a clock skew between the
    NAS and this process must not make a stale backup look infinitely fresh, and it must not
    make a fresh one look impossible either.
    """
    if finished_at is None:
        return Staleness.missing, None
    age = max(int((now - finished_at).total_seconds()), 0)
    if not ok:
        # A run that reported failure is stale regardless of how recently it failed.
        return Staleness.stale, age
    limit = int(threshold.total_seconds())
    if age <= limit:
        return Staleness.fresh, age
    if age <= limit * 2:
        return Staleness.late, age
    return Staleness.stale, age


def read_target(target: str, *, threshold: timedelta, now: datetime | None = None) -> TargetStatus:
    """One target's status, degrading to `missing` for every unreadable case."""
    moment = now if now is not None else utcnow()
    limit = int(threshold.total_seconds())
    path = status_dir() / f"{target}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return TargetStatus(target, Staleness.missing, False, None, None, limit, None, None)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        logger.warning("Unreadable backup status file: %s", path, exc_info=True)
        return TargetStatus(
            target, Staleness.missing, False, None, None, limit, None, "unreadable status file"
        )
    if not isinstance(payload, dict):
        return TargetStatus(
            target, Staleness.missing, False, None, None, limit, None, "malformed status file"
        )

    finished_at = _parse_timestamp(payload.get("finished_at"))
    ok = payload.get("ok") is True  # anything non-True is not a success
    staleness, age = classify(finished_at=finished_at, ok=ok, threshold=threshold, now=moment)
    error = payload.get("error")
    return TargetStatus(
        target=target,
        staleness=staleness,
        ok=ok,
        finished_at=finished_at,
        age_seconds=age,
        threshold_seconds=limit,
        repository=payload.get("repository") if isinstance(payload.get("repository"), str) else None,
        error=error if isinstance(error, str) else None,
    )


def read_all(*, now: datetime | None = None) -> list[TargetStatus]:
    settings = get_settings()
    thresholds = {
        LITESTREAM: timedelta(minutes=settings.backup_litestream_stale_minutes),
        RESTIC: timedelta(hours=settings.backup_restic_stale_hours),
    }
    return [read_target(t, threshold=thresholds[t], now=now) for t in TARGETS]


#: Worst-first, so `overall` is one `min`-style scan.
_SEVERITY = {Staleness.missing: 3, Staleness.stale: 2, Staleness.late: 1, Staleness.fresh: 0}


def overall(statuses: list[TargetStatus]) -> Staleness:
    """The worst target's state. An empty list is `missing`, not `fresh`."""
    if not statuses:
        return Staleness.missing
    return max((s.staleness for s in statuses), key=lambda s: _SEVERITY[s])
```

Import `UTC` from `datetime`.

### Step 3 — The endpoint
**Model:** sonnet — a direct copy of the `email_status` pattern with a named response model.

Add to `backend/src/evertold/api/schemas.py`, near `EmailStatusOut`:

```python
class BackupTargetOut(BaseModel):
    target: str
    # "fresh" | "late" | "stale" | "missing". The screen leads with the worst of these.
    staleness: str
    ok: bool
    finished_at: datetime | None
    age_seconds: int | None
    threshold_seconds: int
    repository: str | None
    error: str | None


class BackupStatusOut(BaseModel):
    # Always both targets, even when a status file is absent: a missing target is the most
    # important thing on this screen, and omitting it would render a reassuring blank.
    targets: list[BackupTargetOut]
    overall: str
```

Add to `backend/src/evertold/api/admin.py`, immediately after `email_status`:

```python
@router.get("/backups/status")
def backup_status() -> BackupStatusOut:
    """How the two backup layers are doing, per the sidecars' status files.

    No database access at all — this reads files on the data volume, which is exactly what
    makes it still answerable when the database is the thing that is broken.
    """
    statuses = backup_status_service.read_all()
    return BackupStatusOut(
        targets=[
            BackupTargetOut(
                target=s.target,
                staleness=str(s.staleness),
                ok=s.ok,
                finished_at=s.finished_at,
                age_seconds=s.age_seconds,
                threshold_seconds=s.threshold_seconds,
                repository=s.repository,
                error=s.error,
            )
            for s in statuses
        ],
        overall=str(backup_status_service.overall(statuses)),
    )
```

Import as `from evertold.ops import backup_status as backup_status_service` to avoid
shadowing the function name. Steward-only auth comes from the router — do not add a
per-route dependency.

### Step 4 — Frontend API client
**Model:** haiku — a new file directly modelled on `adminEmail.ts`, with matching types.

Create `frontend/src/lib/api/adminBackups.ts` mirroring `frontend/src/lib/api/adminEmail.ts`:
exported `BackupStaleness` union type (`'fresh' | 'late' | 'stale' | 'missing'`),
`BackupTarget` and `BackupStatus` interfaces matching the Pydantic models field for field,
and `getBackupStatus(): Promise<BackupStatus>` calling `GET /api/admin/backups/status`
through the shared client in `frontend/src/lib/api/client.ts`.

### Step 5 — Presentation logic
**Model:** opus — the copy chosen here is what does or does not get an elder's memories restored.

Create `frontend/src/lib/admin/backupHealth.ts`, mirroring `emailHealth.ts`'s split exactly
(functions *choose* copy from `$lib/strings`, never author it; `now` is injectable so tests
need no clock mocking):

```ts
export type Tone = 'ok' | 'warn' | 'alarm';

/** Visual weight for a target's state. `late` is a warning; `stale` and `missing` are both
 *  alarms — a backup that has never run is not less urgent than one that stopped. */
export function tone(staleness: BackupStaleness): Tone;

/** "Copied continuously — last change 4 minutes ago" / "No snapshot for 3 days". Plain
 *  language, no jargon: the Steward is family, not an operator. */
export function targetSummary(target: BackupTarget, now?: Date): string;

/** Human duration from seconds: "4 minutes", "18 hours", "3 days". Rounds down, never
 *  shows "0 minutes" (says "just now"). */
export function ageLabel(seconds: number | null): string;

/** The single banner line, from `overall`. Returns null when everything is fresh — a
 *  healthy screen must be quiet, or the banner stops meaning anything. */
export function banner(status: BackupStatus): string | null;

/** What to actually do about it, per worst target. Names the target and the fix
 *  ("the desktop PC may be asleep — wake it and check back tomorrow"). */
export function remedy(status: BackupStatus): string | null;
```

Add every string to the `admin:` block of `frontend/src/lib/strings.ts` and a
`backups:` entry to `titles:`. Copy must satisfy `docs/UX-PRINCIPLES.md`: kind, plain
language, no blame, and it must say what to *do*, not only what is wrong.

### Step 6 — The screen
**Model:** sonnet — a page modelled on an existing one, with the loud-banner requirement stated.

Create `frontend/src/routes/admin/backups/+page.svelte`, modelled on
`frontend/src/routes/admin/email/+page.svelte`:

- `$state` for `status`, `error`; `$effect` calling `getBackupStatus()`; `ApiError` handled
  with `strings.errors.generic` as the fallback, exactly as the sibling pages do.
- **The banner is the point.** When `banner(status)` is non-null, render it above everything
  else as a full-width block with alarm styling, ≥18px type, and the `remedy()` line beneath
  it. When it is null, render a single quiet green line and nothing more.
- Per-target cards, in `TARGETS` order: target name, `targetSummary()`, repository label,
  threshold ("we expect one every night"), and the raw `error` when present.
- Touch targets ≥48px and no hamburger — `docs/UX-PRINCIPLES.md` is binding here too, even
  though only the Steward sees this screen.
- A short static section pointing at `docs/ops/RESTORE-DRILL.md` with the quarterly cadence
  reminder (phase 7 fills that document in; link to the path now).

Add the nav entry to `frontend/src/routes/admin/+layout.svelte` after the Email link,
`href={resolve('/admin/backups')}`, `data-testid="nav-backups"`, label
`strings.admin.navBackups`.

### Step 7 — Tests
**Model:** haiku — bulk test generation from the fully-specified table below.

Write `backend/tests/test_backup_status.py` and
`frontend/src/lib/admin/backupHealth.test.ts` +
`frontend/src/lib/admin/backupsPage.svelte.test.ts` from the Tests table. Backend tests set
`EVERTOLD_DATA_DIR` via the existing conftest pattern and write status files into
`tmp_path / "backup-status"`.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_fresh_when_inside_threshold` | `ok=True`, finished 10 min ago, threshold 60 min | `Staleness.fresh`, age ≈ 600 |
| `test_late_between_one_and_two_thresholds` | finished 90 min ago, threshold 60 min | `Staleness.late` |
| `test_stale_past_two_thresholds` | finished 200 min ago, threshold 60 min | `Staleness.stale` |
| `test_boundary_exactly_at_threshold_is_fresh` | age exactly 3600s, threshold 3600s | `fresh` — the boundary is `<=`, so a poller landing on the second does not flap |
| `test_boundary_exactly_at_double_threshold_is_late` | age exactly 7200s, threshold 3600s | `late`, not `stale` |
| `test_failed_run_is_stale_however_recent` | `ok=False`, finished 1 second ago | `stale` — recency never launders a failure |
| `test_future_timestamp_clamps_age_to_zero` | finished 10 min in the future | `fresh`, `age_seconds == 0`, no negative age |
| `test_missing_file_is_missing_not_fresh` | No `restic.json` at all | `Staleness.missing`, `ok is False`, `finished_at is None` |
| `test_truncated_json_is_missing` | File containing `{"target": "restic"` | `missing`, `error` is set, no exception |
| `test_non_object_json_is_missing` | File containing `[]` | `missing` |
| `test_unparseable_timestamp_is_missing` | `finished_at: "yesterday"` | `missing`, no exception |
| `test_null_finished_at_is_missing` | `finished_at: null`, `ok: true` | `missing` — an `ok` with no timestamp proves nothing |
| `test_naive_timestamp_is_treated_as_utc` | `finished_at` without a `Z` | Parsed as UTC; age is sane, not off by the local offset |
| `test_ok_field_must_be_literally_true` | `ok: "true"` (a string) | Treated as **not** ok |
| `test_read_all_returns_both_targets_when_none_exist` | Empty status dir | Two entries, both `missing`, in `TARGETS` order |
| `test_overall_is_the_worst_target` | litestream `fresh`, restic `stale` | `overall == stale` |
| `test_overall_of_empty_list_is_missing` | `overall([])` | `missing`, not `fresh` |
| `test_status_endpoint_requires_steward` | GET as a Journaler | 403 (router-level auth) |
| `test_status_endpoint_shape` | Both files present and fresh | 200; `targets` has 2 entries; `overall == "fresh"` |
| `test_status_endpoint_works_with_no_files` | Empty status dir | 200 with two `missing` targets — **must not 500 on the day it matters most** |
| `tone maps late to warn and stale/missing to alarm` (Vitest) | Each staleness value | `late`→`warn`, `stale`/`missing`→`alarm`, `fresh`→`ok` |
| `banner returns null when everything is fresh` (Vitest) | Both targets fresh | `null` — a healthy screen stays quiet |
| `banner names the failing target` (Vitest) | restic `missing` | String contains the off-site target's name |
| `ageLabel rounds down and never says zero` (Vitest) | 30, 90, 3700, 200000 seconds | `just now`, `1 minute`, `1 hour`, `2 days` |
| `ageLabel of null` (Vitest) | `null` | The never-run copy, not `NaN` or `null` |
| `page renders the alarm banner when a target is missing` (component) | Mocked `getBackupStatus` returning a `missing` restic | The banner text and the remedy line are both in the DOM |
| `page renders no banner when healthy` (component) | Both fresh | No element with the alarm test id |
| `page shows the API error kindly` (component) | `getBackupStatus` rejects with `ApiError` | The detail renders; the page does not blank |

## Verification

```bash
cd backend && uv run pytest tests/test_backup_status.py -x -q
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests && uv run ruff format --check src tests

cd frontend && npm run test:unit -- --run
cd frontend && npm run lint && npm run check

# Manual, both states — the alarm path is the one that must be checked by eye:
just demo
# 1. Healthy: write plausible fresh JSON into data/backup-status/{litestream,restic}.json,
#    open /admin/backups — expect one quiet green line and no banner.
# 2. Alarmed: delete data/backup-status/restic.json, reload — expect a loud, unmissable
#    banner naming the off-site target plus a remedy line. If you have to look for it, the
#    styling is wrong.
```
