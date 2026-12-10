"""Photo captions are searchable: `attachment_fts(transcript, caption)` and its search pass."""

import sqlalchemy as sa
from factories import (
    make_attachment,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
)
from sqlalchemy.orm import Session

from evertold.attachments import service as attachments_service
from evertold.models import Visibility
from evertold.search import service as search_service
from evertold.search.maintenance import check_integrity


def _hits(session: Session, person_id: str, term: str) -> list:
    session.rollback()
    results = search_service.search(session, person_id, term)
    return [hit for group in results.groups for hit in group.hits]


def _world(session: Session, caption: str | None, **entry_kwargs):  # noqa: ANN003, ANN202
    journaler = make_person(session, name="j")
    viewer = make_person(session, name="v")
    journal = make_journal(session, journaler)
    make_grant(session, journal, viewer)
    make_audience(session, journal, [viewer], default=True)
    entry = make_entry(session, journal, body="a day out", **entry_kwargs)
    photo = make_attachment(session, entry, caption=caption)
    session.commit()
    return journaler, viewer, entry, photo


def test_caption_finds_entry(db_session: Session) -> None:
    _, viewer, entry, _ = _world(db_session, "Ruth's wedding")

    hits = _hits(db_session, viewer.id, "wedding")
    assert [h.entry.id for h in hits] == [entry.id]
    assert "wedding" in hits[0].snippet.text
    assert hits[0].snippet.marks


def test_trashed_photo_caption_not_found(db_session: Session) -> None:
    journaler, viewer, _, photo = _world(db_session, "Ruth's wedding")
    attachments_service.trash_attachment(db_session, journaler.id, photo.id)

    assert _hits(db_session, viewer.id, "wedding") == []


def test_caption_edit_reindexes(db_session: Session) -> None:
    journaler, viewer, entry, photo = _world(db_session, "picnic")
    attachments_service.set_caption(db_session, journaler.id, photo.id, "wedding")

    assert [h.entry.id for h in _hits(db_session, viewer.id, "wedding")] == [entry.id]
    assert _hits(db_session, viewer.id, "picnic") == []
    assert check_integrity(db_session) is True


def test_caption_respects_visibility(db_session: Session) -> None:
    journaler, viewer, _, _ = _world(db_session, "Ruth's wedding", visibility=Visibility.private)

    assert _hits(db_session, viewer.id, "wedding") == []
    assert len(_hits(db_session, journaler.id, "wedding")) == 1


def test_snippet_uses_first_marked_caption_by_position(db_session: Session) -> None:
    _, viewer, entry, _ = _world(db_session, None)
    # Inserted out of position order: the snippet must follow `position`, not insertion.
    make_attachment(db_session, entry, caption="wedding cake", position=1, sha256="b" * 64)
    make_attachment(db_session, entry, caption="wedding dress", position=0, sha256="c" * 64)
    db_session.commit()

    hits = _hits(db_session, viewer.id, "wedding")
    assert [h.entry.id for h in hits] == [entry.id]
    assert hits[0].snippet.text.startswith("wedding dress")


def test_caption_column_indexed_separately(db_session: Session) -> None:
    _world(db_session, "Ruth's wedding")
    count = db_session.execute(
        sa.text("SELECT count(*) FROM attachment_fts WHERE attachment_fts MATCH 'caption:wedding'")
    ).scalar_one()
    assert count == 1
