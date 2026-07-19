from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evertold import db
from evertold.config import get_settings


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    db.reset_engine()
    from evertold.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
    db.reset_engine()
    get_settings.cache_clear()
