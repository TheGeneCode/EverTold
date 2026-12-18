"""Pure file reads: the public-repo policy documents exist and keep their key properties."""

import re
import subprocess
from pathlib import Path

import evertold

REPO_ROOT = Path(__file__).resolve().parents[2]

POLICY_FILES = [
    "SECURITY.md",
    "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
    "CHANGELOG.md",
    ".github/pull_request_template.md",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".github/ISSUE_TEMPLATE/feature_request.yml",
    ".github/ISSUE_TEMPLATE/config.yml",
]
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
OLD_RECORD = "ops/" + "SECURITY.md"  # split so this file never matches itself
# Plans that describe the rename itself, and historical records, legitimately name the old path.
HISTORICAL = ("plans/complete/", "docs/archive/", "plans/oss-must-haves/")


def _read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


def test_policy_files_exist() -> None:
    missing = [name for name in POLICY_FILES if not (REPO_ROOT / name).is_file()]
    assert missing == []


def test_policy_files_publish_no_email_address() -> None:
    found = {name: EMAIL.findall(_read(name)) for name in POLICY_FILES}
    assert {name: hits for name, hits in found.items() if hits} == {}


def test_security_policy_points_at_private_reporting() -> None:
    assert "/security/advisories/new" in _read("SECURITY.md")
    assert "/security/advisories/new" in _read(".github/ISSUE_TEMPLATE/config.yml")


def test_no_live_link_to_renamed_security_record() -> None:
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    offenders = []
    for name in tracked:
        path = REPO_ROOT / name
        if name.startswith(HISTORICAL) or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if OLD_RECORD in text:
            offenders.append(name)
    assert offenders == []
    assert (REPO_ROOT / "docs/ops/HARDENING.md").is_file()
    assert not (REPO_ROOT / "docs/ops" / "SECURITY.md").exists()


def test_code_of_conduct_is_covenant_2_1_with_contact_filled() -> None:
    text = _read("CODE_OF_CONDUCT.md")
    assert "version 2.1" in text
    assert "[INSERT" not in text


def test_changelog_has_current_version() -> None:
    text = _read("CHANGELOG.md")
    assert "## [Unreleased]" in text
    assert f"## [{evertold.__version__}]" in text
