"""docs/CONFIGURATION.md documents every variable something reads, and nothing else."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from evertold.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
_DOC = REPO_ROOT / "docs" / "CONFIGURATION.md"
_ROW = re.compile(r"^\|([^|]*)\|")  # first cell of a table row
_NAME = re.compile(r"`([A-Z][A-Z0-9_]*)`")  # a row may name two: `A` / `B`
_ENV_KEY = re.compile(r"^([A-Z][A-Z0-9_]*)=", re.M)
_WORKER_ENV = re.compile(r'env\.get\(\s*"([A-Z][A-Z0-9_]*)"')
_WORKER_HELPER = re.compile(r'_(?:int|float)\(\s*env,\s*"([A-Z][A-Z0-9_]*)"')
_COMPOSE_REF = re.compile(r"\$\{([A-Z][A-Z0-9_]*)")
_WORKER_CONFIG = REPO_ROOT / "worker" / "transcriber" / "src" / "evertold_transcriber" / "config.py"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def documented_list() -> list[str]:
    """Every name in the first cell of a table row, both names of an `A` / `B` cell."""
    names: list[str] = []
    for line in _read(_DOC).splitlines():
        m = _ROW.match(line)
        if m:
            names.extend(_NAME.findall(m.group(1)))
    return names


def documented() -> set[str]:
    return set(documented_list())


def settings_names() -> set[str]:
    return {f"EVERTOLD_{n.upper()}" for n in Settings.model_fields}


def env_example_names() -> set[str]:
    return set(_ENV_KEY.findall(_read(REPO_ROOT / ".env.example")))


def worker_names() -> set[str]:
    text = _read(_WORKER_CONFIG)
    return set(_WORKER_ENV.findall(text)) | set(_WORKER_HELPER.findall(text))


def compose_names() -> set[str]:
    found: set[str] = set()
    for name in (
        "docker-compose.yml",
        "docker-compose.prod.yml",
        "docker-compose.override.yml",
    ):
        found |= set(_COMPOSE_REF.findall(_read(REPO_ROOT / name)))
    return found


def test_every_setting_is_documented() -> None:
    missing = settings_names() - documented()
    assert missing == set(), f"Add to docs/CONFIGURATION.md: {sorted(missing)}"


def test_every_env_example_key_is_documented() -> None:
    missing = env_example_names() - documented()
    assert missing == set(), f"Add to docs/CONFIGURATION.md: {sorted(missing)}"


def test_every_worker_variable_is_documented() -> None:
    names = worker_names()
    # A regex that stops matching must not pass vacuously.
    assert {"EVERTOLD_TRANSCRIBER_URL", "WHISPER_MODEL"} <= names
    missing = names - documented()
    assert missing == set(), f"Add to docs/CONFIGURATION.md: {sorted(missing)}"


def test_every_compose_variable_is_documented() -> None:
    names = compose_names()
    assert {"CLOUDFLARE_TUNNEL_TOKEN", "RESTIC_REPOSITORY"} <= names
    missing = names - documented()
    assert missing == set(), f"Add to docs/CONFIGURATION.md: {sorted(missing)}"


def test_no_documented_variable_is_unknown() -> None:
    known = settings_names() | env_example_names() | worker_names() | compose_names()
    unknown = documented() - known
    assert unknown == set(), f"Documented but nothing reads them: {sorted(unknown)}"


def test_each_variable_documented_once() -> None:
    dupes = {n: c for n, c in Counter(documented_list()).items() if c > 1}
    assert dupes == {}, f"Listed more than once: {dupes}"


def test_paired_cell_counts_both_names() -> None:
    names = documented()
    assert {"EVERTOLD_SMTP_USERNAME", "EVERTOLD_SMTP_PASSWORD"} <= names
