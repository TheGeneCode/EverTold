"""Attachment integrity report: do the `attachment` rows and the blob store still agree?

Covers `evertold.attachments.integrity.report` as a pure function over a `db_session` +
`blob_root`, plus the Steward-only route `GET /api/admin/attachments/integrity`.
"""

from pathlib import Path

import pytest
from factories import (
    login_as,
    make_attachment,
    make_entry,
    make_journal,
    make_person,
    steward_client,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.attachments import blobs
from evertold.attachments.integrity import MAX_LISTED, report
from evertold.config import get_settings
from evertold.sync.revision import soft_delete

# --- Reusable capping fixtures -------------------------------------------------------------
#
# `MAX_LISTED` is the exact boundary that matters here: the count must stay exact while the
# list truncates. `MAX_LISTED - 1` (no truncation), `MAX_LISTED` (exactly fills, no
# truncation), and `MAX_LISTED + 1` (one over — truncation kicks in) is the classic off-by-one
# triple, tested independently for each of the three capped lists (the handoff only tested one
# list at MAX_LISTED + 5, combined).
_CAP_BOUNDARY_CASES = [MAX_LISTED - 1, MAX_LISTED, MAX_LISTED + 1]


def test_integrity_clean_instance(db_session: Session, blob_root: Path) -> None:
    """Two attachments, both blobs present: everything checks out."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    ref_a = blobs.put_bytes(blob_root, b"photo-a", max_bytes=1_000_000)
    ref_b = blobs.put_bytes(blob_root, b"photo-b", max_bytes=1_000_000)
    make_attachment(db_session, entry, sha256=ref_a.sha256)
    make_attachment(db_session, entry, sha256=ref_b.sha256)
    db_session.commit()

    result = report(db_session, blob_root)

    assert result.missing_count == 0
    assert result.orphan_count == 0
    assert result.ok is True


def test_integrity_detects_missing_file(
    db_session: Session, blob_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Deleting a blob from disk after the row was written is flagged as missing."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    ref = blobs.put_bytes(blob_root, b"photo-a", max_bytes=1_000_000)
    attachment = make_attachment(db_session, entry, sha256=ref.sha256)
    db_session.commit()
    blobs.blob_path(blob_root, ref.sha256).unlink()

    with caplog.at_level("ERROR"):
        result = report(db_session, blob_root)

    assert result.missing_count == 1
    assert result.missing_attachment_ids == [attachment.id]
    assert result.ok is False
    assert any("database-only restore" in record.message for record in caplog.records)


def test_integrity_detects_missing_file_for_trashed_row(
    db_session: Session, blob_root: Path
) -> None:
    """A trashed attachment's file must still be there for the restore window — it is still
    counted missing if its blob is gone."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    ref = blobs.put_bytes(blob_root, b"photo-a", max_bytes=1_000_000)
    attachment = make_attachment(db_session, entry, sha256=ref.sha256)
    soft_delete(attachment)
    db_session.commit()
    blobs.blob_path(blob_root, ref.sha256).unlink()

    result = report(db_session, blob_root)

    assert result.missing_count == 1
    assert result.missing_attachment_ids == [attachment.id]


def test_integrity_detects_orphan_blob(db_session: Session, blob_root: Path) -> None:
    """A file with no row is an orphan, but harmless — `ok` stays True."""
    ref = blobs.put_bytes(blob_root, b"nobody-points-at-me", max_bytes=1_000_000)

    result = report(db_session, blob_root)

    assert result.orphan_count == 1
    assert result.orphan_digests == [ref.sha256]
    assert result.ok is True


def test_integrity_deep_detects_corruption(db_session: Session, blob_root: Path) -> None:
    """`deep=True` re-hashes stored files and flags one whose contents no longer match its
    own digest."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    ref = blobs.put_bytes(blob_root, b"photo-a", max_bytes=1_000_000)
    make_attachment(db_session, entry, sha256=ref.sha256)
    db_session.commit()
    blobs.blob_path(blob_root, ref.sha256).write_bytes(b"tampered-bytes")

    result = report(db_session, blob_root, deep=True)

    assert result.corrupt_digests == [ref.sha256]
    assert result.ok is False


def test_integrity_shallow_skips_corruption(db_session: Session, blob_root: Path) -> None:
    """Without `deep`, corruption is never checked — the call must not read file contents."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    ref = blobs.put_bytes(blob_root, b"photo-a", max_bytes=1_000_000)
    make_attachment(db_session, entry, sha256=ref.sha256)
    db_session.commit()
    blobs.blob_path(blob_root, ref.sha256).write_bytes(b"tampered-bytes")

    result = report(db_session, blob_root, deep=False)

    assert result.corrupt_digests == []
    assert result.deep is False


def test_integrity_counts_dedupe_correctly(db_session: Session, blob_root: Path) -> None:
    """One blob referenced by two rows: attachment count is 2, but the digest and stored blob
    counts are both 1."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    ref = blobs.put_bytes(blob_root, b"shared-photo", max_bytes=1_000_000)
    make_attachment(db_session, entry, sha256=ref.sha256, position=0)
    make_attachment(db_session, entry, sha256=ref.sha256, position=1)
    db_session.commit()

    result = report(db_session, blob_root)

    assert result.attachment_count == 2
    assert result.referenced_digest_count == 1
    assert result.stored_blob_count == 1


def test_integrity_lists_are_capped(db_session: Session, blob_root: Path) -> None:
    """The exact count is always reported; the listed ids are capped at `MAX_LISTED`."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    for i in range(MAX_LISTED + 5):
        make_attachment(db_session, entry, sha256=f"{i:064x}", position=i)
    db_session.commit()

    result = report(db_session, blob_root)

    assert result.missing_count == MAX_LISTED + 5
    assert len(result.missing_attachment_ids) == MAX_LISTED


def test_integrity_route_requires_steward(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Grandma")
    make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    response = client.get("/api/admin/attachments/integrity")

    assert response.status_code == 403


def test_integrity_route_reports_missing(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    journaler = make_person(app_db)
    journal = make_journal(app_db, journaler)
    entry = make_entry(app_db, journal)

    ref = blobs.put_bytes(get_settings().attachment_root, b"photo-a", max_bytes=1_000_000)
    make_attachment(app_db, entry, sha256=ref.sha256)
    app_db.commit()
    blobs.blob_path(get_settings().attachment_root, ref.sha256).unlink()

    response = client.get("/api/admin/attachments/integrity")

    assert response.status_code == 200
    body = response.json()
    assert body["missing_count"] == 1
    assert body["ok"] is False


# --- Missing-row dedupe: a shared digest counted per row, not per digest -------------------


def test_integrity_missing_counts_each_row_not_each_digest(
    db_session: Session, blob_root: Path
) -> None:
    """Two rows share one digest and its file is gone: `missing_count` counts the two rows
    (each has lost its file), while `referenced_digest_count` still reports the one distinct
    digest. The dedupe test above covers the present case; this is the missing-side twin — a
    different code path (`digest_to_ids` fan-out) that could plausibly under- or over-count."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    shared_digest = "b" * 64
    first = make_attachment(db_session, entry, sha256=shared_digest, position=0)
    second = make_attachment(db_session, entry, sha256=shared_digest, position=1)
    db_session.commit()

    result = report(db_session, blob_root)

    assert result.referenced_digest_count == 1
    assert result.missing_count == 2
    assert sorted(result.missing_attachment_ids) == sorted([first.id, second.id])


# --- `ok` boundary: corrupt-only and missing+corrupt-together ------------------------------


def test_integrity_ok_false_when_only_corrupt_no_missing(
    db_session: Session, blob_root: Path
) -> None:
    """`ok` must go False from corruption alone, with `missing_count` staying exactly 0 — the
    cell the handoff's existing `test_integrity_deep_detects_corruption` exercises but never
    pins `missing_count` on directly."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    ref = blobs.put_bytes(blob_root, b"only-corrupt", max_bytes=1_000_000)
    make_attachment(db_session, entry, sha256=ref.sha256)
    db_session.commit()
    blobs.blob_path(blob_root, ref.sha256).write_bytes(b"tampered")

    result = report(db_session, blob_root, deep=True)

    assert result.missing_count == 0
    assert result.corrupt_digests == [ref.sha256]
    assert result.ok is False


def test_integrity_missing_and_corrupt_are_disjoint_and_both_flagged(
    db_session: Session, blob_root: Path
) -> None:
    """One attachment's file is deleted entirely (missing) and a different attachment's file
    is present but tampered (corrupt). Both must be flagged, independently, and a digest can
    never appear in both lists: `corrupt_digests` is only ever computed over `stored_digests`,
    and `missing_digests` is exactly the rows NOT in `stored_digests` — the two sets are
    disjoint by construction, but that is a fact about the current implementation, not
    something the type system enforces, so it is worth pinning with a real test."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    gone_ref = blobs.put_bytes(blob_root, b"will-be-deleted", max_bytes=1_000_000)
    gone = make_attachment(db_session, entry, sha256=gone_ref.sha256, position=0)
    tampered_ref = blobs.put_bytes(blob_root, b"will-be-tampered", max_bytes=1_000_000)
    make_attachment(db_session, entry, sha256=tampered_ref.sha256, position=1)
    db_session.commit()
    blobs.blob_path(blob_root, gone_ref.sha256).unlink()
    blobs.blob_path(blob_root, tampered_ref.sha256).write_bytes(b"tampered")

    result = report(db_session, blob_root, deep=True)

    assert result.missing_count == 1
    assert result.missing_attachment_ids == [gone.id]
    assert result.corrupt_digests == [tampered_ref.sha256]
    assert gone_ref.sha256 not in result.corrupt_digests
    assert tampered_ref.sha256 not in result.missing_attachment_ids
    assert result.ok is False


def test_integrity_deep_true_clean_data_yields_empty_corrupt_list(
    db_session: Session, blob_root: Path
) -> None:
    """`deep=True` on data with nothing wrong must not invent corruption — `corrupt_digests`
    stays empty and `ok` stays True. Guards against a `verify()` call that is ever wired
    backwards (e.g. treating a truthy match as a failure)."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    ref = blobs.put_bytes(blob_root, b"perfectly-fine", max_bytes=1_000_000)
    make_attachment(db_session, entry, sha256=ref.sha256)
    db_session.commit()

    result = report(db_session, blob_root, deep=True)

    assert result.corrupt_digests == []
    assert result.deep is True
    assert result.ok is True


# --- MAX_LISTED capping: exact boundary for each of the three lists, independently --------


@pytest.mark.parametrize("count", _CAP_BOUNDARY_CASES)
def test_integrity_missing_list_capping_exact_boundary(
    db_session: Session, blob_root: Path, count: int
) -> None:
    """`missing_attachment_ids` at MAX_LISTED-1 (no truncation), MAX_LISTED (fills exactly,
    still no truncation) and MAX_LISTED+1 (first row where truncation must kick in). The count
    stays exact at every boundary; the list is the sorted prefix, never an arbitrary subset."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    all_ids = sorted(
        make_attachment(db_session, entry, sha256=f"{i:064x}", position=i).id
        for i in range(count)
    )
    db_session.commit()

    result = report(db_session, blob_root)

    assert result.missing_count == count
    assert len(result.missing_attachment_ids) == min(count, MAX_LISTED)
    assert result.missing_attachment_ids == all_ids[:MAX_LISTED]


@pytest.mark.parametrize("count", _CAP_BOUNDARY_CASES)
def test_integrity_orphan_list_capping_exact_boundary(
    db_session: Session, blob_root: Path, count: int
) -> None:
    """Same MAX_LISTED-1/MAX_LISTED/MAX_LISTED+1 triple for `orphan_digests`, a separately
    computed list (`stored_digests - referenced_digests`) — capping is applied per-list, not
    shared, so this is not guaranteed by the missing-side test passing."""
    all_digests = sorted(
        blobs.put_bytes(blob_root, f"orphan-{i}".encode(), max_bytes=1_000_000).sha256
        for i in range(count)
    )

    result = report(db_session, blob_root)

    assert result.orphan_count == count
    assert len(result.orphan_digests) == min(count, MAX_LISTED)
    assert result.orphan_digests == all_digests[:MAX_LISTED]


@pytest.mark.parametrize("count", _CAP_BOUNDARY_CASES)
def test_integrity_corrupt_list_capping_exact_boundary(
    db_session: Session, blob_root: Path, count: int
) -> None:
    """Same boundary triple for `corrupt_digests`, only populated under `deep=True` and
    computed from a `verify()` pass rather than a set difference — a third, independent
    implementation of the same cap."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    all_digests = []
    for i in range(count):
        ref = blobs.put_bytes(blob_root, f"corrupt-me-{i}".encode(), max_bytes=1_000_000)
        make_attachment(db_session, entry, sha256=ref.sha256, position=i)
        blobs.blob_path(blob_root, ref.sha256).write_bytes(b"tampered")
        all_digests.append(ref.sha256)
    db_session.commit()
    all_digests.sort()

    result = report(db_session, blob_root, deep=True)

    assert len(result.corrupt_digests) == min(count, MAX_LISTED)
    assert result.corrupt_digests == all_digests[:MAX_LISTED]


# --- root parameter: default vs explicit, and a store root that doesn't exist yet ---------


def test_integrity_root_defaults_to_attachment_root(db_session: Session, blob_root: Path) -> None:
    """Every other test in this file passes `root` explicitly. Calling `report()` with no
    `root` at all must resolve to the same store via `attachment_root()` — the actual
    production call site (the admin route) never passes `root` either."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    ref = blobs.put_bytes(blob_root, b"default-root-photo", max_bytes=1_000_000)
    make_attachment(db_session, entry, sha256=ref.sha256)
    db_session.commit()

    result = report(db_session)

    assert result.missing_count == 0
    assert result.stored_blob_count == 1


def test_integrity_nonexistent_root_directory_no_crash(
    db_session: Session, tmp_path: Path
) -> None:
    """A store root that has never been created (fresh instance, nothing uploaded yet) must
    not raise — `blobs.iter_digests` already guards `root.is_dir()`, but that guard living in
    a different module than the caller is exactly the kind of seam an integration test should
    cross, not just a unit test of `iter_digests` alone."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)
    make_attachment(db_session, entry, sha256="c" * 64)
    db_session.commit()

    never_created = tmp_path / "never-created-store"

    result = report(db_session, never_created)

    assert result.stored_blob_count == 0
    assert result.orphan_count == 0
    assert result.missing_count == 1


# --- TOCTOU: a file disappears between the digest listing and the deep re-hash ------------


def test_integrity_deep_toctou_file_removed_after_listing_counts_as_corrupt(
    db_session: Session, blob_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`report()` snapshots `stored_digests` once, then calls `blobs.verify()` per digest.
    If a file is removed in that window (a concurrent purge, a Steward manually cleaning a
    blob), `blobs.verify()` catches `BlobMissingError` and returns False — so the digest lands
    in `corrupt_digests`, not `missing_digests` (missing is only computed from the earlier
    snapshot, and this file was never absent at that snapshot). This pins that current,
    slightly-misleading-but-safe behavior: nothing crashes, and the report still fails closed
    (`ok` is False) rather than silently passing."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal)

    ref = blobs.put_bytes(blob_root, b"race-me", max_bytes=1_000_000)
    make_attachment(db_session, entry, sha256=ref.sha256)
    db_session.commit()

    real_verify = blobs.verify

    def verify_after_concurrent_delete(root: Path, sha256: str) -> bool:
        # Simulates another process deleting the file in the window between this report's
        # `iter_digests` snapshot and this very `verify()` call.
        blobs.blob_path(root, sha256).unlink(missing_ok=True)
        return real_verify(root, sha256)

    monkeypatch.setattr(blobs, "verify", verify_after_concurrent_delete)

    result = report(db_session, blob_root, deep=True)

    assert result.corrupt_digests == [ref.sha256]
    assert result.missing_count == 0
    assert result.ok is False


# --- Route: query-param parsing, default, and full response shape ------------------------


def test_integrity_route_deep_query_param_detects_corruption(
    client: TestClient, app_db: Session
) -> None:
    """`?deep=true` must actually reach `report(deep=True)` end to end through the route,
    not just be accepted as a query param."""
    steward_client(client)
    journaler = make_person(app_db)
    journal = make_journal(app_db, journaler)
    entry = make_entry(app_db, journal)

    ref = blobs.put_bytes(get_settings().attachment_root, b"route-deep", max_bytes=1_000_000)
    make_attachment(app_db, entry, sha256=ref.sha256)
    app_db.commit()
    blobs.blob_path(get_settings().attachment_root, ref.sha256).write_bytes(b"tampered")

    response = client.get("/api/admin/attachments/integrity", params={"deep": "true"})

    assert response.status_code == 200
    body = response.json()
    assert body["deep"] is True
    assert body["corrupt_digests"] == [ref.sha256]
    assert body["missing_count"] == 0
    assert body["ok"] is False


def test_integrity_route_default_deep_is_false_and_full_shape(
    client: TestClient, app_db: Session
) -> None:
    """No `deep` param at all must default to `False`, and the response must carry every field
    of `AttachmentIntegrityOut` — a schema/service field falling out of sync would otherwise
    only surface as a 500 or a silently dropped key."""
    steward_client(client)
    journaler = make_person(app_db)
    journal = make_journal(app_db, journaler)
    entry = make_entry(app_db, journal)

    ref = blobs.put_bytes(get_settings().attachment_root, b"route-shallow", max_bytes=1_000_000)
    make_attachment(app_db, entry, sha256=ref.sha256)
    app_db.commit()

    response = client.get("/api/admin/attachments/integrity")

    assert response.status_code == 200
    body = response.json()
    assert body["deep"] is False
    assert set(body.keys()) == {
        "attachment_count",
        "referenced_digest_count",
        "stored_blob_count",
        "missing_count",
        "missing_attachment_ids",
        "orphan_count",
        "orphan_digests",
        "corrupt_digests",
        "deep",
        "ok",
    }
    assert body["attachment_count"] == 1
    assert body["ok"] is True


def test_integrity_route_orphan_only_stays_ok(client: TestClient, app_db: Session) -> None:
    """An orphan blob with zero attachment rows must still 200 with `ok: true` through the
    route — orphans never fail the report, per `IntegrityReport.ok`'s own docstring."""
    steward_client(client)

    ref = blobs.put_bytes(get_settings().attachment_root, b"route-orphan", max_bytes=1_000_000)

    response = client.get("/api/admin/attachments/integrity")

    assert response.status_code == 200
    body = response.json()
    assert body["orphan_count"] == 1
    assert body["orphan_digests"] == [ref.sha256]
    assert body["ok"] is True
