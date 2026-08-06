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
from evertold.importer.plan import build_plan
from evertold.importer.reader import read_archive
from evertold.models import GrantRole, Journal, Person, Visibility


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
    archive = read_archive(payload)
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
    audience, and an audience-shared entry — so a roundtrip exercises every collection."""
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

        plan = build_plan(target, read_archive(payload))

    assert plan.totals() == {
        "new": 0,
        "updated": 0,
        "identical": len(plan.records),
        "conflict": 0,
    }, plan.counts()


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
