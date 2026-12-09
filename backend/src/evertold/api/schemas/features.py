"""Feature-switch wire shapes: effective values for everyone, raw choices for the Steward."""

from pydantic import BaseModel


class FeaturesOut(BaseModel):
    """The *effective* values — all a Journaler/Viewer device needs."""

    voice_recording: bool
    transcription: bool


class AdminFeaturesOut(BaseModel):
    """The Steward's raw choices, plus whether the host has a transcriber token."""

    voice_recording: bool
    transcription_switch: bool
    transcription_host_ready: bool


class AdminFeaturesPatch(BaseModel):
    """Applied by `model_fields_set`: only the keys sent change."""

    voice_recording: bool | None = None
    transcription_switch: bool | None = None
