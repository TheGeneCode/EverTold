"""A small string persisted as its own file on the data volume, minted on first read.

Two things live this way — the install's identity (`instance.py`) and the unsubscribe HMAC
key (`mail/secret.py`) — and both need the same three careful behaviours: a double-checked
lock so concurrent first-callers settle on one value instead of racing, a write-then-replace
so a crash mid-write cannot leave a half-written value behind, and a length ceiling so a
corrupted or hand-edited file is re-minted rather than silently trusted.
"""

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile

logger = logging.getLogger(__name__)


class DataDirFile:
    """One named string file under the data directory.

    `label` appears in log lines. The value itself is never logged here — one of the two
    callers stores a secret. A caller that *wants* its value logged does it inside its own
    `mint` callable, which runs only for the thread that wins the mint.
    """

    def __init__(self, filename: str, *, max_len: int, label: str) -> None:
        self.filename = filename
        self.max_len = max_len
        self.label = label
        # Guards the mint-and-write below so concurrent first-callers settle on one value
        # instead of each minting their own and racing to have the last write win.
        self._mint_lock = threading.Lock()

    def path(self, data_dir: Path) -> Path:
        return data_dir / self.filename

    def _read_existing(self, path: Path) -> str:
        try:
            existing = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return ""
        return existing if len(existing) <= self.max_len else ""

    def read(self, data_dir: Path, mint: Callable[[], str]) -> str:
        """This file's value, created on first read.

        Not cached: `get_settings` is `lru_cache`d and the test suite repoints `data_dir`
        between tests, so a module-level cache would hand one test's value to the next.
        """
        path = self.path(data_dir)
        existing = self._read_existing(path)
        if existing:
            return existing

        with self._mint_lock:
            existing = self._read_existing(path)
            if existing:
                return existing
            if path.exists():
                logger.warning("Ignoring an unreadable %s; minting a new %s", path, self.label)
            minted = mint()
            path.parent.mkdir(parents=True, exist_ok=True)
            # Write-then-replace so a crash mid-write cannot leave a half-written value
            # behind. A unique-per-call tmp name (not a fixed `.tmp` suffix) so a concurrent
            # first-caller elsewhere never races this one on the same file: Windows denies
            # replace() over a file another thread still has open, unlike POSIX's
            # unconditionally-atomic rename.
            with NamedTemporaryFile(
                dir=path.parent, prefix=f"{path.name}.", suffix=".tmp", delete=False
            ) as f:
                tmp = Path(f.name)
                f.write(minted.encode("utf-8"))
            tmp.replace(path)
            return minted
