"""The dev fixture must be opt-in, idempotent, and invisible in production config."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import run_migrations
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from evertold import db
from evertold.auth.tokens import hash_token
from evertold.config import get_settings
from evertold.main import create_app
from evertold.models import DeviceSession, Person


def _boot_app() -> Iterator[TestClient]:
    """Run one full app startup (the lifespan hook is what triggers the seed)."""
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def seeded_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_DEV_SEED", "1")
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


def test_dev_seed_creates_steward_and_session(seeded_client: TestClient) -> None:
    with db.session_scope() as session:
        steward = session.execute(select(Person)).scalar_one()
        device = session.execute(select(DeviceSession)).scalar_one()

    assert steward.is_steward is True
    assert device.person_id == steward.id
    # The raw token is never stored — only its hash.
    assert device.token_hash == hash_token("dev-steward-token")


def test_dev_seed_is_idempotent_across_startups(seeded_client: TestClient) -> None:
    """A second boot against the same database must reuse the fixture, not duplicate it."""
    with db.session_scope() as session:
        assert _person_count(session) == 1

    for _ in _boot_app():
        break

    with db.session_scope() as session:
        assert _person_count(session) == 1
        assert session.execute(select(func.count()).select_from(DeviceSession)).scalar_one() == 1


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
    as "the same dev fixture". This pins current behavior -- a second Steward and
    device session accumulate rather than the first being reused or replaced -- so a
    future change to that tradeoff is a deliberate decision, not a silent regression."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_DEV_SEED", "1")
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
    raw_token = "dev-steward-token"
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
