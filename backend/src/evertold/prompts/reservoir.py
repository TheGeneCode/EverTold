"""Load the reservoir fixture into the reservoir_prompt table. Idempotent by id."""

import json
from importlib.resources import files
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.models import ReservoirPrompt

_SEED = files("evertold.prompts").joinpath("reservoir_seed.json")


def load_seed_rows() -> list[dict[str, Any]]:
    """The parsed fixture. Separated so the lint test can read it without a DB."""
    return json.loads(_SEED.read_text(encoding="utf-8"))


def load_reservoir(session: Session) -> int:
    """Upsert every fixture row by id. Returns the number of rows inserted or updated.

    Upsert (not insert-if-empty) so editing a prompt's wording in the fixture propagates on
    the next boot without a manual reset, while answered prompts keep their reservoir_prompt_id
    link intact (the id never changes).
    """
    rows = load_seed_rows()
    existing = {rp.id: rp for rp in session.execute(select(ReservoirPrompt)).scalars()}
    for row in rows:
        rp = existing.get(row["id"])
        if rp is None:
            session.add(ReservoirPrompt(**row))
        else:
            rp.text = row["text"]
            rp.category = row["category"]
            rp.era_min_age = row.get("era_min_age")
            rp.era_max_age = row.get("era_max_age")
            rp.requires_facts = row.get("requires_facts", [])
    session.commit()
    return len(rows)
