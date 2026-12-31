from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest

from evertold_transcriber.client import AppClient
from evertold_transcriber.engine import Transcription

TOKEN = "t" * 40


class FakeEngine:
    name = "fake/test"

    def __init__(self, results: list[Transcription] | None = None, exc: Exception | None = None):
        self._results = list(results or [Transcription("hello", 1500)])
        self._exc = exc
        self.paths: list[Path] = []

    def transcribe(self, path: Path) -> Transcription:
        self.paths.append(path)
        assert path.exists(), "audio must be downloaded before transcribing"
        if self._exc is not None:
            raise self._exc
        return self._results.pop(0) if len(self._results) > 1 else self._results[0]


@dataclass
class FakeApp:
    """MockTransport router keyed on method + path, recording every request."""

    claims: list[object] = field(default_factory=list)  # httpx.Response | Exception
    result_status: int = 204
    fail_status: int = 204
    blob_status: int = 200
    health: httpx.Response = field(
        default_factory=lambda: httpx.Response(200, json={"status": "ok", "database": {}})
    )
    calls: list[httpx.Request] = field(default_factory=list)

    def job(self, n: int = 1) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "attachment_id": f"att{n}",
                "lease_id": f"lease{n}",
                "mime": "audio/ogg",
                "size_bytes": 4,
                "lease_expires_at": "2030-01-01T00:00:00Z",
            },
        )

    def paths(self, suffix: str) -> list[httpx.Request]:
        return [c for c in self.calls if c.url.path.endswith(suffix)]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        if path == "/api/health":
            return self.health
        if path.endswith("/claim"):
            item = self.claims.pop(0) if self.claims else httpx.Response(204)
            if isinstance(item, Exception):
                raise item
            assert isinstance(item, httpx.Response)
            return item
        if path.endswith("/blob"):
            return httpx.Response(self.blob_status, content=b"OggS")
        if path.endswith("/result"):
            return httpx.Response(self.result_status)
        if path.endswith("/fail"):
            return httpx.Response(self.fail_status)
        return httpx.Response(500)


@pytest.fixture
def app() -> FakeApp:
    return FakeApp()


@pytest.fixture
def make_client(app: FakeApp) -> Callable[[], AppClient]:
    return lambda: AppClient("http://app:8000", TOKEN, transport=httpx.MockTransport(app.handler))


@pytest.fixture
def client(make_client: Callable[[], AppClient]) -> AppClient:
    return make_client()
