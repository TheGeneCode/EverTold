"""The local dev API port: one value everywhere, and not the backup server's.

8000 is what `docs/ops/BACKUPS.md` tells a family to run `rest-server` on, often on the same
PC, so the dev servers must stay off it. `test_demo_script.py` covers a port that is taken anyway.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


def _only_match(pattern: str, text: str) -> int:
    found = re.findall(pattern, text, flags=re.MULTILINE)
    assert len(found) == 1, f"{pattern!r} matched {found}"
    return int(found[0])


def _dev_api_port() -> int:
    return _only_match(r'^dev_api_port := "(\d+)"$', _read("justfile"))


def test_every_dev_server_entry_point_uses_the_same_api_port() -> None:
    port = _dev_api_port()

    assert _only_match(r"^\$ApiPort\s*=\s*(\d+)$", _read("scripts/demo.ps1")) == port
    proxy = r"'/api': \{ target: 'http://localhost:(\d+)' \}"
    assert _only_match(proxy, _read("frontend/vite.config.ts")) == port
    recipe_ports = re.findall(r"uvicorn evertold\.main:app.* --port (\S+)", _read("justfile"))
    assert recipe_ports == ["{{dev_api_port}}"] * 3  # dev-api, dev-api-lan, serve-prod


def test_dev_api_port_is_not_the_documented_backup_server_port() -> None:
    backup_ports = set(re.findall(r"--listen :(\d+)", _read("docs/ops/BACKUPS.md")))

    assert backup_ports, "BACKUPS.md no longer shows a rest-server --listen port"
    assert str(_dev_api_port()) not in backup_ports
