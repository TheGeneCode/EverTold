"""Anti-drift guard for the `ops`/`slow` marker classification (docs/TEST-PERFORMANCE.md §T4).

This guards the *classification*, not any application code: a new subprocess-heavy test
module that nobody marks would land in `check-fast` and reintroduce both the cost and the
MSYS/xdist flake §T4 removed. Text/AST-based only, no subprocess — `tomllib` and `ast` are
stdlib, and the backend carries no YAML/TOML dependency and must not gain one.
"""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = BACKEND_ROOT / "tests"
PYPROJECT = BACKEND_ROOT / "pyproject.toml"

_OPS_MODULES = frozenset(
    {
        "test_demo_script.py",
        "test_nas_scripts_functional.py",
        "test_ops_compose.py",
        "test_ops_compose_ingress.py",
        "test_ops_deploy_scripts.py",
        "test_ops_restic_backup.py",
        "test_ops_litestream_status.py",
        "test_nas_checkpoint_script.py",
        "test_git_hooks.py",
        "test_prod_compose_args.py",
        "test_publish_rewrite.py",
        "test_transcriber_pc_script.py",
    }
)

# Modules that shell out but are deliberately NOT `ops`, each with the reason. Adding a
# module here is a decision, which is the point: the guard forces one.
_NOT_OPS_BY_DESIGN = {
    "test_privacy_scan.py": (
        "subject is scripts/privacy_scan.py, imported as Python; the only subprocess is native "
        "git (no bash/powershell/docker), fast enough for check-fast"
    ),
    "test_check_links.py": (
        "subject is scripts/check_links.py, imported as Python; the subprocess mentions are "
        "native git (init / ls-files) and a monkeypatched stub, fast enough for check-fast"
    ),
    "test_docs_structure.py": (
        "subject is the public docs; the only subprocess is native git ls-files, fast"
    ),
    "test_repo_policy_docs.py": (
        "subject is repo policy files; the only subprocess is native git ls-files, fast"
    ),
    "test_schemas_package.py": (
        "subject is Python (__all__, import cycles, OpenAPI), not an ops artefact"
    ),
    "test_checkpoint_cli.py": "subject is evertold.checkpoint, a Python CLI module",
    "test_justfile_quiet_wrapper.py": (
        "subject is the justfile's `_q` gate wrapper, whose exit status check-fast itself relies "
        "on, so check-fast must keep running it; ~1s per test"
    ),
}
_SUBPROCESS_THRESHOLD = 1


def _pyproject_pytest_options() -> dict:
    with PYPROJECT.open("rb") as fh:
        data = tomllib.load(fh)
    return data["tool"]["pytest"]["ini_options"]


def _module_pytestmark_source(path: Path) -> str | None:
    """The source text of a module-level `pytestmark` assignment, or None if there is none."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "pytestmark" for target in node.targets
        ):
            return ast.dump(node.value)
    return None


def test_markers_are_registered() -> None:
    markers = _pyproject_pytest_options()["markers"]
    names = {marker.split(":", 1)[0].strip() for marker in markers}
    assert "ops" in names, f"`ops` marker not registered: {markers}"
    assert "slow" in names, f"`slow` marker not registered: {markers}"


def test_marker_strictness_is_on() -> None:
    addopts = _pyproject_pytest_options()["addopts"]
    assert "--strict-markers" in addopts, f"--strict-markers missing from addopts: {addopts}"
    assert "--strict-config" in addopts, f"--strict-config missing from addopts: {addopts}"


def test_every_ops_module_carries_the_marker() -> None:
    for name in sorted(_OPS_MODULES):
        path = TESTS_DIR / name
        dump = _module_pytestmark_source(path)
        assert dump is not None, f"{name} has no module-level `pytestmark` assignment"
        assert "attr='ops'" in dump, (
            f"{name}'s `pytestmark` does not mention `pytest.mark.ops`: {dump}"
        )


def test_no_module_outside_the_ops_set_claims_the_marker() -> None:
    guard_name = Path(__file__).name
    offenders = []
    for path in sorted(TESTS_DIR.glob("*.py")):
        if path.name == guard_name or path.name in _OPS_MODULES:
            continue
        if "pytest.mark.ops" in path.read_text(encoding="utf-8"):
            offenders.append(path.name)
    assert not offenders, (
        f"modules outside `_OPS_MODULES` reference `pytest.mark.ops`: {offenders} — keep "
        "`_OPS_MODULES` the single list"
    )


def test_every_subprocess_module_is_classified() -> None:
    guard_name = Path(__file__).name
    classified = _OPS_MODULES | set(_NOT_OPS_BY_DESIGN)
    unclassified = []
    for path in sorted(TESTS_DIR.glob("test_*.py")):
        if path.name == guard_name or path.name in classified:
            continue
        occurrences = path.read_text(encoding="utf-8").count("subprocess.")
        if occurrences >= _SUBPROCESS_THRESHOLD:
            unclassified.append(path.name)
    assert not unclassified, (
        f"subprocess-heavy modules not classified: {unclassified} — mark them `ops` or add "
        "them to `_NOT_OPS_BY_DESIGN` with a reason"
    )


def test_exemption_reasons_are_non_empty_and_modules_exist() -> None:
    for name, reason in _NOT_OPS_BY_DESIGN.items():
        assert (TESTS_DIR / name).is_file(), f"{name} does not exist"
        assert reason, f"{name}'s exemption reason is empty"


def test_ops_module_list_is_not_vacuous() -> None:
    total_tests = 0
    for name in sorted(_OPS_MODULES):
        path = TESTS_DIR / name
        assert path.is_file(), f"{name} does not exist"
        total_tests += path.read_text(encoding="utf-8").count("def test_")
    assert total_tests >= 100, f"_OPS_MODULES only declare {total_tests} test functions"


def test_slow_label_is_applied_somewhere() -> None:
    guard_name = Path(__file__).name
    hits = [
        path.name
        for path in sorted(TESTS_DIR.glob("*.py"))
        if path.name != guard_name and "@pytest.mark.slow" in path.read_text(encoding="utf-8")
    ]
    assert hits, "no test module applies `@pytest.mark.slow` — the registered marker is dead config"
