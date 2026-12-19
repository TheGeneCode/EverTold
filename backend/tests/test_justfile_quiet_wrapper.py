"""Behaviour of the justfile's `_q` output wrapper, run through the real `just` binary.

`_q` prefixes every gate command (`lint-api`, `lint-web`, `test-*`), so its exit status *is* the
gate's exit status locally and in CI. It used to expand to `run() {…}; run`, and in
`{{_q}} A && {{_q}} B` the second expansion's `;` split the `&&` list, so a failing `A` (ruff,
Prettier) was ignored whenever `B` passed. A regex over the justfile cannot see that; only running
the expansion in a shell can. So these tests copy the *real* `_q` definition (and the shell
setting) into a throwaway justfile and run recipes against it.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
JUSTFILE = REPO_ROOT / "justfile"

pytestmark = pytest.mark.skipif(shutil.which("just") is None, reason="just is not installed")

_FAIL = "sh -c 'echo first-failed; exit 3'"
_PASS = "echo first-passed"
_SECOND = "echo second-ran"
_SECOND_FAILS = "sh -c 'echo second-failed; exit 4'"


def _real_definitions() -> str:
    """The justfile's `windows-shell` setting, `unexport PSModulePath` and `_q`, verbatim."""
    text = JUSTFILE.read_text(encoding="utf-8")
    shell = re.search(r"^set windows-shell := .*$", text, re.MULTILINE)
    unexport = re.search(r"^unexport PSModulePath$", text, re.MULTILINE)
    wrapper = re.search(r"^_q := .*$", text, re.MULTILINE)
    assert shell, "justfile no longer sets windows-shell; update this test's harness"
    assert unexport, "justfile no longer unexports PSModulePath; see its comment for why it must"
    assert wrapper, "justfile no longer defines `_q`; update this test's harness"
    return f"{shell.group(0)}\n{unexport.group(0)}\n{wrapper.group(0)}\n"


def _run_recipe(
    tmp_path: Path, body: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    justfile = tmp_path / "justfile"
    justfile.write_text(f"{_real_definitions()}\nr:\n    @{body}\n", encoding="utf-8", newline="\n")
    return subprocess.run(  # noqa: S603
        ["just", "--justfile", str(justfile), "--working-directory", str(tmp_path), "r"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        env=env,
    )


def test_recipes_never_pass_an_inherited_psmodulepath_to_their_commands(tmp_path: Path) -> None:
    # A pwsh 7 terminal's PSModulePath makes the Windows PowerShell 5.1 that recipes launch
    # load pwsh 7's Microsoft.PowerShell.Utility, which has no Get-FileHash (nas-checkpoint
    # push/pull). conftest.py's pytest_configure strips it from this process, so set it here.
    env = {**os.environ, "PSModulePath": "C:/pwsh7-modules-first"}
    result = _run_recipe(tmp_path, """echo "[${PSModulePath-unset}]" """, env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[unset]"


@pytest.mark.parametrize(
    ("first", "second", "expect_ok"),
    [
        pytest.param(_FAIL, _SECOND, False, id="first-fails"),
        pytest.param(_PASS, _SECOND_FAILS, False, id="second-fails"),
        pytest.param(_PASS, _SECOND, True, id="both-pass"),
    ],
)
def test_chained_wrapper_fails_the_recipe_when_any_command_fails(
    tmp_path: Path, first: str, second: str, *, expect_ok: bool
) -> None:
    result = _run_recipe(tmp_path, f"{{{{_q}}}} {first} && {{{{_q}}}} {second}")
    assert (result.returncode == 0) is expect_ok, result.stdout + result.stderr


def test_a_failing_first_command_short_circuits_and_shows_its_output(tmp_path: Path) -> None:
    result = _run_recipe(tmp_path, f"{{{{_q}}}} {_FAIL} && {{{{_q}}}} {_SECOND}")
    assert result.returncode != 0
    assert "first-failed" in result.stdout
    assert "second-ran" not in result.stdout, "the command after a failing `&&` still ran"


def test_passing_command_prints_only_its_last_three_lines(tmp_path: Path) -> None:
    result = _run_recipe(tmp_path, r"{{_q}} printf 'a\nb\nc\nd\n'")
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["b", "c", "d"]


def test_argument_containing_spaces_stays_one_argument(tmp_path: Path) -> None:
    # Mirrors `-m "not ops"` in test-api-fast: "$@" must not re-split quoted arguments.
    result = _run_recipe(tmp_path, r"""{{_q}} printf '%s|' "not ops" -x""")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "not ops|-x|"


def test_failing_command_prints_everything_and_keeps_its_exit_code(tmp_path: Path) -> None:
    result = _run_recipe(tmp_path, r"""{{_q}} sh -c 'printf "a\nb\nc\nd\n"; exit 7'""")
    assert result.returncode == 7, result.stdout + result.stderr
    assert result.stdout.split() == ["a", "b", "c", "d"]
