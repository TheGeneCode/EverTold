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
from datetime import UTC, datetime, timedelta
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
    repository = payload.get("repository")
    return TargetStatus(
        target=target,
        staleness=staleness,
        ok=ok,
        finished_at=finished_at,
        age_seconds=age,
        threshold_seconds=limit,
        repository=repository if isinstance(repository, str) else None,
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
