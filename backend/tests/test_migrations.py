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
from evertold.models import Base, Entry, Journal, Person, Prompt, PromptSource, PromptState
from evertold.models.base import new_id, utcnow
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


def test_removed_at_and_retired_at_do_not_survive_a_single_migration_round_trip(
    migrated_engine: sa.Engine,
) -> None:
    """`e5b1c93a72d4`'s own docstring says its `downgrade` drops `person.removed_at` and
    `journal.retired_at` and "loses only the removal state itself" — confirm that is actually
    what happens rather than trusting the docstring. A plain nullable column with no server
    default should come back NULL once dropped and recreated, but this is exactly the kind
    of migration where a copied-forward SQLite batch-alter or a stale connection could
    silently let a value survive."""
    with db.session_scope() as session:
        person = Person(display_name="Nan", removed_at=utcnow())
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J", retired_at=utcnow())
        session.add(journal)
        session.commit()
        person_id, journal_id = person.id, journal.id

    cfg = _alembic_config()
    db.reset_engine()
    # Anchored rather than a relative `-1` — see
    # test_migration_downgrade_refuses_with_template_rows. A later head migration
    # (phase-12's `c9a2f61d8e34` is one) would otherwise silently retarget this step.
    command.downgrade(cfg, "f1d74718b35f")
    db.reset_engine()
    command.upgrade(cfg, "head")

    with db.session_scope() as session:
        person = session.get(Person, person_id)
        journal = session.get(Journal, journal_id)
        assert person is not None
        assert journal is not None
        assert person.removed_at is None
        assert journal.retired_at is None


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
    """The phase-3 additive migration reverses cleanly: head -> its parent -> head.

    Additive columns (`role`, `status`, `suggested_by_person_id`) must both appear on the way
    up and vanish on the way down with no error, honouring the reversibility invariant.
    Anchored to the revision *before* phase 3 (`819bec268b5c`) rather than a relative `-1`, so a
    later head migration (phase 5's `f3a9c1d84b27` is one) does not silently retarget the step."""
    added = {"role", "status", "suggested_by_person_id"}
    before_life_fact_columns = "819bec268b5c"

    columns = {c["name"] for c in sa.inspect(migrated_engine).get_columns("life_fact")}
    assert added <= columns

    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, before_life_fact_columns)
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


def _seed_template_parent(session: Session) -> Prompt:
    """A minimal `state='template'` fan-out parent, for the phase-5 CHECK/downgrade tests."""
    person = Person(display_name="Nan")
    session.add(person)
    session.flush()
    journal = Journal(journaler_person_id=person.id, title="J")
    session.add(journal)
    session.flush()
    parent = Prompt(
        journal_id=journal.id,
        source=PromptSource.custom,
        state=PromptState.template,
        template_text="Tell me about {each sibling}.",
        rendered_text="Tell me about {each sibling}.",
        position=0,
    )
    session.add(parent)
    session.commit()
    return parent


def test_migration_adds_template_state(migrated_engine: sa.Engine) -> None:
    """The rewritten state CHECK admits the new `template` value: a fan-out parent inserts."""
    with db.session_scope() as session:
        parent = _seed_template_parent(session)
        assert parent.state is PromptState.template
        stored = session.execute(
            sa.text("SELECT state FROM prompt WHERE id = :id"), {"id": parent.id}
        ).scalar_one()
    assert stored == "template"


def test_migration_downgrade_refuses_with_template_rows(migrated_engine: sa.Engine) -> None:
    """Downgrading with a fan-out parent present must fail loudly, never mutate a Journaler's
    rows to fit the restored five-value CHECK."""
    with db.session_scope() as session:
        _seed_template_parent(session)

    cfg = _alembic_config()
    db.reset_engine()
    # Anchored to the revision before the fan-out migration rather than a relative `-1`, so
    # a later head migration (phase-11's `a1c7e4b90d31` is one) does not silently retarget it.
    with pytest.raises(RuntimeError, match="template"):
        command.downgrade(cfg, "d7e2a9c4b1f0")


def test_migration_round_trips_when_clean(migrated_engine: sa.Engine) -> None:
    """With no `template` rows, the fan-out migration reverses and re-applies with no error."""
    cfg = _alembic_config()
    db.reset_engine()

    # Anchored rather than a relative `-1` — see
    # test_migration_downgrade_refuses_with_template_rows.
    command.downgrade(cfg, "d7e2a9c4b1f0")
    engine = db.get_engine()
    cols = {c["name"] for c in sa.inspect(engine).get_columns("prompt")}
    assert "source_fact_id" not in cols and "render_context" not in cols
    db.reset_engine()

    command.upgrade(cfg, "head")
    engine = db.get_engine()
    cols = {c["name"] for c in sa.inspect(engine).get_columns("prompt")}
    assert "source_fact_id" in cols and "render_context" in cols


def test_migration_check_rejects_invalid_state(migrated_engine: sa.Engine) -> None:
    """The rewritten CHECK still enumerates every legal value: a state string outside the
    six admitted values is refused at the database layer (raw SQL, bypassing the ORM's own
    `enum_type(validate_strings=True)` guard), not silently admitted by a widened comparison."""
    with db.session_scope() as session:
        person = Person(display_name="Nan")
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J")
        session.add(journal)
        session.flush()
        prompt = Prompt(
            journal_id=journal.id,
            source=PromptSource.custom,
            state=PromptState.pile,
            template_text="x",
            rendered_text="x",
            position=0,
        )
        session.add(prompt)
        session.commit()
        prompt_id = prompt.id

    with db.session_scope() as session, pytest.raises(sa.exc.IntegrityError):
        session.execute(
            sa.text("UPDATE prompt SET state = 'bogus' WHERE id = :id"), {"id": prompt_id}
        )
        session.commit()


def test_notify_asked_backfills_existing_rows_on_upgrade(migrated_engine: sa.Engine) -> None:
    """`b7e39f53c68e` adds `person.notify_asked` with `server_default=sa.true()`. SQLite's
    `ALTER TABLE ADD COLUMN` applies a literal server default to every existing row at alter
    time (not just rows inserted afterwards) -- prove that directly rather than trusting the
    migration's docstring: downgrade to the revision before the column existed, insert a
    person row with raw SQL the way a pre-migration production row would look, upgrade to
    head, and read the column back for that same row."""
    cfg = _alembic_config()
    db.reset_engine()
    before_notify_asked = "b0994cfd1a72"

    command.downgrade(cfg, before_notify_asked)
    engine = db.get_engine()
    assert "notify_asked" not in {c["name"] for c in sa.inspect(engine).get_columns("person")}
    person_id = new_id()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO person (id, display_name, is_steward, created_at) "
                "VALUES (:id, :name, 0, :created_at)"
            ),
            {
                "id": person_id,
                "name": "Pre-migration Nan",
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        )
    db.reset_engine()

    command.upgrade(cfg, "head")
    engine = db.get_engine()
    with engine.connect() as conn:
        value = conn.execute(
            sa.text("SELECT notify_asked FROM person WHERE id = :id"), {"id": person_id}
        ).scalar_one()
    assert value == 1


def test_notify_asked_downgrade_does_not_error_with_existing_rows(
    migrated_engine: sa.Engine,
) -> None:
    """Downgrade must not raise with a live row in place, mirroring `test_downgrade_then_
    upgrade_round_trips_with_real_rows`'s convention but scoped to just this column's
    boundary rather than a full drop-to-base."""
    with db.session_scope() as session:
        session.add(Person(display_name="Nan"))
        session.commit()

    cfg = _alembic_config()
    db.reset_engine()
    before_notify_asked = "b0994cfd1a72"

    command.downgrade(cfg, before_notify_asked)
    engine = db.get_engine()
    assert "notify_asked" not in {c["name"] for c in sa.inspect(engine).get_columns("person")}
    db.reset_engine()

    command.upgrade(cfg, "head")
    engine = db.get_engine()
    columns = {c["name"] for c in sa.inspect(engine).get_columns("person")}
    assert "notify_asked" in columns
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM person")).scalar_one() == 1


def test_migration_backfills_private(migrated_engine: sa.Engine) -> None:
    """`c9a2f61d8e34` adds `prompt.visibility` with `server_default="private"`. Mirrors
    `test_notify_asked_backfills_existing_rows_on_upgrade`: downgrade to the revision before the
    column existed, insert a prompt row with raw SQL the way a pre-migration production row
    would look, upgrade to head, and read the column back for that same row."""
    with db.session_scope() as session:
        person = Person(display_name="Nan")
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J")
        session.add(journal)
        session.commit()
        journal_id = journal.id

    cfg = _alembic_config()
    db.reset_engine()
    before_visibility = "e5b1c93a72d4"

    command.downgrade(cfg, before_visibility)
    engine = db.get_engine()
    assert "visibility" not in {c["name"] for c in sa.inspect(engine).get_columns("prompt")}
    prompt_id = new_id()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO prompt "
                "(id, journal_id, source, template_text, rendered_text, render_context, "
                "state, position, rev, created_at, updated_at) "
                "VALUES (:id, :journal_id, 'custom', 'Pre-migration question?', "
                "'Pre-migration question?', '{}', 'pile', 0, 0, :created_at, :created_at)"
            ),
            {
                "id": prompt_id,
                "journal_id": journal_id,
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        )
    db.reset_engine()

    command.upgrade(cfg, "head")
    engine = db.get_engine()
    with engine.connect() as conn:
        value = conn.execute(
            sa.text("SELECT visibility FROM prompt WHERE id = :id"), {"id": prompt_id}
        ).scalar_one()
    assert value == "private"


def test_migration_upgrade_survives_existing_fanout_self_reference(
    migrated_engine: sa.Engine,
) -> None:
    """`prompt` is a foreign-key parent of itself (`parent_prompt_id -> prompt.id`, for fan-out
    children). `c9a2f61d8e34`'s batch rebuild ends in a bare `DROP TABLE prompt`, which SQLite
    answers -- under the `PRAGMA foreign_keys=ON` every connection runs with
    (`db.py::build_engine`) -- by implicitly deleting every row first, still enforcing FKs. Once
    real fan-out data exists (a template row with a still-present child pointing at it via
    `parent_prompt_id`), that implicit delete used to raise "FOREIGN KEY constraint failed" and
    abort the whole migration. Same downgrade-insert-upgrade shape as
    `test_migration_backfills_private`, but with a parent/child pair instead of one row."""
    with db.session_scope() as session:
        person = Person(display_name="Nan")
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J")
        session.add(journal)
        session.commit()
        journal_id = journal.id

    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "e5b1c93a72d4")
    engine = db.get_engine()
    parent_id = new_id()
    child_id = new_id()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO prompt "
                "(id, journal_id, source, template_text, rendered_text, render_context, "
                "state, position, rev, created_at, updated_at) "
                "VALUES (:id, :journal_id, 'reservoir', 't', 't', '{}', "
                "'template', 0, 0, :created_at, :created_at)"
            ),
            {"id": parent_id, "journal_id": journal_id, "created_at": "2026-01-01T00:00:00+00:00"},
        )
        conn.execute(
            sa.text(
                "INSERT INTO prompt "
                "(id, journal_id, source, template_text, rendered_text, render_context, "
                "parent_prompt_id, state, position, rev, created_at, updated_at) "
                "VALUES (:id, :journal_id, 'followup', 't', 't', '{}', "
                ":parent_id, 'pile', 0, 0, :created_at, :created_at)"
            ),
            {
                "id": child_id,
                "journal_id": journal_id,
                "parent_id": parent_id,
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        )
    db.reset_engine()

    command.upgrade(cfg, "head")
    engine = db.get_engine()
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT id, parent_prompt_id, visibility FROM prompt ORDER BY id")
        ).all()
    by_id = {row.id: row for row in rows}
    assert by_id[parent_id].visibility == "private"
    assert by_id[child_id].visibility == "private"
    assert by_id[child_id].parent_prompt_id == parent_id


def test_migration_visibility_check_appears_exactly_once(migrated_engine: sa.Engine) -> None:
    """`c9a2f61d8e34`'s own docstring warns that `create_constraint=True` under batch mode emits
    the CHECK *twice* (once from `add_column`'s ad-hoc table, once from the Enum's event firing
    again on the batch rebuild) -- that is exactly why the migration uses
    `create_constraint=False` and an explicit `batch.create_check_constraint(...)` instead.
    `compare_metadata` cannot catch a duplicate CHECK (handoff item: "which doesn't diff CHECK
    constraints"), so this reads the live `sqlite_master` DDL directly and counts the named
    constraint, the only oracle that would actually notice a regression back to the buggy form."""
    with migrated_engine.connect() as conn:
        create_sql = conn.execute(
            sa.text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'prompt'")
        ).scalar_one()
    assert create_sql.count("promptvisibility") == 1


def test_migration_check_rejects_invalid_visibility(migrated_engine: sa.Engine) -> None:
    """The `promptvisibility` CHECK actually rejects an out-of-band value at the database layer,
    bypassing the ORM's own `enum_type(validate_strings=True)` guard via raw SQL -- the same
    pattern `test_migration_check_rejects_invalid_state` uses for `promptstate`. Handoff's own
    "worth re-verifying... that a raw-SQL bad value is genuinely rejected" (item under "The
    migration's CHECK-constraint handling")."""
    with db.session_scope() as session:
        person = Person(display_name="Nan")
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J")
        session.add(journal)
        session.flush()
        prompt = Prompt(
            journal_id=journal.id,
            source=PromptSource.custom,
            state=PromptState.pile,
            template_text="x",
            rendered_text="x",
            position=0,
        )
        session.add(prompt)
        session.commit()
        prompt_id = prompt.id

    with db.session_scope() as session, pytest.raises(sa.exc.IntegrityError):
        session.execute(
            sa.text("UPDATE prompt SET visibility = 'bogus' WHERE id = :id"), {"id": prompt_id}
        )
        session.commit()


def test_migration_downgrade_drops_source_fact_index_and_fk(migrated_engine: sa.Engine) -> None:
    """The downgrade must undo the batch-alter additions completely, not just the two columns
    `test_migration_round_trips_when_clean` checks -- a left-behind index or FK would silently
    diverge from the restored (pre-phase-5) model on the next `compare_metadata` run."""
    cfg = _alembic_config()
    db.reset_engine()

    # Anchored rather than a relative `-1` — see
    # test_migration_downgrade_refuses_with_template_rows.
    command.downgrade(cfg, "d7e2a9c4b1f0")
    engine = db.get_engine()
    indexes = {ix["name"] for ix in sa.inspect(engine).get_indexes("prompt")}
    fks = {fk["name"] for fk in sa.inspect(engine).get_foreign_keys("prompt")}
    assert "ix_prompt_source_fact_id" not in indexes
    assert "fk_prompt_source_fact_id" not in fks
