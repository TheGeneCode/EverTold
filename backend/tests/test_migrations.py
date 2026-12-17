"""The migration is the schema of record: it must build everything and reverse cleanly."""

import hashlib
import io
import sqlite3
from collections.abc import Iterator
from contextlib import redirect_stdout
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.util.exc import CommandError
from conftest import run_migrations
from sqlalchemy.orm import Session
from test_models import EXPECTED_TABLES

from alembic import command
from evertold import db
from evertold.config import get_settings
from evertold.models import (
    Attachment,
    AttachmentKind,
    Base,
    DeviceSession,
    Entry,
    Journal,
    Person,
    Prompt,
    PromptSource,
    PromptState,
)
from evertold.models.base import new_id, utcnow
from evertold.models.misc import SyncOp
from evertold.search.maintenance import check_integrity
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

    # entry_fts, attachment_fts and their shadow tables are raw-SQL FTS5 objects with no model
    # counterpart, so autogenerate always reports them as "extra" — that is expected, not drift.
    fts_tables = ("entry_fts", "attachment_fts")
    real_diff = [entry for entry in diff if not any(name in str(entry) for name in fts_tables)]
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


def test_migration_backfills_unsubscribe_token_hash(migrated_engine: sa.Engine) -> None:
    """`9c1e5b7a3d20` adds `person.unsubscribe_token_hash` and backfills it from the old
    plaintext `unsubscribe_token` column so a link already sitting in somebody's inbox still
    resolves after the upgrade. Mirrors `test_notify_asked_backfills_existing_rows_on_upgrade`:
    downgrade to the revision before the column existed, insert a plaintext-token row the way
    a pre-migration production row would look, upgrade to head, and read the hash back."""
    cfg = _alembic_config()
    db.reset_engine()
    before_hash_column = "a4f21c7b9e03"

    command.downgrade(cfg, before_hash_column)
    engine = db.get_engine()
    columns = {c["name"] for c in sa.inspect(engine).get_columns("person")}
    assert "unsubscribe_token_hash" not in columns
    assert "unsubscribe_token" in columns

    person_id = new_id()
    plaintext = "pre-migration-plaintext-token"
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO person (id, display_name, is_steward, unsubscribe_token, "
                "created_at) VALUES (:id, :name, 0, :token, :created_at)"
            ),
            {
                "id": person_id,
                "name": "Pre-migration Nan",
                "token": plaintext,
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        )
    db.reset_engine()

    command.upgrade(cfg, "head")
    engine = db.get_engine()
    columns = {c["name"] for c in sa.inspect(engine).get_columns("person")}
    assert "unsubscribe_token" not in columns
    with engine.connect() as conn:
        value = conn.execute(
            sa.text("SELECT unsubscribe_token_hash FROM person WHERE id = :id"),
            {"id": person_id},
        ).scalar_one()
    assert value == hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def test_migration_backfill_gives_each_person_their_own_hash_and_skips_null_tokens(
    migrated_engine: sa.Engine,
) -> None:
    """The backfill loop is `UPDATE ... WHERE id = :id` inside a `fetchall()` loop over
    every non-NULL plaintext token — a single-row test cannot catch a bug that overwrites
    every row with the *last* iterated row's hash, or one that trips over a NULL-token row
    interleaved between two real ones. Three rows: two distinct plaintext tokens and one
    NULL, inserted in an order that would expose an off-by-one or last-write-wins bug."""
    cfg = _alembic_config()
    db.reset_engine()
    before_hash_column = "a4f21c7b9e03"

    command.downgrade(cfg, before_hash_column)
    engine = db.get_engine()

    ids = {name: new_id() for name in ("alice", "no-token", "bob")}
    with engine.begin() as conn:
        for name, token in (("alice", "alice-token"), ("no-token", None), ("bob", "bob-token")):
            conn.execute(
                sa.text(
                    "INSERT INTO person (id, display_name, is_steward, unsubscribe_token, "
                    "created_at) VALUES (:id, :name, 0, :token, :created_at)"
                ),
                {
                    "id": ids[name],
                    "name": name,
                    "token": token,
                    "created_at": "2026-01-01T00:00:00+00:00",
                },
            )
    db.reset_engine()

    command.upgrade(cfg, "head")
    engine = db.get_engine()
    with engine.connect() as conn:
        rows = {
            name: conn.execute(
                sa.text("SELECT unsubscribe_token_hash FROM person WHERE id = :id"),
                {"id": person_id},
            ).scalar_one()
            for name, person_id in ids.items()
        }

    assert rows["alice"] == hashlib.sha256(b"alice-token").hexdigest()
    assert rows["bob"] == hashlib.sha256(b"bob-token").hexdigest()
    assert rows["alice"] != rows["bob"]
    assert rows["no-token"] is None


def test_unsubscribe_token_does_not_survive_a_migration_round_trip(
    migrated_engine: sa.Engine,
) -> None:
    """Documents the lossy direction of `9c1e5b7a3d20`'s downgrade, in the same spirit as
    `test_removed_at_and_retired_at_do_not_survive_a_single_migration_round_trip`: a hash
    cannot be turned back into a plaintext token, so `downgrade()` can only leave the restored
    plaintext column NULL, and the following `upgrade()`'s backfill has nothing to hash."""
    with db.session_scope() as session:
        person = Person(display_name="Nan", unsubscribe_token_hash="a" * 64)
        session.add(person)
        session.commit()
        person_id = person.id

    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "a4f21c7b9e03")
    db.reset_engine()
    command.upgrade(cfg, "head")

    with db.session_scope() as session:
        person = session.get(Person, person_id)
        assert person is not None
        assert person.unsubscribe_token_hash is None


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


def _seed_journal_id() -> str:
    """A person + journal via the ORM, so raw-SQL prompt inserts have a valid `journal_id`."""
    with db.session_scope() as session:
        person = Person(display_name="Nan")
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J")
        session.add(journal)
        session.commit()
        return journal.id


def _insert_fanout_pair(engine: sa.Engine, journal_id: str) -> tuple[str, str]:
    """A `pile` parent and a child pointing at it via `parent_prompt_id`, at head's schema."""
    parent_id = new_id()
    child_id = new_id()
    created = "2026-01-01T00:00:00+00:00"
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO prompt "
                "(id, journal_id, source, template_text, rendered_text, render_context, "
                "state, position, rev, created_at, updated_at, visibility) "
                "VALUES (:id, :journal_id, 'reservoir', 't', 't', '{}', "
                "'pile', 0, 0, :created_at, :created_at, 'private')"
            ),
            {"id": parent_id, "journal_id": journal_id, "created_at": created},
        )
        conn.execute(
            sa.text(
                "INSERT INTO prompt "
                "(id, journal_id, source, template_text, rendered_text, render_context, "
                "parent_prompt_id, state, position, rev, created_at, updated_at, visibility) "
                "VALUES (:id, :journal_id, 'followup', 't', 't', '{}', "
                ":parent_id, 'pile', 0, 0, :created_at, :created_at, 'private')"
            ),
            {
                "id": child_id,
                "journal_id": journal_id,
                "parent_id": parent_id,
                "created_at": created,
            },
        )
    return parent_id, child_id


def test_downgrade_past_reservoir_fk_survives_fanout_self_reference(
    migrated_engine: sa.Engine,
) -> None:
    """BACKLOG #8. `819bec268b5c`'s downgrade rebuilds `prompt` under batch mode, ending in a
    bare `DROP TABLE prompt`. `prompt` is a foreign-key parent of itself
    (`parent_prompt_id -> prompt.id`), and every connection runs with `PRAGMA foreign_keys=ON`
    (`db.py::_set_sqlite_pragmas`), so SQLite used to answer that DROP with an implicit
    row-by-row delete that raised "FOREIGN KEY constraint failed" once a real fan-out child
    existed. The run-wide pragma guard in `alembic/env.py` is what makes this reversible.

    The parent is `state='pile'`, not `'template'`: the path to `c34b347640a4` runs
    `f3a9c1d84b27`'s downgrade, which refuses outright on `template` rows, and the
    self-reference alone is what reproduces the `819` failure."""
    journal_id = _seed_journal_id()
    _insert_fanout_pair(migrated_engine, journal_id)

    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "c34b347640a4")
    engine = db.get_engine()
    columns = {col["name"] for col in sa.inspect(engine).get_columns("prompt")}
    assert "reservoir_prompt_id" not in columns

    db.reset_engine()
    command.upgrade(cfg, "head")
    engine = db.get_engine()
    with engine.connect() as conn:
        surviving = conn.execute(sa.text("SELECT count(*) FROM prompt")).scalar_one()
    assert surviving == 2


def test_migrations_leave_foreign_keys_enforced_for_the_app(
    migrated_engine: sa.Engine,
) -> None:
    """The guard is scoped to the run: application connections must still get
    `PRAGMA foreign_keys=ON` from `db.py::_set_sqlite_pragmas` afterwards, or every FK in the
    schema would be advisory for the life of the process."""
    with migrated_engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1


def test_migration_refuses_when_an_orphan_row_is_present(migrated_engine: sa.Engine) -> None:
    """With enforcement off for the whole run, `PRAGMA foreign_key_check` is the compensating
    net: `env.py::_assert_no_fk_violations` raises rather than finishing a migration over a
    database with dangling references. Seeded through raw `sqlite3`, whose connections default
    to `foreign_keys=OFF`, so the orphan can be written at all."""
    journal_id = _seed_journal_id()
    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "e5b1c93a72d4")

    db_path = get_settings().data_dir / "evertold.db"
    raw = sqlite3.connect(db_path)
    try:
        raw.execute(
            "INSERT INTO prompt "
            "(id, journal_id, source, template_text, rendered_text, render_context, "
            "parent_prompt_id, state, position, rev, created_at, updated_at) "
            "VALUES (?, ?, 'followup', 't', 't', '{}', ?, 'pile', 0, 0, ?, ?)",
            (
                new_id(),
                journal_id,
                new_id(),
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )
        raw.commit()
    finally:
        raw.close()

    db.reset_engine()
    with pytest.raises(RuntimeError, match="foreign-key violation"):
        command.upgrade(cfg, "head")


def _insert_orphan_prompt_rows(journal_id: str, count: int) -> None:
    """Seed `count` prompt rows whose `parent_prompt_id` each point at nothing, via raw
    `sqlite3` (whose connections default to `foreign_keys=OFF`, so the invalid insert is
    possible at all -- same trick as `test_migration_refuses_when_an_orphan_row_is_present`).
    Each row is its own `PRAGMA foreign_key_check` violation tuple, letting the two tests below
    probe the exact `len(rows) > 10` boundary in `env.py::_assert_no_fk_violations`'s detail
    truncation."""
    db_path = get_settings().data_dir / "evertold.db"
    raw = sqlite3.connect(db_path)
    try:
        for _ in range(count):
            raw.execute(
                "INSERT INTO prompt "
                "(id, journal_id, source, template_text, rendered_text, render_context, "
                "parent_prompt_id, state, position, rev, created_at, updated_at) "
                "VALUES (?, ?, 'followup', 't', 't', '{}', ?, 'pile', 0, 0, ?, ?)",
                (
                    new_id(),
                    journal_id,
                    new_id(),
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                ),
            )
        raw.commit()
    finally:
        raw.close()


def test_migration_refuses_orphan_detail_has_no_more_suffix_at_exactly_ten(
    migrated_engine: sa.Engine,
) -> None:
    """`_assert_no_fk_violations` lists `rows[:10]` and only appends `" (and N more)"` when
    `len(rows) > 10`. Exactly ten orphans sit right at that boundary: all ten must be named in
    the message and the suffix must be absent -- the below-threshold half of the boundary pair
    with `test_migration_refuses_orphan_detail_gains_more_suffix_at_eleven`."""
    journal_id = _seed_journal_id()
    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "e5b1c93a72d4")
    _insert_orphan_prompt_rows(journal_id, 10)

    db.reset_engine()
    with pytest.raises(RuntimeError, match=r"10 foreign-key violation\(s\)") as exc_info:
        command.upgrade(cfg, "head")
    assert "more)" not in str(exc_info.value)


def test_migration_refuses_orphan_detail_gains_more_suffix_at_eleven(
    migrated_engine: sa.Engine,
) -> None:
    """One orphan past the ten-row detail cap must add the `"(and 1 more)"` suffix -- the
    above-threshold half of the boundary pair with
    `test_migration_refuses_orphan_detail_has_no_more_suffix_at_exactly_ten`."""
    journal_id = _seed_journal_id()
    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "e5b1c93a72d4")
    _insert_orphan_prompt_rows(journal_id, 11)

    db.reset_engine()
    with pytest.raises(RuntimeError, match=r"11 foreign-key violation\(s\).*\(and 1 more\)"):
        command.upgrade(cfg, "head")


def test_offline_sql_generation_wraps_the_run_in_the_pragma_bracket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`run_migrations_offline` (`alembic/env.py`) has no coverage anywhere else in this suite:
    every other test in this file runs online (`command.upgrade`/`downgrade` against a real
    connection). Generate a real `--sql` script for a batch-free slice of the chain (`base`
    through `c34b347640a4`, the revision right before `819bec268b5c` first calls
    `batch_alter_table` -- see the sibling test below for what that hits) and confirm the
    emitted script actually carries the OFF / foreign_key_check / ON bracket, in that order,
    wrapping the whole run exactly once rather than once per migration.

    Offline SQL goes straight to `sys.stdout`: `env.py` does not pass an `output_buffer` to
    `context.configure`, so `Config.stdout` is not the sink here -- captured with
    `redirect_stdout` instead."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    try:
        cfg = _alembic_config()
        buf = io.StringIO()
        with redirect_stdout(buf):
            command.upgrade(cfg, "base:c34b347640a4", sql=True)
        output = buf.getvalue()

        assert output.count("PRAGMA foreign_keys=OFF") == 1
        assert output.count("PRAGMA foreign_key_check") == 1
        assert output.count("PRAGMA foreign_keys=ON") == 1
        off_at = output.index("PRAGMA foreign_keys=OFF")
        check_at = output.index("PRAGMA foreign_key_check")
        on_at = output.index("PRAGMA foreign_keys=ON")
        first_ddl_at = output.index("CREATE TABLE")
        assert off_at < first_ddl_at < check_at < on_at
    finally:
        get_settings.cache_clear()


def test_offline_sql_generation_across_the_full_chain_cannot_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pins a real, pre-existing gap rather than papering over it: a full `alembic upgrade head
    --sql` from `base` -- the realistic operator command -- cannot actually finish for this
    schema. SQLite's batch-alter strategy needs a live connection to reflect the table it is
    rebuilding unless the migration passes `copy_from`, and none of this repo's batch
    migrations do. `819bec268b5c` -- the very migration this backlog item touches -- is the
    first one in the whole chain to call `batch_alter_table` (to add
    `prompt.reservoir_prompt_id`'s FK), so Alembic raises there, before
    `run_migrations_offline`'s new PRAGMA bracket ever reaches its closing `ON`. That makes the
    bracket's tail untestable end-to-end via the realistic command -- only via the narrower
    slice `test_offline_sql_generation_wraps_the_run_in_the_pragma_bracket` exercises above.
    Not a regression from this change (the same failure predates it, on the first migration
    that still isn't the one under test) -- pinned so nobody assumes `--sql head` works for a
    real deploy without checking first, which is exactly the gap the handoff for this backlog
    item flagged as unverified."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    try:
        cfg = _alembic_config()
        buf = io.StringIO()
        with (
            redirect_stdout(buf),
            pytest.raises(CommandError, match="cannot proceed in --sql mode"),
        ):
            command.upgrade(cfg, "base:head", sql=True)
    finally:
        get_settings.cache_clear()


def test_widened_linkpurpose_check_accepts_password_reset(
    migrated_engine: sa.Engine,
) -> None:
    """The LinkPurpose enum now includes 'password_reset'; the link_token CHECK constraint
    must admit it. Inserting a password_reset link succeeds; a bogus purpose still raises."""
    link_id = new_id()
    person_id = new_id()
    with migrated_engine.begin() as conn:
        # Insert a person first (FK dependency)
        conn.execute(
            sa.text(
                "INSERT INTO person (id, display_name, is_steward, created_at) "
                "VALUES (:id, :name, 0, :created_at)"
            ),
            {
                "id": person_id,
                "name": "Test Person",
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        )

        # Insert a password_reset link: must succeed
        conn.execute(
            sa.text(
                "INSERT INTO link_token "
                "(id, person_id, token_hash, purpose, grant_payload, expires_at, created_by, "
                "created_at) "
                "VALUES (:id, :person_id, :hash, :purpose, '{}', :expires_at, :created_by, "
                ":created_at)"
            ),
            {
                "id": link_id,
                "person_id": person_id,
                "hash": "a" * 64,
                "purpose": "password_reset",
                "expires_at": "2026-02-01T00:00:00+00:00",
                "created_by": person_id,
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        )

    # Verify the insert succeeded by reading it back
    with migrated_engine.connect() as conn:
        stored = conn.execute(
            sa.text("SELECT purpose FROM link_token WHERE id = :id"), {"id": link_id}
        ).scalar_one()
    assert stored == "password_reset"

    # Attempt to insert a bogus purpose: must raise CHECK constraint violation
    with migrated_engine.begin() as conn, pytest.raises(sa.exc.IntegrityError):
        conn.execute(
            sa.text(
                "INSERT INTO link_token "
                "(id, person_id, token_hash, purpose, grant_payload, expires_at, created_by, "
                "created_at) "
                "VALUES (:id, :person_id, :hash, :purpose, '{}', :expires_at, :created_by, "
                ":created_at)"
            ),
            {
                "id": new_id(),
                "person_id": person_id,
                "hash": "b" * 64,
                "purpose": "bogus",
                "expires_at": "2026-02-01T00:00:00+00:00",
                "created_by": person_id,
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        )


def test_widen_linkpurpose_downgrade_refuses_with_password_reset_rows(
    migrated_engine: sa.Engine,
) -> None:
    """Mirrors `test_migration_downgrade_refuses_with_template_rows`'s shape: a live
    password_reset row cannot survive the restored two-value CHECK, so `c59162d149e7`'s
    downgrade must refuse loudly rather than silently delete it."""
    link_id = new_id()
    person_id = new_id()
    with migrated_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO person (id, display_name, is_steward, created_at) "
                "VALUES (:id, :name, 0, :created_at)"
            ),
            {"id": person_id, "name": "Test Person", "created_at": "2026-01-01T00:00:00+00:00"},
        )
        conn.execute(
            sa.text(
                "INSERT INTO link_token "
                "(id, person_id, token_hash, purpose, grant_payload, expires_at, created_by, "
                "created_at) "
                "VALUES (:id, :person_id, :hash, 'password_reset', '{}', :expires_at, "
                ":created_by, :created_at)"
            ),
            {
                "id": link_id,
                "person_id": person_id,
                "hash": "c" * 64,
                "expires_at": "2026-02-01T00:00:00+00:00",
                "created_by": person_id,
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        )

    cfg = _alembic_config()
    db.reset_engine()
    # Anchored to the revision before this migration rather than a relative `-1`, matching
    # the other downgrade tests in this file.
    with pytest.raises(RuntimeError, match="password_reset"):
        command.downgrade(cfg, "f00f825dde4d")


def test_widen_linkpurpose_round_trips_and_the_column_width_actually_changes(
    migrated_engine: sa.Engine,
) -> None:
    """The phase-1 handoff flags its own column-width fix as "new reasoning ... worth
    double-checking" and says it was only verified by hand against a scratch copy of the
    dev DB. This automates that check: the `link_token.purpose` column is really
    VARCHAR(14) at head (not just the CHECK constraint), reverts to VARCHAR(6) on
    downgrade, and the whole thing survives a downgrade-then-reupgrade round trip with no
    password_reset rows in the way."""
    engine = migrated_engine
    cols_at_head = {c["name"]: c for c in sa.inspect(engine).get_columns("link_token")}
    assert cols_at_head["purpose"]["type"].length == 14

    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "f00f825dde4d")

    engine = db.get_engine()
    cols_after_downgrade = {c["name"]: c for c in sa.inspect(engine).get_columns("link_token")}
    assert cols_after_downgrade["purpose"]["type"].length == 6

    # The restored two-value CHECK really is back, not just the column width.
    person_id = new_id()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO person (id, display_name, is_steward, created_at) "
                "VALUES (:id, :name, 0, :created_at)"
            ),
            {"id": person_id, "name": "Test Person", "created_at": "2026-01-01T00:00:00+00:00"},
        )
    with engine.begin() as conn, pytest.raises(sa.exc.IntegrityError):
        conn.execute(
            sa.text(
                "INSERT INTO link_token "
                "(id, person_id, token_hash, purpose, grant_payload, expires_at, created_by, "
                "created_at) VALUES (:id, :person_id, :hash, 'password_reset', '{}', "
                ":expires_at, :created_by, :created_at)"
            ),
            {
                "id": new_id(),
                "person_id": person_id,
                "hash": "d" * 64,
                "expires_at": "2026-02-01T00:00:00+00:00",
                "created_by": person_id,
                "created_at": "2026-01-01T00:00:00+00:00",
            },
        )

    db.reset_engine()
    command.upgrade(cfg, "head")
    engine = db.get_engine()
    cols_after_reupgrade = {c["name"]: c for c in sa.inspect(engine).get_columns("link_token")}
    assert cols_after_reupgrade["purpose"]["type"].length == 14


# --- 89987affba45: device_session.device_key_hash and .revoked_reason ---------------


def test_device_session_revoke_reason_check_appears_exactly_once(
    migrated_engine: sa.Engine,
) -> None:
    """`89987affba45`'s own docstring describes the exact bug `c9a2f61d8e34` hit and that
    `test_migration_visibility_check_appears_exactly_once` guards against: `create_constraint
    =True` under batch mode would emit the `revokereason` CHECK twice (once from `add_column`'s
    ad-hoc table, once from the Enum's event firing again on the rebuild), and a later
    `drop_constraint` would then remove only one of the two, leaving the downgrade's rebuilt
    table with a CHECK over a column it no longer has. That failure mode was never pinned for
    this migration specifically -- `compare_metadata` cannot see it (it doesn't diff CHECK
    constraints), so, like the visibility test, this reads the live `sqlite_master` DDL
    directly and counts the named constraint."""
    with migrated_engine.connect() as conn:
        create_sql = conn.execute(
            sa.text(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'device_session'"
            )
        ).scalar_one()
    assert create_sql.count("revokereason") == 1


def test_device_session_migration_round_trip_preserves_sync_op_fk(
    migrated_engine: sa.Engine,
) -> None:
    """The handoff calls out that the FK-parent rebuild path -- `device_session` is
    `sync_op.device_session_id`'s parent, so the migration's `recreate="always"` batch rebuild
    has to survive a real child row pointing at it -- was "verified by hand against a scratch DB
    seeded with a real sync_op row", not by an automated test. This is that automated test: a
    `device_session` with a live child `sync_op` row must survive downgrade-then-reupgrade with
    the FK intact and `PRAGMA foreign_key_check` clean, matching
    `test_widen_linkpurpose_round_trips_and_the_column_width_actually_changes`'s pattern for a
    different migration."""
    with db.session_scope() as session:
        person = Person(display_name="Nan")
        session.add(person)
        session.flush()
        device = DeviceSession(person_id=person.id, token_hash="t" * 64, label="Test device")
        session.add(device)
        session.flush()
        op = SyncOp(id=new_id(), device_session_id=device.id)
        session.add(op)
        session.commit()
        device_id, op_id = device.id, op.id

    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "c59162d149e7")
    engine = db.get_engine()
    columns = {c["name"] for c in sa.inspect(engine).get_columns("device_session")}
    assert "revoked_reason" not in columns
    assert "device_key_hash" not in columns
    with engine.connect() as conn:
        assert (
            conn.execute(
                sa.text("SELECT device_session_id FROM sync_op WHERE id = :id"), {"id": op_id}
            ).scalar_one()
            == device_id
        )
        assert conn.execute(sa.text("PRAGMA foreign_key_check")).fetchall() == []

    db.reset_engine()
    command.upgrade(cfg, "head")
    engine = db.get_engine()
    with engine.connect() as conn:
        row = conn.execute(
            sa.text(
                "SELECT device_session_id, device_key_hash, revoked_reason FROM sync_op "
                "JOIN device_session ON device_session.id = sync_op.device_session_id "
                "WHERE sync_op.id = :id"
            ),
            {"id": op_id},
        ).one()
        assert row.device_session_id == device_id
        # New columns come back NULL -- lost on downgrade, nothing to backfill on reupgrade,
        # the same lossy-only-for-the-new-columns shape as
        # test_removed_at_and_retired_at_do_not_survive_a_single_migration_round_trip.
        assert row.device_key_hash is None
        assert row.revoked_reason is None
        assert conn.execute(sa.text("PRAGMA foreign_key_check")).fetchall() == []


def test_scrub_link_job_urls_migration(migrated_engine: sa.Engine) -> None:
    """`b4e8d2a61c95` strips the stored raw-token URL from link jobs (BACKLOG #31) and
    touches nothing else."""
    cfg = _alembic_config()
    db.reset_engine()
    command.downgrade(cfg, "89987affba45")
    engine = db.get_engine()

    person_id, link_job, digest_job = new_id(), new_id(), new_id()
    link_payload = '{"purpose": "claim", "claim_url": "https://x.example/join#SECRET"}'
    digest_payload = '{"claim_url": "kept-because-not-a-link-job"}'
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO person (id, display_name, is_steward, created_at) "
                "VALUES (:id, 'Nan', 0, '2026-01-01T00:00:00+00:00')"
            ),
            {"id": person_id},
        )
        for job_id, kind, payload in (
            (link_job, "link", link_payload),
            (digest_job, "digest", digest_payload),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO email_job (id, person_id, kind, payload, due_at, status, "
                    "attempts) VALUES (:id, :pid, :kind, :payload, '2026-01-01T00:00:00+00:00', "
                    "'pending', 0)"
                ),
                {"id": job_id, "pid": person_id, "kind": kind, "payload": payload},
            )
    db.reset_engine()

    command.upgrade(cfg, "head")
    with db.get_engine().connect() as conn:
        stored = dict(conn.execute(sa.text("SELECT id, payload FROM email_job")).all())
    assert "claim_url" not in stored[link_job]
    assert '"purpose"' in stored[link_job]
    assert stored[digest_job] == digest_payload


def _attachment_fts_count(session: Session, expression: str) -> int:
    return session.execute(
        sa.text("SELECT count(*) FROM attachment_fts WHERE attachment_fts MATCH :e"),
        {"e": expression},
    ).scalar_one()


def test_attachment_fts_upgrade_downgrade(migrated_engine: sa.Engine) -> None:
    """The caption column is added by recreating the index; both directions stay consistent."""
    with db.session_scope() as session:
        entry = _make_entry(session, "plain")
        session.add(
            Attachment(
                entry_id=entry.id,
                kind=AttachmentKind.photo,
                sha256="b" * 64,
                mime="image/jpeg",
                size_bytes=10,
                caption="Ruth's wedding",
            )
        )
        session.commit()
        assert _attachment_fts_count(session, "caption:wedding") == 1
        assert check_integrity(session)

    cfg = _alembic_config()
    db.reset_engine()
    # Pinned to the revision before the caption migration, not "-1": later migrations move head.
    command.downgrade(cfg, "5d8a3f2e9c71")
    with db.session_scope() as session:
        assert check_integrity(session)
        assert _attachment_fts_count(session, "wedding") == 0
    db.reset_engine()

    command.upgrade(cfg, "head")
    with db.session_scope() as session:
        assert check_integrity(session)
        assert _attachment_fts_count(session, "caption:wedding") == 1
