"""The migration is the schema of record: it must build everything and reverse cleanly."""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from conftest import run_migrations
from sqlalchemy.orm import Session
from test_models import EXPECTED_TABLES

from alembic import command
from evertold import db
from evertold.config import get_settings
from evertold.models import Base, Entry, Journal, Person
from evertold.sync.revision import soft_delete


def _alembic_config() -> Config:
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(backend_dir / "alembic.ini")
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    return cfg


@pytest.fixture
def migrated_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sa.Engine]:
    """A database built the way production builds it: `alembic upgrade head`."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        yield db.get_engine()
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def _fts_matches(session: Session, term: str) -> int:
    return session.execute(
        sa.text("SELECT count(*) FROM entry_fts WHERE entry_fts MATCH :term"), {"term": term}
    ).scalar_one()


def _make_entry(session: Session, body: str) -> Entry:
    person = Person(display_name="Nan")
    session.add(person)
    session.flush()
    journal = Journal(journaler_person_id=person.id, title="J")
    session.add(journal)
    session.flush()
    entry = Entry(journal_id=journal.id, body=body)
    session.add(entry)
    session.commit()
    return entry


def test_upgrade_creates_all_tables(migrated_engine: sa.Engine) -> None:
    names = set(sa.inspect(migrated_engine).get_table_names())

    assert names >= EXPECTED_TABLES
    with migrated_engine.connect() as conn:
        fts = conn.execute(
            sa.text("SELECT name FROM sqlite_master WHERE name = 'entry_fts'")
        ).scalar_one_or_none()
    assert fts == "entry_fts"


def test_rev_counter_seeded(migrated_engine: sa.Engine) -> None:
    with migrated_engine.connect() as conn:
        value = conn.execute(sa.text("SELECT value FROM rev_counter WHERE id = 1")).scalar_one()

    assert value == 0


def test_migration_matches_metadata(migrated_engine: sa.Engine) -> None:
    """The model<->migration parity gate: drift here breaks prod, which boots on migrations."""
    with migrated_engine.connect() as conn:
        context = MigrationContext.configure(conn)
        diff = compare_metadata(context, Base.metadata)

    # entry_fts and its shadow tables are raw-SQL FTS5 objects with no model counterpart,
    # so autogenerate always reports them as "extra" — that is expected, not drift.
    real_diff = [entry for entry in diff if "entry_fts" not in str(entry)]
    assert real_diff == []


def test_fts_triggers_track_insert_update_delete(migrated_engine: sa.Engine) -> None:
    with db.session_scope() as session:
        entry = _make_entry(session, "sailing to Tasmania")
        assert _fts_matches(session, "Tasmania") == 1

        entry.body = "hiking in Norway"
        session.commit()
        assert _fts_matches(session, "Tasmania") == 0
        assert _fts_matches(session, "Norway") == 1

        # Hard delete only happens in the purge job; the trigger must still keep up.
        session.execute(sa.text("DELETE FROM entry WHERE id = :id"), {"id": entry.id})
        session.commit()
        assert _fts_matches(session, "Norway") == 0


def test_soft_deleted_entry_stays_indexed(migrated_engine: sa.Engine) -> None:
    """Trashed entries stay in the index; phase 9's query filters them at search time."""
    with db.session_scope() as session:
        entry = _make_entry(session, "the orchard at Willowbank")
        assert _fts_matches(session, "Willowbank") == 1

        soft_delete(entry)
        session.commit()

        assert _fts_matches(session, "Willowbank") == 1


def test_downgrade_then_upgrade_round_trips(migrated_engine: sa.Engine) -> None:
    cfg = _alembic_config()
    db.reset_engine()

    command.downgrade(cfg, "base")
    engine = db.get_engine()
    assert set(sa.inspect(engine).get_table_names()) & EXPECTED_TABLES == set()
    db.reset_engine()

    command.upgrade(cfg, "head")
    engine = db.get_engine()
    assert set(sa.inspect(engine).get_table_names()) >= EXPECTED_TABLES
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT value FROM rev_counter WHERE id = 1")).scalar_one() == 0


def test_downgrade_then_upgrade_round_trips_with_real_rows(migrated_engine: sa.Engine) -> None:
    """Downgrade must not raise with live data in place (across person/journal/entry
    and into entry_fts). Losing the data on downgrade is acceptable; a raised exception
    or a broken schema on the following upgrade is not."""
    with db.session_scope() as session:
        _make_entry(session, "won't survive the downgrade")

    cfg = _alembic_config()
    db.reset_engine()

    command.downgrade(cfg, "base")
    engine = db.get_engine()
    assert set(sa.inspect(engine).get_table_names()) & EXPECTED_TABLES == set()
    db.reset_engine()

    command.upgrade(cfg, "head")
    engine = db.get_engine()
    assert set(sa.inspect(engine).get_table_names()) >= EXPECTED_TABLES
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT value FROM rev_counter WHERE id = 1")).scalar_one() == 0
        assert conn.execute(sa.text("SELECT count(*) FROM entry")).scalar_one() == 0
        fts = conn.execute(
            sa.text("SELECT name FROM sqlite_master WHERE name = 'entry_fts'")
        ).scalar_one_or_none()
    assert fts == "entry_fts"


def test_fts_handles_null_title_on_insert_and_later_update(migrated_engine: sa.Engine) -> None:
    """`title` is nullable; the AFTER INSERT trigger must not choke on NULL, and body
    search must still work. A later title update must also index correctly."""
    with db.session_scope() as session:
        person = Person(display_name="Nan")
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J")
        session.add(journal)
        session.flush()

        entry = Entry(journal_id=journal.id, body="an untitled memory of the coast")
        session.add(entry)
        session.commit()

        assert _fts_matches(session, "coast") == 1

        entry.title = "Coastal Days"
        session.commit()
        assert _fts_matches(session, "Coastal") == 1


def test_fts_handles_empty_string_body(migrated_engine: sa.Engine) -> None:
    """`body` is NOT NULL but defaults to "" -- an explicitly empty body must not
    crash the insert trigger, and a later title-only update must still index."""
    with db.session_scope() as session:
        entry = _make_entry(session, "")
        entry.title = "Blank Entry"
        session.commit()

        assert _fts_matches(session, "Blank") == 1


def test_fts_handles_unicode_apostrophes_and_diacritics(migrated_engine: sa.Engine) -> None:
    """`porter unicode61` must tokenize non-ASCII content without crashing and still
    find it via MATCH."""
    with db.session_scope() as session:
        _make_entry(session, "Grandma's café visit to Zürich, 日本語も少し")

        assert _fts_matches(session, "café") == 1
        assert _fts_matches(session, "Zürich") == 1
        assert _fts_matches(session, "Grandma") == 1


def test_fts_multiple_entries_sharing_a_term_are_all_matched(migrated_engine: sa.Engine) -> None:
    """MATCH must return every entry containing the term, not just the first indexed."""
    with db.session_scope() as session:
        person = Person(display_name="Nan")
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J")
        session.add(journal)
        session.flush()
        session.add_all(
            [
                Entry(journal_id=journal.id, body="the lighthouse at dusk"),
                Entry(journal_id=journal.id, title="Another lighthouse story", body="unrelated"),
            ]
        )
        session.commit()

        assert _fts_matches(session, "lighthouse") == 2


def test_update_of_non_indexed_column_does_not_fire_fts_trigger(migrated_engine: sa.Engine) -> None:
    """The update trigger is `AFTER UPDATE OF title, body` -- updating an unrelated
    column (e.g. status) must not run any entry_fts statement at all. Verified by
    tracing every SQL statement SQLite actually executes on the connection, which
    surfaces trigger-fired statements the same as directly-issued ones."""
    with db.session_scope() as session:
        entry = _make_entry(session, "quiet the trigger")
        entry_id = entry.id

    db_path = get_settings().data_dir / "evertold.db"
    conn = sqlite3.connect(str(db_path))
    executed: list[str] = []
    conn.set_trace_callback(executed.append)
    try:
        conn.execute("UPDATE entry SET status = 'published' WHERE id = ?", (entry_id,))
        conn.commit()
    finally:
        conn.set_trace_callback(None)
        conn.close()

    assert not any("entry_fts" in sql for sql in executed)


def test_fts_rowid_reuse_after_delete_has_no_cross_contamination(
    migrated_engine: sa.Engine,
) -> None:
    """SQLite can hand a freed rowid to the next insert. The FTS index must not mix
    the deleted entry's tokens with the new row that reused its rowid."""
    with db.session_scope() as session:
        first = _make_entry(session, "lighthouse keeper stories")
        journal_id = first.journal_id
        first_rowid = session.execute(
            sa.text("SELECT rowid FROM entry WHERE id = :id"), {"id": first.id}
        ).scalar_one()

        session.execute(sa.text("DELETE FROM entry WHERE id = :id"), {"id": first.id})
        session.commit()
        assert _fts_matches(session, "lighthouse") == 0

        second = Entry(journal_id=journal_id, body="carousel painter memories")
        session.add(second)
        session.commit()
        second_rowid = session.execute(
            sa.text("SELECT rowid FROM entry WHERE id = :id"), {"id": second.id}
        ).scalar_one()

        # The reused rowid is what makes this test meaningful: SQLite hands a deleted
        # row's freed rowid to the next insert when that row held the table's max rowid.
        assert second_rowid == first_rowid
        assert _fts_matches(session, "lighthouse") == 0
        assert _fts_matches(session, "carousel") == 1


def test_life_fact_role_status_round_trips(migrated_engine: sa.Engine) -> None:
    """The phase-3 additive migration reverses cleanly: head -> downgrade -1 -> head.

    Additive columns (`role`, `status`, `suggested_by_person_id`) must both appear on the way
    up and vanish on the way down with no error, honouring the reversibility invariant."""
    added = {"role", "status", "suggested_by_person_id"}

    columns = {c["name"] for c in sa.inspect(migrated_engine).get_columns("life_fact")}
    assert added <= columns

    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "-1")
    engine = db.get_engine()
    assert added & {c["name"] for c in sa.inspect(engine).get_columns("life_fact")} == set()
    db.reset_engine()

    command.upgrade(cfg, "head")
    engine = db.get_engine()
    assert added <= {c["name"] for c in sa.inspect(engine).get_columns("life_fact")}


def test_run_migrations_isolates_sequential_data_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """conftest's fixtures rely on: set EVERTOLD_DATA_DIR, clear the settings cache,
    THEN run_migrations(). Reproduce that sequence twice against two different data
    dirs in one test process and confirm each gets its own untouched schema/data -- a
    regression guard for that ordering, since get_settings() is lru_cache'd and a stale
    cache would silently point run_migrations() at the previous dir's database."""
    dir_a = tmp_path / "a"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(dir_a))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        with db.session_scope() as session:
            session.add(Person(display_name="Only in A"))
            session.commit()
            assert session.execute(sa.text("SELECT count(*) FROM person")).scalar_one() == 1
    finally:
        db.reset_engine()
        get_settings.cache_clear()

    dir_b = tmp_path / "b"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(dir_b))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        with db.session_scope() as session:
            assert session.execute(sa.text("SELECT count(*) FROM person")).scalar_one() == 0
    finally:
        db.reset_engine()
        get_settings.cache_clear()

    assert (dir_a / "evertold.db").exists()
    assert (dir_b / "evertold.db").exists()
