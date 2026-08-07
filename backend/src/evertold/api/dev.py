import json
import logging
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.db import get_session
from evertold.jobs.digest import run_digest_tick
from evertold.mail.worker import run_email_tick

logger = logging.getLogger(__name__)

DbDep = Annotated[Session, Depends(get_session)]

router = APIRouter(prefix="/dev", tags=["dev"])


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
