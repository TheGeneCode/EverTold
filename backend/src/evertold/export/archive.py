"""The deterministic zip writer.

`ZipFile.writestr(name, data)` stamps the current clock into each local header, so two exports
of identical data would differ in bytes for no reason a family could understand. Every member
therefore carries an explicit `ZipInfo` with a fixed timestamp and mode, members are written in
one fixed order, and the archive carries no comment.

Media members (attachment blobs) are stored, not deflated. Photographs and audio arrive
already compressed, so deflating them burns NAS CPU on every export and saves essentially
nothing. `ZIP_STORED` also keeps their bytes free of any dependence on the zlib build: for
text `compresslevel=6` pins the deflate output, but stored members need no such pin, so the
bulk of a media-heavy archive is byte-identical across interpreters by construction.
"""

import shutil
import zipfile
from pathlib import Path

from evertold.attachments.blobs import CHUNK_BYTES

#: The DOS epoch. Any fixed value works; 1980-01-01 is the lowest a zip can express, so no
#: tool renders it as a plausible-but-wrong real date.
FIXED_DATE_TIME = (1980, 1, 1, 0, 0, 0)
_UNIX_MODE_644 = 0o644 << 16
_CREATE_SYSTEM_UNIX = 3


def write_archive(
    target: Path,
    members: list[tuple[str, bytes]],
    media: list[tuple[str, Path]] | None = None,
) -> Path:
    """Write `members` (name, bytes) then `media` (name, source path) to `target`.

    Text members keep the given order; media members are sorted by name here, so ordering is a
    property of this writer rather than of whatever dict or set the caller gathered them from.

    `compresslevel=6` is pinned explicitly: the default has changed between CPython releases,
    and an unpinned level makes byte-identity depend on the interpreter build.

    Media is copied in `CHUNK_BYTES` pieces straight from disk — a single attachment can be
    tens of megabytes, and a family archive holds hundreds, so nothing is ever read whole
    into memory.
    """
    # `allowZip64` defaults to True and must stay that way: the text-only format could never
    # approach the classic 4 GB / 65535-entry ceilings, but an archive carrying a few hundred
    # photographs reaches them easily.
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name, payload in members:
            info = zipfile.ZipInfo(filename=name, date_time=FIXED_DATE_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = _UNIX_MODE_644
            info.create_system = _CREATE_SYSTEM_UNIX
            zf.writestr(info, payload)
        for name, source in sorted(media or [], key=lambda item: item[0]):
            info = zipfile.ZipInfo(filename=name, date_time=FIXED_DATE_TIME)
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = _UNIX_MODE_644
            info.create_system = _CREATE_SYSTEM_UNIX
            with zf.open(info, "w") as dest, source.open("rb") as src:
                shutil.copyfileobj(src, dest, length=CHUNK_BYTES)
    return target
