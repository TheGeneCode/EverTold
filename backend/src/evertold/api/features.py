"""Feature switches as any signed-in person sees them (effective values only)."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from evertold import features
from evertold.api.schemas import FeaturesOut
from evertold.attachments.transcriber_presence import get_presence
from evertold.auth.deps import CurrentPersonDep
from evertold.db import get_session

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


@router.get("/features")
def get_features(current: CurrentPersonDep, db: DbDep) -> FeaturesOut:
    """Any role may read; the Steward's raw choices live at `/api/admin/features`."""
    state = features.get_features(db)
    return FeaturesOut(
        voice_recording=state.voice_recording,
        transcription=state.transcription,
        transcriber_missing=get_presence(db).missing,
    )
