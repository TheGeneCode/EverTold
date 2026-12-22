"""`require_joinable_group`: who may reuse a client-minted shared-question group id.

Pure guard cases — session only, no HTTP. The trust boundary: a group id seen on somebody
else's prompt is useless to anyone but its asker, and reads exactly like an unreadable id.
"""

import pytest
from factories import make_journal, make_person, make_prompt
from sqlalchemy.orm import Session

from evertold.journals.service import ConflictStateError, NotFoundError
from evertold.models import Journal, Person
from evertold.models.base import new_id, utcnow
from evertold.prompts.tellings import require_joinable_group


def _world(session: Session) -> tuple[Person, Person, Journal, Journal]:
    ruth = make_person(session, name="Ruth")
    bob = make_person(session, name="Bob")
    grandma = make_journal(session, make_person(session, name="Grandma"))
    grandpa = make_journal(session, make_person(session, name="Grandpa"))
    return ruth, bob, grandma, grandpa


def test_guard_fresh_group_admitted(app_db: Session) -> None:
    ruth, _, grandma, _ = _world(app_db)
    require_joinable_group(app_db, ruth.id, grandma.id, new_id())


def test_guard_own_group_other_journal_admitted(app_db: Session) -> None:
    ruth, _, grandma, grandpa = _world(app_db)
    group = new_id()
    make_prompt(app_db, grandma, author_person_id=ruth.id, telling_group_id=group)
    require_joinable_group(app_db, ruth.id, grandpa.id, group)


def test_guard_foreign_group_not_found(app_db: Session) -> None:
    ruth, bob, grandma, grandpa = _world(app_db)
    group = new_id()
    make_prompt(app_db, grandma, author_person_id=bob.id, telling_group_id=group)
    with pytest.raises(NotFoundError):
        require_joinable_group(app_db, ruth.id, grandpa.id, group)


def test_guard_foreign_checked_before_duplicate(app_db: Session) -> None:
    ruth, bob, grandma, _ = _world(app_db)
    group = new_id()
    make_prompt(app_db, grandma, author_person_id=bob.id, telling_group_id=group)
    with pytest.raises(NotFoundError):
        require_joinable_group(app_db, ruth.id, grandma.id, group)


def test_guard_same_journal_twice_conflict(app_db: Session) -> None:
    ruth, _, grandma, _ = _world(app_db)
    group = new_id()
    make_prompt(app_db, grandma, author_person_id=ruth.id, telling_group_id=group)
    with pytest.raises(ConflictStateError):
        require_joinable_group(app_db, ruth.id, grandma.id, group)


def test_guard_counts_trashed_prompts(app_db: Session) -> None:
    ruth, bob, grandma, grandpa = _world(app_db)
    group = new_id()
    trashed = make_prompt(app_db, grandma, author_person_id=bob.id, telling_group_id=group)
    trashed.deleted_at = utcnow()
    app_db.commit()
    with pytest.raises(NotFoundError):
        require_joinable_group(app_db, ruth.id, grandpa.id, group)
