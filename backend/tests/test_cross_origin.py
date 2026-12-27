"""This app's wiring of `genekit.same_origin`; the header matrix is tested in genekit."""

import pytest
from factories import steward_client
from fastapi.testclient import TestClient

from evertold.config import get_settings


def test_cross_site_logout_refused_through_app(client: TestClient) -> None:
    steward_client(client)

    refused = client.post("/api/auth/logout", headers={"Sec-Fetch-Site": "cross-site"})

    assert refused.status_code == 403
    assert "x-content-type-options" in refused.headers
    assert client.get("/api/auth/me").status_code == 200


@pytest.mark.parametrize("site", ["same-site", "cross-site"])
def test_refused_write_explains_itself(client: TestClient, site: str) -> None:
    refused = client.post("/api/auth/logout", headers={"Sec-Fetch-Site": site})

    assert refused.status_code == 403
    assert refused.json() == {
        "detail": "That request came from another website, so we did not carry it out."
    }


def test_headerless_client_reaches_the_api(client: TestClient) -> None:
    response = client.post("/api/auth/logout")

    assert response.status_code != 403


def test_foreign_origin_without_metadata_refused(client: TestClient) -> None:
    refused = client.post("/api/auth/logout", headers={"Origin": "https://evil.example"})

    assert refused.status_code == 403


def test_non_api_write_is_not_guarded(client: TestClient) -> None:
    response = client.post("/join", headers={"Sec-Fetch-Site": "cross-site"})

    assert response.status_code != 403


def test_cross_site_oversized_write_refused_before_body_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVERTOLD_MAX_REQUEST_BYTES", "1024")
    get_settings.cache_clear()

    refused = client.post(
        "/api/auth/logout", content=b"x" * 2048, headers={"Sec-Fetch-Site": "cross-site"}
    )

    assert refused.status_code == 403
