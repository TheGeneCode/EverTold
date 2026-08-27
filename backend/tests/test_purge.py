"""The purge job — the only hard delete in v1, and off by default."""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from factories import (
    make_attachment,
    make_audience,
    make_entry,
    make_journal,
    make_person,
    share_entry,
)
from pydantic import ValidationError
from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.config import Settings, get_settings
from evertold.jobs.purge import purge_expired_trash
from evertold.models import Attachment, Entry, EntryShare, EntryStatus, Prompt, PromptSource, utcnow


@pytest.fixture
def purge_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Enable the flag for the duration of one test."""
    monkeypatch.setenv("EVERTOLD_PURGE_ENABLED", "1")
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def _trashed_entry(session: Session, *, days_ago: float, minutes: int = 0) -> Entry:
    """An entry tombstoned `days_ago` days (plus `minutes`) in the past."""
    journaler = make_person(session, name=f"j{days_ago}-{minutes}")
    journal = make_journal(session, journaler)
    entry = make_entry(session, journal, status=EntryStatus.published)
    entry.deleted_at = utcnow() - timedelta(days=days_ago, minutes=minutes)
    session.commit()
    return entry


def _entry_exists(session: Session, entry_id: str) -> bool:
    return (
        session.execute(sa.select(Entry.id).where(Entry.id == entry_id)).scalar_one_or_none()
        is not None
    )


def test_purge_disabled_by_default_deletes_nothing(db_session: Session) -> None:
    """The default must be inert: no flag, no deletion, whatever the age."""
    entry = _trashed_entry(db_session, days_ago=40)

    assert purge_expired_trash(db_session) == 0
    assert _entry_exists(db_session, entry.id)


@pytest.mark.usefixtures("purge_on")
def test_purge_enabled_deletes_only_expired_trash(db_session: Session) -> None:
    expired = _trashed_entry(db_session, days_ago=40)
    recent = _trashed_entry(db_session, days_ago=5)
    journaler = make_person(db_session, name="live")
    live = make_entry(db_session, make_journal(db_session, journaler), status=EntryStatus.published)
    live.body = "still here"
    db_session.commit()

    assert purge_expired_trash(db_session) == 1

    assert not _entry_exists(db_session, expired.id)
    assert _entry_exists(db_session, recent.id)
    assert _entry_exists(db_session, live.id)


@pytest.mark.usefixtures("purge_on")
def test_purge_removes_entry_from_the_search_index(db_session: Session) -> None:
    """The FTS delete trigger must fire, or purged memories stay searchable."""
    entry = _trashed_entry(db_session, days_ago=40)
    entry.body = "Tasmania"
    entry.deleted_at = utcnow() - timedelta(days=40)
    db_session.commit()
    matches = sa.text("SELECT count(*) FROM entry_fts WHERE entry_fts MATCH :term")
    assert db_session.execute(matches, {"term": "Tasmania"}).scalar_one() == 1

    purge_expired_trash(db_session)

    assert db_session.execute(matches, {"term": "Tasmania"}).scalar_one() == 0


@pytest.mark.usefixtures("purge_on")
def test_purge_boundary_exact_retention_window(db_session: Session) -> None:
    """The comparison is strictly `<` the cutoff, so the edge favours keeping the memory."""
    just_inside = _trashed_entry(db_session, days_ago=29, minutes=(23 * 60) + 59)
    just_outside = _trashed_entry(db_session, days_ago=30, minutes=1)

    assert purge_expired_trash(db_session) == 1

    assert _entry_exists(db_session, just_inside.id)
    assert not _entry_exists(db_session, just_outside.id)


@pytest.mark.usefixtures("purge_on")
def test_purge_with_nothing_expired_is_a_noop(db_session: Session) -> None:
    _trashed_entry(db_session, days_ago=1)

    assert purge_expired_trash(db_session) == 0


@pytest.mark.usefixtures("purge_on")
def test_purge_explicit_now_parameter_is_honored(db_session: Session) -> None:
    """The `now` seam matters: a future scheduler must get reproducible, injectable time."""
    entry = _trashed_entry(db_session, days_ago=1)
    # Only 1 day old by wall-clock `utcnow()`, but "now" 60 days in the future makes it
    # long-expired — proves the function actually uses the injected clock, not a live one.
    far_future = utcnow() + timedelta(days=60)

    assert purge_expired_trash(db_session, now=far_future) == 1
    assert not _entry_exists(db_session, entry.id)


@pytest.mark.usefixtures("purge_on")
def test_purge_many_expired_entries_in_one_batch(db_session: Session) -> None:
    """Handoff risk note: 'many expired entries at once' — not exercised by the 1-entry cases."""
    expired = [_trashed_entry(db_session, days_ago=40 + i, minutes=i) for i in range(5)]
    recent = [_trashed_entry(db_session, days_ago=1 + i) for i in range(2)]
    journaler = make_person(db_session, name="live-batch")
    live = make_entry(db_session, make_journal(db_session, journaler), status=EntryStatus.published)
    db_session.commit()

    assert purge_expired_trash(db_session) == 5

    for entry in expired:
        assert not _entry_exists(db_session, entry.id)
    for entry in recent:
        assert _entry_exists(db_session, entry.id)
    assert _entry_exists(db_session, live.id)


@pytest.mark.usefixtures("purge_on")
def test_purge_entry_with_shares_and_fts_row_together(db_session: Session) -> None:
    """Handoff risk note: probe 'an entry with shares AND an FTS row' as one case, not two.

    Existing single-entry tests never attach shares, so the `DELETE FROM entry_share`
    pre-step is otherwise untested — if it were skipped, the entry delete below would
    itself fail with a FOREIGN KEY constraint error (entry_share.entry_id -> entry.id).
    """
    journaler = make_person(db_session, name="shares-owner")
    other = make_person(db_session, name="shares-target")
    journal = make_journal(db_session, journaler)
    audience = make_audience(db_session, journal, [other], name="shared-with")
    entry = make_entry(db_session, journal, status=EntryStatus.published, body="Zanzibar")
    share_entry(db_session, entry, audience=audience)
    share_entry(db_session, entry, person=other)
    entry.deleted_at = utcnow() - timedelta(days=40)
    db_session.commit()
    entry_id = entry.id

    fts_count = sa.text("SELECT count(*) FROM entry_fts WHERE entry_fts MATCH :term")
    assert db_session.execute(fts_count, {"term": "Zanzibar"}).scalar_one() == 1

    assert purge_expired_trash(db_session) == 1

    assert not _entry_exists(db_session, entry_id)
    shares_count = sa.select(sa.func.count()).select_from(EntryShare)
    shares_count = shares_count.where(EntryShare.entry_id == entry_id)
    assert db_session.execute(shares_count).scalar_one() == 0
    assert db_session.execute(fts_count, {"term": "Zanzibar"}).scalar_one() == 0


@pytest.mark.usefixtures("purge_on")
def test_purge_detaches_conflict_of_entry_id_reference(db_session: Session) -> None:
    """Regression test for a batch-abort QA found.

    `Entry.conflict_of_entry_id` is a real self-referential FK. The job used to commit once
    after deleting the whole batch, so a single referenced row raised IntegrityError and
    rolled back every other entry with it — a scheduled job would have silently stopped
    purging forever. Each entry now commits in its own transaction, and the pointer on the
    surviving row is cleared rather than blocking the delete.
    """
    journaler = make_person(db_session, name="conflict-owner")
    journal = make_journal(db_session, journaler)
    victim = make_entry(db_session, journal, status=EntryStatus.published)
    victim.deleted_at = utcnow() - timedelta(days=40)
    referrer = make_entry(db_session, journal, status=EntryStatus.published)
    referrer.conflict_of_entry_id = victim.id
    unrelated = _trashed_entry(db_session, days_ago=90)
    db_session.commit()
    victim_id, referrer_id = victim.id, referrer.id

    assert purge_expired_trash(db_session) == 2

    assert not _entry_exists(db_session, victim_id)
    assert not _entry_exists(db_session, unrelated.id), "the rest of the batch must still purge"
    surviving = db_session.get(Entry, referrer_id)
    assert surviving is not None
    assert surviving.conflict_of_entry_id is None


@pytest.mark.usefixtures("purge_on")
def test_purge_detaches_prompt_about_entry_id_reference(db_session: Session) -> None:
    """Same batch-abort bug, but reachable through ordinary v1 use.

    `Prompt.about_entry_id` is the real-FK side of the entry<->prompt cycle, and a family
    answering a follow-up prompt about a memory that later ages out of the trash is a normal
    sequence of events. The prompt keeps its question text and simply stops pointing at a
    memory that no longer exists.
    """
    journaler = make_person(db_session, name="prompt-owner")
    journal = make_journal(db_session, journaler)
    victim = make_entry(db_session, journal, status=EntryStatus.published)
    victim.deleted_at = utcnow() - timedelta(days=40)
    prompt = Prompt(
        journal_id=journal.id,
        source=PromptSource.custom,
        template_text="Tell me about it",
        rendered_text="Tell me about it",
        about_entry_id=victim.id,
    )
    db_session.add(prompt)
    db_session.commit()
    victim_id, prompt_id = victim.id, prompt.id

    assert purge_expired_trash(db_session) == 1

    assert not _entry_exists(db_session, victim_id)
    surviving = db_session.get(Prompt, prompt_id)
    assert surviving is not None
    assert surviving.about_entry_id is None
    assert surviving.rendered_text == "Tell me about it"


@pytest.mark.usefixtures("purge_on")
def test_purge_detaching_about_entry_id_does_not_bump_the_prompts_rev(
    db_session: Session,
) -> None:
    """`_detach_references` clears `about_entry_id` with a Core bulk `UPDATE` executed via
    `session.execute(sa.update(...))`, which bypasses the ORM `before_flush` listener
    (`sync/revision.py::stamp_sync_columns`) that stamps a fresh `rev` on every ordinary
    write — that listener inspects `session.new`/`dirty`/`deleted`, none of which a Core bulk
    statement populates. Empirically confirmed here rather than assumed.

    Pinned as actual behaviour, not asserted correct. The consequence lives in
    `sync/service.py::pull`: a caller who already mirrored this prompt (their cursor is past
    its rev) will never re-fetch it after purge, since the sweep is `Prompt.rev > cursor`. Its
    `about_entry_id` therefore stays pointed at an id the server has now hard-deleted, forever,
    in that mirror — unless the row's rev advances for an unrelated reason later (e.g. a
    Journaler retiring it). A caller pulling from cursor 0 for the first time *after* the purge
    has already happened does not hit this: they fetch the row fresh, with `about_entry_id`
    already `None`. See test_sync_public_prompts.py::test_purged_about_entry_ids_leading_the_
    withdrawn_followup_to_resurface_for_a_fresh_puller for what that means for the widened
    public arm specifically.
    """
    journaler = make_person(db_session, name="rev-check")
    journal = make_journal(db_session, journaler)
    victim = make_entry(db_session, journal, status=EntryStatus.published)
    victim.deleted_at = utcnow() - timedelta(days=40)
    prompt = Prompt(
        journal_id=journal.id,
        source=PromptSource.custom,
        template_text="Tell me about it",
        rendered_text="Tell me about it",
        about_entry_id=victim.id,
    )
    db_session.add(prompt)
    db_session.commit()
    prompt_id, rev_before = prompt.id, prompt.rev

    assert purge_expired_trash(db_session) == 1

    surviving = db_session.get(Prompt, prompt_id)
    assert surviving is not None
    assert surviving.about_entry_id is None
    assert surviving.rev == rev_before


@pytest.mark.usefixtures("purge_on")
def test_purge_deletes_attachment_rows_and_keeps_blobs(
    db_session: Session, blob_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An expired entry's attachment rows are hard-deleted with it; the blob they name is
    deliberately left on disk (content-addressed, refcount-free), and the orphaned digest is
    logged so `attachments/integrity.py` can report it later."""
    journaler = make_person(db_session, name="attach-owner")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    ref = blobs.put_bytes(
        blob_root, b"a real photo" * 10, max_bytes=get_settings().max_attachment_bytes
    )
    attachment = make_attachment(db_session, entry, sha256=ref.sha256, size_bytes=ref.size_bytes)
    entry.deleted_at = utcnow() - timedelta(days=40)
    db_session.commit()
    entry_id, attachment_id = entry.id, attachment.id

    with caplog.at_level("WARNING", logger="evertold.jobs.purge"):
        assert purge_expired_trash(db_session) == 1

    assert not _entry_exists(db_session, entry_id)
    assert db_session.get(Attachment, attachment_id) is None
    assert blobs.exists(blob_root, ref.sha256)
    assert any(ref.sha256 in record.message for record in caplog.records)


@pytest.mark.usefixtures("purge_on")
def test_purge_without_the_detach_would_have_been_skipped(db_session: Session) -> None:
    """Regression guard for the FK this step exists to handle: `Attachment.entry_id` is a real
    `ForeignKey("entry.id")` under `PRAGMA foreign_keys=ON`, so without `_detach_references`
    clearing the attachment rows first, `session.delete(entry)` would raise `IntegrityError`,
    the per-entry `except` branch would swallow it, and this entry would be skipped forever —
    silently, since nothing else asserts the row is genuinely gone rather than merely
    untouched by a batch that quietly failed."""
    journaler = make_person(db_session, name="fk-check")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    make_attachment(db_session, entry)
    entry.deleted_at = utcnow() - timedelta(days=40)
    db_session.commit()
    entry_id = entry.id

    assert purge_expired_trash(db_session) == 1
    assert db_session.get(Entry, entry_id) is None


@pytest.mark.usefixtures("purge_on")
def test_purge_multiple_expired_entries_each_with_attachments(
    db_session: Session, blob_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Handoff risk note: batch purge with several expired entries, each holding its own
    attachment, interacting with the per-entry try/commit/except loop. A bug that reused
    state across iterations (e.g. only detaching the first entry's attachments) would leave
    later entries' rows stuck behind the FK and skipped, exactly like the regression
    `test_purge_without_the_detach_would_have_been_skipped` guards for a single entry."""
    expected: list[tuple[str, str, str]] = []
    for i in range(3):
        journaler = make_person(db_session, name=f"multi-attach-{i}")
        journal = make_journal(db_session, journaler)
        entry = make_entry(db_session, journal, status=EntryStatus.published)
        ref = blobs.put_bytes(
            blob_root, f"photo-{i}".encode() * 10, max_bytes=get_settings().max_attachment_bytes
        )
        attachment = make_attachment(
            db_session, entry, sha256=ref.sha256, size_bytes=ref.size_bytes
        )
        entry.deleted_at = utcnow() - timedelta(days=40)
        db_session.commit()
        expected.append((entry.id, attachment.id, ref.sha256))

    with caplog.at_level("WARNING", logger="evertold.jobs.purge"):
        assert purge_expired_trash(db_session) == 3

    for entry_id, attachment_id, sha256 in expected:
        assert not _entry_exists(db_session, entry_id)
        assert db_session.get(Attachment, attachment_id) is None
        assert blobs.exists(blob_root, sha256)
        assert any(sha256 in record.message for record in caplog.records)


@pytest.mark.parametrize("bad_value", ["0", "-5", "1000000000"])
def test_purge_retention_days_out_of_range_is_rejected(
    monkeypatch: pytest.MonkeyPatch, bad_value: str
) -> None:
    """Regression test for an unvalidated retention window QA found.

    0 or a negative value made the cutoff land on or after "now", so trash was deleted the
    moment the job ran — silently voiding the 30-day promise on a single typo. An absurdly
    large value overflowed `timedelta` with an uncaught `OverflowError`. `Settings` now
    bounds the field, so a bad value fails loudly at construction instead of at delete time.
    """
    monkeypatch.setenv("EVERTOLD_PURGE_RETENTION_DAYS", bad_value)
    get_settings.cache_clear()

    with pytest.raises(ValidationError):
        Settings()

    get_settings.cache_clear()
