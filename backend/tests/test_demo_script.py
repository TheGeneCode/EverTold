"""Execution-based tests for `scripts/demo.ps1`: what `just demo` does when a port is taken.

A clash has to be reported before the demo wipes the database, not in a second window after it.
The script runs for real in Windows PowerShell, from a scratch copy and against fakes.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_DEMO_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "demo.ps1"

pytestmark = [
    pytest.mark.ops,
    pytest.mark.skipif(
        os.name != "nt" or shutil.which("powershell") is None,
        reason="demo.ps1 needs Windows PowerShell",
    ),
]


def _script_port(variable: str) -> int:
    source = _DEMO_SCRIPT.read_text(encoding="utf-8")
    found = re.search(rf"^\${variable}\s*=\s*(\d+)$", source, flags=re.MULTILINE)
    assert found, f"demo.ps1 no longer sets ${variable}"
    return int(found[1])


_API_PORT = _script_port("ApiPort")
_WEB_PORT = _script_port("WebPort")

# PowerShell functions win over programs and cmdlets, so nothing here opens a window, touches
# a database or depends on which ports this PC is using. NetTCPIP is imported first because
# its commands are functions too: a later auto-import would replace the fake.
_FAKES_PS1 = r"""
Import-Module NetTCPIP

$global:polls = 0
function Add-Call([string]$line) { Add-Content -LiteralPath $env:FAKE_LOG -Value $line }
function uv { Add-Call "uv $args"; $global:LASTEXITCODE = 0 }
function Start-Sleep { }
function Start-Process {
    param($FilePath, [switch]$PassThru, $ArgumentList)
    Add-Call "start $FilePath $ArgumentList"
    [pscustomobject]@{ Id = 4242 }
}
function Invoke-WebRequest { [pscustomobject]@{ StatusCode = 200 } }
function taskkill { Add-Call "taskkill $args" }
function Get-Process {
    if (-not $env:FAKE_OWNER_GONE) { [pscustomobject]@{ Id = 77; ProcessName = 'rest-server' } }
}
function Get-NetTCPConnection {
    param($State, $LocalPort)
    if ("$LocalPort" -ne $env:FAKE_BUSY_PORT) { return }
    $global:polls++
    if ($global:polls -gt [int]$env:FAKE_BUSY_POLLS) { return }
    [pscustomobject]@{ LocalPort = $LocalPort; OwningProcess = 77 }
    [pscustomobject]@{ LocalPort = $LocalPort; OwningProcess = 88 }
}

foreach ($name in 'uv', 'taskkill', 'Start-Process', 'Invoke-WebRequest', 'Get-Process',
    'Get-NetTCPConnection') {
    $found = @(Microsoft.PowerShell.Core\Get-Command $name)[0]
    if ($found.CommandType -ne 'Function' -or $found.ModuleName) {
        # Not `exit`: in a dot-sourced file that leaves only this file, and demo.ps1 still runs.
        [Console]::Out.WriteLine("harness: $name is not faked")
        [Environment]::Exit(97)
    }
}
"""

_NEVER_FREED = "1000000"


def _run_demo(
    root: Path,
    *,
    busy_port: int,
    busy_polls: str = _NEVER_FREED,
    switches: str = "",
    pids: str = "",
    owner_gone: str = "",
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run a copy of demo.ps1, so `.demo/pids.json` is the scratch one and never a real run's."""
    script = root / "scripts" / "demo.ps1"
    script.parent.mkdir()
    shutil.copyfile(_DEMO_SCRIPT, script)
    (root / "backend").mkdir()
    (root / ".demo").mkdir()
    (root / ".demo" / "personas.json").write_text(
        '{"steward": {"login_url": "x", "display_name": "x", "password": "x"}, "personas": []}',
        encoding="utf-8",
    )
    if pids:
        (root / ".demo" / "pids.json").write_text(pids, encoding="utf-8")
    fakes = root / "fakes.ps1"
    fakes.write_text(_FAKES_PS1, encoding="ascii")
    log = root / "calls.log"
    command = f". '{fakes}'; & '{script}' -NoBrowser {switches}; exit $LASTEXITCODE"
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        env={
            **os.environ,
            "FAKE_LOG": str(log),
            "FAKE_BUSY_PORT": str(busy_port),
            "FAKE_BUSY_POLLS": busy_polls,
            "FAKE_OWNER_GONE": owner_gone,
        },
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert result.returncode != 97, result.stdout
    return result, log.read_text(errors="replace").splitlines() if log.exists() else []


@pytest.mark.parametrize("switches", ["", "-NoSeed"])
@pytest.mark.parametrize("server", ["api", "web"])
def test_taken_port_stops_the_demo_before_it_touches_anything(
    tmp_path: Path, server: str, switches: str
) -> None:
    port = _API_PORT if server == "api" else _WEB_PORT

    result, calls = _run_demo(tmp_path, busy_port=port, switches=switches)

    assert result.returncode == 1, result.stdout + result.stderr
    assert calls == []  # not seeded (the seed wipes the database), no window opened
    assert f"Port {port}" in result.stdout
    assert "rest-server" in result.stdout


def test_port_still_closing_from_the_previous_run_is_waited_for(tmp_path: Path) -> None:
    result, calls = _run_demo(tmp_path, busy_port=_API_PORT, busy_polls="2")

    assert result.returncode == 0, result.stdout + result.stderr
    assert calls[0].startswith("uv run python -m evertold.demo_seed")
    assert len([c for c in calls if c.startswith("start powershell")]) == 2


def test_api_window_listens_on_the_dev_api_port(tmp_path: Path) -> None:
    result, calls = _run_demo(tmp_path, busy_port=0)

    assert result.returncode == 0, result.stdout + result.stderr
    assert any(f"--port {_API_PORT}" in call for call in calls), calls


def test_stop_still_stops_the_demo_when_a_port_is_taken(tmp_path: Path) -> None:
    pid_file = tmp_path / ".demo" / "pids.json"

    result, calls = _run_demo(
        tmp_path,
        busy_port=_API_PORT,
        switches="-Stop",
        pids='{"api": 111, "web": 222}',
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert calls == ["taskkill /PID 111 /T /F", "taskkill /PID 222 /T /F"]
    assert not pid_file.exists()


def test_taken_port_with_no_readable_owner_still_names_the_process_id(tmp_path: Path) -> None:
    result, calls = _run_demo(tmp_path, busy_port=_API_PORT, owner_gone="1")

    assert result.returncode == 1, result.stdout + result.stderr
    assert calls == []
    assert "in use by another program (process 77)." in result.stdout
