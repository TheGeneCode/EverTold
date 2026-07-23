"""The idempotent reservoir loader against a migrated database."""

import pytest
from factories import make_journal, make_person
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from evertold.models import Prompt, PromptSource, ReservoirPrompt
from evertold.prompts import reservoir as reservoir_module
from evertold.prompts.reservoir import load_reservoir, load_seed_rows


def _count(session: Session) -> int:
    return session.execute(select(func.count()).select_from(ReservoirPrompt)).scalar_one()


def test_load_is_idempotent(db_session: Session) -> None:
    row_count = len(load_seed_rows())

    load_reservoir(db_session)
    assert _count(db_session) == row_count

    # A second load must upsert in place, never duplicate.
    load_reservoir(db_session)
    assert _count(db_session) == row_count


def test_load_updates_text(db_session: Session) -> None:
    load_reservoir(db_session)
    fixture = load_seed_rows()[0]
    target_id = fixture["id"]

    stored = db_session.get(ReservoirPrompt, target_id)
    assert stored is not None
    stored.text = "stale wording that no longer matches the fixture"
    db_session.commit()

    load_reservoir(db_session)

    refreshed = db_session.get(ReservoirPrompt, target_id)
    assert refreshed is not None
    # Same row (id/link preserved), wording reset to the fixture value.
    assert refreshed.id == target_id
    assert refreshed.text == fixture["text"]


def test_load_leaves_orphan_row_untouched(db_session: Session) -> None:
    """A DB row whose id is no longer in the fixture (e.g. retired content) is neither
    deleted nor mutated — load_reservoir only builds its `existing` map to decide
    insert-vs-update, it never diffs the other direction. This is the documented
    contract ("upsert, not sync"): deleting would break any Prompt.reservoir_prompt_id
    still pointing at it.
    """
    row_count = len(load_seed_rows())
    orphan = ReservoirPrompt(
        id="res-orphan-9999",
        text="A retired prompt no longer in the fixture.",
        category="wisdom",
        era_min_age=None,
        era_max_age=None,
        requires_facts=[],
    )
    db_session.add(orphan)
    db_session.commit()

    load_reservoir(db_session)

    assert _count(db_session) == row_count + 1
    still_there = db_session.get(ReservoirPrompt, "res-orphan-9999")
    assert still_there is not None
    assert still_there.text == "A retired prompt no longer in the fixture."


def test_prompt_fk_link_survives_content_reload(db_session: Session) -> None:
    """A Prompt drawn from the reservoir keeps a valid reservoir_prompt_id, and sees the
    refreshed wording through the FK, after the reservoir content is re-loaded — the
    scenario load_reservoir's own docstring calls out ("answered prompts keep their
    reservoir_prompt_id link intact"). The id is stable across reloads, so the FK never
    dangles even though the row's other columns are overwritten in place.
    """
    load_reservoir(db_session)
    target_id = load_seed_rows()[0]["id"]

    person = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, person)
    prompt = Prompt(
        journal_id=journal.id,
        source=PromptSource.reservoir,
        template_text="placeholder",
        rendered_text="placeholder",
        reservoir_prompt_id=target_id,
    )
    db_session.add(prompt)
    db_session.commit()
    prompt_id = prompt.id

    # Mutate the reservoir row directly, as if it were stale, then reload.
    stored = db_session.get(ReservoirPrompt, target_id)
    assert stored is not None
    stored.text = "stale wording"
    db_session.commit()

    load_reservoir(db_session)

    refreshed_prompt = db_session.get(Prompt, prompt_id)
    assert refreshed_prompt is not None
    assert refreshed_prompt.reservoir_prompt_id == target_id
    linked = db_session.get(ReservoirPrompt, refreshed_prompt.reservoir_prompt_id)
    assert linked is not None
    assert linked.text == load_seed_rows()[0]["text"]


def test_load_reservoir_is_all_or_nothing_on_bad_row(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A single content bug (here: a NOT NULL column left null) is only caught at the
    final `session.commit()`, by which point every valid row has already been staged
    via `session.add()`. The failing commit rolls back the whole transaction, so no
    row loads at all — not just the bad one. Documented as an observation: main.py's
    `except OperationalError` around load_reservoir would NOT catch this (IntegrityError
    is a different exception), so a bad fixture row crashes boot rather than degrading.
    """
    good_rows = load_seed_rows()[:5]
    bad_rows = [
        *good_rows,
        {
            "id": "res-wisdom-9998",
            "text": "A row missing its required category.",
            "category": None,  # violates ReservoirPrompt.category NOT NULL
            "era_min_age": None,
            "era_max_age": None,
            "requires_facts": [],
        },
    ]
    monkeypatch.setattr(reservoir_module, "load_seed_rows", lambda: bad_rows)

    with pytest.raises(IntegrityError):
        load_reservoir(db_session)

    db_session.rollback()
    assert _count(db_session) == 0
