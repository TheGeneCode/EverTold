"""Feature-switch wire shapes: effective values for everyone, raw choices for the Steward."""

from datetime import datetime

from pydantic import BaseModel


class FeaturesOut(BaseModel):
    """The *effective* values — all a Journaler/Viewer device needs."""

    voice_recording: bool
    transcription: bool
    # Recordings wait and no Transcriber has called for a long time: the app must not promise
    # the words "in a little while".
    transcriber_missing: bool


class AdminFeaturesOut(BaseModel):
    """The Steward's raw choices, whether the host has a transcriber token, and whether a
    Transcriber is actually calling (`attachments/transcriber_presence.py`)."""

    voice_recording: bool
    transcription_switch: bool
    transcription_host_ready: bool
    transcriber_missing: bool
    transcriber_last_contact_at: datetime | None
    recordings_waiting: int


class AdminFeaturesPatch(BaseModel):
    """Applied by `model_fields_set`: only the keys sent change."""

    voice_recording: bool | None = None
    transcription_switch: bool | None = None
