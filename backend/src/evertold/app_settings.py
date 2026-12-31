"""Read and write one `app_setting` row: the only functions that touch the table.

Callers own their keys and what an absent key means (`features.py` for the Steward's switches,
`attachments/transcriber_presence.py` for what the server remembers about the Transcriber).
"""

from datetime import datetime

from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from evertold.models import AppSetting
from evertold.models.base import utcnow


def read_setting(session: Session, key: str) -> str | None:
    """The stored value, or None when the key was never written."""
    # Fresh from the database, never an identity-map copy: `write_setting` is a Core upsert, and
    # the session factory runs `expire_on_commit=False`.
    row = session.get(AppSetting, key, populate_existing=True)
    return None if row is None else row.value


def setting_written_at(session: Session, key: str) -> datetime | None:
    """When the key was last written, or None when it never was."""
    row = session.get(AppSetting, key, populate_existing=True)
    return None if row is None else row.updated_at


def write_setting(session: Session, key: str, value: str) -> None:
    """Insert or replace one setting. The caller commits.

    One upsert statement, not read-then-add: two workers making their first call at the same
    moment would otherwise both insert, and the loser's request would fail on the primary key.
    """
    now = utcnow()
    session.execute(
        insert(AppSetting)
        .values(key=key, value=value, updated_at=now)
        .on_conflict_do_update(
            index_elements=[AppSetting.key], set_={"value": value, "updated_at": now}
        )
    )
