"""The restore drill's oracle: manifests, and what verify() catches."""

import dataclasses
from pathlib import Path

import pytest
import sqlalchemy as sa
from factories import make_entry, make_journal, make_person, make_prompt
from sqlalchemy.orm import Session

from evertold.models import Entry, Prompt
from evertold.models.base import UTCDateTime
from evertold.ops import manifest as manifest_mod
from evertold.ops.manifest import build_manifest, main, read_manifest, verify, write_manifest

# Bindparams are typed rather than left to the driver on purpose. An untyped aware
# datetime reaches sqlite3's default adapter -- deprecated since Python 3.12, removed in a
# future one -- and it stores an offset-bearing string, which is *not* the naive-UTC shape
# every ORM write produces. `UTCDateTime` normalises it the same way the ORM does, so this
# raw INSERT lands rows that are byte-identical to the ones it replaced. That is the whole
# point of the test.
_INSERT_ENTRY = sa.text(
    "INSERT INTO entry (id, rev, created_at, updated_at, journal_id, title, body, "
    "status, visibility, occurred_precision) VALUES "
    "(:id, :rev, :created_at, :updated_at, :journal_id, :title, :body, "
    ":status, :visibility, :occurred_precision)"
).bindparams(
    sa.bindparam("created_at", type_=UTCDateTime()),
    sa.bindparam("updated_at", type_=UTCDateTime()),
)


def _entries(session: Session, journal, count: int) -> list[Entry]:
    return [make_entry(session, journal, body=f"memory {i}") for i in range(count)]


def test_manifest_round_trips_through_json(db_session: Session, tmp_path: Path) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    _entries(session, journal, 5)

    built = build_manifest(session)
    path = tmp_path / "manifest.json"
    write_manifest(path, built)
    loaded = read_manifest(path)

    assert loaded == built


def test_identical_databases_verify_clean(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    _entries(session, journal, 5)

    built = build_manifest(session)

    assert verify(session, built) == []


def test_row_count_change_is_caught(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    _entries(session, journal, 3)
    built = build_manifest(session)

    make_entry(session, journal, body="a new memory")

    failures = verify(session, built)

    by_check = {f.check: f for f in failures}
    assert by_check["rows:entry"].expected == "3"
    assert by_check["rows:entry"].actual == "4"


def test_deleted_table_row_is_caught(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    prompt = make_prompt(session, journal)
    built = build_manifest(session)

    session.execute(sa.delete(Prompt).where(Prompt.id == prompt.id))
    session.commit()

    failures = verify(session, built)

    assert any(f.check == "rows:prompt" for f in failures)


def test_edited_body_is_caught_by_the_digest(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    entry = make_entry(session, journal, body="original")
    built = build_manifest(session, sample_size=25)
    assert any(s.id == entry.id for s in built.sample)

    session.execute(sa.update(Entry).where(Entry.id == entry.id).values(body="tampered"))
    session.commit()

    failures = verify(session, built)

    checks = {f.check for f in failures}
    assert "entry_digest" in checks
    assert f"entry:{entry.id}" in checks


def test_edited_body_of_an_unsampled_entry_is_still_caught(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    entries = _entries(session, journal, 200)
    built = build_manifest(session, sample_size=5)
    sampled_ids = {s.id for s in built.sample}
    victim = next(e for e in entries if e.id not in sampled_ids)

    session.execute(sa.update(Entry).where(Entry.id == victim.id).values(body="tampered"))
    session.commit()

    failures = verify(session, built)

    assert [f.check for f in failures] == ["entry_digest"]


def test_field_shift_cannot_collide() -> None:
    digest_a = manifest_mod._entry_row_digest("ab", 0, "", "c")
    digest_b = manifest_mod._entry_row_digest("a", 0, "", "bc")

    assert digest_a != digest_b


def test_missing_sampled_entry_is_reported_by_id(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    entries = _entries(session, journal, 5)
    built = build_manifest(session, sample_size=5)
    victim = entries[0]

    session.execute(sa.delete(Entry).where(Entry.id == victim.id))
    session.commit()

    failures = verify(session, built)

    entry_failures = [f for f in failures if f.check == f"entry:{victim.id}"]
    assert len(entry_failures) == 1
    assert entry_failures[0].actual == "missing"
    assert len([f for f in failures if f.check.startswith("entry:")]) == 1


def test_reordered_rows_verify_clean(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    entries = _entries(session, journal, 3)
    built = build_manifest(session)

    # Rebuild the table via raw SQL (bypassing the ORM's rev-stamping flush listener) so the
    # rows land with the same (id, rev, title, body) but in reverse physical/insertion order.
    rows = [
        {
            "id": e.id,
            "rev": e.rev,
            "created_at": e.created_at,
            "updated_at": e.updated_at,
            "journal_id": e.journal_id,
            "title": e.title,
            "body": e.body,
            "status": e.status.value,
            "visibility": e.visibility.value,
            "occurred_precision": e.occurred_precision.value,
        }
        for e in entries
    ]
    session.execute(sa.delete(Entry).where(Entry.id.in_([r["id"] for r in rows])))
    session.commit()
    for row in reversed(rows):
        session.execute(_INSERT_ENTRY, row)
    session.commit()

    assert verify(session, built) == []


def test_sample_is_deterministic_for_a_seed(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    _entries(session, journal, 30)

    first = build_manifest(session, seed=7)
    second = build_manifest(session, seed=7)

    assert [s.id for s in first.sample] == [s.id for s in second.sample]


def test_sample_smaller_than_requested(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    _entries(session, journal, 3)

    built = build_manifest(session, sample_size=25)

    assert len(built.sample) == 3


def test_manifest_on_an_empty_database(db_session: Session) -> None:
    session = db_session

    built = manifest_mod.build_manifest(session)

    assert built.entry_digest == manifest_mod.hashlib.sha256(b"").hexdigest()
    assert verify(session, built) == []


def test_all_metadata_tables_are_counted(db_session: Session) -> None:
    session = db_session
    from evertold.models.base import Base

    built = build_manifest(session)

    assert set(built.row_counts.keys()) == {t.name for t in Base.metadata.sorted_tables}


def test_unexpected_new_table_is_reported(db_session: Session) -> None:
    """A table the OLD manifest never described (e.g. one a later migration added) must be
    flagged, not silently ignored just because the old manifest has nothing to compare it
    against."""
    session = db_session
    built = build_manifest(session)
    stale_row_counts = dict(built.row_counts)
    dropped_table = next(iter(stale_row_counts))
    del stale_row_counts[dropped_table]
    stale = dataclasses.replace(built, row_counts=stale_row_counts)

    failures = verify(session, stale)

    assert any(
        f.actual == "unexpected table" and f.check == f"table:{dropped_table}" for f in failures
    )


def test_verify_reports_every_failure_not_just_the_first(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    entry = make_entry(session, journal, body="original")
    built = build_manifest(session, sample_size=25)

    make_entry(session, journal, body="an additional row")
    session.execute(sa.update(Entry).where(Entry.id == entry.id).values(body="tampered"))
    session.commit()

    failures = verify(session, built)

    checks = {f.check for f in failures}
    assert "rows:entry" in checks
    assert "entry_digest" in checks


def test_cli_verify_exit_codes(db_session: Session, tmp_path: Path) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    _entries(session, journal, 3)
    session.commit()
    path = tmp_path / "manifest.json"
    write_manifest(path, build_manifest(session))

    assert main(["verify", str(path)]) == 0

    make_entry(session, journal, body="dirty")

    assert main(["verify", str(path)]) == 1


def test_separator_char_in_free_text_cannot_collide() -> None:
    """Regression guard: `title`/`body` are free text a Journaler can type anything into,
    including a literal `\\x1f`. A join-by-separator encoding would let a title/body pair
    containing the separator hash identically to a different pair with the content shifted
    across the title/body boundary. Length-prefixing each field (not a bare separator) is
    what `_entry_row_digest` actually uses, precisely so this axis can't collide either —
    `test_field_shift_cannot_collide` above only covers the id/body axis."""
    digest_a = manifest_mod._entry_row_digest("id1", 0, "x\x1fy", "z")
    digest_b = manifest_mod._entry_row_digest("id1", 0, "x", "y\x1fz")

    assert digest_a != digest_b


def test_sample_size_zero_yields_empty_sample(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    _entries(session, journal, 5)

    built = build_manifest(session, sample_size=0)

    assert built.sample == []
    assert verify(session, built, sample_size=0) == []


def test_negative_sample_size_raises_value_error(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    _entries(session, journal, 5)

    with pytest.raises(ValueError):
        build_manifest(session, sample_size=-1)


def test_rev_only_change_is_caught_by_digest(db_session: Session) -> None:
    """A body-identical edit that only bumps `rev` (e.g. a metadata-only save) must still be
    treated as drift -- rev is part of the hashed payload precisely so a restore that lands
    the right body but the wrong revision number is not silently accepted."""
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    entry = make_entry(session, journal, body="unchanged")
    built = build_manifest(session, sample_size=25)

    session.execute(sa.update(Entry).where(Entry.id == entry.id).values(rev=entry.rev + 1))
    session.commit()

    failures = verify(session, built)

    checks = {f.check for f in failures}
    assert "entry_digest" in checks
    assert f"entry:{entry.id}" in checks


def test_title_only_change_is_caught_by_digest(db_session: Session) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    entry = make_entry(session, journal, title="Original Title", body="same body")
    built = build_manifest(session, sample_size=25)

    session.execute(sa.update(Entry).where(Entry.id == entry.id).values(title="Tampered Title"))
    session.commit()

    failures = verify(session, built)

    checks = {f.check for f in failures}
    assert "entry_digest" in checks
    assert f"entry:{entry.id}" in checks


def test_null_title_and_body_do_not_crash_digest() -> None:
    """`title` is nullable on the model and `or ""` is the guard for it; body defaults to ""
    at the model level but the digest helper must not assume that -- confirm None survives
    both fields without raising."""
    digest = manifest_mod._entry_row_digest("id1", 0, None, None)

    assert digest == manifest_mod._entry_row_digest("id1", 0, "", "")


def test_unicode_body_round_trips_through_digest_and_json(
    db_session: Session, tmp_path: Path
) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    make_entry(session, journal, title="日記 🎂", body="grandma's recipe — café, naïve, 中文")

    built = build_manifest(session)
    path = tmp_path / "manifest.json"
    write_manifest(path, built)
    loaded = read_manifest(path)

    assert loaded == built
    assert verify(session, built) == []


def test_cli_write_produces_a_manifest_verify_accepts(db_session: Session, tmp_path: Path) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    _entries(session, journal, 4)
    session.commit()
    path = tmp_path / "manifest.json"

    assert main(["write", str(path)]) == 0
    assert path.exists()
    assert main(["verify", str(path)]) == 0


def test_cli_unknown_command_exits_nonzero() -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["bogus"])

    assert exc_info.value.code != 0


def test_read_manifest_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        read_manifest(tmp_path / "does-not-exist.json")


def test_write_manifest_creates_missing_parent_directories(
    db_session: Session, tmp_path: Path
) -> None:
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    _entries(session, journal, 2)
    built = build_manifest(session)
    nested = tmp_path / "a" / "b" / "c" / "manifest.json"

    write_manifest(nested, built)

    assert nested.exists()
    assert read_manifest(nested) == built


def test_verify_catches_drift_even_when_internal_resample_seed_differs(
    db_session: Session,
) -> None:
    """`verify()`'s own internal `build_manifest` call always re-samples with the default
    seed (0), regardless of what seed produced the manifest being checked against. This only
    stays correct because the sample-comparison loop falls back to a direct by-id query when
    the tampered id isn't in the freshly-resampled set -- pin that behavior explicitly with a
    seed (7) chosen so the two samples are very unlikely to coincide."""
    session = db_session
    journal = make_journal(session, make_person(session, name="J"))
    entries = _entries(session, journal, 100)
    built = build_manifest(session, sample_size=3, seed=7)
    victim = next(e for e in entries if e.id in {s.id for s in built.sample})

    session.execute(sa.update(Entry).where(Entry.id == victim.id).values(body="tampered"))
    session.commit()

    failures = verify(session, built, sample_size=3)

    assert f"entry:{victim.id}" in {f.check for f in failures}
