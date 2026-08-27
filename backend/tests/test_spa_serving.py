from pathlib import Path

import pytest
from conftest import SPA_ASSET, SPA_SHELL, _app_client
from fastapi import HTTPException
from fastapi.testclient import TestClient

from evertold.config import Settings
from evertold.http_paths import is_api_path
from evertold.main import _spa_response


def test_root_serves_index(spa_client: TestClient) -> None:
    response = spa_client.get("/")

    assert response.status_code == 200
    assert "spa-shell" in response.text


def test_asset_served_directly(spa_client: TestClient) -> None:
    response = spa_client.get("/_app/immutable/app.js")

    assert response.status_code == 200
    assert response.text == SPA_ASSET
    assert "spa-shell" not in response.text


def test_webmanifest_served_with_its_own_media_type(spa_client: TestClient, tmp_path: Path) -> None:
    """Chrome refuses a manifest served as text/plain, and an app whose manifest is refused
    cannot be installed at all — which is the whole point of shipping one."""
    (tmp_path / "static" / "manifest.webmanifest").write_text(
        '{"name": "Evertold"}', encoding="utf-8"
    )

    response = spa_client.get("/manifest.webmanifest")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/manifest+json")


def test_icons_are_served_as_files_not_the_shell(spa_client: TestClient, tmp_path: Path) -> None:
    """An icon answered with index.html installs a text file as the Home Screen artwork."""
    icons = tmp_path / "static" / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    (icons / "icon-192.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    response = spa_client.get("/icons/icon-192.png")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert b"spa-shell" not in response.content


def test_deep_link_falls_back_to_index(spa_client: TestClient) -> None:
    response = spa_client.get("/journal/some-entry")

    assert response.status_code == 200
    assert "spa-shell" in response.text


def test_api_404_not_swallowed_by_spa(spa_client: TestClient) -> None:
    response = spa_client.get("/api/nope")

    assert response.status_code == 404
    assert "spa-shell" not in response.text
    assert response.headers["content-type"].startswith("application/json")


def test_health_still_reachable_with_static_dir(spa_client: TestClient) -> None:
    """The catch-all must not shadow the API router."""
    response = spa_client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.parametrize(
    "path",
    [
        "/../pyproject.toml",
        "/..%2f..%2fpyproject.toml",
        "/..%2F..%2F..%2Fpyproject.toml",
        "/_app/../../pyproject.toml",
        "/%2e%2e/pyproject.toml",
    ],
)
def test_traversal_blocked(spa_client: TestClient, path: str) -> None:
    """Never serve a file from outside static_dir: shell or 404, never real contents."""
    response = spa_client.get(path)

    assert response.status_code in (200, 404)
    if response.status_code == 200:
        assert "spa-shell" in response.text
    assert "[project]" not in response.text
    assert "evertold-backend" not in response.text


def test_absolute_path_request_does_not_escape(spa_client: TestClient, tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("top-secret", encoding="utf-8")

    response = spa_client.get(f"/{secret.as_posix()}")

    assert "top-secret" not in response.text


def test_health_still_ok_without_static_dir(client: TestClient) -> None:
    """API-only mode is unchanged: no catch-all, so unknown paths stay 404."""
    assert client.get("/api/health").status_code == 200

    fallback = client.get("/journal/some-entry")

    assert fallback.status_code == 404
    assert SPA_SHELL not in fallback.text


def test_blank_static_dir_is_treated_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: pydantic-settings normalizes `Path("")` to `Path(".")`, so without the
    `static_dir` validator a blank env var would mount the catch-all against the backend's
    own working directory. Blank (and whitespace) must mean "no SPA configured".
    """
    for blank in ("", "   ", "\t"):
        monkeypatch.setenv("EVERTOLD_STATIC_DIR", blank)

        assert Settings().static_dir is None


def test_blank_static_dir_does_not_serve_backend_source_tree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression (security): `EVERTOLD_STATIC_DIR=""` is a realistic deploy mistake. It
    must not expose the backend's working directory -- pyproject.toml, .env, source -- over
    HTTP. With no SPA mounted, unknown paths are plain 404s.
    """
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_STATIC_DIR", "")

    with _app_client() as test_client:
        response = test_client.get("/pyproject.toml")

    assert response.status_code == 404
    assert "evertold-backend" not in response.text


def test_missing_index_html_returns_404(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An incomplete/broken frontend build (static dir present, no index.html) must fail
    cleanly. `FileResponse` only validates the path when the response is sent, so the shell's
    existence is checked up front instead of crashing inside Starlette.
    """
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_STATIC_DIR", str(static_dir))

    with _app_client() as test_client:
        response = test_client.get("/")

    assert response.status_code == 404


@pytest.mark.parametrize("path", ["/", "/journal/foo", "/_app/immutable/app.js"])
def test_static_dir_pointing_at_a_file_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, path: str
) -> None:
    """A static_dir misconfigured to point at a file must not be mounted at all. Otherwise
    the root request (`requested == ""`) resolves back to that file, passes `is_file()`, and
    Evertold serves its raw bytes as though they were the SPA shell.
    """
    static_file = tmp_path / "static-build.tar"
    static_file.write_text("not-a-directory-contents", encoding="utf-8")
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_STATIC_DIR", str(static_file))

    with _app_client() as test_client:
        response = test_client.get(path)

    assert response.status_code == 404
    assert "not-a-directory-contents" not in response.text


def test_api_still_works_when_static_dir_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Refusing a bad static dir degrades to API-only; it must not take the API down."""
    monkeypatch.setenv("EVERTOLD_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("EVERTOLD_STATIC_DIR", str(tmp_path / "does-not-exist"))

    with _app_client() as test_client:
        response = test_client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.parametrize("path", ["/_app", "/_app/"])
def test_directory_request_falls_back_to_shell(spa_client: TestClient, path: str) -> None:
    """A real subdirectory that isn't itself a file -- with or without a trailing slash --
    must fail the `is_file()` check and fall back to the shell, not crash or 404.
    """
    response = spa_client.get(path)

    assert response.status_code == 200
    assert "spa-shell" in response.text


@pytest.mark.parametrize("path", ["/API/health", "/Api/nope", "/API/nope"])
def test_api_guard_survives_case_variations(spa_client: TestClient, path: str) -> None:
    """Regression: a differently-cased API path must not fall through to the catch-all and
    get answered with the SPA shell.
    """
    response = spa_client.get(path)

    assert response.status_code == 404
    assert "spa-shell" not in response.text


@pytest.mark.parametrize(
    "requested",
    ["api", "api/nope", "/api/nope", "//api/nope", "API", "/API/health", "///api/x"],
)
def test_is_api_path_normalizes_case_and_leading_slashes(requested: str) -> None:
    """Tested at the function level: httpx treats a leading `//` as scheme-relative, so a
    multi-slash path can only reach the guard from an ASGI server, not from TestClient.
    """
    assert is_api_path(requested)


@pytest.mark.parametrize("requested", ["", "apiary", "journal/api", "apis/x", "index.html"])
def test_is_api_path_does_not_over_match(requested: str) -> None:
    assert not is_api_path(requested)


@pytest.mark.parametrize(
    "path",
    [
        "/..\\..\\pyproject.toml",
        "/%2e%2e%5c%2e%2e%5cpyproject.toml",
    ],
)
def test_backslash_traversal_blocked(spa_client: TestClient, path: str) -> None:
    """Windows treats "\\" as a path separator, so `root / requested` could in principle
    split into extra segments the URL layer never treated as such -- but the guard
    re-resolves and checks the *actual* resolved path, so this stays blocked regardless.
    """
    response = spa_client.get(path)

    assert response.status_code == 200
    assert "spa-shell" in response.text
    assert "[project]" not in response.text


def test_null_byte_in_path_does_not_crash_or_leak(spa_client: TestClient) -> None:
    """A literal %00 in the path reaches the handler rather than being rejected upstream;
    pin that it degrades to the shell, not a crash or a leaked file.
    """
    response = spa_client.get("/foo%00.html")

    assert response.status_code == 200
    assert "spa-shell" in response.text


def test_symlink_escape_blocked(spa_client: TestClient, tmp_path: Path) -> None:
    """A symlink inside static_dir pointing outside it must not leak the link target: the
    `is_relative_to` check runs against the *resolved* path, which follows the symlink.
    """
    static_dir = tmp_path / "static"
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("outside-secret", encoding="utf-8")
    link = static_dir / "escape.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlink creation not permitted in this environment: {exc}")

    response = spa_client.get("/escape.txt")

    assert response.status_code == 200
    assert "spa-shell" in response.text
    assert "outside-secret" not in response.text


def test_very_long_path_segment_does_not_crash(spa_client: TestClient) -> None:
    """A multi-thousand-character path segment must not blow past Windows MAX_PATH-style
    limits in `.resolve()` with an unhandled OSError/ValueError.
    """
    response = spa_client.get("/" + "a" * 5000)

    assert response.status_code == 200
    assert "spa-shell" in response.text


def test_lone_surrogate_in_requested_does_not_crash(tmp_path: Path) -> None:
    """A lone surrogate codepoint (e.g. `\\ud800`) makes `Path.resolve()` raise
    `UnicodeEncodeError` on POSIX -- fsencode's `surrogateescape` handler only round-trips
    surrogates in the U+DC80-DCFF range, so anything else fails to encode to bytes for the
    syscall. `UnicodeEncodeError` is a `ValueError` subclass, so the existing `except
    ValueError` already covers it -- this pins that down explicitly, since it isn't obvious
    from the except clause alone. Real HTTP requests can't reach this: Starlette's `unquote`
    replaces invalid byte sequences with U+FFFD rather than producing raw surrogates (see
    `test_invalid_percent_encoded_utf8_falls_back_to_shell`), so this calls `_spa_response`
    directly to exercise the code path a differently-decoding caller could still hit.
    """
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(SPA_SHELL, encoding="utf-8")

    response = _spa_response(static_dir, "\ud800lone-surrogate")

    assert response.status_code == 200
    assert response.path == static_dir.resolve() / "index.html"


@pytest.mark.parametrize(
    "path",
    [
        "/%ed%a0%80",
        "/%ff%fe",
        "/%c0%80",
        "/%e2%28",
    ],
)
def test_invalid_percent_encoded_utf8_falls_back_to_shell(
    spa_client: TestClient, path: str
) -> None:
    """Malformed UTF-8 byte sequences decoded from the URL (a surrogate-encoding, lone
    continuation bytes, an overlong-encoded NUL, a truncated multibyte sequence) must not
    crash the endpoint or leak a file outside `static_dir`. Starlette's `unquote` replaces
    each of these with U+FFFD rather than raising or reproducing a raw byte, but pin the
    end-to-end behavior anyway since decoding is out of this function's control.
    """
    response = spa_client.get(path)

    assert response.status_code == 200
    assert "spa-shell" in response.text


@pytest.mark.parametrize("path", ["/CON", "/NUL", "/con.txt", "/nul/aux"])
def test_windows_reserved_device_name_falls_back_to_shell(
    spa_client: TestClient, path: str
) -> None:
    """Windows reserved device names (CON, NUL, AUX, ...) must not be treated as existing
    files or otherwise misbehave when resolved/stat'd -- confirmed empirically that
    `Path.resolve()` and `.is_file()` both treat them as ordinary (non-existent) path
    components, but pin that down as a regression test since it's Windows-deploy-relevant
    even though CI runs on Linux.
    """
    response = spa_client.get(path)

    assert response.status_code == 200
    assert "spa-shell" in response.text


def test_static_dir_resolve_failure_returns_503(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`root = static_dir.resolve()` re-resolves on *every* request. `static_dir` is
    validated with `.is_dir()` only once, at startup; a NAS mount dropping, a permission
    change, or any other environment failure that makes the directory itself unresolvable
    after boot must degrade to a clean 503 rather than crashing every subsequent request.
    Empirically triggered by patching `Path.resolve` to raise `OSError` for `static_dir`
    specifically.
    """
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(SPA_SHELL, encoding="utf-8")

    real_resolve = Path.resolve

    def flaky_resolve(self: Path, *args: object, **kwargs: object) -> Path:
        if self == static_dir:
            raise OSError(13, "Permission denied")
        return real_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", flaky_resolve)

    with pytest.raises(HTTPException) as exc_info:
        _spa_response(static_dir, "foo")

    assert exc_info.value.status_code == 503


def test_permission_denied_stat_falls_back_to_shell(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`candidate.is_file()` can raise `PermissionError` -- unlike ENOENT/ENOTDIR/EBADF/ELOOP,
    `pathlib`'s `is_file()` does NOT swallow EACCES, so it re-raises instead of returning
    `False`. A file inside `static_dir` whose permissions get revoked after a deploy (a real
    possibility on the family NAS this app targets) must fall back to the shell instead of
    crashing the request. Empirically triggered by patching `Path.stat` to raise
    `PermissionError` for one file.
    """
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text(SPA_SHELL, encoding="utf-8")
    (static_dir / "locked.html").write_text("secret contents", encoding="utf-8")

    real_stat = Path.stat

    def flaky_stat(self: Path, *args: object, **kwargs: object) -> object:
        if self.name == "locked.html":
            raise PermissionError(13, "Permission denied")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", flaky_stat)

    response = _spa_response(static_dir, "locked.html")

    assert response.status_code == 200
    assert response.path == static_dir.resolve() / "index.html"
