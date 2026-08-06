"""Golden-file comparison for rendered output (currently: mail templates)."""

import difflib
import os
from pathlib import Path

_SNAPSHOT_DIR = Path(__file__).parent / "snapshots" / "mail"


def assert_snapshot(name: str, actual: str) -> None:
    """Compare against tests/snapshots/mail/<name>; write it on first run when
    EVERTOLD_UPDATE_SNAPSHOTS=1, otherwise fail with a diff."""
    path = _SNAPSHOT_DIR / name
    if os.environ.get("EVERTOLD_UPDATE_SNAPSHOTS") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(actual, encoding="utf-8")
        return
    if not path.exists():
        raise AssertionError(
            f"No snapshot at {path}; run with EVERTOLD_UPDATE_SNAPSHOTS=1 to create it."
        )
    expected = path.read_text(encoding="utf-8")
    if actual != expected:
        diff = "\n".join(
            difflib.unified_diff(
                expected.splitlines(),
                actual.splitlines(),
                fromfile="expected",
                tofile="actual",
                lineterm="",
            )
        )
        raise AssertionError(f"{name} does not match snapshot:\n{diff}")
