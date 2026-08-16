import json
import logging
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.db import get_session
from evertold.demo_seed.bulk import seed_bulk_for_journal
from evertold.jobs.digest import run_digest_tick
from evertold.mail.worker import run_email_tick
from evertold.models import Journal
from evertold.people import service

logger = logging.getLogger(__name__)

DbDep = Annotated[Session, Depends(get_session)]

router = APIRouter(prefix="/dev", tags=["dev"])

# Separate router, separate flag (EVERTOLD_DEV_SEED_API): writes arbitrary entries to any
# journal_id with no auth check, which is a different — and wider — blast radius than the
# mailbox route's read-only credential dump. Enabling one dev surface must never silently
# enable the other, so this is mounted independently in main.py::create_app.
seed_router = APIRouter(prefix="/dev", tags=["dev"])


@router.get("/mailbox")
def list_mailbox(limit: int = 50) -> list[dict[str, Any]]:
    """Every message the dev file mailbox has written, newest first.

    Mounted ONLY when EVERTOLD_DEV_MAILBOX_API=1 (see api/__init__.py). It hands out claim
    links, invite links and unsubscribe tokens in plaintext, so it is a credential dump by
    design — that is acceptable for a Playwright run against a throwaway database and
    acceptable nowhere else.
    """
    directory = get_settings().dev_mailbox_dir
    if not directory.is_dir():
        return []

    entries: list[dict[str, Any]] = []
    for path in sorted(directory.iterdir(), reverse=True)[:limit]:
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            logger.warning("Skipping unparseable dev mailbox file: %s", path)
            continue
        entry["file"] = path.name
        entries.append(entry)
    return entries


class RunJobsIn(BaseModel):
    #: Overrides the digest tick's clock. The e2e suite needs it: `run_digest_tick`'s window
    #: ends at a fixed weekday+hour, and a spec publishing an entry and sweeping for it minutes
    #: later — both "today" at whatever real time the suite happens to run — cannot otherwise
    #: land inside that window without either skipping the tick ("not yet") or missing the
    #: entry (window closed before it was published). Passing a `now` late enough in the day
    #: sidesteps both. Real production traffic never sends this field.
    now: datetime | None = None


@router.post("/run-jobs")
def run_jobs(db: DbDep, payload: RunJobsIn | None = None) -> dict[str, int]:
    """Run the digest sweep and the email worker once, synchronously.

    Exists so the e2e suite is driven by assertions rather than by sleeps. Behind the same
    flag as the mailbox route, and equally unfit for production.
    """
    now = payload.now if payload is not None else None
    queued = run_digest_tick(db, now=now)
    sent, failed = run_email_tick(db, now=now)
    return {"digest_queued": queued, "sent": sent, "failed": failed}


class BulkEntriesIn(BaseModel):
    journal_id: str
    # Clamped at 1000: this exists to provoke a "large journal" state for the e2e suite, not
    # to be a general-purpose data loader. A larger request is a 422, not a silently truncated
    # write.
    count: int = Field(ge=1, le=1000)


class StewardIn(BaseModel):
    display_name: str
    password: str


@seed_router.post("/steward", status_code=201)
def create_steward(db: DbDep, payload: StewardIn) -> dict[str, str]:
    """Create a second bare Steward, with no journal, for the e2e suite only.

    Mounted ONLY when EVERTOLD_DEV_SEED_API=1. The `/journal`-less twin of
    `/steward-with-journal` below — exists so `multi-role.spec.ts` can exercise
    `POST /admin/people/{id}/journal`'s UI path against an isolated Steward the rest of the
    suite never touches, for the same reason that route exists rather than reusing the shared
    bootstrapped Steward.
    """
    person = service.create_steward(
        db, display_name=payload.display_name, password=payload.password
    )
    return {"person_id": person.id}


class StewardWithJournalIn(BaseModel):
    display_name: str
    password: str


@seed_router.post("/steward-with-journal", status_code=201)
def create_steward_with_journal(db: DbDep, payload: StewardWithJournalIn) -> dict[str, str]:
    """Create a second Steward who also writes their own journal, for the e2e suite only.

    Mounted ONLY when EVERTOLD_DEV_SEED_API=1 (see main.py::create_app). The public bootstrap
    flow (`api/auth.py::bootstrap`) permits exactly one Steward, so this is the only way the
    e2e suite can exercise "a Steward who writes" without mutating the shared bootstrapped
    Steward every other spec assumes owns no journal — see
    `people/service.py::create_steward_with_journal` for why that state is otherwise valid.
    """
    person, journal = service.create_steward_with_journal(
        db, display_name=payload.display_name, password=payload.password
    )
    return {"person_id": person.id, "journal_id": journal.id}


@seed_router.post("/bulk-entries")
def create_bulk_entries(db: DbDep, payload: BulkEntriesIn) -> dict[str, int]:
    """Write deterministic filler entries onto an existing journal for large-list testing.

    Mounted ONLY when EVERTOLD_DEV_SEED_API=1 (see main.py::create_app). Reuses the same
    deterministic generator as `just demo-seed -Bulk`, targeted at an arbitrary journal_id
    instead of Marjorie's, so the e2e suite can provoke a 500-entry journal for any Journaler
    it just created without 500 sequential HTTP writes.
    """
    journal = db.get(Journal, payload.journal_id)
    if journal is None:
        raise HTTPException(status_code=404, detail="No journal with that id.")

    created = seed_bulk_for_journal(db, journal.journaler_person_id, journal.id, payload.count)
    return {"created": created}
