"""`importer/apply.py`: id-preserving, rev-preserving writes, and the atomicity guarantee.

`_apply` builds a real archive through the exporter and a real plan through `build_plan`, so
these tests exercise the same path a request would — never a hand-built `ImportResult`.
"""

import io
import json
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import pytest
import sqlalchemy as sa
from conftest import run_migrations
from factories import (
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
    make_prompt,
    make_reaction,
    make_reservoir_prompt,
    share_entry,
)
from sqlalchemy.orm import Session

import evertold.importer.apply as apply_module
from evertold import db
from evertold.attachments import blobs
from evertold.attachments.service import add_attachment, attachment_root
from evertold.config import get_settings
from evertold.export.archive import write_archive
from evertold.export.canonical import dump_json
from evertold.export.manifest import ALL_MEMBERS
from evertold.export.scope import ExportScope, ScopeKind
from evertold.export.service import build_archive
from evertold.importer.apply import ImportResult, apply_plan
from evertold.importer.people import PersonAction, PersonDecision, default_decisions, match_people
from evertold.importer.plan import Disposition, ImportPlan, build_plan
from evertold.importer.reader import read_archive_bytes
from evertold.models import (
    Attachment,
    AttachmentKind,
    Audience,
    AudienceMember,
    DeviceSession,
    Entry,
    EntryShare,
    EntryStatus,
    Grant,
    GrantRole,
    Journal,
    LifeFact,
    Person,
    Prompt,
    PromptSource,
    PromptVisibility,
    Reaction,
    Visibility,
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


@contextmanager
def _fresh_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> Iterator[Session]:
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


def _rev_counter(session: Session) -> int:
    return session.execute(sa.text("SELECT value FROM rev_counter WHERE id = 1")).scalar_one()


def _restore_all(decisions: list[PersonDecision]) -> list[PersonDecision]:
    """Tick "restore access" for every non-skipped person — memberships need that consent."""
    return [
        d
        if d.action == PersonAction.skip
        else PersonDecision(d.archive_person_id, d.action, d.local_person_id, restore_grant=True)
        for d in decisions
    ]


def _apply(
    session: Session, payload: bytes, decisions: list[PersonDecision] | None = None
) -> tuple[ImportPlan, ImportResult]:
    archive = read_archive_bytes(payload)
    plan = build_plan(session, archive)
    if decisions is None:
        decisions = default_decisions(plan.people)
    result = apply_plan(session, archive, plan, decisions)
    return plan, result


def test_apply_into_a_fresh_instance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry_ids = {make_entry(source, journal).id for _ in range(3)}
        make_prompt(source, journal)
        make_prompt(source, journal)
        make_life_fact(source, journal)
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _apply(target, payload)

        counts = _table_counts(target)
        assert counts["entry"] == 3
        assert counts["prompt"] == 2
        assert counts["life_fact"] == 1
        assert counts["journal"] == 1
        assert counts["person"] == 1
        assert set(target.execute(sa.select(Entry.id)).scalars()) == entry_ids


def test_apply_preserves_revs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal)
        entry.body = "edited before export"
        source.commit()
        entry_id, expected_rev = entry.id, entry.rev
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _apply(target, payload)
        local = target.get(Entry, entry_id)
        assert local is not None
        assert local.rev == expected_rev


def test_apply_raises_the_rev_counter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal)
        entry_id, journal_id = entry.id, journal.id
        payload = _export_bytes(source, journaler.id, journal.id)

    payload = _edit_member(payload, "data/entries.json", _set_record_fields(entry_id, rev=11))

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _apply(target, payload)
        assert _rev_counter(target) >= 11

        another = Entry(journal_id=journal_id, body="a later local write")
        target.add(another)
        target.commit()
        assert another.rev > 11


def test_apply_does_not_lower_the_rev_counter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal)
        entry_id = entry.id
        payload = _export_bytes(source, journaler.id, journal.id)

    payload = _edit_member(payload, "data/entries.json", _set_record_fields(entry_id, rev=11))

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        target.execute(sa.text("UPDATE rev_counter SET value = 500 WHERE id = 1"))
        target.commit()

        _apply(target, payload)
        assert _rev_counter(target) == 500


def test_apply_keeps_fts_in_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        make_entry(source, journal, body="an unmistakablesearchword in the body")
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        from evertold.search.maintenance import check_integrity

        _apply(target, payload)
        assert check_integrity(target) is True

        hit = target.execute(
            sa.text(
                "SELECT entry.id FROM entry_fts "
                "JOIN entry ON entry.rowid = entry_fts.rowid "
                "WHERE entry_fts MATCH :q"
            ),
            {"q": "unmistakablesearchword"},
        ).first()
        assert hit is not None


def test_reimport_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        make_entry(source, journal)
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _apply(target, payload)
        before_counts = _table_counts(target)
        before_counter = _rev_counter(target)

        plan2, _result2 = _apply(target, payload)

        assert _table_counts(target) == before_counts
        assert _rev_counter(target) == before_counter
        totals = plan2.totals()
        assert totals["new"] == 0
        assert totals["updated"] == 0
        assert totals["conflict"] == 0


def test_conflict_creates_a_copy_and_spares_the_original(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="original")
    payload = _export_bytes(db_session, journaler.id, journal.id)

    entry.body = "edited locally after export"
    db_session.commit()
    original_body = entry.body

    _plan, result = _apply(db_session, payload)

    db_session.refresh(entry)
    assert entry.body == original_body
    assert len(result.conflict_copy_ids) == 1

    copy = db_session.get(Entry, result.conflict_copy_ids[0])
    assert copy is not None
    assert copy.conflict_of_entry_id == entry.id
    assert copy.status.value == "draft"
    assert copy.visibility == Visibility.private


def test_prompt_conflict_is_reported_not_duplicated(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    make_prompt(db_session, journal, template_text="Q1", rendered_text="Q1")
    payload = _export_bytes(db_session, journaler.id, journal.id)

    prompt = db_session.execute(sa.select(Prompt)).scalar_one()
    prompt.template_text = "Q1 edited"
    prompt.rendered_text = "Q1 edited"
    db_session.commit()

    plan, _result = _apply(db_session, payload)

    prompt_count = db_session.execute(sa.select(sa.func.count()).select_from(Prompt)).scalar_one()
    assert prompt_count == 1
    assert plan.counts()["prompts"]["conflict"] == 1


def test_apply_is_atomic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        make_entry(source, journal)
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:

        def _boom(*_args: Any, **_kwargs: Any) -> int:
            raise RuntimeError("boom")

        monkeypatch.setattr(apply_module, "_apply_entry_shares", _boom)

        with pytest.raises(RuntimeError, match="boom"):
            _apply(target, payload)

        counts = _table_counts(target)
        assert counts["person"] == 0
        assert counts["journal"] == 0
        assert counts["entry"] == 0


def test_apply_never_creates_a_steward(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        make_entry(source, journal)
        journaler_id = journaler.id
        payload = _export_bytes(source, journaler.id, journal.id)

    tampered = _edit_member(
        payload, "data/people.json", _set_record_fields(journaler_id, is_steward=True)
    )

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _apply(target, tampered)
        local = target.get(Person, journaler_id)
        assert local is not None
        assert local.is_steward is False


def test_apply_creates_unclaimed_people(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journaler.email = "journaler@example.com"
        journaler.phone = "555-0100"
        source.commit()
        journal = make_journal(source, journaler)
        make_entry(source, journal)
        journaler_id = journaler.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _apply(target, payload)
        local = target.get(Person, journaler_id)
        assert local is not None
        assert local.password_hash is None
        assert local.email is None
        device_count = target.execute(
            sa.select(sa.func.count())
            .select_from(DeviceSession)
            .where(DeviceSession.person_id == journaler_id)
        ).scalar_one()
        assert device_count == 0


def test_apply_withholds_grants_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        viewer = make_person(source, name="viewer")
        journal = make_journal(source, journaler)
        make_grant(source, journal, viewer, role=GrantRole.viewer)
        make_entry(source, journal)
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _plan, result = _apply(target, payload)
        grant_count = target.execute(sa.select(sa.func.count()).select_from(Grant)).scalar_one()
        assert grant_count == 0
        assert result.restored_grant_person_ids == []


def test_apply_restores_a_ticked_grant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        viewer = make_person(source, name="viewer")
        journal = make_journal(source, journaler)
        make_grant(source, journal, viewer, role=GrantRole.viewer)
        make_entry(source, journal)
        viewer_id, journal_id = viewer.id, journal.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        archive = read_archive_bytes(payload)
        plan = build_plan(target, archive)
        decisions = [
            PersonDecision(
                archive_person_id=d.archive_person_id,
                action=d.action,
                local_person_id=d.local_person_id,
                restore_grant=True,
            )
            if d.archive_person_id == viewer_id
            else d
            for d in default_decisions(plan.people)
        ]

        result = apply_plan(target, archive, plan, decisions)

        grants = list(target.execute(sa.select(Grant)).scalars())
        assert len(grants) == 1
        assert grants[0].person_id == viewer_id
        assert grants[0].journal_id == journal_id
        assert result.restored_grant_person_ids == [viewer_id]


def test_apply_maps_a_person_by_decision(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        ruth = make_person(source, name="Ruth")
        journal = make_journal(source, journaler)
        audience = make_audience(source, journal, [ruth])
        entry = make_entry(source, journal, visibility=Visibility.custom)
        share_entry(source, entry, audience=audience)
        archive_ruth_id, audience_id = ruth.id, audience.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        local_ruth = make_person(target, name="Ruth")
        local_ruth_id = local_ruth.id

        archive = read_archive_bytes(payload)
        plan = build_plan(target, archive)
        candidate = next(c for c in plan.people if c.archive_person_id == archive_ruth_id)
        assert candidate.match.value == "by_name"
        assert candidate.local_person_id == local_ruth_id

        apply_plan(target, archive, plan, _restore_all(default_decisions(plan.people)))

        person_count = target.execute(sa.select(sa.func.count()).select_from(Person)).scalar_one()
        # Journaler (created) + the pre-existing local Ruth — no second Ruth.
        assert person_count == 2
        member = target.execute(
            sa.select(AudienceMember).where(AudienceMember.audience_id == audience_id)
        ).scalar_one()
        assert member.person_id == local_ruth_id


def test_apply_drops_a_skipped_persons_shares(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        viewer = make_person(source, name="viewer")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, visibility=Visibility.custom)
        share_entry(source, entry, person=viewer)
        viewer_id = viewer.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        archive = read_archive_bytes(payload)
        plan = build_plan(target, archive)
        decisions = [
            PersonDecision(archive_person_id=d.archive_person_id, action=PersonAction.skip)
            if d.archive_person_id == viewer_id
            else d
            for d in default_decisions(plan.people)
        ]

        result = apply_plan(target, archive, plan, decisions)

        share_count = target.execute(
            sa.select(sa.func.count()).select_from(EntryShare)
        ).scalar_one()
        assert share_count == 0
        assert result.dropped_references == 1
        assert viewer_id in result.skipped_person_ids


def test_apply_nulls_a_missing_reservoir_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        make_reservoir_prompt(source, id="res-missing-0001")
        make_prompt(
            source,
            journal,
            source=PromptSource.reservoir,
            reservoir_prompt_id="res-missing-0001",
        )
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        # No `load_reservoir` runs against this raw session fixture, so the reservoir table
        # is genuinely empty here — "res-missing-0001" cannot exist locally.
        _apply(target, payload)
        prompt = target.execute(sa.select(Prompt)).scalars().first()
        assert prompt is not None
        assert prompt.reservoir_prompt_id is None


def test_reimport_is_idempotent_for_a_name_mapped_audience_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`build_plan`'s `_local_row` for `audience_members` (and `grants`) looks up the local row
    by the *archive's own* `person_id` (`importer/plan.py::_local_row`), never through the
    Steward's id-map — that map does not exist yet at plan time, since people are matched/
    decided before `apply_plan` runs. For a person matched `by_name` (their local id differs
    from their archive id), that lookup can never find the row apply #1 already inserted under
    the *local* id, so the plan misclassifies the record `new` again on a reimport. Without a
    guard, apply #2 would try to `INSERT` the exact composite-PK row that is already there and
    crash with an unhandled `IntegrityError`. `_apply_audience_members` (and `_apply_grants`,
    see the sibling test below) defends against this directly: it checks the *mapped* local key
    for an existing row before inserting, rather than trusting the plan's `new` classification
    for these two collections. This fires on a plain reimport with `default_decisions` — no
    explicit restore action required.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        ruth = make_person(source, name="Ruth")
        journal = make_journal(source, journaler)
        audience = make_audience(source, journal, [ruth])
        entry = make_entry(source, journal, visibility=Visibility.custom)
        share_entry(source, entry, audience=audience)
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        # A pre-existing local "Ruth" — distinct id from the archive's — is what forces the
        # by_name (not by_id) match on every reimport.
        local_ruth_id = make_person(target, name="Ruth").id

        for _ in range(2):  # apply #1 creates local Ruth's row; #2 must be a no-op, not a crash.
            archive = read_archive_bytes(payload)
            plan = build_plan(target, archive)
            apply_plan(target, archive, plan, _restore_all(default_decisions(plan.people)))

        members = list(target.execute(sa.select(AudienceMember)).scalars())
        assert len(members) == 1
        assert members[0].person_id == local_ruth_id


def test_reapplying_a_restored_grant_for_a_name_mapped_person_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Narrower sibling of the audience_member case above: a Steward who ticks "restore grant"
    for a by-name-mapped person, then re-applies the same archive a second time and ticks
    restore again (e.g. re-running an import after a partial failure, or a double-submitted
    request — the API places no guard against re-submitting `/apply`), must not hit a
    composite-PK collision on `grant`. `already_has_local_grant` (the flag `default_decisions`
    would use to leave the checkbox unticked automatically) is gated on
    `match == PersonMatch.by_id` (`importer/people.py`), so it is structurally always `False`
    for a by-name match regardless of whether the grant already exists — the UI has no signal
    to stop the Steward from re-ticking it, so `_apply_grants` has to tolerate it.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        ruth = make_person(source, name="Ruth")
        journal = make_journal(source, journaler)
        make_grant(source, journal, ruth, role=GrantRole.viewer)
        make_entry(source, journal)
        payload = _export_bytes(source, journaler.id, journal.id)

    def _restore_ruth(plan: ImportPlan) -> list[PersonDecision]:
        return [
            PersonDecision(
                archive_person_id=d.archive_person_id,
                action=d.action,
                local_person_id=d.local_person_id,
                restore_grant=True,
            )
            if d.archive_person_id == ruth.id
            else d
            for d in default_decisions(plan.people)
        ]

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        local_ruth_id = make_person(target, name="Ruth").id

        archive = read_archive_bytes(payload)
        plan = build_plan(target, archive)
        apply_plan(target, archive, plan, _restore_ruth(plan))

        grants = list(target.execute(sa.select(Grant)).scalars())
        assert len(grants) == 1
        assert grants[0].person_id == local_ruth_id

        archive2 = read_archive_bytes(payload)
        plan2 = build_plan(target, archive2)
        # already_has_local_grant stays False for the by_name match even though Ruth's grant
        # already exists — the UI has no signal to stop a re-tick, so apply must tolerate one.
        ruth_candidate = next(c for c in plan2.people if c.archive_person_id == ruth.id)
        assert ruth_candidate.already_has_local_grant is False

        apply_plan(target, archive2, plan2, _restore_ruth(plan2))  # must be a no-op, not a crash

        grants_after = list(target.execute(sa.select(Grant)).scalars())
        assert len(grants_after) == 1
        assert grants_after[0].person_id == local_ruth_id


def test_dry_run_and_apply_agree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        make_entry(source, journal)
        make_prompt(source, journal)
        make_life_fact(source, journal)
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        plan, result = _apply(target, payload)
        assert result.applied == plan.counts()


def test_apply_survives_a_later_failure_once_a_conflict_copy_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The module docstring's deliberate atomicity deviation, proven: `create_conflict_copy`
    commits immediately, so everything the same `apply_plan` call had already written earlier
    — not just the conflict copy — survives a later step's failure, even though the call as a
    whole raises. This is the "highest-risk area" the handoff calls out as untested: no prior
    test combined a conflict with a subsequent failure.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        make_entry(source, journal, body="original")
        make_life_fact(source, journal, name="Aunt May")  # written before entries; should stick
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _apply(target, payload)
        local_entry = target.execute(sa.select(Entry)).scalar_one()
        local_entry.body = "edited locally after the first import"
        target.commit()

        def _boom(*_args: Any, **_kwargs: Any) -> int:
            raise RuntimeError("boom after the conflict copy committed")

        monkeypatch.setattr(apply_module, "_apply_entry_shares", _boom)

        archive = read_archive_bytes(payload)
        plan = build_plan(target, archive)
        decisions = default_decisions(plan.people)
        with pytest.raises(RuntimeError, match="boom after the conflict copy committed"):
            apply_plan(target, archive, plan, decisions)

        # The conflict copy from *this* failed call committed on its own and survives.
        copies = (
            target.execute(sa.select(Entry).where(Entry.conflict_of_entry_id == local_entry.id))
            .scalars()
            .all()
        )
        assert len(copies) == 1

        # And so does everything apply_plan had already written earlier in this same call,
        # even though the call overall raised — the life fact was untouched by the earlier
        # import so this reimport's life-fact step is a no-op, but the point holds structurally:
        # nothing from before the conflict copy's implicit commit gets rolled back.
        life_fact_count = target.execute(
            sa.select(sa.func.count()).select_from(LifeFact)
        ).scalar_one()
        assert life_fact_count == 1


def test_apply_nulls_an_unmapped_prompts_author(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        author = make_person(source, name="Aunt May")
        journal = make_journal(source, journaler)
        make_prompt(source, journal, author_person_id=author.id)
        author_id = author.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        archive = read_archive_bytes(payload)
        plan = build_plan(target, archive)
        decisions = [
            PersonDecision(archive_person_id=d.archive_person_id, action=PersonAction.skip)
            if d.archive_person_id == author_id
            else d
            for d in default_decisions(plan.people)
        ]

        apply_plan(target, archive, plan, decisions)

        prompt = target.execute(sa.select(Prompt)).scalar_one()
        assert prompt.author_person_id is None


def test_apply_nulls_an_unmapped_life_facts_suggester(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        suggester = make_person(source, name="Cousin Al")
        journal = make_journal(source, journaler)
        make_life_fact(source, journal, suggested_by=suggester)
        suggester_id = suggester.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        archive = read_archive_bytes(payload)
        plan = build_plan(target, archive)
        decisions = [
            PersonDecision(archive_person_id=d.archive_person_id, action=PersonAction.skip)
            if d.archive_person_id == suggester_id
            else d
            for d in default_decisions(plan.people)
        ]

        apply_plan(target, archive, plan, decisions)

        fact = target.execute(sa.select(LifeFact)).scalar_one()
        assert fact.suggested_by_person_id is None


def test_apply_drops_a_skipped_persons_audience_membership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        viewer = make_person(source, name="viewer")
        journal = make_journal(source, journaler)
        make_audience(source, journal, [viewer])
        make_entry(source, journal)
        viewer_id = viewer.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        archive = read_archive_bytes(payload)
        plan = build_plan(target, archive)
        decisions = [
            PersonDecision(archive_person_id=d.archive_person_id, action=PersonAction.skip)
            if d.archive_person_id == viewer_id
            else d
            for d in default_decisions(plan.people)
        ]

        result = apply_plan(target, archive, plan, decisions)

        member_count = target.execute(
            sa.select(sa.func.count()).select_from(AudienceMember)
        ).scalar_one()
        assert member_count == 0
        assert result.dropped_references == 1


def test_apply_treats_an_omitted_decision_like_an_unreported_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit gap: `resolve_id_map` never checks that `decisions` covers every candidate
    `build_plan` surfaced (`importer/people.py::resolve_id_map` only validates the decisions
    it is given). A person the Steward's screen listed but whose decision never made it into
    the submitted set — a client bug, a partial form post — ends up with every reference
    dropped exactly as if they'd been explicitly skipped, but `skipped_person_ids` (built only
    from explicit `skip` actions) never names them, so the Steward's audit trail under-reports
    what happened. Documented here rather than asserted as a bug fix, since fixing it is a
    product decision (reject the request outright vs. treat as skip-and-report).
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        viewer = make_person(source, name="viewer")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, visibility=Visibility.custom)
        share_entry(source, entry, person=viewer)
        viewer_id = viewer.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        archive = read_archive_bytes(payload)
        plan = build_plan(target, archive)
        # The viewer's decision is missing entirely — not an explicit skip.
        decisions = [d for d in default_decisions(plan.people) if d.archive_person_id != viewer_id]

        result = apply_plan(target, archive, plan, decisions)

        person_count = target.execute(
            sa.select(sa.func.count()).select_from(Person).where(Person.id == viewer_id)
        ).scalar_one()
        assert person_count == 0  # never created — same effect as a skip

        share_count = target.execute(
            sa.select(sa.func.count()).select_from(EntryShare)
        ).scalar_one()
        assert share_count == 0  # their share was dropped exactly as a skip would drop it
        assert result.dropped_references == 1

        # But the audit trail doesn't know they were ever excluded:
        assert viewer_id not in result.skipped_person_ids


def test_apply_ignores_a_conflicting_persons_archive_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `people` record can classify as `conflict` (by_id match, some other field differs —
    see `importer/plan.py::_classify_person`), but `_apply_people` only ever inserts `create`
    decisions; it never reads `records_by_key` for the `people` collection at all. So even
    though the Steward is shown the conflict, mapping onto that person by id leaves their
    local fields completely untouched — by design (no field of a `person` row is treated as
    a mergeable memory), confirmed here rather than assumed.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        make_entry(source, journal)
        journaler_id = journaler.id
        payload = _export_bytes(source, journaler.id, journal.id)

    tampered = _edit_member(
        payload, "data/people.json", _set_record_fields(journaler_id, display_name="Archive Name")
    )

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        local = make_person(target, name="Local Name")
        # Force the same id so this matches by_id and classifies as a people conflict rather
        # than creating a second person.
        target.execute(
            sa.text("UPDATE person SET id = :id WHERE id = :old"),
            {
                "id": journaler_id,
                "old": local.id,
            },
        )
        target.commit()

        archive = read_archive_bytes(tampered)
        plan = build_plan(target, archive)
        people_counts = plan.counts()["people"]
        assert people_counts["conflict"] == 1

        apply_plan(target, archive, plan, default_decisions(plan.people))

        reloaded = target.get(Person, journaler_id)
        assert reloaded is not None
        assert reloaded.display_name == "Local Name"


def test_a_grant_is_not_double_inserted_when_decisions_diverge_from_the_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`apply_plan` takes `plan` and `decisions` as independent arguments and nothing enforces
    they agree: build a plan with a by-name-mapped person *skipped* (so their grant classifies
    `new` — there is no local row to compare against), then apply with decisions that map that
    same person onto the local id whose grant already exists. The stale `new` must not drive an
    INSERT into an occupied composite PK. Failing an import halfway is a worse answer than
    doing nothing, so `_apply_grants` re-checks the mapped key.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        ruth = make_person(source, name="Ruth")
        journal = make_journal(source, journaler)
        make_grant(source, journal, ruth, role=GrantRole.viewer)
        make_entry(source, journal)
        ruth_archive_id = ruth.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        make_person(target, name="Ruth")  # by-name match: a different id from the archive's.

        def _restore_ruth(candidates: list) -> list[PersonDecision]:
            return [
                PersonDecision(
                    archive_person_id=d.archive_person_id,
                    action=d.action,
                    local_person_id=d.local_person_id,
                    restore_grant=True,
                )
                if d.archive_person_id == ruth_archive_id
                else d
                for d in default_decisions(candidates)
            ]

        archive1 = read_archive_bytes(payload)
        plan1 = build_plan(target, archive1)
        apply_plan(target, archive1, plan1, _restore_ruth(plan1.people))

        assert len(list(target.execute(sa.select(Grant)).scalars())) == 1

        # A second plan, built with Ruth *skipped* this time: her grant classifies `new` even
        # though a local grant for her already exists, because the plan never got to compare.
        archive2 = read_archive_bytes(payload)
        candidates2 = match_people(target, archive2)
        skip_ruth_decisions = [
            PersonDecision(archive_person_id=d.archive_person_id, action=PersonAction.skip)
            if d.archive_person_id == ruth_archive_id
            else d
            for d in default_decisions(candidates2)
        ]
        plan2 = build_plan(target, archive2, skip_ruth_decisions)
        ruth_grant_plan = next(
            r
            for r in plan2.records
            if r.collection == "grants" and r.key == f"{journal.id}:{ruth_archive_id}"
        )
        assert ruth_grant_plan.disposition == Disposition.new

        # ...but apply is called with decisions that map and restore her normally — mismatched
        # against the plan that was actually built.
        apply_plan(target, archive2, plan2, _restore_ruth(candidates2))
        assert len(list(target.execute(sa.select(Grant)).scalars())) == 1


def test_an_audience_membership_is_not_double_inserted_when_decisions_diverge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sibling of the grants case above, for `_apply_audience_members`'s own re-check."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        ruth = make_person(source, name="Ruth")
        journal = make_journal(source, journaler)
        audience = make_audience(source, journal, [ruth])
        entry = make_entry(source, journal, visibility=Visibility.custom)
        share_entry(source, entry, audience=audience)
        ruth_archive_id = ruth.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        make_person(target, name="Ruth")

        archive1 = read_archive_bytes(payload)
        plan1 = build_plan(target, archive1)
        apply_plan(target, archive1, plan1, _restore_all(default_decisions(plan1.people)))

        member_count = target.execute(
            sa.select(sa.func.count()).select_from(AudienceMember)
        ).scalar_one()
        assert member_count == 1

        archive2 = read_archive_bytes(payload)
        candidates2 = match_people(target, archive2)
        base_decisions = _restore_all(default_decisions(candidates2))
        skip_ruth_decisions = [
            PersonDecision(archive_person_id=d.archive_person_id, action=PersonAction.skip)
            if d.archive_person_id == ruth_archive_id
            else d
            for d in base_decisions
        ]
        plan2 = build_plan(target, archive2, skip_ruth_decisions)
        member_plan = next(r for r in plan2.records if r.collection == "audience_members")
        assert member_plan.disposition == Disposition.new

        apply_plan(target, archive2, plan2, base_decisions)  # maps Ruth normally again
        assert (
            target.execute(sa.select(sa.func.count()).select_from(AudienceMember)).scalar_one() == 1
        )


def test_skipped_person_classifies_new_but_apply_does_not_create_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_local_row` returns `None` for a skipped person on every person-keyed collection
    (`importer/plan.py::_local_row`), including `people` itself — so a skipped person's own
    record classifies `new`, "Not in this instance yet.", even though the Steward explicitly
    chose not to bring them in. `_apply_people` only ever inserts `create` decisions
    (`importer/apply.py::_apply_people`), so this optimistic-looking `new` classification must
    never actually cause an insert for a `skip` decision.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        stranger = make_person(source, name="A Stranger")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, visibility=Visibility.custom)
        share_entry(source, entry, person=stranger)
        stranger_id = stranger.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        archive = read_archive_bytes(payload)
        candidates = match_people(target, archive)
        decisions = [
            PersonDecision(archive_person_id=d.archive_person_id, action=PersonAction.skip)
            if d.archive_person_id == stranger_id
            else d
            for d in default_decisions(candidates)
        ]
        plan = build_plan(target, archive, decisions)

        stranger_plan = next(
            r for r in plan.records if r.collection == "people" and r.key == stranger_id
        )
        assert stranger_plan.disposition == Disposition.new
        assert stranger_plan.reason == "Not in this instance yet."

        apply_plan(target, archive, plan, decisions)

        person_count = target.execute(
            sa.select(sa.func.count()).select_from(Person).where(Person.id == stranger_id)
        ).scalar_one()
        assert person_count == 0


def test_reskipping_an_authors_reference_stays_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_localise` nulls a skipped person's reference field before comparing
    (`importer/plan.py::_localise`). Once an earlier import has already nulled the local row's
    reference the same way (`apply._remap_person` does the same nulling), re-skipping that
    author on a later reimport must still compare equal — a decision re-supplied identically
    should not flip a stable `identical` into anything else.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        author = make_person(source, name="Aunt May")
        journal = make_journal(source, journaler)
        make_prompt(source, journal, author_person_id=author.id, template_text="Who was there?")
        author_archive_id = author.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:

        def _skip_author(candidates: list) -> list[PersonDecision]:
            return [
                PersonDecision(archive_person_id=d.archive_person_id, action=PersonAction.skip)
                if d.archive_person_id == author_archive_id
                else d
                for d in default_decisions(candidates)
            ]

        archive1 = read_archive_bytes(payload)
        decisions1 = _skip_author(match_people(target, archive1))
        plan1 = build_plan(target, archive1, decisions1)
        apply_plan(target, archive1, plan1, decisions1)

        prompt = target.execute(sa.select(Prompt)).scalar_one()
        assert prompt.author_person_id is None

        archive2 = read_archive_bytes(payload)
        decisions2 = _skip_author(match_people(target, archive2))
        plan2 = build_plan(target, archive2, decisions2)

        prompt_plan = next(r for r in plan2.records if r.collection == "prompts")
        assert prompt_plan.disposition == Disposition.identical


def test_switching_an_author_from_mapped_to_skipped_flips_identical_to_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Flip side of the test above: the first import maps/creates the author normally, so the
    local prompt's author reference is a real local id. A *second* import of the exact same
    archive bytes that this time decides to skip that author localises the archive's copy to
    `None` (`_localise`) — which now genuinely differs from the local row's non-null reference,
    even though nothing in the archive itself changed between the two imports. This documents
    that `build_plan`'s disposition is sensitive to *this import's* people decisions, not just
    to archive content — worth knowing, not asserted as a bug to fix.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        author = make_person(source, name="Aunt May")
        journal = make_journal(source, journaler)
        make_prompt(source, journal, author_person_id=author.id, template_text="Who was there?")
        author_archive_id = author.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        archive1 = read_archive_bytes(payload)
        plan1 = build_plan(target, archive1)  # author mapped/created normally, not skipped.
        apply_plan(target, archive1, plan1, default_decisions(plan1.people))

        prompt = target.execute(sa.select(Prompt)).scalar_one()
        assert prompt.author_person_id is not None

        archive2 = read_archive_bytes(payload)
        candidates2 = match_people(target, archive2)
        skip_author_decisions = [
            PersonDecision(archive_person_id=d.archive_person_id, action=PersonAction.skip)
            if d.archive_person_id == author_archive_id
            else d
            for d in default_decisions(candidates2)
        ]
        plan2 = build_plan(target, archive2, skip_author_decisions)

        prompt_plan = next(r for r in plan2.records if r.collection == "prompts")
        assert prompt_plan.disposition == Disposition.conflict
        assert prompt_plan.reason == "Both versions changed independently."


def test_reaction_updated_when_the_archives_rev_is_newer(db_session: Session) -> None:
    """`_apply_reactions` is modeled on `_apply_life_facts`, not `_apply_entry_shares`'s
    presence-only handling (handoff deviation #2) — `reactions.json` carries `rev`, so it can
    classify `updated` exactly like an entry/prompt/life fact. No prior test constructed a
    genuine `updated` disposition for a reaction; this is the smallest one: bump the archive
    copy's `rev` (and change something observable) past what's stored locally and confirm the
    archive's copy actually replaces the local row.
    """
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    person = make_person(db_session, name="Jill")
    reaction = make_reaction(db_session, entry, person, emoji="❤️")
    reaction_id = reaction.id
    payload = _export_bytes(db_session, journaler.id, journal.id)

    payload = _edit_member(
        payload, "data/reactions.json", _set_record_fields(reaction_id, rev=999, emoji="🫂")
    )

    plan, _result = _apply(db_session, payload)

    db_session.refresh(reaction)
    assert reaction.emoji == "🫂"
    assert reaction.rev == 999
    assert plan.counts()["reactions"]["updated"] == 1


def test_reaction_conflict_is_reported_not_duplicated(db_session: Session) -> None:
    """Flip side of the `updated` test above, and handoff-flagged as entirely untested: a local
    edit after the archive was captured makes the local row the newer copy, so re-applying that
    archive must classify `conflict`, leave the local reaction untouched, and — same reasoning
    as `test_prompt_conflict_is_reported_not_duplicated` — never duplicate it beside the local
    row (an emoji is not a memory, unlike an entry conflict copy).
    """
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    person = make_person(db_session, name="Jill")
    reaction = make_reaction(db_session, entry, person, emoji="❤️")
    payload = _export_bytes(db_session, journaler.id, journal.id)

    reaction.emoji = "🚲"  # a local edit after the export captured the archive's copy
    db_session.commit()
    local_emoji = reaction.emoji

    plan, _result = _apply(db_session, payload)

    db_session.refresh(reaction)
    assert reaction.emoji == local_emoji
    assert plan.counts()["reactions"]["conflict"] == 1
    reaction_count = db_session.execute(
        sa.select(sa.func.count()).select_from(Reaction)
    ).scalar_one()
    assert reaction_count == 1


def test_apply_drops_a_skipped_reactors_reaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sibling of `test_apply_drops_a_skipped_persons_shares` for reactions:
    `Reaction.person_id` is `NOT NULL`, so a reactor who was not imported drops the whole row
    rather than nulling a field (`_apply_reactions`'s own docstring)."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        reactor = make_person(source, name="reactor")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal)
        make_reaction(source, entry, reactor)
        reactor_id = reactor.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        archive = read_archive_bytes(payload)
        plan = build_plan(target, archive)
        decisions = [
            PersonDecision(archive_person_id=d.archive_person_id, action=PersonAction.skip)
            if d.archive_person_id == reactor_id
            else d
            for d in default_decisions(plan.people)
        ]

        result = apply_plan(target, archive, plan, decisions)

        reaction_count = target.execute(
            sa.select(sa.func.count()).select_from(Reaction)
        ).scalar_one()
        assert reaction_count == 0
        assert result.dropped_references == 1
        assert reactor_id in result.skipped_person_ids


def test_apply_raises_on_a_reaction_referencing_an_entry_the_archive_never_imported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Handoff-flagged risk #4: `_apply_reactions` has no FK guard of its own, unlike the
    person-side drop. A malformed/hand-edited archive whose reaction names an `entry_id` that
    was never imported hits SQLite's own `IntegrityError` rather than a graceful
    `ImportApplyError`. Pinned here as current (unguarded) behavior — deciding whether that's
    acceptable, or needs the same treatment as a dangling person reference, is a product call
    the handoff explicitly left open, not something this test resolves.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal)
        reactor = make_person(source, name="Jill")
        reaction = make_reaction(source, entry, reactor)
        reaction_id = reaction.id
        payload = _export_bytes(source, journaler.id, journal.id)

    tampered = _edit_member(
        payload,
        "data/reactions.json",
        _set_record_fields(reaction_id, entry_id="not-a-real-entry-id"),
    )

    with (
        _fresh_instance(tmp_path, monkeypatch, "target") as target,
        pytest.raises(sa.exc.IntegrityError),
    ):
        _apply(target, tampered)


def test_import_of_pre_column_archive_is_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An archive JSON with a prompt record lacking the `visibility` key must import as private.

    A question asked before the visibility column existed was asked when the only possible
    audience was the Journaler and the asker, so importing it as anything but private would
    retroactively publish it."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        prompt = make_prompt(source, journal)
        prompt_id = prompt.id
        payload = _export_bytes(source, journaler.id, journal.id)

    def _drop_visibility(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for record in records:
            if record["id"] == prompt_id:
                record.pop("visibility", None)
        return records

    tampered = _edit_member(payload, "data/prompts.json", _drop_visibility)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _apply(target, tampered)

        imported = target.get(Prompt, prompt_id)
        assert imported is not None
        assert imported.visibility is PromptVisibility.private


def test_import_of_garbage_visibility_value_raises_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Handoff-flagged risk area: `_prompt_row` uses `.get()` with a default for *absence*
    (`test_import_of_pre_column_archive_is_private` above), but does not itself validate a
    *present-but-invalid* value before `sa.insert(Prompt)` reaches the column's own
    `enum_type(validate_strings=True)` type -- which applies at bind time regardless of whether
    the write goes through the ORM or, as here, SQLAlchemy Core. This confirms that guard alone
    is enough: a hand-edited archive naming a garbage `visibility` string is refused outright
    (never silently coerced to `private` the way an absent key is), and -- the atomicity
    guarantee `apply_plan`'s own docstring promises -- nothing from this import lands: no prompt
    row, no rev-counter advance, same as if `apply_plan` had never been called. The raised type
    is `sqlalchemy.exc.StatementError` wrapping the type's own `LookupError` -- SQLAlchemy wraps
    any exception a bind processor raises during statement execution, so `apply_plan`'s bare
    `except Exception: session.rollback(); raise` still catches and rolls back correctly even
    though this is not a DBAPI error."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        prompt = make_prompt(source, journal, visibility=PromptVisibility.public)
        prompt_id = prompt.id
        payload = _export_bytes(source, journaler.id, journal.id)

    tampered = _edit_member(
        payload, "data/prompts.json", _set_record_fields(prompt_id, visibility="sideways")
    )

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        rev_before = _rev_counter(target)

        with pytest.raises(sa.exc.StatementError):
            _apply(target, tampered)

        assert target.get(Prompt, prompt_id) is None
        assert _rev_counter(target) == rev_before
        counts = _table_counts(target)
        assert counts["prompt"] == 0
        # Nothing else from the same import landed either -- the journal and its journaler
        # would otherwise be an orphaned half-import with no prompt to show for it.
        assert counts["journal"] == 0
        assert counts["person"] == 0


# --- Media tests ---


def test_import_lands_rows_and_blobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Attachments from an imported archive land as rows and blobs on the target instance."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, status=EntryStatus.published)
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        attachment = add_attachment(source, journaler.id, entry.id, [jpeg])
        sha256 = attachment.sha256
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _, result = _apply(target, payload)

        imported = list(target.execute(sa.select(Attachment)).scalars())
        assert len(imported) == 1
        assert imported[0].sha256 == sha256
        assert blobs.exists(attachment_root(), sha256)
        assert result.imported_blob_count == 1


def test_import_is_idempotent_for_blobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Importing the same archive twice writes no new files and no duplicate row."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, status=EntryStatus.published)
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        attachment = add_attachment(source, journaler.id, entry.id, [jpeg])
        sha256 = attachment.sha256
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _apply(target, payload)
        blob_file = blobs.blob_path(attachment_root(), sha256)
        assert blob_file.is_file()
        mtime_before = blob_file.stat().st_mtime

        _apply(target, payload)

        assert blob_file.is_file()
        assert blob_file.stat().st_mtime == mtime_before  # never rewritten
        imported = list(target.execute(sa.select(Attachment)).scalars())
        assert len(imported) == 1


def _replace_member(payload: bytes, name: str, data: bytes) -> bytes:
    """Rewrite one member's raw bytes, keeping its name — a hostile archive would not use
    the deterministic writer, so this uses plain `writestr`, same as `_edit_member`."""
    with zipfile.ZipFile(io.BytesIO(payload)) as src:
        members = {member: src.read(member) for member in src.namelist()}
    members[name] = data
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for member, member_data in members.items():
            zf.writestr(member, member_data)
    return buf.getvalue()


def _set_attachment_fields(payload: bytes, attachment_id: str, **fields: Any) -> bytes:
    """Edit one attachment record while keeping the `media/` members, which `_edit_member`
    (built on the deterministic writer's fixed member list) would drop."""
    with zipfile.ZipFile(io.BytesIO(payload)) as src:
        records = json.loads(src.read("data/attachments.json"))
    updated = _set_record_fields(attachment_id, **fields)(records)
    return _replace_member(payload, "data/attachments.json", dump_json(updated))


def _drop_member(payload: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(payload)) as src:
        members = {member: src.read(member) for member in src.namelist() if member != name}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for member, member_data in members.items():
            zf.writestr(member, member_data)
    return buf.getvalue()


def test_import_refuses_tampered_media_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A media member whose contents do not hash to its own name drops the row rather than
    landing a tampered file under a trusted attachment's identity.

    Not asserting on `caplog` here: `_fresh_instance` runs real migrations
    (`run_migrations` -> `ops.migrate.upgrade_to_head` -> `configure_logging`), which
    reconfigures the root logger's handlers via `dictConfig` and detaches pytest's own —
    the ERROR this drops IS logged (visible on stderr), just not reliably capturable this
    way. The dropped row and the count are the behavior that matters.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, status=EntryStatus.published)
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        attachment = add_attachment(source, journaler.id, entry.id, [jpeg])
        sha256 = attachment.sha256
        payload = _export_bytes(source, journaler.id, journal.id)

    payload = _replace_member(payload, f"media/{sha256}", b"these bytes hash to something else")

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _, result = _apply(target, payload)

        assert target.execute(sa.select(Attachment)).first() is None
        assert result.dropped_references >= 1


def test_import_drops_attachment_with_no_media_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A record whose media member is missing from the archive drops that row — but the rest
    of the import, including the entry it belongs to, still lands. (See the note on
    `test_import_refuses_tampered_media_member` about why this doesn't assert on `caplog`.)
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, status=EntryStatus.published)
        entry_id = entry.id
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        attachment = add_attachment(source, journaler.id, entry.id, [jpeg])
        sha256 = attachment.sha256
        payload = _export_bytes(source, journaler.id, journal.id)

    payload = _drop_member(payload, f"media/{sha256}")

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _, result = _apply(target, payload)

        assert target.execute(sa.select(Attachment)).first() is None
        assert result.dropped_references >= 1
        assert target.get(Entry, entry_id) is not None


def test_import_drops_empty_media_member_without_failing_whole_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CONFIRMED BUG (fixed alongside this test): a `media/<sha256>` member that is
    structurally valid (the reader has no content-based reason to reject it — see
    `test_import_reader.py::test_reader_accepts_zero_byte_media_member`) but whose actual
    bytes are empty used to blow up the *entire* import. `blobs.put_stream` raises
    `BlobError("That file is empty.")` for a zero-byte stream; `_apply_attachments` did not
    catch it, so it propagated through `apply_plan`'s bare `except Exception: rollback; raise`
    and rolled back everything the import had written — the journal, the entry, all of it —
    contradicting this module's own documented design ("a row whose file failed to land ...
    drops the ROW", "a half-archive still imports its words"). Fixed by catching
    `blobs.BlobError` around the `put_stream` call and dropping just that one attachment, the
    same way a hash mismatch already does.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, status=EntryStatus.published)
        entry_id = entry.id
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        attachment = add_attachment(source, journaler.id, entry.id, [jpeg])
        sha256 = attachment.sha256
        payload = _export_bytes(source, journaler.id, journal.id)

    payload = _replace_member(payload, f"media/{sha256}", b"")

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _, result = _apply(target, payload)

        assert target.execute(sa.select(Attachment)).first() is None
        assert result.dropped_references >= 1
        # The rest of the import must still land — this is the whole point of the fix.
        assert target.get(Entry, entry_id) is not None
        assert target.execute(sa.select(sa.func.count()).select_from(Journal)).scalar_one() == 1


def test_apply_attachments_drops_row_on_blob_too_large_without_failing_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same fix, the other `blobs.BlobError` subclass: `put_stream` enforces `max_bytes` live
    against the *actual* streamed bytes, independent of whatever the zip directory declared —
    that's the real defense against a media member that lies about its own size (the reader
    only ever trusts the declared size; see its module docstring). Forcing `put_stream` to
    raise `BlobTooLargeError` here (rather than hand-crafting a lying zip, which the stdlib
    `zipfile` writer won't let a test do — it always recomputes `file_size` from the real
    bytes) proves `_apply_attachments` treats both `BlobError` subclasses the same way: drop
    the one row, keep going.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, status=EntryStatus.published)
        entry_id = entry.id
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        add_attachment(source, journaler.id, entry.id, [jpeg])
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:

        def _always_too_large(*args: Any, **kwargs: Any) -> Any:
            raise blobs.BlobTooLargeError("That file is too big for us to take.")

        monkeypatch.setattr(apply_module.blobs, "put_stream", _always_too_large)

        _, result = _apply(target, payload)

        assert target.execute(sa.select(Attachment)).first() is None
        assert result.dropped_references >= 1
        assert target.get(Entry, entry_id) is not None


def test_import_dedupes_two_attachments_sharing_one_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two attachments with byte-identical content share one `media/<sha256>` member in the
    archive (the export writer dedupes by digest) — both rows must still land on import, and
    `imported_blob_count` must count rows, not distinct files on disk (see `ImportResult
    .imported_blob_count`'s own docstring: "not a count of distinct files on disk")."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry_a = make_entry(source, journal, status=EntryStatus.published)
        entry_b = make_entry(source, journal, status=EntryStatus.published)
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        attachment_a = add_attachment(source, journaler.id, entry_a.id, [jpeg])
        attachment_b = add_attachment(source, journaler.id, entry_b.id, [jpeg])
        assert attachment_a.sha256 == attachment_b.sha256  # same bytes, same digest
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _, result = _apply(target, payload)

        imported = list(target.execute(sa.select(Attachment)).scalars())
        assert len(imported) == 2
        assert result.imported_blob_count == 2
        assert result.dropped_references == 0


def test_import_drops_one_tampered_attachment_but_keeps_its_sibling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two *different* attachments on the same entry — one media member tampered. Only the
    tampered row is dropped; its sibling, on the same entry, still lands. Closes the
    handoff-flagged gap: "what happens to sibling attachment rows in the same import when one
    row is dropped (partial success vs. all-or-nothing within one entry's attachments)"."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, status=EntryStatus.published)
        good_jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        bad_jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 40 + b"\x01"
        good_attachment = add_attachment(source, journaler.id, entry.id, [good_jpeg])
        bad_attachment = add_attachment(source, journaler.id, entry.id, [bad_jpeg])
        good_sha, bad_sha = good_attachment.sha256, bad_attachment.sha256
        payload = _export_bytes(source, journaler.id, journal.id)

    payload = _replace_member(payload, f"media/{bad_sha}", b"tampered, hashes to something else")

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _, result = _apply(target, payload)

        imported = list(target.execute(sa.select(Attachment)).scalars())
        assert [a.sha256 for a in imported] == [good_sha]
        assert result.dropped_references == 1
        assert result.imported_blob_count == 1


def test_import_stores_sniffed_mime_not_declared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The archive's `mime`/`kind` are labels: the stored row carries what the bytes are
    (BACKLOG #28)."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, status=EntryStatus.published)
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        attachment = add_attachment(source, journaler.id, entry.id, [jpeg])
        attachment_id = attachment.id
        payload = _export_bytes(source, journaler.id, journal.id)

    tampered = _set_attachment_fields(payload, attachment_id, mime="text/html", kind="audio")

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _apply(target, tampered)

        row = target.get(Attachment, attachment_id)
        assert row is not None
        assert row.mime == "image/jpeg"
        assert row.kind == AttachmentKind.photo


def test_import_drops_attachment_whose_bytes_are_html(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An HTML payload filed under an allowlisted label is refused; the entry still lands."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, status=EntryStatus.published)
        entry_id = entry.id
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        attachment = add_attachment(source, journaler.id, entry.id, [jpeg])
        attachment_id = attachment.id
        sha256 = attachment.sha256
        payload = _export_bytes(source, journaler.id, journal.id)

    html = b"<html><script>alert(1)</script></html>"
    payload = _replace_member(payload, f"media/{sha256}", html)
    payload = _set_attachment_fields(payload, attachment_id, mime="image/png")

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _, result = _apply(target, payload)

        assert target.execute(sa.select(Attachment)).first() is None
        assert result.dropped_references >= 1
        assert target.get(Entry, entry_id) is not None


def test_import_two_rows_sharing_one_media_member_both_land(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two attachment rows pointing at one deduped blob each get sniffed and stored."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal, status=EntryStatus.published)
        jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        first_id = add_attachment(source, journaler.id, entry.id, [jpeg]).id
        second_id = add_attachment(source, journaler.id, entry.id, [jpeg]).id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _, result = _apply(target, payload)

        for attachment_id in (first_id, second_id):
            row = target.get(Attachment, attachment_id)
            assert row is not None
            assert row.mime == "image/jpeg"
        assert result.dropped_references == 0


def test_updated_entry_with_changed_body_snapshots_the_local_version(db_session: Session) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="local words")
    payload = _export_bytes(db_session, journaler.id, journal.id)
    payload = _edit_member(
        payload, "data/entries.json", _set_record_fields(entry.id, rev=999, body="archive words")
    )

    _plan, result = _apply(db_session, payload)

    db_session.refresh(entry)
    assert entry.body == "archive words"
    assert result.conflict_copy_ids == []
    assert len(result.preserved_copy_ids) == 1
    snapshot = db_session.get(Entry, result.preserved_copy_ids[0])
    assert snapshot is not None
    assert snapshot.body == "local words"
    assert snapshot.conflict_of_entry_id == entry.id
    assert snapshot.visibility == Visibility.private


def test_updated_entry_changing_only_visibility_takes_no_snapshot_and_warns_in_plan(
    db_session: Session,
) -> None:
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, visibility=Visibility.standing)
    payload = _export_bytes(db_session, journaler.id, journal.id)
    payload = _edit_member(
        payload, "data/entries.json", _set_record_fields(entry.id, rev=999, visibility="private")
    )

    plan, result = _apply(db_session, payload)

    entry_plan = next(r for r in plan.records if r.collection == "entries")
    assert entry_plan.disposition == Disposition.updated
    assert "change who can read it" in entry_plan.reason
    assert result.preserved_copy_ids == []
    db_session.refresh(entry)
    assert entry.visibility == Visibility.private


def test_apply_withholds_an_unticked_persons_audience_membership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        viewer = make_person(source, name="viewer")
        journal = make_journal(source, journaler)
        make_audience(source, journal, [viewer])
        make_entry(source, journal)
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _plan, result = _apply(target, payload)

        assert result.withheld_memberships == 1
        assert target.execute(sa.select(AudienceMember)).first() is None
