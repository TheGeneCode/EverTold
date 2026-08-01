"""The two denormalisations a Viewer's screens depend on, and the mapper wiring behind them.

`Entry.answered_prompt` joins over a column that carries no ForeignKey, so the join is
hand-written and can fail in exactly one silent way: resolve to `None` forever instead of
erroring. `configure_mappers()` is the guard that turns that silence into a loud failure,
and the text assertions pin the rendered-vs-template distinction a leak would blur.
"""

from factories import make_journal, make_person, make_prompt
from sqlalchemy.orm import Session, configure_mappers

from evertold.models import Entry
from evertold.models.base import new_id


def test_mappers_configure() -> None:
    """The non-FK `primaryjoin` on `Entry.answered_prompt` must resolve at configure time.

    Without the `foreign()` annotation SQLAlchemy cannot tell which side is the many and
    raises here; a bad join that merely returned `None` at read time would sail past this,
    which is why the text assertions below exist too.
    """
    configure_mappers()


def test_answered_prompt_text_resolves(db_session: Session) -> None:
    journaler = make_person(db_session, name="Mary")
    journal = make_journal(db_session, journaler)
    prompt = make_prompt(
        db_session,
        journal,
        template_text="What do you remember about {milestone}?",
        rendered_text="What do you remember about your wedding day?",
    )
    entry = Entry(journal_id=journal.id, body="It rained.", answered_prompt_id=prompt.id)
    db_session.add(entry)
    db_session.commit()

    # `rendered_text`, never `template_text`: a reader must not be shown a raw `{milestone}`.
    assert entry.answered_prompt_text == "What do you remember about your wedding day?"
    assert entry.answered_prompt_text != prompt.template_text


def test_answered_prompt_text_is_none_without_a_prompt(db_session: Session) -> None:
    journaler = make_person(db_session, name="Mary")
    journal = make_journal(db_session, journaler)
    entry = Entry(journal_id=journal.id, body="A memory.", answered_prompt_id=None)
    db_session.add(entry)
    db_session.commit()

    assert entry.answered_prompt_text is None


def test_answered_prompt_text_survives_a_dangling_id(db_session: Session) -> None:
    """`answered_prompt_id` carries no FK, so it can legally name a row that does not exist
    (a prompt hard-deleted before v1's soft-delete rule, or a client-minted id that never
    landed). The join must resolve to `None`, not raise."""
    journaler = make_person(db_session, name="Mary")
    journal = make_journal(db_session, journaler)
    entry = Entry(journal_id=journal.id, body="A memory.", answered_prompt_id=new_id())
    db_session.add(entry)
    db_session.commit()

    assert entry.answered_prompt_text is None


def test_answered_prompt_text_does_not_leak_across_journals_when_forged(
    db_session: Session,
) -> None:
    """`answered_prompt_id` carries no ForeignKey, so a forged or corrupted value could name a
    prompt in a *different* journal. The relationship's `primaryjoin` is scoped to the entry's
    own journal (`Entry.journal_id == Prompt.journal_id`) precisely so that such a value
    resolves to `None` rather than leaking another journal's rendered question. `create_entry`
    guards the write path, but this read must not depend on every write path being correct
    forever — same defense-in-depth reasoning as the journal-scoped `default_audience_id` /
    `EntryShare.audience_id` checks in `journals/visibility.py`.
    """
    mary = make_person(db_session, name="Mary")
    mary_journal = make_journal(db_session, mary)
    other_journaler = make_person(db_session, name="Someone Else")
    other_journal = make_journal(db_session, other_journaler)
    foreign_prompt = make_prompt(
        db_session,
        other_journal,
        template_text="What do you remember about {something}?",
        rendered_text="A secret question belonging to another family entirely.",
    )
    entry = Entry(journal_id=mary_journal.id, body="A memory.")
    db_session.add(entry)
    db_session.flush()
    # Forged: never passed through create_entry's `answered_prompt.journal_id != journal_id`
    # guard. The same-journal scope on the relationship catches it anyway.
    entry.answered_prompt_id = foreign_prompt.id
    db_session.commit()

    assert entry.answered_prompt_text is None


def test_journaler_display_name(db_session: Session) -> None:
    journaler = make_person(db_session, name="Mary")
    journal = make_journal(db_session, journaler)

    assert journal.journaler_display_name == "Mary"
