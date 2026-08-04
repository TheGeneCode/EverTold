"""`evertold.search.maintenance` — the rebuild the phase-12 restore drill runs."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from factories import make_entry, make_journal, make_person
from sqlalchemy.orm import Session

from evertold.search import maintenance
from evertold.search import service as search_service
from evertold.search.maintenance import check_integrity, rebuild_index


def _load_migration_module() -> ModuleType:
    """The v1-schema migration, loaded by path.

    `alembic/versions/1312f37a0f4b_v1_schema.py` starts with a digit, so it cannot be a
    package import target — loaded by file path instead, which is also what keeps this test
    from drifting: it reads the *exact* `_TRIGGERS_UP` / `_TRIGGER_NAMES` the migration ships,
    not a retyped copy that could quietly diverge from it.
    """
    path = (
        Path(__file__).resolve().parents[1] / "alembic" / "versions" / "1312f37a0f4b_v1_schema.py"
    )
    spec = importlib.util.spec_from_file_location("v1_schema_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_MIGRATION = _load_migration_module()


def _drop_triggers(session: Session) -> None:
    for name in _MIGRATION._TRIGGER_NAMES:
        session.execute(sa.text(f"DROP TRIGGER IF EXISTS {name}"))
    session.commit()


def _recreate_triggers(session: Session) -> None:
    for trigger_sql in _MIGRATION._TRIGGERS_UP:
        session.execute(sa.text(trigger_sql))
    session.commit()


def _search_ids(session: Session, person_id: str, term: str) -> set[str]:
    session.rollback()
    results = search_service.search(session, person_id, term)
    return {hit.entry.id for group in results.groups for hit in group.hits}


def test_check_integrity_passes_on_a_healthy_index(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    journal = make_journal(db_session, journaler)
    make_entry(db_session, journal, body="a healthy memory")

    assert check_integrity(db_session) is True


def test_rebuild_index_returns_the_entry_count(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    journal = make_journal(db_session, journaler)
    for n in range(3):
        make_entry(db_session, journal, body=f"memory {n}")

    assert rebuild_index(db_session) == 3


def test_rebuild_repairs_a_drifted_index(db_session: Session) -> None:
    """The literal LIKE pass also matches substrings, so this must probe with a *stemmed*
    term ("dance" against "dancing") that only the FTS index — the thing actually drifting
    here — can answer, or a passing assertion would prove nothing about the drift."""
    journaler = make_person(db_session, name="j")
    journal = make_journal(db_session, journaler)

    _drop_triggers(db_session)
    try:
        entry = make_entry(db_session, journal, body="we were dancing all night")
    finally:
        _recreate_triggers(db_session)

    assert entry.id not in _search_ids(db_session, journaler.id, "dance")

    assert rebuild_index(db_session) == 1

    assert entry.id in _search_ids(db_session, journaler.id, "dance")


def test_rebuild_is_idempotent(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    journal = make_journal(db_session, journaler)
    for n in range(4):
        make_entry(db_session, journal, body=f"memory number {n}")

    first_count = rebuild_index(db_session)
    first_ids = _search_ids(db_session, journaler.id, "memory")

    second_count = rebuild_index(db_session)
    second_ids = _search_ids(db_session, journaler.id, "memory")

    assert first_count == second_count == 4
    assert first_ids == second_ids


def test_rebuild_preserves_stemming(db_session: Session) -> None:
    journaler = make_person(db_session, name="j")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, body="we were dancing all night")

    rebuild_index(db_session)

    assert entry.id in _search_ids(db_session, journaler.id, "dance")


def test_check_integrity_passes_on_an_empty_database(db_session: Session) -> None:
    """No entries at all is the degenerate-healthy case, not a broken one."""
    assert check_integrity(db_session) is True


def test_rebuild_index_returns_zero_on_an_empty_database(db_session: Session) -> None:
    assert rebuild_index(db_session) == 0


def test_check_integrity_fails_on_a_drifted_index(db_session: Session) -> None:
    """The same drift `test_rebuild_repairs_a_drifted_index` proves `search` misses is
    also what `check_integrity` exists to catch on its own, before anyone has searched
    anything — this is the check a restore drill actually runs.

    This is the test that caught `check_integrity` running FTS5's `integrity-check` with
    a `0` argument (internal-structure-only) instead of a non-zero one (also verifies
    against the content table) — with `0`, this assertion failed: the function returned
    `True` on a database it had just been proven, by `_search_ids`, not to agree with."""
    journaler = make_person(db_session, name="j")
    journal = make_journal(db_session, journaler)

    _drop_triggers(db_session)
    try:
        make_entry(db_session, journal, body="a stranded index all alone")
    finally:
        _recreate_triggers(db_session)

    assert check_integrity(db_session) is False


def test_main_completes_without_exiting_when_healthy(
    db_session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    """`db_session` only exists here to leave a migrated, healthy database behind for
    `main()`'s own `session_scope()` to open — its yielded session is otherwise unused."""
    maintenance.main()

    out = capsys.readouterr().out
    assert "Integrity check before rebuild: OK" in out
    assert "Integrity check after rebuild: OK" in out


def test_main_exits_nonzero_when_the_post_rebuild_check_still_fails(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A rebuild that does not repair the index is the one outcome `main()` must not let
    a restore drill mistake for success — genuinely hard to cause for real (it needs
    corruption that survives a rebuild), so the two checks are stubbed to disagree."""
    results = iter([True, False])
    monkeypatch.setattr(maintenance, "check_integrity", lambda session: next(results))
    monkeypatch.setattr(maintenance, "rebuild_index", lambda session: 0)

    with pytest.raises(SystemExit) as exc_info:
        maintenance.main()

    assert exc_info.value.code == 1
    out = capsys.readouterr().out
    assert "Integrity check before rebuild: OK" in out
    assert "Integrity check after rebuild: FAILED" in out
