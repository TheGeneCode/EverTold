"""Functional tests for the tracked git hooks in `.githooks/` and `scripts/format-staged.sh`.

Each commit test runs in a throwaway repo with the hooks copied in and `core.hooksPath` set, so
the real repo's index and history are never touched. Only `notes.txt` is ever staged, so the
formatter stage is a no-op and `just` is not needed. Denylist values are fictional.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.ops

REPO_ROOT = Path(__file__).resolve().parents[2]
_BASH = shutil.which("bash")
_GIT = shutil.which("git")
_UV = shutil.which("uv")
_GITLEAKS = shutil.which("gitleaks")

if not (_BASH and _GIT):
    pytest.skip("bash and git are required", allow_module_level=True)

_FICTIONAL = "zz-private-sibling"
_needs_uv = pytest.mark.skipif(_UV is None, reason="uv not available")


def _run(
    args: list[str], cwd: Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args, cwd=cwd, env=env, capture_output=True, text=True, timeout=120, check=False
    )


def _path_without_gitleaks() -> str:
    """PATH holding only git's, bash's and uv's directories, so gitleaks cannot be found."""
    dirs = {str(Path(p).parent) for p in (_GIT, _BASH, _UV) if p}
    path = os.pathsep.join(sorted(dirs))
    if shutil.which("gitleaks", path=path):
        pytest.skip("gitleaks shares a directory with git/bash/uv; cannot hide it via PATH")
    return path


@pytest.fixture
def hook_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["git", "init", "-q", "-b", "main"],
        ["git", "config", "user.name", "Test"],
        ["git", "config", "user.email", "test@example.test"],
        ["git", "config", "commit.gpgsign", "false"],
    ):
        _run(cmd, repo)
    shutil.copytree(REPO_ROOT / ".githooks", repo / ".githooks")
    (repo / "scripts").mkdir()
    for name in ("format-staged.sh", "privacy_scan.py"):
        shutil.copy(REPO_ROOT / "scripts" / name, repo / "scripts" / name)
    shutil.copy(REPO_ROOT / ".gitleaks.toml", repo / ".gitleaks.toml")
    _run(["git", "config", "core.hooksPath", ".githooks"], repo)
    return repo


def _commit(repo: Path, content: str, message: str = "add notes", *, path: str | None = None):
    (repo / "notes.txt").write_text(content, encoding="utf-8")
    _run(["git", "add", "notes.txt"], repo)
    env = {**os.environ, "PATH": path} if path is not None else None
    return _run(["git", "commit", "-q", "-m", message], repo, env)


def _commit_count(repo: Path) -> int:
    result = _run(["git", "rev-list", "--count", "--all"], repo)
    return int(result.stdout.strip() or 0)


@pytest.mark.parametrize(
    "rel", [".githooks/pre-commit", ".githooks/commit-msg", "scripts/format-staged.sh"]
)
def test_hooks_parse(rel: str) -> None:
    assert _BASH is not None
    assert _run([_BASH, "-n", rel], REPO_ROOT).returncode == 0


def test_hooks_are_executable_in_the_index() -> None:
    result = _run(["git", "ls-files", "-s", ".githooks", "scripts/format-staged.sh"], REPO_ROOT)
    modes = [line.split()[0] for line in result.stdout.splitlines()]
    assert modes, "no hook files tracked"
    assert set(modes) == {"100755"}


def test_install_hooks_sets_core_hooks_path() -> None:
    text = (REPO_ROOT / "justfile").read_text(encoding="utf-8")
    body = text.split("\ninstall-hooks:\n", 1)[1].split("\n\n", 1)[0]
    assert "git config core.hooksPath .githooks" in body
    assert ".git/hooks" not in body


def test_ci_secrets_job_pins_gitleaks_by_checksum() -> None:
    text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "GITLEAKS_SHA256: '" in text
    assert "sha256sum -c" in text


def test_commit_passes_without_gitleaks_with_warning(hook_repo: Path) -> None:
    result = _commit(hook_repo, "hello\n", path=_path_without_gitleaks())
    assert result.returncode == 0, result.stderr
    assert "gitleaks not installed" in result.stderr


def test_commit_without_denylist_is_silent_noop(hook_repo: Path) -> None:
    result = _commit(hook_repo, "hello\n", path=_path_without_gitleaks())
    assert result.returncode == 0, result.stderr
    assert "privacy-scan" not in result.stdout + result.stderr


@_needs_uv
def test_staged_denylisted_string_blocks_commit_masked(hook_repo: Path) -> None:
    (hook_repo / ".publish-denylist").write_text(_FICTIONAL + "\n", encoding="utf-8")
    result = _commit(hook_repo, f"see {_FICTIONAL} here\n", path=_path_without_gitleaks())
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "z***" in output
    assert _FICTIONAL not in output
    assert _commit_count(hook_repo) == 0


@_needs_uv
def test_commit_message_denylisted_string_blocked(hook_repo: Path) -> None:
    (hook_repo / ".publish-denylist").write_text(_FICTIONAL + "\n", encoding="utf-8")
    result = _commit(
        hook_repo, "clean\n", message=f"mentions {_FICTIONAL}", path=_path_without_gitleaks()
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "commit-msg" in output
    assert _FICTIONAL not in output
    assert _commit_count(hook_repo) == 0


@pytest.mark.skipif(_GITLEAKS is None, reason="gitleaks not available")
def test_gitleaks_blocks_staged_secret(hook_repo: Path) -> None:
    fake_key = "AKIA" + "ABCDEFGHIJKLMNOP"  # built at runtime: no secret-shaped literal in source
    result = _commit(hook_repo, f"aws_access_key_id = {fake_key}\n")
    assert result.returncode != 0
    assert "possible secret staged" in result.stdout + result.stderr
    assert fake_key not in result.stdout + result.stderr
    assert _commit_count(hook_repo) == 0
