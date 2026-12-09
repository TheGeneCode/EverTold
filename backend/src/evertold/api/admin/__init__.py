"""Steward-only administration: people, links, devices, and audiences.

`get_current_steward` is declared on the **router**, not on individual routes, so a future
endpoint added here cannot forget the privilege check.

A Journaler or Viewer hitting these routes gets 403 rather than 404: they are already known
to be signed in, so there is nothing to hide by pretending the route does not exist. That is
the opposite of the entry rules, where invisibility must look like nonexistence.
"""

from fastapi import APIRouter, Depends

from evertold.api.admin import (
    data_safety,
    devices,
    facts,
    features,
    journals,
    links,
    mail,
    people,
    prompts,
)
from evertold.auth.deps import get_current_steward

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(get_current_steward)],
)

for _module in (people, links, mail, data_safety, devices, journals, prompts, facts, features):
    router.include_router(_module.router)
