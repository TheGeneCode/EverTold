from collections.abc import Iterator
from pathlib import Path

import pytest

from evertold.config import Settings, get_settings


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_get_settings_default_data_dir_is_relative(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_DATA_DIR", raising=False)

    settings = get_settings()

    assert settings.data_dir == Path("data")
    assert settings.static_dir is None


def test_get_settings_is_memoized_across_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """lru_cache means a later env change is NOT picked up without cache_clear()."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", "first")

    first = get_settings()
    monkeypatch.setenv("EVERTOLD_DATA_DIR", "second")
    second = get_settings()

    assert first is second
    assert second.data_dir == Path("first")


def test_get_settings_cache_clear_picks_up_new_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", "first")
    get_settings()

    monkeypatch.setenv("EVERTOLD_DATA_DIR", "second")
    get_settings.cache_clear()
    refreshed = get_settings()

    assert refreshed.data_dir == Path("second")


def test_data_dir_empty_string_resolves_to_current_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", "")

    settings = get_settings()

    assert settings.data_dir == Path(".")
    assert settings.database_url == "sqlite:///evertold.db"


@pytest.mark.parametrize(
    "raw_dir",
    [
        "nested/two/three",
        "dir with spaces",
        "dir-with-üñïçødé",
    ],
    ids=["nested-path", "path-with-space", "unicode-path"],
)
def test_database_url_embeds_data_dir_variants(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, raw_dir: str
) -> None:
    target = tmp_path / raw_dir
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(target))

    settings = get_settings()

    assert settings.data_dir == target
    assert settings.database_url == f"sqlite:///{target / 'evertold.db'}"


def test_static_dir_defaults_to_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVERTOLD_STATIC_DIR", raising=False)

    settings = Settings()

    assert settings.static_dir is None


def test_static_dir_reads_from_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("EVERTOLD_STATIC_DIR", str(tmp_path / "static"))

    settings = get_settings()

    assert settings.static_dir == tmp_path / "static"
