"""The property the whole export/import feature exists to guarantee: export, import into a
fresh instance, export again — the same bytes come back out, save for the manifest's
per-instance provenance.
"""

import io
import json
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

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
    share_entry,
)
from sqlalchemy.orm import Session

from evertold import db
from evertold.config import get_settings
from evertold.export.manifest import MEMBER_MANIFEST
from evertold.export.scope import ExportScope, ScopeKind
from evertold.export.service import build_archive
from evertold.importer.apply import apply_plan
from evertold.importer.people import PersonAction, PersonCandidate, PersonDecision
from evertold.importer.plan import Disposition, build_plan
from evertold.importer.reader import read_archive_bytes
from evertold.models import (
    GrantRole,
    Journal,
    Person,
    Prompt,
    PromptVisibility,
    Reaction,
    Visibility,
)


def members_of(payload: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def content_members(payload: bytes) -> dict[str, bytes]:
    """Everything but `manifest.json`. The manifest legitimately differs across instances —
    it carries the *provenance* (which install, which Steward, when), and provenance that
    survived a move to a different machine would be a lie."""
    return {k: v for k, v in members_of(payload).items() if k != "manifest.json"}


def _export_bytes(session: Session, person_id: str, journal_id: str) -> bytes:
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal_id)
    path = build_archive(session, person_id, scope)
    try:
        return path.read_bytes()
    finally:
        path.unlink()


def _full_restore_decisions(candidates: list[PersonCandidate]) -> list[PersonDecision]:
    """A disaster-recovery style Steward: map or create every person, same as
    `default_decisions`, but also restore every grant the archive carries — the point of a
    roundtrip test is full fidelity, not the conservative "withhold access" default a real
    Steward's screen starts on."""
    decisions = []
    for candidate in candidates:
        decisions.append(
            PersonDecision(
                archive_person_id=candidate.archive_person_id,
                action=candidate.suggested_action,
                local_person_id=(
                    candidate.local_person_id
                    if candidate.suggested_action == PersonAction.map
                    else None
                ),
                restore_grant=candidate.has_grant_in_archive,
            )
        )
    return decisions


def _import(session: Session, payload: bytes) -> None:
    archive = read_archive_bytes(payload)
    plan = build_plan(session, archive)
    apply_plan(session, archive, plan, _full_restore_decisions(plan.people))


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


def _build_sample_journal(session: Session) -> tuple[str, str]:
    """A journal with one of everything: an entry, a prompt, a life fact, a viewer grant, an
    audience, an audience-shared entry, and a reaction on it — so a roundtrip exercises every
    collection, `reactions.json` included."""
    journaler = make_person(session, name="journaler")
    journal = make_journal(session, journaler)
    make_entry(session, journal, title="First memory", body="Something that happened")
    make_prompt(session, journal)
    make_life_fact(session, journal, name="A relative")
    viewer = make_person(session, name="viewer")
    make_grant(session, journal, viewer, role=GrantRole.viewer)
    audience = make_audience(session, journal, [viewer])
    shared_entry = make_entry(session, journal, visibility=Visibility.custom)
    share_entry(session, shared_entry, audience=audience)
    make_reaction(session, shared_entry, viewer, emoji="❤️")
    return journaler.id, journal.id


def test_roundtrip_content_is_byte_identical(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler_id, journal_id = _build_sample_journal(source)
        first_payload = _export_bytes(source, journaler_id, journal_id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _import(target, first_payload)
        second_payload = _export_bytes(target, journaler_id, journal_id)

    first = content_members(first_payload)
    second = content_members(second_payload)
    assert set(first) == set(second)
    for name in first:
        assert first[name] == second[name], name


def _build_referencing_journal(session: Session) -> tuple[str, str]:
    """`_build_sample_journal`, plus the three things a plain roundtrip never exercises:
    people with contact details, a prompt somebody authored, and a Viewer-suggested life fact.
    Those are exactly the fields import re-resolves rather than copies."""
    journaler_id, journal_id = _build_sample_journal(session)
    journal = session.get(Journal, journal_id)
    assert journal is not None
    viewer = session.execute(sa.select(Person).where(Person.display_name == "viewer")).scalar_one()
    session.get(Person, journaler_id).email = "journaler@example.test"  # type: ignore[union-attr]
    viewer.email = "viewer@example.test"
    make_prompt(session, journal, author_person_id=viewer.id, template_text="Who was there?")
    make_life_fact(session, journal, name="Great-aunt Edith", suggested_by=viewer)
    session.commit()
    return journaler_id, journal_id


def test_reimporting_an_applied_archive_asks_for_no_further_decisions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Importing the same archive twice must be a no-op the second time.

    The local person matched by name carries a different id from the archive's, so every row
    referencing them — grant, audience membership, prompt author — landed under that local id;
    and a created person's contact details are deliberately never carried over. None of that
    is a divergence for a Steward to decide about, so the second plan must be all-identical.
    """
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler_id, journal_id = _build_referencing_journal(source)
        payload = _export_bytes(source, journaler_id, journal_id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        # Shares the archive viewer's display name but not their id, so the import maps them
        # by name and rewrites every reference to their local id.
        make_person(target, name="viewer")
        _import(target, payload)

        plan = build_plan(target, read_archive_bytes(payload))

    assert plan.totals() == {
        "new": 0,
        "updated": 0,
        "identical": len(plan.records),
        "conflict": 0,
    }, plan.counts()


def test_viewer_export_round_trips_through_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Viewer's narrowed archive (own grant/memberships only, no contact details) must still
    pass the reader's shape checks and apply cleanly; the re-export from the target, by the
    same Viewer, carries the same content."""
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler_id, journal_id = _build_referencing_journal(source)
        viewer = source.execute(
            sa.select(Person).where(Person.display_name == "viewer")
        ).scalar_one()
        viewer_id = viewer.id
        payload = _export_bytes(source, viewer_id, journal_id)
    assert json.loads(members_of(payload)["data/people.json"])
    assert all(p["email"] is None for p in json.loads(members_of(payload)["data/people.json"]))

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _import(target, payload)
        again = _export_bytes(target, viewer_id, journal_id)

    first = content_members(payload)
    second = content_members(again)
    assert set(first) == set(second)
    for name in first:
        assert first[name] == second[name], name
    assert journaler_id in {p["id"] for p in json.loads(first["data/people.json"])}


def test_roundtrip_manifest_counts_match(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler_id, journal_id = _build_sample_journal(source)
        first_payload = _export_bytes(source, journaler_id, journal_id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _import(target, first_payload)
        second_payload = _export_bytes(target, journaler_id, journal_id)

    first_manifest = json.loads(members_of(first_payload)[MEMBER_MANIFEST])
    second_manifest = json.loads(members_of(second_payload)[MEMBER_MANIFEST])
    assert first_manifest["counts"] == second_manifest["counts"]
    assert first_manifest["scope"] == second_manifest["scope"]


def test_same_instance_roundtrip_matches_the_manifest_too(db_session: Session) -> None:
    journaler_id, journal_id = _build_sample_journal(db_session)
    first_payload = _export_bytes(db_session, journaler_id, journal_id)

    _import(db_session, first_payload)
    second_payload = _export_bytes(db_session, journaler_id, journal_id)

    first_members = members_of(first_payload)
    second_members = members_of(second_payload)
    assert set(first_members) == set(second_members)
    for name in first_members:
        if name == MEMBER_MANIFEST:
            continue
        assert first_members[name] == second_members[name], name

    first_manifest = json.loads(first_members[MEMBER_MANIFEST])
    second_manifest = json.loads(second_members[MEMBER_MANIFEST])
    for key in first_manifest:
        if key == "generated_at":
            continue
        assert first_manifest[key] == second_manifest[key], key


def _rewrite_reaction_label(payload: bytes, reaction_id: str, label: str) -> bytes:
    """`payload` with one `data/reactions.json` record's `label` hand-edited — everything else
    byte-for-byte the same zip, so `read_archive`'s member-set/shape checks still pass."""
    members = members_of(payload)
    reactions = json.loads(members["data/reactions.json"])
    for record in reactions:
        if record["id"] == reaction_id:
            record["label"] = label
    members["data/reactions.json"] = json.dumps(reactions).encode("utf-8")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buffer.getvalue()


def test_import_restores_reactions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal)
        reactor = make_person(source, name="Jill")
        reaction = make_reaction(source, entry, reactor, emoji="❤️")
        reaction_id, reactor_id = reaction.id, reactor.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _import(target, payload)

        restored = target.get(Reaction, reaction_id)
        assert restored is not None
        assert restored.emoji == "❤️"
        # A fresh instance has nobody named "Jill" yet, so the reactor is created rather than
        # mapped — `_apply_people` writes a created person under the archive's own id verbatim.
        assert restored.person_id == reactor_id


def test_import_ignores_label(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal)
        reactor = make_person(source, name="Jill")
        reaction = make_reaction(source, entry, reactor, emoji="❤️")
        reaction_id = reaction.id
        payload = _export_bytes(source, journaler.id, journal.id)

    tampered = _rewrite_reaction_label(payload, reaction_id, "a hand-edited label")

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _import(target, tampered)

        restored = target.get(Reaction, reaction_id)
        assert restored is not None
        assert restored.label == "a heart"


def test_import_remaps_a_reactor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal)
        reactor = make_person(source, name="Jill")
        reaction = make_reaction(source, entry, reactor, emoji="❤️")
        reaction_id = reaction.id
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        # Shares the archive reactor's display name but not their id, same setup as
        # `test_reimporting_an_applied_archive_asks_for_no_further_decisions`.
        local_jill = make_person(target, name="Jill")
        _import(target, payload)

        restored = target.get(Reaction, reaction_id)
        assert restored is not None
        assert restored.person_id == local_jill.id


def test_import_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        entry = make_entry(source, journal)
        reactor = make_person(source, name="Jill")
        make_reaction(source, entry, reactor, emoji="❤️")
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _import(target, payload)
        _import(target, payload)

        count = target.execute(sa.select(sa.func.count(Reaction.id))).scalar_one()
        assert count == 1

        plan = build_plan(target, read_archive_bytes(payload))
        reaction_plans = [record for record in plan.records if record.collection == "reactions"]
        assert reaction_plans
        assert all(record.disposition == Disposition.identical for record in reaction_plans)


def test_visibility_survives_export_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with _fresh_instance(tmp_path, monkeypatch, "source") as source:
        journaler = make_person(source, name="journaler")
        journal = make_journal(source, journaler)
        public_prompt = make_prompt(source, journal, visibility=PromptVisibility.public)
        private_prompt = make_prompt(source, journal, visibility=PromptVisibility.private)
        payload = _export_bytes(source, journaler.id, journal.id)

    with _fresh_instance(tmp_path, monkeypatch, "target") as target:
        _import(target, payload)

        public = target.get(Prompt, public_prompt.id)
        assert public is not None
        assert public.visibility is PromptVisibility.public

        private = target.get(Prompt, private_prompt.id)
        assert private is not None
        assert private.visibility is PromptVisibility.private
