"""Life facts, resolved once into the immutable value the template engine reads.

`build_context` is the *only* place that decides which facts are eligible: confirmed and
not tombstoned. Phase 3 adds `status`; until then every fact counts as confirmed, which is
why the check is written defensively with `getattr`.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from evertold.models import LifeFact, Relation

# `life_fact.role` values with exactly one meaningful holder per journal (phase 3 adds the
# column). Anything else is a collection member, keyed by `relation`.
ROLE_SELF = "self"
ROLE_HOMETOWN = "hometown"


@dataclass(frozen=True)
class FactRef:
    """One fact, flattened to what a template may read about it."""

    id: str
    name: str
    birth_year: int | None = None
    death_year: int | None = None
    start_year: int | None = None
    end_year: int | None = None


@dataclass(frozen=True)
class FactContext:
    """Everything the engine may know about one journal. Immutable and cheap to build."""

    name: str | None = None
    birth_year: int | None = None
    hometown: str | None = None
    spouse: str | None = None
    self_fact_id: str | None = None
    hometown_fact_id: str | None = None
    spouse_fact_id: str | None = None
    # Keyed by `Relation` value ("sibling", "child", …). Every listed relation is present,
    # possibly as an empty tuple, so a lookup never needs a `.get(..., ())` at every call
    # site.
    collections: Mapping[str, tuple[FactRef, ...]] = field(default_factory=dict)

    def collection(self, relation: str) -> tuple[FactRef, ...]:
        return self.collections.get(relation, ())


EMPTY_CONTEXT = FactContext(collections={relation.value: () for relation in Relation})


def _is_eligible(fact: LifeFact) -> bool:
    """Confirmed and live. A Viewer's unconfirmed suggestion never personalizes anything."""
    if fact.deleted_at is not None:
        return False
    status = getattr(fact, "status", "confirmed")
    return str(status) == "confirmed"


def _sort_key(fact: LifeFact) -> tuple[int, int, str, str]:
    """Oldest first, unknown years last, then by name then id.

    Deterministic ordering is not cosmetic: fan-out queues one prompt per member in this
    order, and the phase-2 conformance fixture pins the resulting sequence exactly.
    """
    known = 0 if fact.birth_year is not None else 1
    return (known, fact.birth_year or 0, fact.name.casefold(), fact.id)


def _ref(fact: LifeFact) -> FactRef:
    return FactRef(
        id=fact.id,
        name=fact.name,
        birth_year=fact.birth_year,
        death_year=fact.death_year,
        start_year=fact.start_year,
        end_year=fact.end_year,
    )


def build_context(facts: Iterable[LifeFact]) -> FactContext:
    """Resolve a journal's life facts into a `FactContext`.

    Singletons (`self`, `hometown`) take the first eligible fact in sort order when a
    journal somehow holds two — a Steward correcting a duplicate should see a stable
    answer, not one that flips between renders.
    """
    eligible = sorted((fact for fact in facts if _is_eligible(fact)), key=_sort_key)

    collections: dict[str, list[FactRef]] = {relation.value: [] for relation in Relation}
    self_fact: LifeFact | None = None
    hometown_fact: LifeFact | None = None

    for fact in eligible:
        role = getattr(fact, "role", None)
        if role == ROLE_SELF and self_fact is None:
            self_fact = fact
            continue
        if role == ROLE_HOMETOWN and hometown_fact is None:
            hometown_fact = fact
            continue
        if fact.relation is not None:
            collections[fact.relation.value].append(_ref(fact))

    spouses = collections[Relation.spouse.value]
    return FactContext(
        name=self_fact.name if self_fact is not None else None,
        birth_year=self_fact.birth_year if self_fact is not None else None,
        hometown=hometown_fact.name if hometown_fact is not None else None,
        spouse=spouses[0].name if spouses else None,
        self_fact_id=self_fact.id if self_fact is not None else None,
        hometown_fact_id=hometown_fact.id if hometown_fact is not None else None,
        spouse_fact_id=spouses[0].id if spouses else None,
        collections={key: tuple(value) for key, value in collections.items()},
    )
