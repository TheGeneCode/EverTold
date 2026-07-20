import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from evertold import __version__
from evertold.db import get_session

logger = logging.getLogger(__name__)

router = APIRouter()


class DatabaseHealth(BaseModel):
    connected: bool
    journal_mode: str
    schema_revision: str | None


class HealthReport(BaseModel):
    status: str
    version: str
    database: DatabaseHealth


def _schema_revision(session: Session) -> str | None:
    """The applied Alembic revision, or None if the database has never been migrated.

    An unmigrated database is a health signal worth reporting, not a reason to 500 —
    so a missing alembic_version table degrades to None rather than propagating.
    """
    try:
        return session.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
    except OperationalError:
        logger.warning("No alembic_version table; database has not been migrated")
        return None


@router.get("/health")
def read_health(session: Annotated[Session, Depends(get_session)]) -> HealthReport:
    session.execute(text("SELECT 1"))
    journal_mode = session.execute(text("PRAGMA journal_mode")).scalar_one()
    schema_revision = _schema_revision(session)
    logger.info(
        "Health check ok (journal_mode=%s, schema_revision=%s)", journal_mode, schema_revision
    )
    return HealthReport(
        status="ok",
        version=__version__,
        database=DatabaseHealth(
            connected=True, journal_mode=journal_mode, schema_revision=schema_revision
        ),
    )
