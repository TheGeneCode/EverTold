"""The dev fixture must be opt-in, idempotent, and invisible in production config."""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from conftest import DEV_TOKEN, run_migrations
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from evertold import db
from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.main import create_app
from evertold.models import Audience, DeviceSession, Journal, LifeFact, Person, Relation
from evertold.models.base import utcnow
from evertold.prompts.facts import build_context


def _boot_app() -> Iterator[TestClient]:
    """Run one full app startup (the lifespan hook is what triggers the seed)."""
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def seeded_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_DEV_SEED", "1")
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "0")
    monkeypatch.setenv("EVERTOLD_DEV_SESSION_TOKEN", DEV_TOKEN)
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        yield from _boot_app()
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def _person_count(session: Session) -> int:
    return session.execute(select(func.count()).select_from(Person)).scalar_one()


def _count(session: Session, model: type) -> int:
    return session.execute(select(func.count()).select_from(model)).scalar_one()


def test_dev_seed_creates_steward_and_session(seeded_client: TestClient) -> None:
    with db.session_scope() as session:
        steward = session.execute(select(Person)).scalar_one()
        device = session.execute(select(DeviceSession)).scalar_one()

    assert steward.is_steward is True
    assert device.person_id == steward.id
    # The raw token is never stored — only its hash.
    assert device.token_hash == hash_token(DEV_TOKEN)


def test_dev_seed_creates_a_journal_the_steward_writes(seeded_client: TestClient) -> None:
    """The dev Steward doubles as their own Journaler (GLOSSARY.md: roles are per-journal),
    so the one seeded login can write entries and compose prompts with no second person or
    session to set up."""
    with db.session_scope() as session:
        steward = session.execute(select(Person)).scalar_one()
        journal = session.execute(select(Journal)).scalar_one()
        audience = session.execute(select(Audience)).scalar_one()

    assert journal.journaler_person_id == steward.id
    assert audience.journal_id == journal.id
    assert journal.default_audience_id == audience.id


def test_dev_seed_creates_starter_life_facts_for_personalization(
    seeded_client: TestClient,
) -> None:
    """Mirrors `shared/template-cases.json`'s "full" golden case, so every template
    variable -- including `{each sibling}` -- has something to resolve against with no
    fact-entry screen (phase 8) required.

    Asserts through `build_context` (the same function the real prompt-preview and
    fan-out code paths call), not just raw row contents -- a fact wired to the wrong
    `role` (e.g. Dayton tagged "self" instead of Marjorie) would still pass a check that
    only inspects `name`/`relation`, but would leave `{name}`/`{hometown}` unresolved for
    every real caller.
    """
    with db.session_scope() as session:
        journal = session.execute(select(Journal)).scalar_one()
        facts = session.execute(select(LifeFact)).scalars().all()
        context = build_context(facts)

    assert all(fact.journal_id == journal.id for fact in facts)
    assert context.name == "Marjorie"
    assert context.birth_year == 1942
    assert context.hometown == "Dayton"
    assert context.spouse == "Harold"
    siblings = {(ref.name, ref.birth_year) for ref in context.collection(Relation.sibling.value)}
    assert siblings == {("Alan", 1938), ("Ruth", 1944)}
    spouses = {(ref.name, ref.birth_year) for ref in context.collection(Relation.spouse.value)}
    assert spouses == {("Harold", 1940)}


def test_dev_seed_backfills_journal_for_a_pre_existing_dev_steward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dev database seeded by an older version of this fixture -- Steward and device
    session only, no journal -- must not be left without one forever just because a
    DeviceSession with the dev token hash already exists. The idempotency guard is keyed
    on the journal, not just the session, so a boot against such a database backfills it."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_DEV_SEED", "1")
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "0")
    monkeypatch.setenv("EVERTOLD_DEV_SESSION_TOKEN", DEV_TOKEN)
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        with db.session_scope() as session:
            steward = Person(display_name="Dev Steward", is_steward=True)
            session.add(steward)
            session.flush()
            steward_id = steward.id
            session.add(
                DeviceSession(
                    person_id=steward_id,
                    token_hash=hash_token(DEV_TOKEN),
                    label="dev fixture",
                )
            )
            session.commit()

        for _ in _boot_app():
            break

        with db.session_scope() as session:
            assert _person_count(session) == 1
            journal = session.execute(select(Journal)).scalar_one()
            facts = session.execute(select(LifeFact)).scalars().all()

        assert journal.journaler_person_id == steward_id
        assert len(facts) == 5
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_dev_seed_is_idempotent_across_startups(seeded_client: TestClient) -> None:
    """A second boot against the same database must reuse the fixture, not duplicate it."""
    with db.session_scope() as session:
        assert _person_count(session) == 1

    for _ in _boot_app():
        break

    with db.session_scope() as session:
        assert _person_count(session) == 1
        assert session.execute(select(func.count()).select_from(DeviceSession)).scalar_one() == 1
        assert _count(session, Journal) == 1
        assert _count(session, Audience) == 1
        assert _count(session, LifeFact) == 5


def test_dev_seed_session_is_live_after_reboot_on_a_long_idle_database(
    seeded_client: TestClient,
) -> None:
    """The fixture promises a *live* Steward session on every boot. A dev database left idle
    past the Steward TTL must not boot with the publicised cookie already expired."""
    stale = utcnow() - timedelta(days=get_settings().steward_session_ttl_days + 1)
    with db.session_scope() as session:
        device = session.execute(select(DeviceSession)).scalar_one()
        device.last_seen_at = stale
        session.commit()

    for test_client in _boot_app():
        test_client.cookies.set(get_settings().session_cookie_name, DEV_TOKEN)
        assert test_client.get("/api/auth/me").status_code == 200
        break


def test_dev_seed_off_by_default_creates_nothing(client: TestClient) -> None:
    with db.session_scope() as session:
        assert _person_count(session) == 0
        assert session.execute(select(func.count()).select_from(DeviceSession)).scalar_one() == 0


@pytest.mark.parametrize("falsy_value", ["0", "false", "no"])
def test_dev_seed_off_via_explicit_falsy_env_values_creates_nothing(
    falsy_value: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pins the lifespan wiring against explicit-off, not just the implicit default."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_DEV_SEED", falsy_value)
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        for _ in _boot_app():
            break
        with db.session_scope() as session:
            assert _person_count(session) == 0
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_dev_seed_changed_token_between_boots_creates_a_second_steward(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Idempotency is keyed on token_hash, so a different EVERTOLD_DEV_SESSION_TOKEN
    between boots against the same database hashes differently and is NOT recognized
    as "the same dev fixture". This pins current behavior -- a second Steward, journal,
    and set of starter facts accumulate rather than the first being reused or replaced --
    so a future change to that tradeoff is a deliberate decision, not a silent regression."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_DEV_SEED", "1")
    monkeypatch.setenv("EVERTOLD_COOKIE_SECURE", "0")
    monkeypatch.setenv("EVERTOLD_DEV_SESSION_TOKEN", DEV_TOKEN)
    monkeypatch.setenv("EVERTOLD_DEV_SESSION_TOKEN", "token-a")
    get_settings.cache_clear()
    db.reset_engine()
    try:
        run_migrations()
        for _ in _boot_app():
            break

        monkeypatch.setenv("EVERTOLD_DEV_SESSION_TOKEN", "token-b")
        get_settings.cache_clear()
        for _ in _boot_app():
            break

        with db.session_scope() as session:
            assert _person_count(session) == 2
            assert _count(session, Journal) == 2
            assert _count(session, Audience) == 2
            assert _count(session, LifeFact) == 10
            hashes = set(session.execute(select(DeviceSession.token_hash)).scalars().all())
        assert hashes == {hash_token("token-a"), hash_token("token-b")}
    finally:
        db.reset_engine()
        get_settings.cache_clear()


def test_dev_seed_raw_token_not_persisted_anywhere_in_seeded_rows(
    seeded_client: TestClient,
) -> None:
    """Only hash_token(raw) may ever land in a column; the plaintext dev token must
    not appear in any string field of the rows the seed wrote."""
    raw_token = DEV_TOKEN
    with db.session_scope() as session:
        steward = session.execute(select(Person)).scalar_one()
        device = session.execute(select(DeviceSession)).scalar_one()

    checked_values = [
        steward.display_name,
        steward.email,
        steward.id,
        device.token_hash,
        device.label,
        device.id,
        device.person_id,
    ]
    assert all(raw_token not in (value or "") for value in checked_values)
