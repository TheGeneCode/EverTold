"""Shared helpers for tests that drive bash scripts or build throwaway git repos."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


def resolve_bash() -> str:
    """Find a real MSYS/git-bash executable, not Windows' `System32\\bash.exe` (the WSL
    launcher stub). See test_nas_scripts_functional's docstring for why."""
    for guess in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
        if Path(guess).exists():
            return guess
    found = shutil.which("bash")
    if found and "system32" not in found.lower():
        return found
    return found or "bash"


BASH: str = resolve_bash()


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        env={**os.environ, **(env or {})},
    )


def commit(
    repo: Path,
    files: dict[str, str | None],
    message: str,
    env: dict[str, str] | None = None,
) -> None:
    """Write `files` (a `None` value deletes that path) and commit them."""
    for name, body in files.items():
        target = repo / name
        if body is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message, env=env)


def init_repo(path: Path) -> Path:
    path.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    git(path, "config", "user.name", "Fixture")
    git(path, "config", "user.email", "fixture@example.test")
    git(path, "config", "commit.gpgsign", "false")
    return path
