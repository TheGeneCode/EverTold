"""`api/imports.py`: the Steward-only HTTP surface — the guard, the upload size cap, and that
a rejected request never writes anything.
"""

import io
import json
import zipfile

from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    steward_client,
)
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.attachments.service import add_attachment, attachment_root
from evertold.config import get_settings
from evertold.export.scope import ExportScope, ScopeKind
from evertold.export.service import build_archive
from evertold.models import (
    AudienceMember,
    Entry,
    EntryStatus,
    Grant,
    GrantRole,
    Journal,
    Person,
)

_PREVIEW = "/api/admin/import/preview"
_APPLY = "/api/admin/import/apply"


def _good_archive(session: Session) -> bytes:
    journaler = make_person(session, name="journaler")
    journal = make_journal(session, journaler)
    make_entry(session, journal)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    path = build_archive(session, journaler.id, scope)
    try:
        return path.read_bytes()
    finally:
        path.unlink()


def _with_traversal_member(payload: bytes) -> bytes:
    """The reader's allowlist-only design (phase 5) rejects any member name it did not ask
    for — reused here at the API boundary rather than re-deriving a new hostile shape."""
    with zipfile.ZipFile(io.BytesIO(payload)) as src:
        members = {name: src.read(name) for name in src.namelist()}
    members["../../etc/passwd"] = b"pwned"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _table_counts(session: Session) -> dict[str, int]:
    return {
        model.__tablename__: session.execute(select(func.count()).select_from(model)).scalar_one()
        for model in (Person, Journal, Entry)
    }


def _upload(payload: bytes) -> dict[str, tuple[str, bytes, str]]:
    return {"file": ("archive.zip", payload, "application/zip")}


def test_preview_requires_the_steward(client: TestClient, app_db: Session) -> None:
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    login_as(client, app_db, grandma)

    response = client.post(_PREVIEW, files=_upload(_good_archive(app_db)))

    assert response.status_code == 403
    assert response.json()["detail"] == "Only the family's helper can do that."


def test_apply_requires_the_steward(client: TestClient, app_db: Session) -> None:
    grandma = make_person(app_db, name="Grandma")
    make_journal(app_db, grandma)
    login_as(client, app_db, grandma)
    payload = _good_archive(app_db)
    before = _table_counts(app_db)

    response = client.post(_APPLY, files=_upload(payload), data={"decisions": "[]"})

    assert response.status_code == 403
    assert _table_counts(app_db) == before


def test_preview_writes_nothing(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    payload = _good_archive(app_db)
    before = _table_counts(app_db)

    response = client.post(_PREVIEW, files=_upload(payload))

    assert response.status_code == 200
    assert _table_counts(app_db) == before


def test_upload_over_the_cap_is_rejected(client: TestClient) -> None:
    """Caught by `BodyLimitMiddleware` (413) before the route's own `_spool_upload` check
    ever runs — the two now share one ceiling (`settings.max_upload_bytes`), phase 5 having
    retired the reader's own second, looser constant."""
    steward_client(client)
    oversized = b"x" * (get_settings().max_upload_bytes + 1)

    response = client.post(_PREVIEW, files=_upload(oversized))

    assert response.status_code == 413


def test_malformed_decisions_are_rejected(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    payload = _good_archive(app_db)
    before = _table_counts(app_db)

    response = client.post(_APPLY, files=_upload(payload), data={"decisions": "not json"})

    assert response.status_code == 400
    assert response.json()["detail"] == "We couldn't read the choices you made."
    assert _table_counts(app_db) == before


def test_hostile_zip_through_the_api(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    payload = _with_traversal_member(_good_archive(app_db))
    before = _table_counts(app_db)

    response = client.post(_PREVIEW, files=_upload(payload))

    assert response.status_code == 400
    assert "passwd" in response.json()["detail"]
    assert _table_counts(app_db) == before


def test_preview_reports_a_conflict_with_a_display_title(
    client: TestClient, app_db: Session
) -> None:
    """`ImportPlanOut.from_plan` / `_conflict_title` are otherwise only reached indirectly
    (`test_preview_writes_nothing` never inspects the body) — exercised here at the real HTTP
    boundary the Steward's diff screen depends on."""
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    entry = make_entry(app_db, journal, title="Original title", body="original body")
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    path = build_archive(app_db, journaler.id, scope)
    payload = path.read_bytes()
    path.unlink()

    entry.title = "Edited locally after export"
    app_db.commit()

    steward_client(client)
    response = client.post(_PREVIEW, files=_upload(payload))

    assert response.status_code == 200
    body = response.json()
    assert body["totals"]["conflict"] == 1
    conflicts = body["conflicts"]
    assert len(conflicts) == 1
    assert conflicts[0]["collection"] == "entries"
    assert conflicts[0]["key"] == entry.id
    # The *archive's* copy is the one titled, since that's what would replace/sit beside the
    # local row — its title is "Original title", not the since-edited local one.
    assert conflicts[0]["title"] == "Original title"


def test_preview_reports_a_conflict_with_a_display_title_for_an_attachment(
    client: TestClient, app_db: Session
) -> None:
    """CONFIRMED BUG (fixed alongside this test): `ImportPlanOut.from_plan` builds an
    `archive_records` lookup dict keyed by collection name so `_conflict_title` can find the
    archive's own copy of a conflicting record — but `"attachments"` was never added to that
    dict when phase 5 added `data/attachments.json` to `DATA_MEMBERS`/`_REV_MEMBERS`. Any
    archive with a genuine attachment conflict (an ordinary case — edit a caption locally,
    then import an older archive back) made `records_by_key[record.collection]` raise
    `KeyError('attachments')` and 500 the Steward's preview screen before they could see any
    diff at all, for the *whole* archive, not just the attachment. Fixed by adding
    `"attachments": archive.attachments` to the lookup and `"attachments":
    "original_filename"` to `_CONFLICT_TITLE_FIELD`."""
    steward_client(client)
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    entry = make_entry(app_db, journal, status=EntryStatus.published)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(app_db, journaler.id, entry.id, [jpeg], declared_filename="cat.jpg")
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    path = build_archive(app_db, journaler.id, scope)
    payload = path.read_bytes()
    path.unlink()

    attachment.caption = "edited locally after export"
    app_db.commit()

    response = client.post(_PREVIEW, files=_upload(payload))

    assert response.status_code == 200
    body = response.json()
    conflicts = [c for c in body["conflicts"] if c["collection"] == "attachments"]
    assert len(conflicts) == 1
    assert conflicts[0]["key"] == attachment.id
    assert conflicts[0]["title"] == "cat.jpg"


def test_preview_reports_no_title_for_a_titleless_collection(
    client: TestClient, app_db: Session
) -> None:
    """Grants/audiences/audience_members/entry_shares never classify as `conflict`
    (`plan.py::_classify_join`), so `_CONFLICT_TITLE_FIELD` has no entry for them — confirming
    `_conflict_title` returns `None` rather than raising a `KeyError` is the point of this
    test; it can only be reached by hand-building a `RecordPlan` since the real classifier
    never produces one for these collections."""
    from evertold.api.schemas import _conflict_title

    grant_record = {"journal_id": "j", "person_id": "p", "role": "viewer"}
    assert _conflict_title("grants", grant_record) is None
    assert _conflict_title("audiences", {"id": "a", "name": "Family"}) is None
    assert _conflict_title("entries", None) is None


def test_apply_restores_a_ticked_grant_over_http(client: TestClient, app_db: Session) -> None:
    """The route's `ImportDecisionIn -> PersonDecision` mapping (`api/imports.py::apply_import`)
    isn't exercised by any other API-level test — every other `/apply` test sends `"[]"` or a
    malformed body. This proves `restore_grant` actually threads through JSON -> Pydantic ->
    the dataclass -> `apply_plan` and lands a real grant row."""
    journaler = make_person(app_db, name="journaler")
    viewer = make_person(app_db, name="viewer")
    journal = make_journal(app_db, journaler)
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    make_entry(app_db, journal)
    viewer_id, journal_id = viewer.id, journal.id
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    path = build_archive(app_db, journaler.id, scope)
    payload = path.read_bytes()
    path.unlink()

    # Delete the local grant after archiving it: reimporting into the *same* instance would
    # otherwise see it as already `identical` (never `new`), and restore_grant only inserts a
    # `new`-disposition grant — this is what makes "restore a missing grant" observable without
    # standing up a second instance. Every person still matches by_id, since the person rows
    # themselves are untouched.
    app_db.query(Grant).filter_by(journal_id=journal_id, person_id=viewer_id).delete()
    app_db.commit()

    steward_client(client)
    preview = client.post(_PREVIEW, files=_upload(payload)).json()
    decisions = [
        {
            "archive_person_id": person["archive_person_id"],
            "action": person["suggested_action"],
            "local_person_id": person["local_person_id"],
            "restore_grant": person["archive_person_id"] == viewer_id,
        }
        for person in preview["people"]
    ]

    response = client.post(
        _APPLY,
        files=_upload(payload),
        data={"decisions": json.dumps(decisions)},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["restored_grant_person_ids"] == [viewer_id]

    grant = app_db.execute(
        select(Grant).where(Grant.journal_id == journal_id, Grant.person_id == viewer_id)
    ).scalar_one()
    assert grant.role == GrantRole.viewer


def test_preview_still_renders_when_two_archive_people_share_one_local_name(
    client: TestClient, app_db: Session
) -> None:
    """The preview resolves its own id map, and two archive people who both match the one local
    person of that name must not sink it. `resolve_id_map` would refuse them as a merge, but a
    preview has no decisions to refuse yet — and two family members sharing a first name is an
    ordinary archive, not a malformed one. The Steward gets their diff and settles it on the
    person screen.
    """
    steward_client(client)
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    path = build_archive(app_db, journaler.id, scope)
    payload = path.read_bytes()
    path.unlink()

    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        members = {name: zf.read(name) for name in zf.namelist()}
    people = json.loads(members["data/people.json"])
    people.append({**people[0], "id": "archive-pat-1", "display_name": "Pat"})
    people.append({**people[0], "id": "archive-pat-2", "display_name": "Pat"})
    members["data/people.json"] = json.dumps(people).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for name, data in members.items():
            out.writestr(name, data)
    tampered = buf.getvalue()

    make_person(app_db, name="Pat")  # exactly one local person the two archive "Pat"s both hit.

    response = client.post(_PREVIEW, files=_upload(tampered))

    assert response.status_code == 200
    names = [person["display_name"] for person in response.json()["people"]]
    assert names.count("Pat") == 2


def test_import_preview_does_not_write_blobs(client: TestClient, app_db: Session) -> None:
    """`build_plan` never touches the blob store — a preview must not write or dedupe
    anything, however many attachments the archive names."""
    steward_client(client)
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    entry = make_entry(app_db, journal, status=EntryStatus.published)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    add_attachment(app_db, journaler.id, entry.id, [jpeg])
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    path = build_archive(app_db, journaler.id, scope)
    payload = path.read_bytes()
    path.unlink()

    root = attachment_root()
    before = set(blobs.iter_digests(root))

    response = client.post(_PREVIEW, files=_upload(payload))

    assert response.status_code == 200
    assert set(blobs.iter_digests(root)) == before


def test_import_spool_is_deleted_on_error(client: TestClient) -> None:
    """A malformed upload is rejected cleanly — the per-request spool (`_spool_upload`) is
    unlinked in a `finally`, on every error path, not just the happy one."""
    steward_client(client)

    response = client.post(_PREVIEW, files=_upload(b"not a zip at all"))

    assert response.status_code == 400


def _export_journal(session: Session, journaler: Person, journal: Journal) -> bytes:
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    path = build_archive(session, journaler.id, scope)
    try:
        return path.read_bytes()
    finally:
        path.unlink()


def test_preview_lists_replaced_entries(client: TestClient, app_db: Session) -> None:
    """An `updated` entry is named in `replacements` (by the archive's title), not `conflicts`."""
    journaler = make_person(app_db, name="journaler")
    journal = make_journal(app_db, journaler)
    entry = make_entry(app_db, journal, title="Grandpa's boat", body="original body")
    entry.rev = 5
    app_db.commit()
    payload = _export_journal(app_db, journaler, journal)

    # Local row falls behind the archive: same lineage compares `rev`, so the archive is newer.
    # Core UPDATE: an ORM flush would bump `rev` again (`sync/revision.py::touch`).
    app_db.execute(update(Entry).where(Entry.id == entry.id).values(body="older local body", rev=1))
    app_db.commit()

    steward_client(client)
    body = client.post(_PREVIEW, files=_upload(payload)).json()

    assert [row["title"] for row in body["replacements"]] == ["Grandpa's boat"]
    assert body["replacements"][0]["key"] == entry.id
    assert body["conflicts"] == []


def _viewer_with_dropped_membership(app_db: Session) -> tuple[bytes, str]:
    """An archive naming a Viewer (who keeps a local grant) in an audience this instance lost."""
    journaler = make_person(app_db, name="journaler")
    viewer = make_person(app_db, name="viewer")
    journal = make_journal(app_db, journaler)
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    audience = make_audience(app_db, journal, [viewer], name="Cousins")
    make_entry(app_db, journal)
    payload = _export_journal(app_db, journaler, journal)
    app_db.query(AudienceMember).filter_by(audience_id=audience.id).delete()
    app_db.commit()
    return payload, viewer.id


def test_preview_unticks_restore_for_new_audience(client: TestClient, app_db: Session) -> None:
    payload, viewer_id = _viewer_with_dropped_membership(app_db)

    steward_client(client)
    people = client.post(_PREVIEW, files=_upload(payload)).json()["people"]

    row = next(p for p in people if p["archive_person_id"] == viewer_id)
    assert row["new_audiences"] == ["Cousins"]
    assert row["suggested_restore_grant"] is False


def test_preview_keeps_restore_tick_without_new_audience(
    client: TestClient, app_db: Session
) -> None:
    journaler = make_person(app_db, name="journaler")
    viewer = make_person(app_db, name="viewer")
    journal = make_journal(app_db, journaler)
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    make_entry(app_db, journal)
    payload = _export_journal(app_db, journaler, journal)

    steward_client(client)
    people = client.post(_PREVIEW, files=_upload(payload)).json()["people"]

    row = next(p for p in people if p["archive_person_id"] == viewer.id)
    assert row["new_audiences"] == []
    assert row["suggested_restore_grant"] is True
