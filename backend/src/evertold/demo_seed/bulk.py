"""Bulk filler entries for paging and search-volume testing. Deterministic across runs."""

import logging
import random
from datetime import date

from sqlalchemy.orm import Session

from evertold.demo_seed.personas import DemoWorld
from evertold.journals.service import create_entry, publish_entry
from evertold.models import OccurredPrecision

logger = logging.getLogger(__name__)

BULK_SEED = 1979

_SUBJECTS: tuple[str, ...] = (
    "the kitchen table",
    "grandma's quilt",
    "the old rocking chair",
    "the front porch",
    "the family cat",
    "the garden hose",
    "a shoebox of photographs",
    "the good china",
    "the woodstove",
    "the church picnic",
    "the clothesline",
    "the neighbor's dog",
    "a jar of buttons",
    "the piano bench",
)

_PLACES: tuple[str, ...] = (
    "the lake house",
    "the county fair",
    "the corner store",
    "grandpa's workshop",
    "the schoolyard",
    "the train station",
    "the old farmhouse",
    "the town square",
    "the fishing dock",
    "the back porch",
    "the general store",
    "the church hall",
)

_OBJECTS: tuple[str, ...] = (
    "a tin of biscuits",
    "a hand-me-down coat",
    "a box of old letters",
    "a pair of work boots",
    "a chipped teacup",
    "a wool blanket",
    "a bag of marbles",
    "a stack of hymnals",
    "a jar of preserves",
    "a spool of thread",
    "a coffee percolator",
    "a paper fan",
)


def seed_bulk(session: Session, world: DemoWorld, count: int) -> int:
    """Write `count` filler entries on Marjorie's journal and return how many were written."""
    marjorie_id = world.person_ids["marjorie"]
    journal_id = world.journal_ids["marjorie"]
    return seed_bulk_for_journal(session, marjorie_id, journal_id, count)


def seed_bulk_for_journal(session: Session, person_id: str, journal_id: str, count: int) -> int:
    """Write `count` filler entries on the given journal and return how many were written.

    A no-op returning 0 when `count <= 0`. Goes through the service layer rather than direct
    ORM inserts so `entry_fts` gets populated — that is the entire point of bulk data, which
    exists to give the Find screen paging and search-volume something to chew on.
    """
    if count <= 0:
        return 0

    # A fresh instance, not `random.seed()` on the module global, so two runs produce
    # byte-identical output without leaking RNG state into any other caller.
    rng = random.Random(BULK_SEED)

    for i in range(count):
        title = f"{rng.choice(_SUBJECTS).capitalize()} at {rng.choice(_PLACES)}"

        sentence_count = rng.randint(4, 8)
        sentences = []
        for _ in range(sentence_count):
            template = rng.choice(
                [
                    f"I still think about {rng.choice(_SUBJECTS)} whenever I pass "
                    f"{rng.choice(_PLACES)}.",
                    f"We kept {rng.choice(_OBJECTS)} near {rng.choice(_SUBJECTS)} for years.",
                    f"There was always {rng.choice(_OBJECTS)} waiting for us at "
                    f"{rng.choice(_PLACES)}.",
                    f"{rng.choice(_SUBJECTS).capitalize()} and {rng.choice(_OBJECTS)} "
                    f"remind me of {rng.choice(_PLACES)}.",
                ]
            )
            sentences.append(template)
        body = " ".join(sentences) + f" (memory {i + 1})"

        year = rng.randint(1948, 2004)
        occurred_start = date(year, rng.randint(1, 12), 1)

        entry = create_entry(
            session,
            person_id,
            journal_id,
            title=title,
            body=body,
            occurred_precision=OccurredPrecision.year,
            occurred_start=occurred_start,
        )
        publish_entry(session, person_id, entry.id)

    logger.info("Seeded %d bulk entries", count)
    return count
