"""Integration tests for scripts/publish_rewrite.sh (release phase 6 history rewrite).

Drives the real script against a throwaway fixture repo. Needs git-filter-repo and uv, so it
skips in CI and runs on the maintainer's box via `just test-api-ops`. Fixture values are
fictional (`198.51.100.7`, `person@private.invalid`, `zz-private-sibling`).
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
from script_support import BASH, commit, git, init_repo

pytestmark = pytest.mark.ops

_FILTER_REPO = subprocess.run(["git", "filter-repo", "--version"], capture_output=True).returncode
if _FILTER_REPO != 0 or not shutil.which("uv"):
    pytest.skip("git-filter-repo and uv are required", allow_module_level=True)

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "publish_rewrite.sh"
IP = "198.51.100.7"
EMAIL = "person@private.invalid"
NOREPLY = "1+Fixture@users.noreply.github.com"
SIBLING = "zz-private-sibling"


@pytest.fixture
def source_repo(tmp_path: Path) -> Path:
    src = init_repo(tmp_path / "src")
    git(src, "config", "user.email", NOREPLY)
    private = {"GIT_AUTHOR_EMAIL": EMAIL, "GIT_COMMITTER_EMAIL": EMAIL}
    commit(
        src,
        {".gitignore": ".publish-*\n", "notes.txt": f"host {IP}\n", "jar": "cookie"},
        f"add notes from {IP}",
        env=private,
    )
    commit(src, {"notes.txt": "host redacted\n", "jar": None}, "tidy notes")
    commit(src, {"README.md": "# fixture\n"}, "add readme")
    (src / ".publish-denylist").write_text(f"{IP}\n{EMAIL}==>{NOREPLY}\n")
    (src / ".publish-mailmap").write_text(f"Fixture <{NOREPLY}> <{EMAIL}>\n")
    return src


def run_script(src: Path, scratch: Path) -> subprocess.CompletedProcess[str]:
    bin_dir = src.parent / "bin"
    bin_dir.mkdir(exist_ok=True)
    stub = bin_dir / "gitleaks"
    stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="\n")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(
        [BASH, str(SCRIPT), str(scratch)],
        cwd=src,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _log(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "log", "--all", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _head(repo: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def test_rewrite_scrubs_history_and_keeps_head_tree(source_repo: Path, tmp_path: Path) -> None:
    before = _head(source_repo)
    scratch = tmp_path / "scratch"
    result = run_script(source_repo, scratch)
    assert result.returncode == 0, result.stdout + result.stderr
    for name in ("PASS tree", "PASS privacy-scan", "PASS idents"):
        assert name in result.stdout
    clone = scratch / "evertold"
    scrubbed = _log(clone, "-p", "--format=%B%n%ae%n%ce")
    assert IP not in scrubbed and EMAIL not in scrubbed
    assert "jar" not in _log(clone, "--name-only", "--format=")
    assert _head(source_repo) == before
    assert EMAIL in _log(source_repo, "--format=%ae")


def test_residual_path_hit_fails_without_printing_value(source_repo: Path, tmp_path: Path) -> None:
    commit(source_repo, {f"{SIBLING}.md": "x\n"}, "add file")
    commit(source_repo, {f"{SIBLING}.md": None}, "remove file")
    with (source_repo / ".publish-denylist").open("a", encoding="utf-8") as fh:
        fh.write(f"{SIBLING}\n")
    result = run_script(source_repo, tmp_path / "scratch")
    assert result.returncode == 1
    assert "FAIL privacy-scan" in result.stdout
    assert SIBLING not in result.stdout + result.stderr


def test_missing_mailmap_exits_2_and_creates_nothing(source_repo: Path, tmp_path: Path) -> None:
    (source_repo / ".publish-mailmap").unlink()
    scratch = tmp_path / "scratch"
    assert run_script(source_repo, scratch).returncode == 2
    assert not scratch.exists()


def test_refuses_to_delete_unmarked_scratch_dir(source_repo: Path, tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    (scratch / "keep.txt").write_text("keep", encoding="utf-8")
    assert run_script(source_repo, scratch).returncode == 2
    assert (scratch / "keep.txt").exists()


def test_rerun_replaces_its_own_scratch_dir(source_repo: Path, tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    assert run_script(source_repo, scratch).returncode == 0
    assert run_script(source_repo, scratch).returncode == 0
