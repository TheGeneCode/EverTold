"""Steward feature switches: voice recording and transcription.

Both default **on** (a missing `app_setting` row means on — `DEFAULTS` is the single place to
change that). They are independent: a family can keep recording with transcription off (a host
that cannot run Whisper), or the reverse.

Contract for everything that reads these (phases 2-6): **off** hides the recorder and stops
*new* transcription jobs and worker claims. It never hides, blocks or deletes anything that
already exists — recordings stay playable, transcripts stay readable and searchable, and a
recording already on a phone still uploads (memories are sacred; a switch flipped after a person
pressed Record must not lose their voice). Pending jobs wait and resume if the switch returns.
"""

import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from evertold.app_settings import read_setting, setting_written_at, write_setting
from evertold.config import get_settings

logger = logging.getLogger(__name__)

_VOICE_KEY = "voice_recording_enabled"
_TRANSCRIPTION_KEY = "transcription_enabled"

DEFAULTS: dict[str, bool] = {_VOICE_KEY: True, _TRANSCRIPTION_KEY: True}


@dataclass(frozen=True)
class Features:
    voice_recording: bool  # Steward switch, default True: show the recorder
    transcription_switch: bool  # the Steward's raw choice, what the admin toggle shows
    transcription: bool  # EFFECTIVE: transcription_switch AND host token present
    transcription_host_ready: bool  # token present — lets the admin UI explain a greyed switch


def _read(session: Session, key: str) -> bool:
    value = read_setting(session, key)
    return DEFAULTS[key] if value is None else value == "1"


def get_features(session: Session) -> Features:
    switch = _read(session, _TRANSCRIPTION_KEY)
    host_ready = get_settings().transcription_available
    return Features(
        voice_recording=_read(session, _VOICE_KEY),
        transcription_switch=switch,
        transcription=switch and host_ready,
        transcription_host_ready=host_ready,
    )


def voice_recording_enabled(session: Session) -> bool:
    return get_features(session).voice_recording


def transcription_enabled(session: Session) -> bool:
    return get_features(session).transcription


def transcription_switched_at(session: Session) -> datetime | None:
    """When the Steward last set the transcription switch; None if it was never touched."""
    return setting_written_at(session, _TRANSCRIPTION_KEY)


def set_features(
    session: Session,
    *,
    voice_recording: bool | None = None,
    transcription: bool | None = None,
) -> Features:
    """Upsert only the switches that were sent, commit, and return the new state."""
    for key, value in ((_VOICE_KEY, voice_recording), (_TRANSCRIPTION_KEY, transcription)):
        if value is None:
            continue
        text = "1" if value else "0"
        write_setting(session, key, text)
        logger.info("feature switch %s set to %s", key, text)
    session.commit()
    return get_features(session)
