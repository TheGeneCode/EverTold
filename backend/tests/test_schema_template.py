"""The template must be indistinguishable from a real `alembic upgrade head`.

Everything else in the suite now trusts that; this is where it is checked.
"""

import shutil
import sqlite3
import threading
from pathlib import Path

import conftest
import pytest
import sqlalchemy as sa
from alembic.script import ScriptDirectory
from conftest import _schema_fingerprint, _versions_digest, provision_schema, run_migrations
from factories import make_entry, make_journal, make_person
from filelock import FileLock
from sqlalchemy.orm import Session

from evertold import db
from evertold.config import get_settings
from evertold.migrations import alembic_config


def _split_top_level(body: str) -> list[str]:
    """Split a CREATE TABLE column/constraint list on top-level commas only."""
    parts = []
    depth = 0
    current: list[str] = []
    for ch in body:
        if ch in "([":
            depth += 1
            current.append(ch)
        elif ch in ")]":
            depth -= 1
            current.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


def _normalize_table_sql(sql: str) -> str:
    """Canonicalize a CREATE TABLE statement's column/constraint order.

    Two independent `alembic upgrade head` runs in the same process already emit
    FOREIGN KEY / UNIQUE constraint clauses in different orders for multi-constraint
    tables (verified against this tree's `link_token`, `prompt` and `device_session`
    tables: unrelated to the schema-template change, it reproduces with two bare
    `upgrade_to_head()` calls and no copy involved at all). Sorting the top-level
    clauses makes the comparison check schema *structure*, which is what this test
    means to assert, rather than incidental constraint-clause ordering.
    """
    if "(" not in sql:
        return sql
    open_paren = sql.index("(")
    close_paren = sql.rindex(")")
    header = " ".join(sql[:open_paren].split())
    body = sql[open_paren + 1 : close_paren]
    suffix = " ".join(sql[close_paren + 1 :].split())
    clauses = sorted(" ".join(c.split()) for c in _split_top_level(body))
    return f"{header}({', '.join(clauses)}){suffix}"


def _schema_objects(database: Path) -> set[tuple[str, str, str]]:
    """Every table, index, trigger and view in a SQLite file, with its defining SQL."""
    con = sqlite3.connect(database)
    try:
        rows = con.execute(
            "SELECT type, name, COALESCE(sql, '') FROM sqlite_master ORDER BY type, name"
        ).fetchall()
    finally:
        con.close()
    return {
        (str(t), str(n), _normalize_table_sql(str(s)) if t == "table" else str(s))
        for t, n, s in rows
    }


def test_provisioned_schema_is_identical_to_a_real_migration_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The load-bearing assertion of the whole change: a copied template and a fresh
    `alembic upgrade head` must produce the same schema objects.

    Deliberately does not go through `db_session`: opening a real app session runs
    `db.py::_set_sqlite_pragmas`'s `PRAGMA optimize=0x10002` on connect, which is
    unrelated to how the schema was built and would make this comparison depend on
    which side happened to have a live engine connection.
    """
    dir_a = tmp_path / "a"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(dir_a))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        provision_schema()
        provisioned = Path(get_settings().database_url.removeprefix("sqlite:///"))
        objects_a = _schema_objects(provisioned)
    finally:
        db.reset_engine()
        get_settings.cache_clear()

    dir_b = tmp_path / "b"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(dir_b))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        migrated = Path(get_settings().database_url.removeprefix("sqlite:///"))
        objects_b = _schema_objects(migrated)
    finally:
        db.reset_engine()
        get_settings.cache_clear()

    assert objects_a == objects_b


def test_provisioned_database_is_stamped_at_head(db_session: Session) -> None:
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    version = db_session.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
    assert version == head


def test_fts5_triggers_still_fire_in_a_copied_database(db_session: Session) -> None:
    """Proves the raw-SQL FTS5 triggers survive `shutil.copy2`, not just the tables."""
    person = make_person(db_session)
    journal = make_journal(db_session, person)
    make_entry(db_session, journal, body="lighthouse")

    count = db_session.execute(
        sa.text("SELECT count(*) FROM entry_fts WHERE entry_fts MATCH 'lighthouse'")
    ).scalar_one()
    assert count == 1


def test_provision_schema_writes_exactly_the_database_url_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(data_dir))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        provision_schema()
        database = Path(get_settings().database_url.removeprefix("sqlite:///"))
        assert database.exists()
        assert sorted(p.name for p in data_dir.iterdir()) == ["evertold.db"]
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_provision_schema_isolates_sequential_data_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A copied template is a fresh database, not a shared one."""
    dir_a = tmp_path / "a"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(dir_a))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        provision_schema()
        with db.session_scope() as session:
            make_person(session)
            assert session.execute(sa.text("SELECT count(*) FROM person")).scalar_one() == 1
    finally:
        db.reset_engine()
        get_settings.cache_clear()

    dir_b = tmp_path / "b"
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(dir_b))
    get_settings.cache_clear()
    db.reset_engine()
    try:
        provision_schema()
        with db.session_scope() as session:
            assert session.execute(sa.text("SELECT count(*) FROM person")).scalar_one() == 0
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_fingerprint_changes_when_a_migration_script_is_edited_in_place(tmp_path: Path) -> None:
    cfg = alembic_config()
    real_versions = Path(cfg.get_main_option("script_location")) / "versions"
    versions = tmp_path / "versions"
    shutil.copytree(real_versions, versions)

    before = _versions_digest(versions)
    target = next(versions.glob("*.py"))
    with target.open("a", encoding="utf-8") as f:
        f.write("\n# edit\n")
    after = _versions_digest(versions)

    assert before != after


def test_fingerprint_embeds_the_head_revision() -> None:
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    fingerprint = _schema_fingerprint()
    assert fingerprint.startswith(f"{head}-")
    suffix = fingerprint.removeprefix(f"{head}-")
    assert len(suffix) == 12
    assert all(c in "0123456789abcdef" for c in suffix)


def test_concurrent_template_builds_serialize_to_a_single_valid_template(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mirrors the lock-then-check-then-build sequence in `_schema_template`, under real
    thread contention on the same target path.

    `just test-api` runs `-n auto`; every xdist worker's `_schema_template` fixture races
    to build the same fingerprinted file under a `FileLock`. If the exists() check ever moved
    outside the lock (TOCTOU) or the lock stopped covering the whole build-and-publish, more
    than one worker would run `_build_template` concurrently against shared process globals
    (`get_settings` cache, the engine). A `threading.Barrier` forces genuine contention instead
    of relying on scheduling luck.
    """
    n_workers = 6
    target = tmp_path / "race-template.db"
    build_count = 0
    count_lock = threading.Lock()
    real_build = conftest._build_template

    def counting_build(build_target: Path, scratch: Path) -> None:
        nonlocal build_count
        with count_lock:
            build_count += 1
        real_build(build_target, scratch)

    monkeypatch.setattr(conftest, "_build_template", counting_build)

    barrier = threading.Barrier(n_workers)
    errors: list[BaseException] = []

    def worker(worker_id: int) -> None:
        barrier.wait()
        try:
            with FileLock(f"{target}.lock"):
                if not target.exists():
                    conftest._build_template(target, tmp_path / f"scratch-{worker_id}")
        except BaseException as exc:  # noqa: BLE001 - surfaced via `errors`, not swallowed
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors
    assert build_count == 1
    con = sqlite3.connect(target)
    try:
        version = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    finally:
        con.close()
    assert version == ScriptDirectory.from_config(alembic_config()).get_current_head()
