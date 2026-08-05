"""The deterministic zip writer.

`ZipFile.writestr(name, data)` stamps the current clock into each local header, so two exports
of identical data would differ in bytes for no reason a family could understand. Every member
therefore carries an explicit `ZipInfo` with a fixed timestamp and mode, members are written in
one fixed order, and the archive carries no comment.
"""

import zipfile
from pathlib import Path

#: The DOS epoch. Any fixed value works; 1980-01-01 is the lowest a zip can express, so no
#: tool renders it as a plausible-but-wrong real date.
FIXED_DATE_TIME = (1980, 1, 1, 0, 0, 0)
_UNIX_MODE_644 = 0o644 << 16
_CREATE_SYSTEM_UNIX = 3


def write_archive(target: Path, members: list[tuple[str, bytes]]) -> Path:
    """Write `members` (name, bytes) to `target` in the given order, deterministically.

    `compresslevel=6` is pinned explicitly: the default has changed between CPython releases,
    and an unpinned level makes byte-identity depend on the interpreter build.
    """
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name, payload in members:
            info = zipfile.ZipInfo(filename=name, date_time=FIXED_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = _UNIX_MODE_644
            info.create_system = _CREATE_SYSTEM_UNIX
            zf.writestr(info, payload)
    return target
