"""Execution-based tests for `scripts/transcriber-pc.ps1`, the PC Transcriber installer.

The script runs for real in Windows PowerShell with `LOCALAPPDATA` in a scratch directory.
PowerShell functions win over programs and cmdlets, so every tool that would change the PC
(`uv`, `schtasks.exe`, `Register-ScheduledTask`, the process cmdlets) is a fake that appends
to one call log. The harness refuses to start the script unless each fake is in place, so
no test can reach the real Task Scheduler.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "transcriber-pc.ps1"

_HAS_POWERSHELL = shutil.which("powershell") is not None
pytestmark = [
    pytest.mark.ops,
    pytest.mark.skipif(not _HAS_POWERSHELL, reason="powershell not available in this environment"),
]

# The `ScheduledTasks` module is imported first: its commands are functions too, and a later
# auto-import would replace a fake of the same name with the real one.
_FAKES_PS1 = r"""
Import-Module ScheduledTasks

function Add-Call([string]$line) { Add-Content -LiteralPath $env:FAKE_LOG -Value $line }
function Get-Flag([string]$name) { Join-Path $env:FAKE_STATE $name }
function Test-Flag([string]$name) { Microsoft.PowerShell.Management\Test-Path (Get-Flag $name) }
function Set-Flag([string]$name) { Set-Content -LiteralPath (Get-Flag $name) -Value 1 }
function Clear-Flag([string]$name) {
    if (Test-Flag $name) { Microsoft.PowerShell.Management\Remove-Item (Get-Flag $name) }
}

function uv {
    Add-Call "uv $args"
    if ($env:FAKE_UV_EXIT) { $global:LASTEXITCODE = [int]$env:FAKE_UV_EXIT; return }
    if ($env:FAKE_UV_NO_PROGRAM) { $global:LASTEXITCODE = 0; return }
    $bin = Join-Path $env:UV_PROJECT_ENVIRONMENT 'Scripts'
    New-Item -ItemType Directory -Force -Path $bin | Out-Null
    Set-Content -LiteralPath (Join-Path $bin 'evertold-transcriber.cmd') -Encoding Ascii -Value @(
        '@echo off'
        'echo tool %*>>"%FAKE_LOG%"'
        'if "%1"=="setup" exit /b %FAKE_SETUP_EXIT%'
        'if "%1"=="check" exit /b %FAKE_CHECK_EXIT%'
        'exit /b 0'
    )
    $global:LASTEXITCODE = 0
}

function git { Add-Call "git $args"; $global:LASTEXITCODE = 0 }

function schtasks.exe {
    Add-Call "schtasks $args"
    $code = 0
    switch ($args[0]) {
        '/Query' { if (-not (Test-Flag 'task')) { $code = 1 } }
        '/Run' { if (-not $env:FAKE_RUN_DEAD) { Set-Flag 'running' } }
        '/End' { Clear-Flag 'running' }
        '/Delete' { Clear-Flag 'task' }
    }
    $global:LASTEXITCODE = $code
}

function Register-ScheduledTask {
    param($TaskName, $Action, $Trigger, $Principal, $Settings, $Description, [switch]$Force)
    Add-Call (
        "register $TaskName execute=$($Action.Execute) arguments=[$($Action.Arguments)] " +
        "directory=$($Action.WorkingDirectory) limit=$($Settings.ExecutionTimeLimit) " +
        "batteryblock=$($Settings.DisallowStartIfOnBatteries) level=$($Principal.RunLevel)"
    )
    Set-Flag 'task'
    $global:LASTEXITCODE = 0
}

function Get-Process {
    if (Test-Flag 'running') {
        $exe = 'evertold-transcriber\env\Scripts\evertold-transcriberw.exe'
        [pscustomobject]@{ Id = 4242; Path = (Join-Path $env:LOCALAPPDATA $exe) }
    }
}

function Stop-Process { Add-Call "stop-process"; Clear-Flag 'running' }

function Start-Sleep { }

function Test-Path {
    param(
        [Parameter(Position = 0)][string]$Path,
        [string]$LiteralPath,
        [string]$PathType
    )
    if ("$Path$LiteralPath" -like '*nvml.dll') { return (-not $env:FAKE_NO_DRIVER) }
    Microsoft.PowerShell.Management\Test-Path @PSBoundParameters
}

if ($env:FAKE_NO_UV) {
    function Get-Command {
        param([Parameter(Position = 0)][string]$Name, $CommandType)
        if ($Name -eq 'uv') { return }
        Microsoft.PowerShell.Core\Get-Command @PSBoundParameters
    }
}

$faked = 'uv', 'git', 'schtasks.exe', 'Register-ScheduledTask', 'Get-Process',
    'Stop-Process', 'Start-Sleep', 'Test-Path'
foreach ($name in $faked) {
    $found = @(Microsoft.PowerShell.Core\Get-Command $name)[0]
    if ($found.CommandType -ne 'Function' -or $found.ModuleName) {
        # Not `exit`: in a dot-sourced file that leaves only this file, and the script still runs.
        [Console]::Out.WriteLine("harness: $name is not faked")
        [Environment]::Exit(97)
    }
}
"""


class _Pc:
    """One fake PC: a state directory, a call log and the environment the fakes read."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.state_dir = root / "evertold-transcriber"
        self.log = root / "calls.log"
        self.fakes = root / "fakes.ps1"
        self.fakes.write_text(_FAKES_PS1, encoding="ascii")
        self.env: dict[str, str] = {}

    def flag(self, name: str) -> None:
        (self.root / name).write_text("1", encoding="ascii")

    def install(self) -> None:
        """Lay down what a successful earlier run leaves behind."""
        bin_dir = self.state_dir / "env" / "Scripts"
        bin_dir.mkdir(parents=True)
        tool = '@echo off\necho tool %*>>"%FAKE_LOG%"\n'
        tool += 'if "%1"=="check" exit /b %FAKE_CHECK_EXIT%\nexit /b 0\n'
        (bin_dir / "evertold-transcriber.cmd").write_text(tool, encoding="ascii", newline="\r\n")
        self.flag("task")

    def run(self, switches: str = "") -> subprocess.CompletedProcess[str]:
        command = f". '{self.fakes}'; & '{_SCRIPT}' {switches}; exit $LASTEXITCODE"
        env = {
            **os.environ,
            "LOCALAPPDATA": str(self.root),
            "FAKE_STATE": str(self.root),
            "FAKE_LOG": str(self.log),
            "FAKE_SETUP_EXIT": "0",
            "FAKE_CHECK_EXIT": "0",
            **self.env,
        }
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        assert result.returncode != 97, result.stdout
        return result

    def calls(self) -> list[str]:
        if not self.log.exists():
            return []
        return [line.strip() for line in self.log.read_text(errors="replace").splitlines()]


@pytest.fixture
def pc(tmp_path: Path) -> _Pc:
    return _Pc(tmp_path)


def _index(calls: list[str], prefix: str) -> int:
    for position, call in enumerate(calls):
        if call.startswith(prefix):
            return position
    raise AssertionError(f"no call starting {prefix!r} in {calls}")


def _made(calls: list[str], prefix: str) -> bool:
    return any(call.startswith(prefix) for call in calls)


def _output(result: subprocess.CompletedProcess[str]) -> str:
    """All output with whitespace removed: PowerShell wraps error text mid-word."""
    return re.sub(r"\s+", "", result.stdout + result.stderr)


def test_missing_fake_ends_the_process_before_the_script(
    pc: _Pc, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The target is a harmless probe: if the guard fails, the real script must not run."""
    ran = tmp_path / "probe-ran"
    probe = tmp_path / "probe.ps1"
    probe.write_text(f"Set-Content -LiteralPath '{ran}' -Value 1", encoding="ascii")
    monkeypatch.setitem(globals(), "_SCRIPT", probe)
    fakes = _FAKES_PS1.replace("function Stop-Process {", "function Not-Faked {")
    assert fakes != _FAKES_PS1
    pc.fakes.write_text(fakes, encoding="ascii")

    with pytest.raises(AssertionError, match="harness: Stop-Process is not faked"):
        pc.run()

    assert not ran.exists()


def test_first_install_order(pc: _Pc) -> None:
    result = pc.run()

    assert result.returncode == 0, result.stdout + result.stderr
    calls = pc.calls()
    order = [
        _index(calls, "uv sync"),
        _index(calls, "tool setup --if-needed"),
        _index(calls, "register EvertoldTranscriber"),
        _index(calls, "schtasks /Run"),
    ]
    assert order == sorted(order), calls


def test_update_stops_before_replacing(pc: _Pc) -> None:
    pc.install()
    pc.flag("running")

    result = pc.run()

    assert result.returncode == 0, result.stdout + result.stderr
    calls = pc.calls()
    assert _index(calls, "schtasks /End") < _index(calls, "uv sync")
    assert [c for c in calls if c.startswith("schtasks")][-1].startswith("schtasks /Run")


def test_uv_flags(pc: _Pc) -> None:
    pc.run()

    sync = pc.calls()[_index(pc.calls(), "uv sync")]
    for flag in (
        "--locked",
        "--no-dev",
        "--no-editable",
        "--extra engine",
        "--extra cuda",
        "--reinstall-package evertold-transcriber",
        "--managed-python",
        "--python 3.13",
    ):
        assert flag in sync


def test_failed_setup_registers_nothing(pc: _Pc) -> None:
    pc.env["FAKE_SETUP_EXIT"] = "1"

    result = pc.run()

    assert result.returncode != 0
    calls = pc.calls()
    assert _made(calls, "tool setup")
    assert not _made(calls, "register")
    assert not _made(calls, "schtasks /Run")
    assert "-Uninstall" in _output(result)


def test_no_nvidia_driver_downloads_nothing(pc: _Pc) -> None:
    pc.install()
    pc.flag("running")
    pc.env["FAKE_NO_DRIVER"] = "1"

    result = pc.run()

    assert result.returncode != 0
    assert not _made(pc.calls(), "uv")
    assert not _made(pc.calls(), "schtasks /End")
    assert "TRANSCRIPTION.md" in _output(result)


@pytest.mark.parametrize(("switch", "expected"), [("-Uninstall", 0), ("-Status", 1)])
def test_uninstall_and_status_need_no_driver(pc: _Pc, switch: str, expected: int) -> None:
    pc.env["FAKE_NO_DRIVER"] = "1"

    result = pc.run(switch)

    assert result.returncode == expected, result.stdout + result.stderr
    assert "TRANSCRIPTION.md" not in _output(result)


def test_install_without_a_program_registers_nothing(pc: _Pc) -> None:
    pc.env["FAKE_UV_NO_PROGRAM"] = "1"

    result = pc.run()

    assert result.returncode != 0
    assert not _made(pc.calls(), "register")


def test_failed_update_starts_the_old_worker_again(pc: _Pc) -> None:
    pc.install()
    pc.flag("running")
    pc.env["FAKE_UV_EXIT"] = "1"

    result = pc.run()

    assert result.returncode != 0
    calls = pc.calls()
    assert _index(calls, "uv sync") < _index(calls, "schtasks /Run")
    assert not _made(calls, "register")


def test_setup_switch_asks_again(pc: _Pc) -> None:
    result = pc.run("-Setup")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "tool setup" in pc.calls()
    assert not _made(pc.calls(), "tool setup --if-needed")


def test_uninstall_removes_everything(pc: _Pc) -> None:
    pc.install()
    pc.flag("running")
    (pc.state_dir / "token.txt").write_text("secret", encoding="ascii")

    result = pc.run("-Uninstall")

    assert result.returncode == 0, result.stdout + result.stderr
    assert _made(pc.calls(), "schtasks /Delete /TN EvertoldTranscriber /F")
    assert not pc.state_dir.exists()


def test_uninstall_twice_is_fine(pc: _Pc) -> None:
    result = pc.run("-Uninstall")

    assert result.returncode == 0, result.stdout + result.stderr
    assert not _made(pc.calls(), "schtasks /Delete")


@pytest.mark.parametrize(
    ("running", "check_exit", "expected"),
    [(True, "0", 0), (False, "0", 1), (True, "1", 1)],
    ids=["running", "not-running", "check-fails"],
)
def test_status_exit_code(pc: _Pc, running: bool, check_exit: str, expected: int) -> None:
    pc.install()
    if running:
        pc.flag("running")
    pc.env["FAKE_CHECK_EXIT"] = check_exit

    result = pc.run("-Status")

    assert result.returncode == expected, result.stdout + result.stderr
    assert "tool check" in pc.calls()


def test_missing_uv_names_the_fix(pc: _Pc) -> None:
    pc.install()
    pc.flag("running")
    pc.env["FAKE_NO_UV"] = "1"

    result = pc.run()

    assert result.returncode != 0
    assert "wingetinstall" in _output(result)
    assert "astral-sh.uv" in _output(result)
    assert not _made(pc.calls(), "schtasks /End")


def test_task_definition_has_no_token(pc: _Pc) -> None:
    pc.run()

    register = pc.calls()[_index(pc.calls(), "register")]
    assert "arguments=[]" in register
    assert "limit=PT0S" in register
    assert "batteryblock=False" in register
    assert "level=Limited" in register
