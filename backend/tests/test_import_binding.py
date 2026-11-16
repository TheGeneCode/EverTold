"""`importer/binding.py`: an archive may only touch the journal it names (BACKLOG #29).

Driven through `build_plan` (which runs the guard first) against an archive exported from one
journal and then hand-edited to reach into a second journal on the same instance.
"""

from collections.abc import Callable
from typing import Any

import pytest
from factories import (
    make_audience,
    make_entry,
    make_journal,
    make_life_fact,
    make_person,
    make_prompt,
    make_reaction,
    share_entry,
)
from sqlalchemy.orm import Session
from test_import_plan import _edit_member, _export_bytes, _set_record_fields, plan_for

from evertold.importer.plan import ImportPlanError
from evertold.models import Journal, Visibility

_MATCH = "different journal"


def _two_journals(session: Session) -> tuple[Journal, Journal, str]:
    """Journal A (the archive's) and an unrelated journal B on the same instance."""
    journaler_a = make_person(session, name="ja")
    journal_a = make_journal(session, journaler_a, title="A")
    journal_b = make_journal(session, make_person(session, name="jb"), title="B")
    return journal_a, journal_b, journaler_a.id


def _set_journal_fields(**fields: Any) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def mutate(record: dict[str, Any]) -> dict[str, Any]:
        record.update(fields)
        return record

    return mutate


def test_binding_refuses_an_entry_id_that_lives_in_another_journal(db_session: Session) -> None:
    journal_a, journal_b, journaler_id = _two_journals(db_session)
    entry = make_entry(db_session, journal_a)
    payload = _export_bytes(db_session, journaler_id, journal_a.id)
    entry.journal_id = journal_b.id
    db_session.commit()

    with pytest.raises(ImportPlanError, match=_MATCH):
        plan_for(db_session, payload)


def test_binding_refuses_a_reaction_id_that_hangs_off_another_journals_entry(
    db_session: Session,
) -> None:
    journal_a, journal_b, journaler_id = _two_journals(db_session)
    fan = make_person(db_session, name="fan")
    reaction_a = make_reaction(db_session, make_entry(db_session, journal_a), fan)
    foreign_reaction = make_reaction(db_session, make_entry(db_session, journal_b), fan, emoji="🫂")
    payload = _export_bytes(db_session, journaler_id, journal_a.id)
    payload = _edit_member(
        payload, "data/reactions.json", _set_record_fields(reaction_a.id, id=foreign_reaction.id)
    )

    with pytest.raises(ImportPlanError, match=_MATCH):
        plan_for(db_session, payload)


def test_binding_refuses_a_journal_record_with_a_different_id_to_the_manifest(
    db_session: Session,
) -> None:
    journal_a, _journal_b, journaler_id = _two_journals(db_session)
    payload = _export_bytes(db_session, journaler_id, journal_a.id)
    payload = _edit_member(payload, "data/journal.json", _set_journal_fields(id="someone-elses"))

    with pytest.raises(ImportPlanError, match=_MATCH):
        plan_for(db_session, payload)


def test_binding_refuses_a_prompt_sourced_from_another_journals_life_fact(
    db_session: Session,
) -> None:
    journal_a, journal_b, journaler_id = _two_journals(db_session)
    prompt = make_prompt(db_session, journal_a)
    foreign_fact = make_life_fact(db_session, journal_b)
    payload = _export_bytes(db_session, journaler_id, journal_a.id)
    payload = _edit_member(
        payload, "data/prompts.json", _set_record_fields(prompt.id, source_fact_id=foreign_fact.id)
    )

    with pytest.raises(ImportPlanError, match=_MATCH):
        plan_for(db_session, payload)


def test_binding_allows_a_reference_that_exists_nowhere(db_session: Session) -> None:
    """A dangling reference is apply's to null out; only one resolving into another journal is
    refused."""
    journal_a, _journal_b, journaler_id = _two_journals(db_session)
    prompt = make_prompt(db_session, journal_a)
    payload = _export_bytes(db_session, journaler_id, journal_a.id)
    payload = _edit_member(
        payload, "data/prompts.json", _set_record_fields(prompt.id, source_fact_id="no-such-fact")
    )

    plan_for(db_session, payload)


def test_binding_refuses_a_default_audience_in_another_journal(db_session: Session) -> None:
    journal_a, journal_b, journaler_id = _two_journals(db_session)
    foreign_audience = make_audience(db_session, journal_b, [make_person(db_session, name="x")])
    payload = _export_bytes(db_session, journaler_id, journal_a.id)
    payload = _edit_member(
        payload,
        "data/journal.json",
        _set_journal_fields(default_audience_id=foreign_audience.id),
    )

    with pytest.raises(ImportPlanError, match=_MATCH):
        plan_for(db_session, payload)


def test_binding_refuses_an_entry_share_aimed_at_another_journals_audience(
    db_session: Session,
) -> None:
    journal_a, journal_b, journaler_id = _two_journals(db_session)
    viewer = make_person(db_session, name="viewer")
    own_audience = make_audience(db_session, journal_a, [viewer], name="own")
    foreign_audience = make_audience(db_session, journal_b, [viewer], name="foreign")
    entry = make_entry(db_session, journal_a, visibility=Visibility.custom)
    share = share_entry(db_session, entry, audience=own_audience)
    payload = _export_bytes(db_session, journaler_id, journal_a.id)
    payload = _edit_member(
        payload,
        "data/entry_shares.json",
        _set_record_fields(share.id, audience_id=foreign_audience.id),
    )

    with pytest.raises(ImportPlanError, match=_MATCH):
        plan_for(db_session, payload)
