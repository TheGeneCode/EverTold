"""Seed life facts: confirmed, suggested, and trashed, for both journals."""

from sqlalchemy.orm import Session

from evertold.demo_seed.personas import DemoWorld
from evertold.facts.service import suggest_fact, trash_fact, upsert_fact
from evertold.models import LifeFactKind, Relation
from evertold.prompts.facts import ROLE_HOMETOWN, ROLE_SELF


def seed_facts(session: Session, world: DemoWorld) -> None:
    marjorie_id = world.person_ids["marjorie"]
    marjorie_journal_id = world.journal_ids["marjorie"]
    harold_id = world.person_ids["harold"]
    harold_journal_id = world.journal_ids["harold"]

    upsert_fact(
        session,
        marjorie_id,
        marjorie_journal_id,
        kind=LifeFactKind.person,
        name="Marjorie",
        role=ROLE_SELF,
        birth_year=1942,
    )
    upsert_fact(
        session,
        marjorie_id,
        marjorie_journal_id,
        kind=LifeFactKind.place,
        name="Dayton",
        role=ROLE_HOMETOWN,
    )
    upsert_fact(
        session,
        marjorie_id,
        marjorie_journal_id,
        kind=LifeFactKind.person,
        name="Harold",
        relation=Relation.spouse,
        birth_year=1940,
    )
    upsert_fact(
        session,
        marjorie_id,
        marjorie_journal_id,
        kind=LifeFactKind.person,
        name="Alan",
        relation=Relation.sibling,
        birth_year=1938,
    )
    upsert_fact(
        session,
        marjorie_id,
        marjorie_journal_id,
        kind=LifeFactKind.person,
        name="Ruth",
        relation=Relation.sibling,
        birth_year=1944,
    )
    upsert_fact(
        session,
        marjorie_id,
        marjorie_journal_id,
        kind=LifeFactKind.person,
        name="Nina",
        relation=Relation.child,
        birth_year=1968,
    )
    upsert_fact(
        session,
        marjorie_id,
        marjorie_journal_id,
        kind=LifeFactKind.person,
        name="Biscuit",
        relation=Relation.pet,
    )
    upsert_fact(
        session, marjorie_id, marjorie_journal_id, kind=LifeFactKind.place, name="Lake Erie"
    )
    upsert_fact(
        session,
        marjorie_id,
        marjorie_journal_id,
        kind=LifeFactKind.event,
        name="The county fair",
        start_year=1959,
        end_year=1959,
    )
    upsert_fact(
        session,
        marjorie_id,
        marjorie_journal_id,
        kind=LifeFactKind.freeform,
        name="Sunday roast at noon, always",
    )

    upsert_fact(
        session,
        harold_id,
        harold_journal_id,
        kind=LifeFactKind.person,
        name="Harold",
        role=ROLE_SELF,
        birth_year=1940,
    )
    upsert_fact(
        session,
        harold_id,
        harold_journal_id,
        kind=LifeFactKind.place,
        name="Toledo",
        role=ROLE_HOMETOWN,
    )
    upsert_fact(
        session,
        harold_id,
        harold_journal_id,
        kind=LifeFactKind.person,
        name="Marjorie",
        relation=Relation.spouse,
        birth_year=1942,
    )

    suggest_fact(
        session,
        world.person_ids["ruth"],
        marjorie_journal_id,
        kind=LifeFactKind.person,
        name="Great-aunt Edith",
        relation=Relation.other,
        birth_year=1911,
    )

    throwaway = upsert_fact(
        session,
        marjorie_id,
        marjorie_journal_id,
        kind=LifeFactKind.freeform,
        name="An old note that was wrong",
    )
    trash_fact(session, marjorie_id, marjorie_journal_id, throwaway.id)
