"""Steward control over the voice-recording and transcription switches."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from evertold import features
from evertold.api.schemas import AdminFeaturesOut, AdminFeaturesPatch
from evertold.attachments.transcriber_presence import get_presence
from evertold.db import get_session

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


def _out(db: Session, state: features.Features) -> AdminFeaturesOut:
    presence = get_presence(db)
    return AdminFeaturesOut(
        voice_recording=state.voice_recording,
        transcription_switch=state.transcription_switch,
        transcription_host_ready=state.transcription_host_ready,
        transcriber_missing=presence.missing,
        transcriber_last_contact_at=presence.last_contact_at,
        recordings_waiting=presence.waiting,
    )


@router.get("/features")
def get_admin_features(db: DbDep) -> AdminFeaturesOut:
    return _out(db, features.get_features(db))


@router.patch("/features")
def patch_admin_features(payload: AdminFeaturesPatch, db: DbDep) -> AdminFeaturesOut:
    """Only sent keys change (`model_fields_set`), like the notification prefs patch."""
    sent = payload.model_fields_set
    state = features.set_features(
        db,
        voice_recording=payload.voice_recording if "voice_recording" in sent else None,
        transcription=payload.transcription_switch if "transcription_switch" in sent else None,
    )
    return _out(db, state)
