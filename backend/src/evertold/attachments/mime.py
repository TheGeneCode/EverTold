"""What kinds of file this instance will accept, decided by looking at the bytes.

An allowlist, never a blocklist, and the *sniffed* type wins over the declared one. A browser
sends whatever `Content-Type` it likes on a multipart part; storing that string and later
echoing it back as a response header is how a text/html payload gets served from your own
origin. So the first bytes of the file decide, the declared value is consulted only where the
container format is genuinely ambiguous, and an unrecognised file is refused.

No SVG, deliberately: it is a document format that executes script, and nothing about
"attach a photo of your wedding" needs it.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from evertold.models import AttachmentKind

MAX_SNIFF_BYTES = 32


class UnsupportedMediaError(Exception):
    """The file is not a kind this instance stores. The message is shown to the person."""


@dataclass(frozen=True)
class MediaType:
    mime: str
    kind: AttachmentKind
    #: Extension used when naming a downloaded copy. Never used to build a stored path —
    #: blobs are named by their hash and carry no extension at all.
    extension: str


#: (offset, magic) -> MediaType, checked in order. Kept as a tuple of tuples rather than a
#: dict so the ordering is explicit: the ISO-BMFF entries below overlap and the first match
#: must be the more specific one.
_SIGNATURES: tuple[tuple[int, bytes, MediaType], ...] = (
    (0, b"\xff\xd8\xff", MediaType("image/jpeg", AttachmentKind.photo, "jpg")),
    (0, b"\x89PNG\r\n\x1a\n", MediaType("image/png", AttachmentKind.photo, "png")),
    (0, b"GIF87a", MediaType("image/gif", AttachmentKind.photo, "gif")),
    (0, b"GIF89a", MediaType("image/gif", AttachmentKind.photo, "gif")),
    (0, b"OggS", MediaType("audio/ogg", AttachmentKind.audio, "ogg")),
    (0, b"ID3", MediaType("audio/mpeg", AttachmentKind.audio, "mp3")),
    (0, b"\xff\xfb", MediaType("audio/mpeg", AttachmentKind.audio, "mp3")),
    (0, b"\xff\xf3", MediaType("audio/mpeg", AttachmentKind.audio, "mp3")),
    (0, b"\x1a\x45\xdf\xa3", MediaType("audio/webm", AttachmentKind.audio, "webm")),
)

#: `ftyp` brands at offset 4, for the two ISO-BMFF families a phone actually produces.
_FTYP_BRANDS: tuple[tuple[bytes, MediaType], ...] = (
    (b"heic", MediaType("image/heic", AttachmentKind.photo, "heic")),
    (b"heix", MediaType("image/heic", AttachmentKind.photo, "heic")),
    (b"heif", MediaType("image/heif", AttachmentKind.photo, "heif")),
    (b"mif1", MediaType("image/heif", AttachmentKind.photo, "heif")),
    (b"M4A ", MediaType("audio/mp4", AttachmentKind.audio, "m4a")),
    (b"mp42", MediaType("audio/mp4", AttachmentKind.audio, "m4a")),
    (b"isom", MediaType("audio/mp4", AttachmentKind.audio, "m4a")),
)

#: RIFF containers: the form type at offset 8 is what distinguishes them.
_RIFF_FORMS: tuple[tuple[bytes, MediaType], ...] = (
    (b"WEBP", MediaType("image/webp", AttachmentKind.photo, "webp")),
    (b"WAVE", MediaType("audio/wav", AttachmentKind.audio, "wav")),
)

#: Every type this instance can store, for the error message and for the export format doc.
SUPPORTED: tuple[MediaType, ...] = (
    tuple({media.mime: media for _, _, media in _SIGNATURES}.values())
    + tuple({media.mime: media for _, media in _FTYP_BRANDS}.values())
    + tuple({media.mime: media for _, media in _RIFF_FORMS}.values())
)


def sniff(head: bytes) -> MediaType:
    """The media type of a file from its first bytes, or `UnsupportedMediaError`.

    `head` must be at least `MAX_SNIFF_BYTES` long unless the whole file is shorter.
    """
    for offset, magic, media in _SIGNATURES:
        if head[offset : offset + len(magic)] == magic:
            return media

    if head[4:8] == b"ftyp":
        brand = head[8:12]
        for candidate, media in _FTYP_BRANDS:
            if brand == candidate:
                return media

    if head[0:4] == b"RIFF":
        form = head[8:12]
        for candidate, media in _RIFF_FORMS:
            if form == candidate:
                return media

    raise UnsupportedMediaError(
        "We can take photos and voice recordings, but not that kind of file."
    )


def media_for_mime(mime: str) -> MediaType | None:
    """The `MediaType` for a stored mime string. Used by the importer, which has a record
    rather than bytes, and by the download-filename builder."""
    for media in SUPPORTED:
        if media.mime == mime:
            return media
    return None


def sniff_stream(chunks: Iterable[bytes]) -> tuple[MediaType, Iterator[bytes]]:
    """Identify a stream from its first bytes without consuming it.

    Pulls only as many chunks as it takes to buffer `MAX_SNIFF_BYTES`, decides, and hands back
    a generator that re-yields the buffered head before the untouched remainder. An
    unsupported file therefore raises before the rest of it is ever read off the socket or
    written anywhere — which is the whole point: refusing a 30 MiB payload should not first
    cost 30 MiB of disk.

    An empty stream sniffs as unsupported rather than reaching `blobs.put_stream`'s "that file
    is empty"; both are a refusal the person sees, and this one happens without touching disk.

    Shared by upload and import (`importer/apply.py`), so both decide a stored type the same way.
    """
    source = iter(chunks)
    head = bytearray()
    for chunk in source:
        head.extend(chunk)
        if len(head) >= MAX_SNIFF_BYTES:
            break
    media = sniff(bytes(head))

    def restream() -> Iterator[bytes]:
        yield bytes(head)
        yield from source

    return media, restream()
