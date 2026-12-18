"""Pure file reads: one app version, one licence, declared consistently everywhere."""

import json
import tomllib
from pathlib import Path
from typing import Any

import evertold

REPO_ROOT = Path(__file__).resolve().parents[2]
AGPL = "AGPL-3.0-or-later"


def _pyproject(relative: str) -> dict[str, Any]:
    return tomllib.loads((REPO_ROOT / relative).read_text(encoding="utf-8"))


def _package_json() -> dict[str, Any]:
    return json.loads((REPO_ROOT / "frontend/package.json").read_text(encoding="utf-8"))


def test_frontend_version_matches_backend() -> None:
    assert _package_json()["version"] == evertold.__version__


def test_backend_version_is_read_from_package() -> None:
    """`evertold.__version__` is the single source; pyproject must not carry a second copy."""
    pyproject = _pyproject("backend/pyproject.toml")
    project = pyproject["project"]

    assert "version" in project["dynamic"]
    assert "version" not in project
    assert pyproject["tool"]["hatch"]["version"]["path"] == "src/evertold/__init__.py"


def test_every_manifest_declares_agpl() -> None:
    package = _package_json()

    assert _pyproject("backend/pyproject.toml")["project"]["license"] == AGPL
    assert _pyproject("worker/transcriber/pyproject.toml")["project"]["license"] == AGPL
    assert package["license"] == AGPL
    assert package["private"] is True


def test_licence_file_is_verbatim_agpl3() -> None:
    licence = REPO_ROOT / "LICENSE"

    assert licence.is_file()
    text = licence.read_text(encoding="utf-8")
    first_line = next(line.strip() for line in text.splitlines() if line.strip())
    assert first_line == "GNU AFFERO GENERAL PUBLIC LICENSE"
    assert "Version 3, 19 November 2007" in text
