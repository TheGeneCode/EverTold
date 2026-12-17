"""CrossOriginGuardMiddleware: unsafe /api/ requests from another site are refused."""

import asyncio
import json
from typing import Any

import pytest
from factories import steward_client
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from evertold.middleware.cross_origin import CrossOriginGuardMiddleware


class _Probe:
    """Stub downstream app recording whether it was reached."""

    def __init__(self) -> None:
        self.called = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        self.called = True
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})


def _drive(method: str, path: str, site: str | None) -> tuple[_Probe, list[Message], int]:
    probe = _Probe()
    headers = [(b"sec-fetch-site", site.encode())] if site is not None else []
    scope: Scope = {"type": "http", "method": method, "path": path, "headers": headers}
    received = 0
    sent: list[Message] = []

    async def receive() -> Message:
        nonlocal received
        received += 1
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    asyncio.run(CrossOriginGuardMiddleware(probe)(scope, receive, send))
    return probe, sent, received


@pytest.mark.parametrize("site", ["cross-site", "same-site", "Cross-Site"])
def test_cross_and_same_site_post_refused(site: str) -> None:
    probe, sent, received = _drive("POST", "/api/x", site)

    assert not probe.called
    assert received == 0
    assert sent[0]["status"] == 403
    body: dict[str, Any] = json.loads(sent[1]["body"])
    assert "detail" in body


@pytest.mark.parametrize("site", ["same-origin", "none", None])
def test_same_origin_none_and_absent_pass(site: str | None) -> None:
    probe, _, _ = _drive("POST", "/api/x", site)

    assert probe.called


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
def test_safe_methods_pass_even_cross_site(method: str) -> None:
    probe, _, _ = _drive(method, "/api/x", "cross-site")

    assert probe.called


def test_non_api_path_passes() -> None:
    probe, _, _ = _drive("POST", "/join", "cross-site")

    assert probe.called


def test_non_http_scope_passes() -> None:
    probe = _Probe()

    async def receive() -> Message:
        return {"type": "lifespan.startup"}

    async def send(message: Message) -> None:
        return None

    asyncio.run(CrossOriginGuardMiddleware(probe)({"type": "lifespan"}, receive, send))

    assert probe.called


def test_cross_site_logout_refused_through_app(client: TestClient) -> None:
    steward_client(client)

    refused = client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"})

    assert refused.status_code == 403
    assert "x-content-type-options" in refused.headers
    assert client.get("/api/auth/me").status_code == 200
