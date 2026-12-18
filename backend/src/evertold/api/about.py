"""What this instance is and where its source lives — public, no database, no session.

The About screen reads this to make the AGPL-3.0 §13 source offer, so it must answer for a
signed-out visitor too. Listed in docs/ops/HARDENING.md
§ What a stranger can learn without signing in.
"""

import logging

from fastapi import APIRouter
from pydantic import BaseModel

from evertold import __version__
from evertold.config import get_settings

logger = logging.getLogger(__name__)

router = APIRouter()

#: SPDX identifier; mirrors `license` in backend/pyproject.toml and the root LICENSE.
LICENCE = "AGPL-3.0-or-later"


class AboutReport(BaseModel):
    name: str
    version: str
    licence: str
    source_url: str


@router.get("/about")
def read_about() -> AboutReport:
    return AboutReport(
        name="Evertold", version=__version__, licence=LICENCE, source_url=get_settings().source_url
    )
