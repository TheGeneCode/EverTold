"""`importer/plan.py`: the dry-run classification matrix is the safety proof.

`plan_for` builds a real archive through the exporter, so "identical" is tested against the
exporter's own serializer rather than a hand-rolled expectation.
"""

import io
import json
import logging
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import run_migrations
from factories import make_entry, make_journal, make_person, make_prompt
from sqlalchemy.orm import Session

from evertold import db
from evertold.attachments.service import add_attachment
from evertold.config import get_settings
from evertold.export.archive import write_archive
from evertold.export.canonical import dump_json
from evertold.export.manifest import ALL_MEMBERS, MEMBER_MANIFEST
from evertold.export.scope import ExportScope, ScopeKind
from evertold.export.service import build_archive
from evertold.importer.plan import Disposition, ImportPlan, ImportPlanError, build_plan
from evertold.importer.reader import Archive, read_archive_bytes
from evertold.models import (
    Audience,
    AudienceMember,
    Entry,
    EntryShare,
    EntryStatus,
    Grant,
    Journal,
    LifeFact,
    Person,
    Prompt,
    utcnow,
)

_ALL_MODELS = (
    Journal,
    Person,
    Grant,
    Audience,
    AudienceMember,
    LifeFact,
    Entry,
    Prompt,
    EntryShare,
)


def _export_bytes(session: Session, person_id: str, journal_id: str) -> bytes:
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal_id)
    path = build_archive(session, person_id, scope)
    try:
        return path.read_bytes()
    finally:
        path.unlink()


def _edit_member(payload: bytes, member: str, mutate: Callable[[Any], Any]) -> bytes:
    """Hand-edit one archive member's parsed JSON and rebuild the zip around it."""
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        members = {name: zf.read(name) for name in zf.namelist()}
    data = json.loads(members[member])
    members[member] = dump_json(mutate(data))
    with NamedTemporaryFile(delete=False, suffix=".zip") as tmp:
        target = Path(tmp.name)
    write_archive(target, [(name, members[name]) for name in ALL_MEMBERS])
    try:
        return target.read_bytes()
    finally:
        target.unlink()


def _set_record_fields(
    record_id: str, **fields: Any
) -> Callable[[list[dict[str, Any]]], list[dict[str, Any]]]:
    def mutate(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for record in records:
            if record["id"] == record_id:
                record.update(fields)
        return records

    return mutate


def plan_for(session: Session, payload: bytes) -> ImportPlan:
    return build_plan(session, read_archive_bytes(payload))


def _person_record(
    person_id: str,
    name: str,
    *,
    is_steward: bool = False,
    email: str | None = None,
    phone: str | None = None,
) -> dict[str, Any]:
    return {
        "id": person_id,
        "display_name": name,
        "is_steward": is_steward,
        "email": email,
        "email_verified_at": "2024-01-01T00:00:00+00:00" if email else None,
        "phone": phone,
        "created_at": "2024-01-01T00:00:00+00:00",
    }


def _bare_archive(journal: Journal, people: list[dict[str, Any]]) -> Archive:
    """A hand-built `Archive` sharing the target's own journal id, so `people` can be crafted
    directly without an export round-trip — mirrors `test_import_people.py`'s `_archive()`."""
    return Archive(
        manifest={
            "instance_id": "other-instance",
            "journal": {
                "id": journal.id,
                "title": journal.title,
                "journaler_display_name": "Journaler",
            },
        },
        journal_md="",
        journal={
            "id": journal.id,
            "journaler_person_id": journal.journaler_person_id,
            "title": journal.title,
            "default_audience_id": None,
            "cadence": "off",
            "cadence_n": None,
            "timezone": "UTC",
            "created_at": "2024-01-01T00:00:00+00:00",
        },
        people=people,
        grants=[],
        audiences=[],
        audience_members=[],
        life_facts=[],
        entries=[],
        prompts=[],
        entry_shares=[],
        reactions=[],
        source=Path("unused-test-archive.zip"),
    )


@contextmanager
def _fresh_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> Iterator[Session]:
    """A second, genuinely empty instance — its own data dir, migrated fresh.

    Mirrors `conftest.db_session` exactly, parametrized by name, so a test can hold two live
    instances (a source to export from, a target to plan against) without either leaking
    into the other's engine or settings cache.
    """
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / name))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        with db.session_scope() as session:
            yield session
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def _table_counts(session: Session) -> dict[str, int]:
    return {
        model.__tablename__: session.execute(
            sa.select(sa.func.count()).select_from(model)
        ).scalar_one()
        for model in _ALL_MODELS
    }


def test_fresh_instance_is_all_new(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        make_entry(source, journal)
        make_prompt(source, journal)
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        plan = plan_for(target, payload)

    assert plan.same_lineage is False
    assert plan.records
    assert all(record.disposition == Disposition.new for record in plan.records)
    assert plan.totals()["conflict"] == 0


def test_same_instance_reimport_is_all_identical(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    make_entry(db_session, journal)
    make_prompt(db_session, journal)
    payload = _export_bytes(db_session, journaler.id, journal.id)

    plan = plan_for(db_session, payload)

    assert plan.same_lineage is True
    assert plan.records
    assert all(record.disposition == Disposition.identical for record in plan.records)
    totals = plan.totals()
    assert totals["new"] == 0
    assert totals["updated"] == 0
    assert totals["conflict"] == 0


def test_locally_edited_entry_is_a_conflict(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="original")
    other_entry = make_entry(db_session, journal, body="untouched")
    payload = _export_bytes(db_session, journaler.id, journal.id)

    entry.body = "edited after export"
    db_session.commit()

    plan = plan_for(db_session, payload)

    by_key = {record.key: record for record in plan.records if record.collection == "entries"}
    assert by_key[entry.id].disposition == Disposition.conflict
    assert by_key[other_entry.id].disposition == Disposition.identical


def test_archive_newer_is_an_update(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="v2")
    entry.body = "v3"
    db_session.commit()
    payload = _export_bytes(db_session, journaler.id, journal.id)

    db_session.execute(sa.update(Entry).where(Entry.id == entry.id).values(rev=1, body="v1"))
    db_session.commit()
    db_session.expire_all()

    plan = plan_for(db_session, payload)

    record = next(r for r in plan.records if r.collection == "entries" and r.key == entry.id)
    assert record.disposition == Disposition.updated


def test_tie_with_different_content_is_a_conflict(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="original")
    payload = _export_bytes(db_session, journaler.id, journal.id)

    tampered = _edit_member(
        payload, "data/entries.json", _set_record_fields(entry.id, body="archive says different")
    )

    plan = plan_for(db_session, tampered)

    record = next(r for r in plan.records if r.collection == "entries" and r.key == entry.id)
    assert record.disposition == Disposition.conflict
    assert record.reason == "Both versions changed independently."


def test_cross_instance_uses_timestamps(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="v2")
    entry.body = "v3"
    db_session.commit()  # rev=2, updated_at = now
    payload = _export_bytes(db_session, journaler.id, journal.id)

    later = utcnow() + timedelta(days=1)
    db_session.execute(
        sa.update(Entry)
        .where(Entry.id == entry.id)
        .values(rev=1, updated_at=later, body="local edit, later timestamp")
    )
    db_session.commit()
    db_session.expire_all()

    cross_instance = _edit_member(
        payload, MEMBER_MANIFEST, lambda data: {**data, "instance_id": "a-different-instance"}
    )

    plan = plan_for(db_session, cross_instance)

    assert plan.same_lineage is False
    record = next(r for r in plan.records if r.collection == "entries" and r.key == entry.id)
    # By rev alone the archive (rev=2) would look newer than the local row (rev=1) and win as
    # "updated" — exactly the wrong answer once lineage differs, since the local row's
    # updated_at is genuinely later. Timestamp overrides rev here, and the conflict is the
    # proof that it did.
    assert record.disposition == Disposition.conflict


def test_cross_instance_exact_timestamp_tie_with_different_content_is_a_conflict(
    db_session: Session,
) -> None:
    """Cross-instance ties fall back to `updated_at`, but two instances *can* legitimately
    hold the exact same timestamp (e.g. a clock-quantized import chain) while disagreeing on
    content. Neither `archive_is_newer` nor `local_is_newer` fires, so this must land on the
    same "Both versions changed independently." fallback the same-lineage rev-tie test hits —
    not silently prefer one side."""
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="original")
    payload = _export_bytes(db_session, journaler.id, journal.id)

    # Diverge content only — updated_at is left exactly as exported, matching the untouched
    # local row byte-for-byte.
    payload = _edit_member(
        payload, "data/entries.json", _set_record_fields(entry.id, body="archive diverged")
    )
    cross_instance = _edit_member(
        payload, MEMBER_MANIFEST, lambda data: {**data, "instance_id": "a-different-instance"}
    )

    plan = plan_for(db_session, cross_instance)

    assert plan.same_lineage is False
    record = next(r for r in plan.records if r.collection == "entries" and r.key == entry.id)
    assert record.disposition == Disposition.conflict
    assert record.reason == "Both versions changed independently."


def test_rev_zero_on_both_sides_with_different_content_is_a_conflict(db_session: Session) -> None:
    """`rev` starts at 0, meaning "never stamped" — two rows that were both never touched by
    the sync stamping listener compare equal (0 > 0 is False, 0 < 0 is False) even though their
    content genuinely differs. This must not be misread as "identical" or silently pick a
    winner; it is exactly the same conflict a nonzero tie produces."""
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="original")
    payload = _export_bytes(db_session, journaler.id, journal.id)

    payload = _edit_member(
        payload,
        "data/entries.json",
        _set_record_fields(entry.id, rev=0, body="archive says different"),
    )
    db_session.execute(sa.update(Entry).where(Entry.id == entry.id).values(rev=0))
    db_session.commit()
    db_session.expire_all()

    plan = plan_for(db_session, payload)

    assert plan.same_lineage is True
    record = next(r for r in plan.records if r.collection == "entries" and r.key == entry.id)
    assert record.disposition == Disposition.conflict
    assert record.reason == "Both versions changed independently."


# --- Attachments -----------------------------------------------------------------------
# `data/attachments.json` was added to `_REV_MEMBERS` (a judgment call the phase 5 handoff
# flagged for a second look) but had zero direct classification tests before this pass — every
# case above exercises `_classify_syncable` only through entries. The dispatch is generic
# (`plan.py::_classify` routes any `_REV_MEMBERS` member the same way), so these are deliberately
# thin: proving attachments really do get `new`/`identical`/`conflict` like entries do, not
# re-deriving the whole rev/timestamp matrix a second time.


def test_new_attachment_is_new(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, status=EntryStatus.published)
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        attachment = add_attachment(source, journaler.id, entry.id, [jpeg])
        attachment_id = attachment.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        plan = plan_for(target, payload)

    record = next(r for r in plan.records if r.collection == "attachments")
    assert record.key == attachment_id
    assert record.disposition == Disposition.new


def test_same_instance_reimport_of_attachment_is_identical(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    add_attachment(db_session, journaler.id, entry.id, [jpeg])
    payload = _export_bytes(db_session, journaler.id, journal.id)

    plan = plan_for(db_session, payload)

    record = next(r for r in plan.records if r.collection == "attachments")
    assert record.disposition == Disposition.identical


def test_locally_edited_attachment_caption_is_a_conflict(db_session: Session) -> None:
    """The concrete scenario behind the `ImportPlanOut.from_plan` KeyError this pass also
    found and fixed (`api/schemas/imports.py` never listed `"attachments"` in the collection
    it looks record titles up under): editing a caption bumps the row's `rev` via the ordinary
    sync-stamping listener, so re-importing the older archive copy must classify as a real
    `conflict`, not silently be dropped or crash the caller building the diff screen. See
    `test_import_api.py::test_preview_reports_a_conflict_with_a_display_title_for_an_attachment`
    for the fix pinned at the HTTP boundary."""
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    payload = _export_bytes(db_session, journaler.id, journal.id)

    attachment.caption = "changed after export"
    db_session.commit()

    plan = plan_for(db_session, payload)

    record = next(r for r in plan.records if r.collection == "attachments")
    assert record.key == attachment.id
    assert record.disposition == Disposition.conflict


def test_new_journal_warns_when_journaler_already_has_a_local_journal(
    db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """`_guard_journal_identity` only *logs* when a brand-new archive journal's writer already
    has a different local journal (two journals per person is legal) — it never raises. No
    existing test watches for that log actually firing; without it the branch could silently
    stop warning and nothing would fail.

    Built as a hand-crafted `Archive` (like `test_import_people.py`'s `_archive()` helper)
    rather than through `_fresh_instance` + a real export: `_fresh_instance` runs
    `run_migrations()` inside the test body, and alembic's `fileConfig()` call there
    reconfigures the root logger's handlers, which silently detaches pytest's `caplog`
    handler installed for this test's call phase — the log still fires (visible on stderr)
    but `caplog.records` stays empty. Using `db_session` keeps migrations in fixture setup,
    before that handler is attached, so capture actually works.
    """
    local_journaler = make_person(db_session, name="Journaler")
    make_journal(db_session, local_journaler)

    archive = Archive(
        manifest={
            "instance_id": "other-instance",
            "journal": {
                "id": "new-archive-journal-id",
                "title": "A Second Journal",
                "journaler_display_name": "Journaler",
            },
        },
        journal_md="",
        journal={
            "id": "new-archive-journal-id",
            "journaler_person_id": local_journaler.id,
            "title": "A Second Journal",
            "default_audience_id": None,
            "cadence": "off",
            "cadence_n": None,
            "timezone": "UTC",
            "created_at": "2024-01-01T00:00:00+00:00",
        },
        people=[
            {
                "id": local_journaler.id,
                "display_name": "Journaler",
                "is_steward": False,
                "email": None,
                "email_verified_at": None,
                "phone": None,
                "created_at": "2024-01-01T00:00:00+00:00",
            }
        ],
        grants=[],
        audiences=[],
        audience_members=[],
        life_facts=[],
        entries=[],
        prompts=[],
        entry_shares=[],
        reactions=[],
        source=Path("unused-test-archive.zip"),
    )

    with caplog.at_level(logging.WARNING, logger="evertold.importer.plan"):
        plan = build_plan(db_session, archive)

    journal_plan = next(r for r in plan.records if r.collection == "journal")
    assert journal_plan.disposition == Disposition.new
    assert any("already has" in record.message for record in caplog.records)


def test_counts_group_by_collection(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    for _ in range(3):
        make_entry(db_session, journal)
    make_prompt(db_session, journal)
    payload = _export_bytes(db_session, journaler.id, journal.id)

    plan = plan_for(db_session, payload)

    assert sum(plan.counts()["entries"].values()) == 3


def test_max_archive_rev(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry_a = make_entry(db_session, journal)
    entry_b = make_entry(db_session, journal)
    prompt = make_prompt(db_session, journal)
    payload = _export_bytes(db_session, journaler.id, journal.id)

    def bump_entries(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for record in records:
            record["rev"] = 4 if record["id"] == entry_a.id else 9
        return records

    payload = _edit_member(payload, "data/entries.json", bump_entries)
    payload = _edit_member(payload, "data/prompts.json", _set_record_fields(prompt.id, rev=11))

    plan = plan_for(db_session, payload)

    assert plan.max_archive_rev == 11
    assert entry_b.id  # keeps the fixture referenced; only its rev (9) matters above


def test_multi_journal_archive_is_rejected(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    payload = _export_bytes(db_session, journaler.id, journal.id)

    tampered = _edit_member(
        payload, "data/entries.json", _set_record_fields(entry.id, journal_id="some-other-journal")
    )

    with pytest.raises(ImportPlanError, match="more than one journal"):
        plan_for(db_session, tampered)


def test_plan_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        make_entry(source, journal)
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        before = _table_counts(target)

        plan_for(target, payload)

        after = _table_counts(target)
        assert before == after
        assert not target.dirty
        assert not target.new


def test_person_matched_by_a_case_folded_name_is_not_a_conflict(db_session: Session) -> None:
    """Matching and classification have to agree on what "the same name" means. `match_people`
    matches case-foldingly, so an archive person whose name differs from the matched local
    person only in case was matched *because* they are the same person — classifying them a
    conflict would flag them on every import of that archive, forever.
    """
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    local_ruth = make_person(db_session, name="Ruth")

    archive = _bare_archive(
        journal,
        [
            _person_record(journaler.id, journaler.display_name),
            _person_record("archive-ruth-lowercase", "ruth"),
        ],
    )

    plan = build_plan(db_session, archive)

    ruth_candidate = next(c for c in plan.people if c.archive_person_id == "archive-ruth-lowercase")
    assert ruth_candidate.match.value == "by_name"
    assert ruth_candidate.local_person_id == local_ruth.id

    person_plan = next(
        r for r in plan.records if r.collection == "people" and r.key == "archive-ruth-lowercase"
    )
    assert person_plan.disposition == Disposition.identical


def test_a_preview_still_renders_when_two_archive_people_share_one_local_name(
    db_session: Session,
) -> None:
    """Two family members sharing a first name is ordinary, not malformed. Both match by name
    onto the one local person of that name, which `resolve_id_map` would refuse as a merge —
    but a preview has no decisions to refuse yet, and refusing to show the diff would hide the
    very screen on which the Steward untangles them. Neither is mapped; both read as `new`.
    """
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_person(db_session, name="Pat")

    archive = _bare_archive(
        journal,
        [
            _person_record(journaler.id, journaler.display_name),
            _person_record("archive-pat-1", "Pat"),
            _person_record("archive-pat-2", "Pat"),
        ],
    )

    plan = build_plan(db_session, archive)

    contested = [
        record
        for record in plan.records
        if record.collection == "people" and record.key.startswith("archive-pat-")
    ]
    assert [record.disposition for record in contested] == [Disposition.new, Disposition.new]


def test_classify_person_ignores_contact_details_and_steward_flag(db_session: Session) -> None:
    """`_classify_person` now compares only `display_name` (the fix's whole point — importing a
    person copies their name and nothing else). An archive record differing in `email`,
    `phone`, or claiming `is_steward: true` for an already-matched local person must still
    classify `identical`, never the old "This instance's {field} differs" reason the fix
    removed."""
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    local = make_person(db_session, name="Aunt May")

    archive = _bare_archive(
        journal,
        [
            _person_record(journaler.id, journaler.display_name),
            _person_record(
                local.id,
                "Aunt May",
                is_steward=True,
                email="aunt.may@example.test",
                phone="555-0100",
            ),
        ],
    )

    plan = build_plan(db_session, archive)

    person_plan = next(r for r in plan.records if r.collection == "people" and r.key == local.id)
    assert person_plan.disposition == Disposition.identical
    assert person_plan.reason == "Already here, unchanged."
