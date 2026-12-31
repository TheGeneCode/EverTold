"""Settings and token a home PC keeps between starts.

The names are the environment variables', so `load_config` stays the only parser. The token has
its own file, so the settings can be shown to someone without giving it away.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from genekit.atomic_write import atomic_write_text

TOKEN_KEY = "EVERTOLD_TRANSCRIBER_TOKEN"
_FOLDER = "evertold-transcriber"
_SETTINGS_FILE = "settings.json"
_TOKEN_FILE = "token.txt"
_DAMAGED = "The saved settings are damaged. Run setup again."


def home_dir(env: Mapping[str, str]) -> Path | None:
    """The worker's own folder; None where there is no `LOCALAPPDATA` (Linux, the container)."""
    local = env.get("LOCALAPPDATA", "").strip()
    return Path(local) / _FOLDER if local else None


def _read(path: Path) -> str | None:
    try:
        # `utf-8-sig`: Notepad and Windows PowerShell may add a byte order mark.
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None


def load_saved(home: Path | None) -> dict[str, str]:
    """The saved values, token included; empty when nothing was saved."""
    if home is None:
        return {}
    try:
        settings = _read(home / _SETTINGS_FILE)
        token = _read(home / _TOKEN_FILE)
        values = {} if settings is None else json.loads(settings)
    except ValueError:  # not JSON, or not text
        # `from None`: the decode error carries the file's contents.
        raise SystemExit(_DAMAGED) from None
    if not isinstance(values, dict) or not all(isinstance(v, str) for v in values.values()):
        raise SystemExit(_DAMAGED)
    if token is not None:
        values[TOKEN_KEY] = token.strip()
    return values


def save(home: Path, values: Mapping[str, str], token: str) -> None:
    """Write the token, then the settings."""
    if TOKEN_KEY in values:
        raise ValueError(f"{TOKEN_KEY} belongs in the token file, not in the settings.")
    atomic_write_text(home / _TOKEN_FILE, token, mkdir=True)
    atomic_write_text(home / _SETTINGS_FILE, json.dumps(dict(values), indent=2), mkdir=True)
