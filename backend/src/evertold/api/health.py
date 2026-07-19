import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from evertold import __version__
from evertold.db import get_session

logger = logging.getLogger(__name__)

router = APIRouter()


class DatabaseHealth(BaseModel):
    connected: bool
    journal_mode: str


class HealthReport(BaseModel):
    status: str
    version: str
    database: DatabaseHealth


@router.get("/health")
def read_health(session: Annotated[Session, Depends(get_session)]) -> HealthReport:
    session.execute(text("SELECT 1"))
    journal_mode = session.execute(text("PRAGMA journal_mode")).scalar_one()
    logger.info("Health check ok (journal_mode=%s)", journal_mode)
    return HealthReport(
        status="ok",
        version=__version__,
        database=DatabaseHealth(connected=True, journal_mode=journal_mode),
    )
