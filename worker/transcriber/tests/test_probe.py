from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest
from conftest import TOKEN, FakeApp

from evertold_transcriber.client import AppClient, Probe, probe_server


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> AppClient:
    return AppClient("http://app:8000", TOKEN, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (409, Probe.ACCEPTED),
        (401, Probe.REJECTED),
        (429, Probe.THROTTLED),
        (503, Probe.UNREACHABLE),
        (302, Probe.NOT_EVERTOLD),
        (200, Probe.NOT_EVERTOLD),
    ],
)
def test_probe_maps_every_answer(status: int, expected: Probe) -> None:
    client = _client(lambda _: httpx.Response(status, text="<html></html>"))
    assert client.probe() is expected


def test_probe_connect_error_is_unreachable() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    assert _client(refuse).probe() is Probe.UNREACHABLE


@pytest.mark.parametrize(
    ("health", "expected"),
    [
        (httpx.Response(200, json={"status": "ok", "database": {}}), Probe.OFF),
        (httpx.Response(404), Probe.NOT_EVERTOLD),
        (httpx.Response(200, text="<html></html>"), Probe.NOT_EVERTOLD),
    ],
)
def test_probe_404_tells_off_from_another_site(
    app: FakeApp, client: AppClient, health: httpx.Response, expected: Probe
) -> None:
    app.blob_status = 404
    app.health = health
    assert client.probe() is expected


@pytest.mark.parametrize("status", [409, 404])
def test_probe_never_claims(app: FakeApp, client: AppClient, status: int) -> None:
    app.blob_status = status
    client.probe()
    assert app.calls
    assert not app.paths("/claim")


@pytest.mark.parametrize("url", ["https://[bad", "https://family..example", "https://xn--.example"])
def test_probe_server_bad_address(url: str) -> None:
    assert probe_server(url, TOKEN) is Probe.UNREACHABLE
