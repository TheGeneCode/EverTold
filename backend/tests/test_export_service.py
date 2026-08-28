"""`export/service.py`: member order, counts and the manifest must stay in agreement."""

import json
import logging
import re
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

from factories import make_entry, make_grant, make_journal, make_life_fact, make_person, make_prompt
from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.attachments.service import add_attachment
from evertold.export.manifest import ALL_MEMBERS
from evertold.export.scope import ExportScope, ScopeKind, resolve
from evertold.export.service import archive_filename, build_archive
from evertold.models import EntryStatus


def _read_archive(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def test_build_archive_member_set(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    make_entry(db_session, journal)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    path = build_archive(db_session, journaler.id, scope)
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
        assert names == list(ALL_MEMBERS)
    finally:
        path.unlink()


def test_build_archive_is_deterministic(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    make_entry(db_session, journal)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    pinned = datetime(2026, 1, 1, tzinfo=UTC)

    first = build_archive(db_session, journaler.id, scope, generated_at=pinned)
    second = build_archive(db_session, journaler.id, scope, generated_at=pinned)
    try:
        assert first.read_bytes() == second.read_bytes()
    finally:
        first.unlink()
        second.unlink()


def test_build_archive_counts_match_files(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    for _ in range(3):
        make_entry(db_session, journal)
    for _ in range(2):
        make_prompt(db_session, journal)
    make_life_fact(db_session, journal)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    path = build_archive(db_session, journaler.id, scope)
    try:
        members = _read_archive(path)
        manifest = json.loads(members["manifest.json"])
        assert manifest["counts"]["entries"] == len(json.loads(members["data/entries.json"])) == 3
        assert manifest["counts"]["prompts"] == len(json.loads(members["data/prompts.json"])) == 2
        assert (
            manifest["counts"]["life_facts"]
            == len(json.loads(members["data/life_facts.json"]))
            == 1
        )
    finally:
        path.unlink()


def test_build_archive_manifest_scope_echo(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    entry.occurred_start = date(1970, 1, 1)
    db_session.commit()
    scope = ExportScope(
        kind=ScopeKind.selection,
        journal_id=journal.id,
        occurred_from=date(1960, 1, 1),
        occurred_to=date(1980, 1, 1),
    )

    path = build_archive(db_session, journaler.id, scope)
    try:
        manifest = json.loads(_read_archive(path)["manifest.json"])
        assert manifest["scope"] == {
            "kind": "selection",
            "entry_ids": None,
            "occurred_from": "1960-01-01",
            "occurred_to": "1980-01-01",
            "era_label": None,
        }
    finally:
        path.unlink()


def test_build_archive_journal_member_is_an_object(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    make_entry(db_session, journal)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    path = build_archive(db_session, journaler.id, scope)
    try:
        members = _read_archive(path)
        assert isinstance(json.loads(members["data/journal.json"]), dict)
        for name in ALL_MEMBERS:
            if name in ("manifest.json", "journal.md", "data/journal.json"):
                continue
            assert isinstance(json.loads(members[name]), list)
    finally:
        path.unlink()


def test_archive_filename_scrubs(db_session: Session) -> None:
    journaler = make_person(db_session, name='Ruth / O\'Neill "Nan"')
    journal = make_journal(db_session, journaler)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    rows = resolve(db_session, journaler.id, scope)

    name = archive_filename(rows, scope, datetime(2026, 1, 1, tzinfo=UTC))

    assert re.match(r"^evertold-[a-z0-9-]+-\d{4}-\d{2}-\d{2}\.zip$", name)


def test_archive_filename_falls_back(db_session: Session) -> None:
    journaler = make_person(db_session, name="…")
    journal = make_journal(db_session, journaler)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    rows = resolve(db_session, journaler.id, scope)

    name = archive_filename(rows, scope, datetime(2026, 1, 1, tzinfo=UTC))

    assert "evertold-journal-" in name


def test_archive_filename_falls_back_on_empty_display_name(db_session: Session) -> None:
    journaler = make_person(db_session, name="")
    journal = make_journal(db_session, journaler)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    rows = resolve(db_session, journaler.id, scope)

    name = archive_filename(rows, scope, datetime(2026, 1, 1, tzinfo=UTC))

    assert "evertold-journal-" in name


def test_archive_filename_truncates_at_40_chars(db_session: Session) -> None:
    journaler = make_person(db_session, name="a" * 45)
    journal = make_journal(db_session, journaler)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    rows = resolve(db_session, journaler.id, scope)

    name = archive_filename(rows, scope, datetime(2026, 1, 1, tzinfo=UTC))

    assert name == f"evertold-{'a' * 40}-2026-01-01.zip"


def test_archive_filename_strips_trailing_hyphen_left_by_truncation(db_session: Session) -> None:
    """Boundary case for the truncate-then-strip order at service.py:129: build a display
    name whose collapsed slug has a hyphen landing exactly at character 40, so slicing to
    `_SLUG_MAX_LEN` would otherwise leave a dangling trailing hyphen."""
    journaler = make_person(db_session, name=("a" * 39) + " " + ("b" * 10))
    journal = make_journal(db_session, journaler)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    rows = resolve(db_session, journaler.id, scope)

    name = archive_filename(rows, scope, datetime(2026, 1, 1, tzinfo=UTC))

    assert name == f"evertold-{'a' * 39}-2026-01-01.zip"


def test_build_archive_manifest_role_for_viewer_and_steward(db_session: Session) -> None:
    """Only the journaler's `role` was exercised anywhere in this phase's tests; the
    viewer/steward branches in `build_archive` (service.py:81) had zero coverage."""
    journaler = make_person(db_session, name="journaler")
    viewer = make_person(db_session, name="viewer")
    steward = make_person(db_session, name="steward", steward=True)
    journal = make_journal(db_session, journaler)
    make_grant(db_session, journal, viewer)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    viewer_path = build_archive(db_session, viewer.id, scope)
    steward_path = build_archive(db_session, steward.id, scope)
    try:
        viewer_manifest = json.loads(_read_archive(viewer_path)["manifest.json"])
        steward_manifest = json.loads(_read_archive(steward_path)["manifest.json"])
        assert viewer_manifest["generated_by"]["role"] == "viewer"
        assert steward_manifest["generated_by"]["role"] == "steward"
    finally:
        viewer_path.unlink()
        steward_path.unlink()


def test_archive_contains_media_member(db_session: Session, blob_root: Path) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    path = build_archive(db_session, journaler.id, scope)
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            assert "data/attachments.json" in names
            media_name = f"media/{attachment.sha256}"
            assert media_name in names
            assert zf.read(media_name) == jpeg
    finally:
        path.unlink()


def test_archive_media_is_stored_not_deflated(db_session: Session, blob_root: Path) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    path = build_archive(db_session, journaler.id, scope)
    try:
        with zipfile.ZipFile(path) as zf:
            assert (
                zf.getinfo(f"media/{attachment.sha256}").compress_type == zipfile.ZIP_STORED
            )
            assert zf.getinfo("journal.md").compress_type == zipfile.ZIP_DEFLATED
    finally:
        path.unlink()


def test_archive_is_byte_identical_across_two_builds(db_session: Session, blob_root: Path) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    pinned = datetime(2026, 1, 1, tzinfo=UTC)

    # Add three attachments with distinct content
    for i in range(3):
        jpeg = b"\xff\xd8\xff\xe0" + bytes([i]) * 28
        add_attachment(db_session, journaler.id, entry.id, [jpeg])

    first = build_archive(db_session, journaler.id, scope, generated_at=pinned)
    second = build_archive(db_session, journaler.id, scope, generated_at=pinned)
    try:
        assert first.read_bytes() == second.read_bytes()
    finally:
        first.unlink()
        second.unlink()


def test_archive_media_order_is_sorted_by_digest(db_session: Session, blob_root: Path) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    # Add three attachments with distinct content/sha256
    for i in range(3):
        jpeg = b"\xff\xd8\xff\xe0" + bytes([i]) * 28
        add_attachment(db_session, journaler.id, entry.id, [jpeg])

    path = build_archive(db_session, journaler.id, scope)
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
        media_members = [n for n in names if n.startswith("media/")]
        # Check that media names are sorted
        assert media_members == sorted(media_members)
        # Check that all media members come after all text members
        non_media = [n for n in names if not n.startswith("media/")]
        assert non_media == names[: len(non_media)]
    finally:
        path.unlink()


def test_archive_dedupes_shared_blob(db_session: Session, blob_root: Path) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry1 = make_entry(db_session, journal, status=EntryStatus.published)
    entry2 = make_entry(db_session, journal, status=EntryStatus.published)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    # Attach the SAME jpeg bytes to both entries
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    add_attachment(db_session, journaler.id, entry1.id, [jpeg])
    add_attachment(db_session, journaler.id, entry2.id, [jpeg])

    path = build_archive(db_session, journaler.id, scope)
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            attachments_json = json.loads(zf.read("data/attachments.json"))
            manifest_json = json.loads(zf.read("manifest.json"))

        # Two attachment records
        assert len(attachments_json) == 2
        # But only one media member (shared blob)
        media_names = [n for n in names if n.startswith("media/")]
        assert len(media_names) == 1
        # Manifest shows the dedup
        assert manifest_json["media"]["count"] == 1
        assert manifest_json["media"]["bytes"] == len(jpeg)
    finally:
        path.unlink()


def test_archive_skips_missing_blob_and_logs(db_session: Session, blob_root: Path, caplog) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    # Delete the blob file from disk
    blob_path = blobs.blob_path(blob_root, attachment.sha256)
    blob_path.unlink()

    caplog.set_level(logging.ERROR, logger="evertold.export.service")
    path = build_archive(db_session, journaler.id, scope)
    try:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
            # No media member for the missing blob
            assert f"media/{attachment.sha256}" not in names
        # Error was logged mentioning the sha256
        assert attachment.sha256 in caplog.text
    finally:
        path.unlink()


def test_manifest_reports_media_counts(db_session: Session, blob_root: Path) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)

    # Add two attachments with distinct blobs
    jpeg1 = b"\xff\xd8\xff\xe0" + b"\x00" * 100
    jpeg2 = b"\xff\xd8\xff\xe0" + b"\x01" * 200
    add_attachment(db_session, journaler.id, entry.id, [jpeg1])
    add_attachment(db_session, journaler.id, entry.id, [jpeg2])

    path = build_archive(db_session, journaler.id, scope)
    try:
        with zipfile.ZipFile(path) as zf:
            manifest_json = json.loads(zf.read("manifest.json"))

        expected_total = len(jpeg1) + len(jpeg2)
        assert manifest_json["media"]["count"] == 2
        assert manifest_json["media"]["bytes"] == expected_total
        assert manifest_json["format_version"] == 2
    finally:
        path.unlink()
