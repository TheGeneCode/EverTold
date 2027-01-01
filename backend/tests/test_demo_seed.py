"""Tests for the demo seed module: personas, reset, people, facts, and reporting."""

import dataclasses
import json
import sqlite3
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import second_database
from factories import make_journal, make_person
from sqlalchemy.orm import Session

from evertold import db
from evertold.auth.links import link_state
from evertold.auth.passwords import verify_password
from evertold.config import get_settings
from evertold.demo_seed import people as people_module
from evertold.demo_seed.__main__ import main
from evertold.demo_seed.bulk import bulk_entry_fields, seed_bulk, seed_bulk_for_journal
from evertold.demo_seed.facts import seed_facts
from evertold.demo_seed.people import seed_people
from evertold.demo_seed.personas import DEMO_PASSWORD, ViewerSpec
from evertold.demo_seed.report import print_report, write_manifest
from evertold.demo_seed.reset import (
    RefusedToResetError,
    demo_marker_path,
    is_unmigrated,
    prepare_schema,
    reset_database,
)
from evertold.journals.service import NotFoundError
from evertold.migrations import upgrade_to_head
from evertold.models import (
    Audience,
    AudienceMember,
    Entry,
    Grant,
    GrantRole,
    Journal,
    LifeFact,
    LifeFactStatus,
    LinkToken,
    OccurredPrecision,
    Person,
)
from evertold.models.base import utcnow
from evertold.people.service import list_audiences, list_devices
from evertold.prompts.reservoir import load_seed_rows
from evertold.prompts.service import preview_fanout

# === Seeding tests ===


def test_seed_people_creates_the_whole_cast(db_session: Session) -> None:
    """Seed creates 1 steward + 2 journalers + 4 viewers (7 total)."""
    world = seed_people(db_session)

    persons = db_session.query(Person).all()
    assert len(persons) == 7

    stewards = [p for p in persons if p.is_steward]
    assert len(stewards) == 1
    assert stewards[0].id == world.steward_id


def test_steward_password_verifies(db_session: Session) -> None:
    """The seeded steward's password hashes correctly."""
    world = seed_people(db_session)
    steward = db_session.query(Person).filter_by(id=world.steward_id).one()

    assert verify_password(steward.password_hash, DEMO_PASSWORD)


def test_each_journal_has_a_default_audience(db_session: Session) -> None:
    """Both journals have a non-null default_audience_id naming an Audience on that journal."""
    world = seed_people(db_session)

    for _journaler_key, journal_id in world.journal_ids.items():
        journal = db_session.query(Journal).filter_by(id=journal_id).one()
        assert journal.default_audience_id is not None

        audience = db_session.query(Audience).filter_by(id=journal.default_audience_id).one()
        assert audience.journal_id == journal_id


def test_marjorie_has_three_audiences(db_session: Session) -> None:
    """Marjorie's journal has Everyone, Grandchildren, and Just Ruth audiences."""
    world = seed_people(db_session)
    marjorie_journal_id = world.journal_ids["marjorie"]

    audiences = list_audiences(db_session, marjorie_journal_id)
    audience_names = {aud.name for aud in audiences}

    assert audience_names == {"Everyone", "Grandchildren", "Just Ruth"}


def test_alan_holds_grants_on_both_journals(db_session: Session) -> None:
    """Alan has one Grant per journal (2 total)."""
    world = seed_people(db_session)
    alan_id = world.person_ids["alan"]

    grants = db_session.query(Grant).filter_by(person_id=alan_id).all()
    assert len(grants) == 2

    grant_journal_ids = {g.journal_id for g in grants}
    expected_journal_ids = {
        world.journal_ids["marjorie"],
        world.journal_ids["harold"],
    }
    assert grant_journal_ids == expected_journal_ids


def test_steward_reads_marjories_journal_through_its_default_audience(
    db_session: Session,
) -> None:
    """The Steward holds a viewer Grant on Marjorie's journal and sits in its default audience."""
    world = seed_people(db_session)
    marjorie_journal_id = world.journal_ids["marjorie"]

    grants = db_session.query(Grant).filter_by(person_id=world.steward_id).all()
    assert [(g.journal_id, g.role) for g in grants] == [(marjorie_journal_id, GrantRole.viewer)]

    journal = db_session.query(Journal).filter_by(id=marjorie_journal_id).one()
    member = db_session.get(
        AudienceMember,
        {"audience_id": journal.default_audience_id, "person_id": world.steward_id},
    )
    assert member is not None


def test_dana_has_a_grant_but_no_default_audience_membership(
    db_session: Session,
) -> None:
    """Dana has a Grant on Marjorie's journal but no AudienceMember row for its default audience."""
    world = seed_people(db_session)
    dana_id = world.person_ids["dana"]
    marjorie_journal_id = world.journal_ids["marjorie"]

    grant = (
        db_session.query(Grant).filter_by(person_id=dana_id, journal_id=marjorie_journal_id).one()
    )
    assert grant is not None

    journal = db_session.query(Journal).filter_by(id=marjorie_journal_id).one()
    default_audience_member = (
        db_session.query(AudienceMember)
        .filter_by(person_id=dana_id, audience_id=journal.default_audience_id)
        .first()
    )
    assert default_audience_member is None


def test_every_non_steward_gets_one_live_claim_link(db_session: Session) -> None:
    """Exactly 6 active LinkTokens (one per non-steward) with used_at=None and expires_at > now."""
    world = seed_people(db_session)

    now = utcnow()
    live_tokens = (
        db_session.query(LinkToken)
        .filter(LinkToken.used_at.is_(None), LinkToken.expires_at > now)
        .all()
    )
    assert len(live_tokens) == 6

    for url in world.claim_urls.values():
        assert url.startswith(get_settings().public_base_url.rstrip("/"))
        assert "/join#" in url


def test_link_states_cover_used_and_expired(db_session: Session) -> None:
    """Ruth has active+used tokens; Dana has active+expired."""
    world = seed_people(db_session)
    ruth_id = world.person_ids["ruth"]
    dana_id = world.person_ids["dana"]

    ruth_tokens = db_session.query(LinkToken).filter_by(person_id=ruth_id).all()
    ruth_states = {link_state(token) for token in ruth_tokens}
    assert ruth_states == {"active", "used"}

    dana_tokens = db_session.query(LinkToken).filter_by(person_id=dana_id).all()
    dana_states = {link_state(token) for token in dana_tokens}
    assert dana_states == {"active", "expired"}


def test_device_sessions_exist_for_marjorie_and_ruth(db_session: Session) -> None:
    """Marjorie and Ruth each have one unrevoked DeviceSession."""
    world = seed_people(db_session)
    marjorie_id = world.person_ids["marjorie"]
    ruth_id = world.person_ids["ruth"]

    marjorie_devices = list_devices(db_session, marjorie_id)
    ruth_devices = list_devices(db_session, ruth_id)

    assert len(marjorie_devices) == 1
    assert marjorie_devices[0].revoked_at is None

    assert len(ruth_devices) == 1
    assert ruth_devices[0].revoked_at is None


def test_seed_facts_creates_confirmed_suggested_and_trashed(db_session: Session) -> None:
    """Facts: 10 confirmed on Marjorie, 1 suggested, 1 trashed (soft-deleted)."""
    world = seed_people(db_session)
    seed_facts(db_session, world)
    marjorie_journal_id = world.journal_ids["marjorie"]
    ruth_id = world.person_ids["ruth"]

    facts = db_session.query(LifeFact).filter_by(journal_id=marjorie_journal_id).all()

    confirmed = [f for f in facts if f.status == LifeFactStatus.confirmed and f.deleted_at is None]
    assert len(confirmed) == 10

    suggested = [f for f in facts if f.status == LifeFactStatus.suggested]
    assert len(suggested) == 1
    assert suggested[0].suggested_by_person_id == ruth_id

    trashed = [f for f in facts if f.deleted_at is not None]
    assert len(trashed) == 1


def test_facts_render_a_fanout_template(db_session: Session) -> None:
    """Preview fanout template renders multiple instances for the 2 siblings."""
    world = seed_people(db_session)
    seed_facts(db_session, world)
    marjorie_journal_id = world.journal_ids["marjorie"]

    preview = preview_fanout(
        db_session,
        marjorie_journal_id,
        template_text="What do you remember about {each sibling}?",
    )

    assert preview.is_fanout is True
    assert preview.count == 2
    # Instances should include names of the two siblings: Alan and Ruth
    rendered_texts = [inst.fact_name for inst in preview.instances]
    assert any("Alan" in text for text in rendered_texts)
    assert any("Ruth" in text for text in rendered_texts)


def test_seed_people_viewer_spec_with_no_memberships_raises_index_error(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Documents current behavior: `seed_people` does `memberships[0]` unconditionally, so a
    `ViewerSpec` with an empty `memberships` dict crashes with a bare `IndexError` instead of
    a clear configuration error. Not reachable via the current `VIEWERS` constant (every entry
    has at least one membership), but the function itself has no guard if that ever changes."""
    broken_viewer = ViewerSpec("nobody", "Nobody", "nobody@demo.test", {})
    monkeypatch.setattr(people_module, "VIEWERS", (broken_viewer,))

    with pytest.raises(IndexError):
        people_module.seed_people(db_session)


# === Reset and schema tests ===


def test_reset_refuses_without_the_marker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Reset raises RefusedToResetError if DB exists but marker does not."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_path = data_dir / "evertold.db"
    db_path.write_bytes(b"fake db content")

    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()

    try:
        with pytest.raises(RefusedToResetError):
            reset_database()

        assert db_path.exists()
        assert db_path.read_bytes() == b"fake db content"
    finally:
        db.reset_engine()
        get_settings.cache_clear()


@pytest.fixture
def unmigrated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """What an API start before any migration leaves: opening the engine creates the file."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    db.reset_engine()
    db.get_engine()
    db.reset_engine()
    assert (data_dir / "evertold.db").exists()
    yield data_dir
    db.reset_engine()
    get_settings.cache_clear()


def test_reset_replaces_an_unmigrated_database_without_the_marker(
    unmigrated_data_dir: Path,
) -> None:
    """The guard protects memories; a file with no schema holds none. It must not displace an
    earlier backup either, since that one may hold something."""
    earlier_backup = unmigrated_data_dir / "evertold.db.pre-demo-reset.bak"
    earlier_backup.write_bytes(b"earlier backup")

    assert reset_database() is None

    assert not (unmigrated_data_dir / "evertold.db").exists()
    assert earlier_backup.read_bytes() == b"earlier backup"


def test_reset_refuses_an_unmarked_schema_that_is_only_in_the_wal(
    unmigrated_data_dir: Path,
) -> None:
    """A live instance's tables can sit in the -wal while the main file still looks blank."""
    db_path = unmigrated_data_dir / "evertold.db"
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("CREATE TABLE entry (id TEXT)")
        connection.commit()

        with pytest.raises(RefusedToResetError):
            reset_database()

        assert db_path.exists()
    finally:
        connection.close()


@pytest.mark.parametrize(
    "data_dir",
    [
        pytest.param("data", id="relative-like-the-default"),
        pytest.param("a #1 %41", id="uri-metacharacters"),
    ],
)
def test_is_unmigrated_opens_the_named_file_for_awkward_paths(
    data_dir: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A path mangled into the URI would read some other, blank file and unlink this one."""
    monkeypatch.chdir(tmp_path)
    Path(data_dir).mkdir()
    db_path = Path(data_dir) / "evertold.db"
    db_path.touch()
    assert is_unmigrated(db_path)

    connection = sqlite3.connect(db_path)
    connection.execute("CREATE TABLE entry (id TEXT)")
    connection.commit()
    connection.close()

    assert not is_unmigrated(db_path)


def test_reset_refuses_an_unmarked_file_it_cannot_read(unmigrated_data_dir: Path) -> None:
    """Unreadable is not empty: a damaged database may still be recoverable."""
    db_path = unmigrated_data_dir / "evertold.db"
    damaged = b"damaged, not a SQLite header " * 200
    db_path.write_bytes(damaged)

    with pytest.raises(RefusedToResetError):
        reset_database()

    assert db_path.read_bytes() == damaged


@pytest.mark.parametrize("state", ["missing", "unmigrated"])
def test_check_resumable_refuses_when_there_is_nothing_to_resume(
    state: str,
    unmigrated_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`just demo-resume` must not boot the API on a file with no schema."""
    if state == "missing":
        (unmigrated_data_dir / "evertold.db").unlink()
    monkeypatch.setattr(sys, "argv", ["demo_seed", "--check-resumable"])

    with pytest.raises(SystemExit) as excinfo:
        main()

    assert excinfo.value.code == 1
    assert "nothing to resume" in capsys.readouterr().err


def test_check_resumable_accepts_a_database_with_a_schema_and_leaves_it_alone(
    unmigrated_data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = unmigrated_data_dir / "evertold.db"
    connection = sqlite3.connect(db_path)
    connection.execute("CREATE TABLE entry (id TEXT)")
    connection.commit()
    connection.close()
    before = db_path.read_bytes()
    monkeypatch.setattr(sys, "argv", ["demo_seed", "--check-resumable"])

    main()

    assert db_path.read_bytes() == before


def test_reset_refuses_an_empty_main_file_beside_a_wal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A truncated main file with frames still in the -wal is damage, not a blank database,
    and even a read-only open would discard that -wal."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "evertold.db").write_bytes(b"")
    (data_dir / "evertold.db-wal").write_bytes(b"committed frames")
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()

    try:
        with pytest.raises(RefusedToResetError):
            reset_database()

        assert (data_dir / "evertold.db-wal").read_bytes() == b"committed frames"
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_reset_backup_keeps_rows_that_are_only_in_the_wal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A killed server leaves committed rows in the -wal; the backup must still hold them,
    under a name that pairs the two."""
    source = tmp_path / "source.db"
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    writer = sqlite3.connect(source)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE entry (id TEXT)")
        writer.execute("INSERT INTO entry VALUES ('kept')")
        writer.commit()
        # Copied while the writer is open: the state a killed process leaves on disk.
        for suffix in ("", "-wal"):
            (data_dir / f"evertold.db{suffix}").write_bytes(
                source.with_name(source.name + suffix).read_bytes()
            )
    finally:
        writer.close()
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()

    try:
        backup_path = reset_database(force=True)

        assert backup_path is not None
        assert not (data_dir / "evertold.db-wal").exists()
        backup = sqlite3.connect(backup_path)
        try:
            assert backup.execute("SELECT id FROM entry").fetchall() == [("kept",)]
        finally:
            backup.close()
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_reset_keeps_rows_when_an_earlier_reset_stopped_before_moving_the_wal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stopping between the two renames strands the -wal without a database. The next reset
    must set it aside, so renaming it next to its backup brings the rows back."""
    source = tmp_path / "source.db"
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    writer = sqlite3.connect(source)
    try:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE entry (id TEXT)")
        writer.execute("INSERT INTO entry VALUES ('kept')")
        writer.commit()
        for suffix in ("", "-wal"):
            (data_dir / f"evertold.db{suffix}").write_bytes(
                source.with_name(source.name + suffix).read_bytes()
            )
    finally:
        writer.close()
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    real_replace = Path.replace

    def stop_at_the_wal(self: Path, target: Path) -> Path:
        if self.name.endswith("-wal"):
            raise KeyboardInterrupt
        return real_replace(self, target)

    try:
        with monkeypatch.context() as patched:
            patched.setattr(Path, "replace", stop_at_the_wal)
            with pytest.raises(KeyboardInterrupt):
                reset_database(force=True)

        assert reset_database() is None

        assert not (data_dir / "evertold.db-wal").exists()
        [backup] = data_dir.glob("evertold.db.pre-demo-reset.*.bak")
        [wal] = data_dir.glob("evertold.db.pre-demo-reset.*.bak-wal")
        wal.rename(backup.with_name(backup.name + "-wal"))
        connection = sqlite3.connect(backup)
        try:
            assert connection.execute("SELECT id FROM entry").fetchall() == [("kept",)]
        finally:
            connection.close()
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_reset_keeps_the_earlier_backup_when_the_rename_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refuses the rename while another process holds the database open."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "evertold.db").write_bytes(b"current")
    earlier = [
        data_dir / f"evertold.db.pre-demo-reset.bak{suffix}" for suffix in ("", "-wal", "-shm")
    ]
    for path in earlier:
        path.write_bytes(b"earlier backup")
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()

    def held_open(self: Path, target: Path) -> Path:
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "replace", held_open)
    try:
        with pytest.raises(PermissionError):
            reset_database(force=True)

        assert [path.read_bytes() for path in earlier] == [b"earlier backup"] * 3
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_reset_backs_up_rather_than_deletes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reset backs up DB to .bak and returns the backup path."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_path = data_dir / "evertold.db"
    original_bytes = b"fake db content"
    db_path.write_bytes(original_bytes)

    # Create the marker so reset won't refuse
    marker = data_dir / ".demo-seed"
    marker.write_text("created by evertold.demo_seed\n")

    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()

    try:
        backup_path = reset_database()

        assert backup_path is not None
        assert backup_path.match("evertold.db.pre-demo-reset.*.bak")
        assert backup_path.read_bytes() == original_bytes
        assert not db_path.exists()
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_reset_force_overrides_the_marker_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reset with force=True backs up DB even without the marker."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_path = data_dir / "evertold.db"
    original_bytes = b"fake db content"
    db_path.write_bytes(original_bytes)

    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()

    try:
        backup_path = reset_database(force=True)

        assert backup_path is not None
        assert backup_path.read_bytes() == original_bytes
        assert not db_path.exists()
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_reset_cleans_an_empty_wal_and_shm_without_the_main_db(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty -wal and any -shm hold no rows, so they are cleared, not kept as backups."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "evertold.db-wal").write_bytes(b"")
    (data_dir / "evertold.db-shm").write_bytes(b"stale shm")

    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()

    try:
        assert reset_database() is None

        assert list(data_dir.iterdir()) == []
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_reset_never_overwrites_an_earlier_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--force` over real data leaves the marker behind, so the next plain reset goes ahead.
    Even within the same second it must not replace the only copy of that data."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_path = data_dir / "evertold.db"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    monkeypatch.setattr("evertold.demo_seed.reset._timestamp", lambda: "20270101T000000Z")
    get_settings.cache_clear()

    try:
        db_path.write_bytes(b"real family data")
        first = reset_database(force=True)
        (data_dir / ".demo-seed").write_text("created by evertold.demo_seed\n")
        db_path.write_bytes(b"demo data")
        second = reset_database()

        assert first is not None
        assert second is not None
        assert first.read_bytes() == b"real family data"
        assert second.read_bytes() == b"demo data"
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_reset_never_reuses_the_name_of_a_set_aside_wal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A set-aside -wal has no .bak beside it, yet its name is taken: a later one must not
    overwrite it, and a later backup must not pair with it. All within the same second."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    monkeypatch.setattr("evertold.demo_seed.reset._timestamp", lambda: "20270101T000000Z")
    get_settings.cache_clear()

    try:
        for frames in (b"first stranded", b"second stranded"):
            (data_dir / "evertold.db-wal").write_bytes(frames)
            assert reset_database() is None
        (data_dir / "evertold.db").write_bytes(b"later database")
        backup = reset_database(force=True)

        assert backup is not None
        assert not backup.with_name(backup.name + "-wal").exists()
        assert sorted(path.read_bytes() for path in data_dir.glob("*.bak-wal")) == [
            b"first stranded",
            b"second stranded",
        ]
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_reset_on_an_empty_data_dir_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reset on empty dir returns None."""
    data_dir = tmp_path / "data"

    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()

    try:
        result = reset_database()
        assert result is None
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_prepare_schema_writes_the_marker_and_loads_the_reservoir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prepare writes marker and returns reservoir row count."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    db.reset_engine()

    try:
        reset_database()
        count = prepare_schema()

        marker = demo_marker_path()
        assert marker.exists()

        expected_count = len(load_seed_rows())
        assert count == expected_count
    finally:
        db.reset_engine()
        get_settings.cache_clear()


# === Manifest tests ===


def test_manifest_shape(db_session: Session, tmp_path: Path) -> None:
    """Manifest has base_url, steward data, and 6 personas with required keys."""
    world = seed_people(db_session)
    manifest_path = tmp_path / "personas.json"

    write_manifest(world, manifest_path)

    data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert "base_url" in data
    assert "steward" in data
    assert data["steward"]["password"] == DEMO_PASSWORD
    assert data["steward"]["display_name"]
    assert data["steward"]["login_url"]

    assert "personas" in data
    assert len(data["personas"]) == 6

    for persona in data["personas"]:
        assert "key" in persona
        assert "role" in persona
        assert "person_id" in persona
        assert "claim_url" in persona
        assert persona["role"] in ("journaler", "viewer")


def test_manifest_includes_counts_when_provided(db_session: Session, tmp_path: Path) -> None:
    """`just demo` (scripts/demo.ps1) reads `data.counts` from the manifest, so a manifest
    written with a counts dict must surface it verbatim under the top-level "counts" key."""
    world = seed_people(db_session)
    manifest_path = tmp_path / "personas.json"
    counts = {
        "entries": 3,
        "trashed_entries": 1,
        "conflict_copies": 0,
        "prompts": 2,
        "life_facts": 12,
        "bulk_entries": 50,
    }

    write_manifest(world, manifest_path, counts=counts)

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert data["counts"] == counts


def test_manifest_omits_counts_key_when_not_provided(db_session: Session, tmp_path: Path) -> None:
    """`demo.ps1` gates its bulk-entries summary line on `if ($data.counts)`; that only works
    if the key is truly absent (not `null`) when the caller passes no counts, so pin the
    negative space `test_manifest_shape` leaves unchecked."""
    world = seed_people(db_session)
    manifest_path = tmp_path / "personas.json"

    write_manifest(world, manifest_path)

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert "counts" not in data


# === seed_bulk boundary tests ===


def test_seed_bulk_zero_count_is_a_noop(db_session: Session) -> None:
    """`count == 0` (the CLI default) must not create any entries or consume the RNG."""
    world = seed_people(db_session)

    written = seed_bulk(db_session, world, 0)

    assert written == 0
    assert db_session.query(Entry).count() == 0


def test_seed_bulk_negative_count_is_a_noop(db_session: Session) -> None:
    """The docstring promises `count <= 0` is a no-op; a hand-typed `--bulk -5` must not
    raise (e.g. from `range(-5)` silently doing nothing further down) or write rows."""
    world = seed_people(db_session)

    written = seed_bulk(db_session, world, -5)

    assert written == 0
    assert db_session.query(Entry).count() == 0


def test_seed_bulk_one_count_writes_exactly_one_entry(db_session: Session) -> None:
    """Boundary just above the no-op threshold: `count == 1` writes exactly one entry."""
    world = seed_people(db_session)

    written = seed_bulk(db_session, world, 1)

    assert written == 1
    assert db_session.query(Entry).count() == 1


def test_seed_bulk_is_deterministic_across_independent_worlds(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`seed_bulk` seeds its own `random.Random(BULK_SEED)` instance, so two independent runs
    with the same count must produce byte-identical entry bodies (not just the same count)."""
    world1 = seed_people(db_session)
    seed_bulk(db_session, world1, 5)
    bodies1 = sorted(e.body for e in db_session.query(Entry).all())

    with second_database(db_session, tmp_path / "other", monkeypatch) as session2:
        world2 = seed_people(session2)
        seed_bulk(session2, world2, 5)
        bodies2 = sorted(e.body for e in session2.query(Entry).all())

    assert bodies1 == bodies2


def test_seed_bulk_for_journal_attributes_entries_to_an_arbitrary_non_marjorie_journal(
    db_session: Session,
) -> None:
    """`seed_bulk_for_journal` (the function the dev-seed HTTP route calls directly) had
    only ever been exercised via `seed_bulk`'s fixed Marjorie ids, or indirectly through the
    route with a correctly-wired `journal.journaler_person_id`. Call it directly with an
    arbitrary journaler/journal pair so a future regression that mismatches person_id and
    journal_id is caught here rather than only downstream."""
    journaler = make_person(db_session, name="Nora")
    journal = make_journal(db_session, journaler, title="Nora's Journal")

    written = seed_bulk_for_journal(db_session, journaler.id, journal.id, 3)

    assert written == 3
    entries = db_session.query(Entry).filter_by(journal_id=journal.id).all()
    assert len(entries) == 3
    assert all(e.journal_id == journal.id for e in entries)


def test_seed_bulk_for_journal_rejects_a_person_who_is_not_the_journals_journaler(
    db_session: Session,
) -> None:
    """The entry-write path (`create_entry`) enforces `journal.journaler_person_id ==
    person_id` via `_require_journaler` before `seed_bulk_for_journal` ever gets to write a
    row. This pins that guard from the seed layer's side: a future regression in the
    dev-seed route that swapped in the wrong person_id (e.g. a Viewer's id, or a person from
    a different journal entirely) would raise loudly here, not silently misattribute
    entries — there is no author column on `Entry` to misattribute onto in the first
    place, so this guard at write time is the only thing standing between a bad person_id
    and a confusing 404/403 versus a silent wrong-write."""
    journaler = make_person(db_session, name="Nora")
    journal = make_journal(db_session, journaler, title="Nora's Journal")
    stranger = make_person(db_session, name="Wanda")

    with pytest.raises(NotFoundError):
        seed_bulk_for_journal(db_session, stranger.id, journal.id, 3)

    assert db_session.query(Entry).filter_by(journal_id=journal.id).count() == 0


def test_seed_bulk_for_journal_concurrent_calls_on_the_same_journal_do_not_collide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two concurrent `POST /dev/bulk-entries` calls could target the same journal_id (a
    slow client double-submit, or two e2e workers racing to seed the same fixture). Each
    call seeds a *fresh* `random.Random(BULK_SEED)` instance rather than sharing module RNG
    state, so there is no RNG hazard; `Entry` also carries no unique/dedup constraint on
    title or body. Confirm both calls succeed and every entry lands, rather than just
    asserting the no-shared-RNG-state claim from the docstring."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()

    try:
        upgrade_to_head()
        with db.session_scope() as session:
            journaler = make_person(session, name="Nora")
            journal = make_journal(session, journaler, title="Nora's Journal")
            journaler_id = journaler.id
            journal_id = journal.id

        barrier = threading.Barrier(2)
        errors: list[BaseException] = []
        written: list[int] = []

        def worker() -> None:
            try:
                barrier.wait(timeout=5)
                with db.session_scope() as session:
                    written.append(seed_bulk_for_journal(session, journaler_id, journal_id, 5))
            except BaseException as exc:  # noqa: BLE001 - captured to fail the test loudly
                errors.append(exc)

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        assert not errors, errors
        assert written == [5, 5]
        with db.session_scope() as session:
            total = session.query(Entry).filter_by(journal_id=journal_id).count()
        assert total == 10
    finally:
        db.reset_engine()
        get_settings.cache_clear()


# === bulk_entry_fields boundary tests ===
#
# `bulk_entry_fields` was extracted from `seed_bulk_for_journal` (large-journal-scaling phase 4)
# so the perf suite (`tests/test_large_journal_perf.py`) can persist the same corpus over a
# faster route. `seed_bulk`/`seed_bulk_for_journal`'s own count boundaries (0, -5, 1,
# determinism, concurrency) are covered above; these tests cover the extracted pure function
# directly rather than only through those wrappers.


def test_bulk_entry_fields_negative_count_returns_empty_list() -> None:
    """`count < 0` (below the `count <= 0` guard's threshold) must return `[]`, not raise from
    `range(negative)` or index arithmetic further down."""
    assert bulk_entry_fields(-5) == []


def test_bulk_entry_fields_zero_count_returns_empty_list() -> None:
    """`count == 0` (the guard's own boundary) must return `[]`."""
    assert bulk_entry_fields(0) == []


def test_bulk_entry_fields_one_count_returns_a_single_correctly_numbered_row() -> None:
    """Boundary just above the no-op threshold: exactly one row, numbered `(memory 1)` — the
    `i + 1` numbering must not be off by one at the smallest non-empty input."""
    rows = bulk_entry_fields(1)

    assert len(rows) == 1
    assert rows[0].body.endswith("(memory 1)")


def test_bulk_entry_fields_last_row_memory_number_matches_count() -> None:
    """Off-by-one check at the other end: the last row of an N-row batch must read
    `(memory N)`, not `(memory N-1)` or `(memory N+1)`."""
    rows = bulk_entry_fields(3)

    assert [r.body.split("(memory ")[-1].rstrip(")") for r in rows] == ["1", "2", "3"]


def test_bulk_entry_fields_content_stays_within_documented_bounds() -> None:
    """Every row's `occurred_precision` is `year` and `occurred_start` falls within the
    generator's `date(rng.randint(1948, 2004), rng.randint(1, 12), 1)` range — nominal-size
    batch (200) so both `randint` boundaries (1948/2004, 1/12) get exercised many times."""
    rows = bulk_entry_fields(200)

    assert len(rows) == 200
    assert all(r.occurred_precision == OccurredPrecision.year for r in rows)
    assert all(1948 <= r.occurred_start.year <= 2004 for r in rows)
    assert all(1 <= r.occurred_start.month <= 12 for r in rows)
    assert all(r.occurred_start.day == 1 for r in rows)
    assert all(r.title.strip() and r.body.strip() for r in rows)


def test_bulk_entry_fields_rows_are_frozen() -> None:
    """`BulkEntryFields` is declared `@dataclass(frozen=True)`; a caller (the perf suite persists
    these directly into `Entry(...)` kwargs) must not be able to mutate a row in place."""
    row = bulk_entry_fields(1)[0]

    with pytest.raises(dataclasses.FrozenInstanceError):
        row.title = "tampered"  # type: ignore[misc]


def test_bulk_entry_fields_draws_are_independent_of_the_requested_count() -> None:
    """The docstring's contract is that this is *the* generator so a second caller (the perf
    suite) never drifts from `seed_bulk_for_journal`'s corpus. That only holds if each row's RNG
    draws depend on its own index, not on the total `count` passed in — confirmed here by
    checking that a smaller batch is an exact prefix of a larger one drawn from the same seed."""
    small = bulk_entry_fields(3)
    large = bulk_entry_fields(10)

    assert large[:3] == small


# === print_report tests ===


def test_print_report_shows_bulk_line_when_nonzero(
    db_session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    """`counts["bulk_entries"] > 0` must print the extra bulk-entries line."""
    world = seed_people(db_session)
    counts = {
        "entries": 3,
        "trashed_entries": 0,
        "conflict_copies": 0,
        "prompts": 2,
        "life_facts": 12,
        "bulk_entries": 50,
    }

    print_report(world, counts)

    out = capsys.readouterr().out
    assert "+ 50 bulk entries" in out


def test_print_report_omits_bulk_line_when_zero(
    db_session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    """`counts["bulk_entries"] == 0` (the CLI default) must not print a "+ 0 bulk entries"
    line — mirrors `demo.ps1`'s own `if ($data.counts.bulk_entries)` truthiness gate."""
    world = seed_people(db_session)
    counts = {
        "entries": 3,
        "trashed_entries": 0,
        "conflict_copies": 0,
        "prompts": 2,
        "life_facts": 12,
        "bulk_entries": 0,
    }

    print_report(world, counts)

    out = capsys.readouterr().out
    assert "bulk entries" not in out


def test_print_report_omits_counts_line_when_none(
    db_session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    """`counts=None` must skip the whole "Seeded ..." summary line without raising."""
    world = seed_people(db_session)

    print_report(world, None)

    out = capsys.readouterr().out
    assert "Seeded" not in out
    assert "Demo environment ready." in out


# === Determinism test ===


def test_seed_is_deterministic_in_names(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seeding twice produces identical display_name lists (ids may differ)."""
    seed_people(db_session)
    persons1 = db_session.query(Person).all()
    names1 = sorted([p.display_name for p in persons1])

    with second_database(db_session, tmp_path / "other", monkeypatch) as session2:
        seed_people(session2)
        persons2 = session2.query(Person).all()
        names2 = sorted([p.display_name for p in persons2])

    assert names1 == names2


# === CLI (`__main__.py`) tests ===
#
# No API routes were added in this phase, so these are the only coverage of the CLI's own
# argument wiring and ordering guarantees (env/cache ordering, --force passthrough, --reset
# skip, --json manifest, --bulk no-op). Each test isolates its own EVERTOLD_DATA_DIR and
# resets the module-global engine before and after, same as the reset/prepare_schema tests
# above — main() does not reset the engine itself on the --no-reset path.


def test_main_refuses_without_force_and_exits_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A markerless db + default (on) --reset + no --force exits 1, leaves the db bytes
    and marker state untouched, and never reaches prepare_schema/seeding."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_path = data_dir / "evertold.db"
    db_path.write_bytes(b"real family data, not a demo db")

    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    monkeypatch.setattr(sys, "argv", ["prog"])
    get_settings.cache_clear()
    db.reset_engine()

    try:
        with pytest.raises(SystemExit) as exc_info:
            main()

        assert exc_info.value.code == 1
        assert "doesn't look like a demo database" in capsys.readouterr().err
        assert db_path.read_bytes() == b"real family data, not a demo db"
        assert not demo_marker_path().exists()
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_main_force_flag_backs_up_a_markerless_database_and_seeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--force threads through to reset_database(force=True): the markerless db still gets
    backed up (never deleted) and the full cast gets seeded on the fresh schema."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_path = data_dir / "evertold.db"
    db_path.write_bytes(b"pretend real family data")

    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    monkeypatch.setattr(sys, "argv", ["prog", "--force"])
    get_settings.cache_clear()
    db.reset_engine()

    try:
        main()

        [backup] = data_dir.glob("evertold.db.pre-demo-reset.*.bak")
        assert backup.read_bytes() == b"pretend real family data"

        db.reset_engine()
        with db.session_scope() as session:
            assert session.query(Person).count() == 7
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_main_no_reset_skips_reset_database_and_preserves_existing_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--no-reset must never call reset_database: a pre-existing row survives the run and
    no .bak file appears, even though the run still seeds the full cast on top of it."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    db.reset_engine()

    try:
        upgrade_to_head()
        with db.session_scope() as session:
            sentinel = Person(display_name="Sentinel Pre-Existing Person")
            session.add(sentinel)
            session.commit()
            sentinel_id = sentinel.id
        db.reset_engine()

        monkeypatch.setattr(sys, "argv", ["prog", "--no-reset"])
        main()

        db.reset_engine()
        with db.session_scope() as session:
            assert session.query(Person).filter_by(id=sentinel_id).one_or_none() is not None
            assert session.query(Person).count() == 8  # sentinel + the normal 7-person cast

        assert list(data_dir.glob("*.bak")) == []
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_main_base_url_flag_is_used_for_claim_urls_before_seeding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--base-url must be applied (env set + cache cleared) before seeding runs, or claim
    URLs would silently point at the argparse/settings default instead."""
    data_dir = tmp_path / "data"
    manifest_path = tmp_path / "out" / "personas.json"

    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    monkeypatch.setattr(
        sys,
        "argv",
        ["prog", "--base-url", "https://demo.example", "--json", str(manifest_path)],
    )
    get_settings.cache_clear()
    db.reset_engine()

    try:
        main()

        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert data["base_url"] == "https://demo.example"
        marjorie = next(p for p in data["personas"] if p["key"] == "marjorie")
        assert marjorie["claim_url"].startswith("https://demo.example/join#")
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_main_without_json_flag_writes_no_manifest_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Omitting --json must not leave a manifest file behind anywhere under the temp root."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    monkeypatch.setattr(sys, "argv", ["prog"])
    get_settings.cache_clear()
    db.reset_engine()

    try:
        main()
        assert list(tmp_path.glob("**/*.json")) == []
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_main_bulk_flag_writes_filler_entries_without_changing_the_cast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--bulk N writes N filler entries on top of the fixture content, but the cast (people)
    it seeds is unaffected."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    monkeypatch.setattr(sys, "argv", ["prog", "--bulk", "50"])
    get_settings.cache_clear()
    db.reset_engine()

    try:
        main()

        db.reset_engine()
        with db.session_scope() as session:
            assert session.query(Person).count() == 7
            bulk_entries = session.query(Entry).filter(Entry.body.like("%(memory %")).count()
            assert bulk_entries == 50
    finally:
        db.reset_engine()
        get_settings.cache_clear()
