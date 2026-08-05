"""`export/service.py`: member order, counts and the manifest must stay in agreement."""

import json
import re
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

from factories import make_entry, make_grant, make_journal, make_life_fact, make_person, make_prompt
from sqlalchemy.orm import Session

from evertold.export.manifest import ALL_MEMBERS
from evertold.export.scope import ExportScope, ScopeKind, resolve
from evertold.export.service import archive_filename, build_archive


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
