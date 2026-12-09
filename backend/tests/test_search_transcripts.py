"""Spoken words are searchable: `attachment_fts` and `search.service._transcript_pass`."""

import sqlalchemy as sa
from factories import make_attachment, make_entry, make_journal, make_person
from sqlalchemy.orm import Session

from evertold.features import set_features
from evertold.models import AttachmentKind, Visibility, utcnow
from evertold.search import service as search_service
from evertold.search.maintenance import check_integrity, rebuild_index


def _match_count(session: Session, term: str) -> int:
    return session.execute(
        sa.text("SELECT count(*) FROM attachment_fts WHERE attachment_fts MATCH :t"), {"t": term}
    ).scalar_one()


def _recording(session: Session, entry, transcript: str | None):  # noqa: ANN001, ANN202
    attachment = make_attachment(
        session, entry, kind=AttachmentKind.audio, mime="audio/webm", original_filename=None
    )
    attachment.transcript = transcript
    session.commit()
    return attachment


def _hits(session: Session, person_id: str, term: str) -> list:
    session.rollback()
    results = search_service.search(session, person_id, term)
    return [hit for group in results.groups for hit in group.hits]


def test_attachment_fts_tracks_insert_update_delete(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    entry = make_entry(db_session, make_journal(db_session, journaler))
    attachment = _recording(db_session, entry, "he played the accordion")
    assert _match_count(db_session, "accordion") == 1

    attachment.transcript = "she sang a ballad"
    db_session.commit()
    assert _match_count(db_session, "accordion") == 0
    assert _match_count(db_session, "ballad") == 1

    db_session.delete(attachment)
    db_session.commit()
    assert _match_count(db_session, "ballad") == 0


def test_search_finds_entry_by_spoken_word_only(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    entry = make_entry(db_session, make_journal(db_session, journaler), body="a quiet evening")
    _recording(db_session, entry, "grandpa played the accordion on the porch")

    hits = _hits(db_session, journaler.id, "accordion")
    assert [h.entry.id for h in hits] == [entry.id]
    assert "accordion" in hits[0].snippet.text


def test_search_body_snippet_preferred_when_both_match(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    entry = make_entry(
        db_session, make_journal(db_session, journaler), body="the accordion was bright red"
    )
    _recording(db_session, entry, "he played the accordion")

    hits = _hits(db_session, journaler.id, "accordion")
    assert "bright red" in hits[0].snippet.text


def test_search_transcript_hit_respects_visibility(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    stranger = make_person(db_session, name="s")
    entry = make_entry(
        db_session,
        make_journal(db_session, journaler),
        visibility=Visibility.private,
        body="nothing here",
    )
    _recording(db_session, entry, "the accordion story")

    assert _hits(db_session, stranger.id, "accordion") == []
    assert len(_hits(db_session, journaler.id, "accordion")) == 1


def test_search_finds_spoken_word_with_both_switches_off(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    entry = make_entry(db_session, make_journal(db_session, journaler), body="plain")
    _recording(db_session, entry, "the accordion story")
    set_features(db_session, voice_recording=False, transcription=False)

    assert len(_hits(db_session, journaler.id, "accordion")) == 1


def test_search_ignores_trashed_recording(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    entry = make_entry(db_session, make_journal(db_session, journaler), body="plain")
    attachment = _recording(db_session, entry, "the accordion story")
    attachment.deleted_at = utcnow()
    db_session.commit()

    assert _hits(db_session, journaler.id, "accordion") == []


def test_rebuild_and_integrity_cover_attachment_fts(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    _recording(db_session, entry, "the accordion story")
    for name in ("ai", "ad", "au"):
        db_session.execute(sa.text(f"DROP TRIGGER attachment_fts_{name}"))
    other = make_entry(db_session, journal)
    _recording(db_session, other, "a ballad")
    db_session.commit()
    assert _match_count(db_session, "ballad") == 0

    assert rebuild_index(db_session) == 2
    assert _match_count(db_session, "ballad") == 1
    assert check_integrity(db_session) is True
