"""The first-run setup code (BACKLOG #38): minting, override, matching, boot announcement."""

import logging
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from factories import make_steward
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold import db
from evertold.auth.setup_code import (
    announce_setup_code,
    current_setup_code,
    normalise,
    setup_code_matches,
)
from evertold.config import get_settings
from evertold.main import create_app

_SHAPE = re.compile(r"^[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}$")
_ENV = "EVERTOLD_SETUP_CODE"


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scratch data dir with the env code unset, so the minted-file path is in play."""
    monkeypatch.delenv(_ENV, raising=False)
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    yield tmp_path / "data"
    get_settings.cache_clear()


def test_minted_code_shape_and_persistence(data_dir: Path) -> None:
    first = current_setup_code()

    assert _SHAPE.match(first)
    assert current_setup_code() == first
    assert (data_dir / "setup_code").read_text(encoding="utf-8").strip() == first


def test_env_code_overrides_file(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(_ENV, "  my-own-family-code ")
    get_settings.cache_clear()

    assert current_setup_code() == "my-own-family-code"
    assert not (data_dir / "setup_code").exists()


@pytest.mark.parametrize("blank", ["", "  "])
def test_blank_env_falls_back_to_minted(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, blank: str
) -> None:
    monkeypatch.setenv(_ENV, blank)
    get_settings.cache_clear()

    assert _SHAPE.match(current_setup_code())


@pytest.mark.parametrize("typed", ["ab12-cd34-ef56", "AB12 CD34 EF56", " ab12cd34ef56 "])
def test_matches_ignores_case_spaces_and_hyphens(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, typed: str
) -> None:
    monkeypatch.setenv(_ENV, "AB12-CD34-EF56")
    get_settings.cache_clear()

    assert setup_code_matches(typed)


def test_mismatch_and_empty_do_not_match(data_dir: Path) -> None:
    assert not setup_code_matches("WRONG")
    assert not setup_code_matches("")
    assert not setup_code_matches(" - ")


def test_normalise() -> None:
    assert normalise(" ab-c d ") == "ABCD"


def test_announce_logs_code_only_before_setup(
    data_dir: Path, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="evertold.auth.setup_code"):
        announce_setup_code(db_session)
    assert [r.levelno for r in caplog.records] == [logging.WARNING]
    assert current_setup_code() in caplog.records[0].getMessage()

    caplog.clear()
    make_steward(db_session)
    with caplog.at_level(logging.WARNING, logger="evertold.auth.setup_code"):
        announce_setup_code(db_session)
    assert caplog.records == []


def test_announce_does_not_echo_env_code(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(_ENV, "owner-chosen-secret")
    get_settings.cache_clear()

    with caplog.at_level(logging.WARNING, logger="evertold.auth.setup_code"):
        announce_setup_code(db_session)

    assert caplog.records
    assert "owner-chosen-secret" not in caplog.text
    assert "EVERTOLD_SETUP_CODE" in caplog.text


def test_lifespan_announces_setup_code_on_boot(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = MagicMock()
    monkeypatch.setattr("evertold.main.announce_setup_code", spy)
    db.reset_engine()
    try:
        with TestClient(create_app()):
            pass
    finally:
        db.reset_engine()

    spy.assert_called_once()


def test_normalise_is_shared() -> None:
    from evertold import config
    from evertold.auth import setup_code

    assert setup_code.normalise is config.normalise_setup_code


@pytest.mark.parametrize("env", ["---", " - "])
def test_env_code_with_nothing_to_match_is_ignored(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, env: str
) -> None:
    monkeypatch.setenv(_ENV, env)
    get_settings.cache_clear()

    assert not setup_code_matches("-")
    assert not setup_code_matches(" ")
    assert _SHAPE.match(current_setup_code())
