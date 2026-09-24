"""Steward administration of a person's signed-in devices: list, rename, revoke."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from evertold.api.schemas import DeviceOut, DevicePatch
from evertold.auth.deps import StewardDep
from evertold.auth.sessions import revoke_session
from evertold.db import get_session
from evertold.models import RevokeReason
from evertold.people import service

logger = logging.getLogger(__name__)

router = APIRouter()

DbDep = Annotated[Session, Depends(get_session)]


# --- devices --------------------------------------------------------------------------


@router.get("/people/{person_id}/devices")
def list_devices(person_id: str, current: StewardDep, db: DbDep) -> list[DeviceOut]:
    service.get_person(db, person_id)
    return [
        DeviceOut(
            id=device.id,
            label=device.label,
            created_at=device.created_at,
            last_seen_at=device.last_seen_at,
            revoked_at=device.revoked_at,
            is_current=device.id == current.session.id,
        )
        for device in service.list_devices(db, person_id)
    ]


@router.patch("/devices/{device_session_id}")
def rename_device(
    device_session_id: str, payload: DevicePatch, current: StewardDep, db: DbDep
) -> DeviceOut:
    """Override the UA-derived label, e.g. to tell two same-model iPhones apart."""
    device = service.rename_device(db, device_session_id=device_session_id, label=payload.label)
    logger.info("Steward %s renamed device %s", current.person.id, device_session_id)
    return DeviceOut(
        id=device.id,
        label=device.label,
        created_at=device.created_at,
        last_seen_at=device.last_seen_at,
        revoked_at=device.revoked_at,
        is_current=device.id == current.session.id,
    )


@router.delete("/devices/{device_session_id}")
def revoke_device(device_session_id: str, current: StewardDep, db: DbDep) -> DeviceOut:
    """Revoke a device. Idempotent.

    A Steward killing a lost laptop from a second device is the normal case, so this does
    perform the revocation even when the target is the caller's own session — but the
    response flags `is_current` so the UI can warn about signing itself out.
    """
    device = service.get_device(db, device_session_id)
    is_current = device.id == current.session.id
    revoke_session(db, device, reason=RevokeReason.steward)
    return DeviceOut(
        id=device.id,
        label=device.label,
        created_at=device.created_at,
        last_seen_at=device.last_seen_at,
        revoked_at=device.revoked_at,
        is_current=is_current,
    )
