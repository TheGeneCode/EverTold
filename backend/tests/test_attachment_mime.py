"""MIME type detection from file headers."""

import pytest

from evertold.attachments.mime import (
    AttachmentKind,
    UnsupportedMediaError,
    sniff,
    sniff_stream,
)


def test_sniff_recognises_each_supported_type() -> None:
    """Each supported format's magic bytes sniff correctly."""
    # JPEG
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    result = sniff(jpeg)
    assert result.mime == "image/jpeg"
    assert result.kind == AttachmentKind.photo

    # PNG
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
    result = sniff(png)
    assert result.mime == "image/png"
    assert result.kind == AttachmentKind.photo

    # GIF87a
    gif87 = b"GIF87a" + b"\x00" * 26
    result = sniff(gif87)
    assert result.mime == "image/gif"
    assert result.kind == AttachmentKind.photo

    # GIF89a
    gif89 = b"GIF89a" + b"\x00" * 26
    result = sniff(gif89)
    assert result.mime == "image/gif"
    assert result.kind == AttachmentKind.photo

    # OggS
    ogg = b"OggS" + b"\x00" * 28
    result = sniff(ogg)
    assert result.mime == "audio/ogg"
    assert result.kind == AttachmentKind.audio

    # MP3 ID3
    mp3_id3 = b"ID3" + b"\x00" * 29
    result = sniff(mp3_id3)
    assert result.mime == "audio/mpeg"
    assert result.kind == AttachmentKind.audio

    # MP3 0xFFxFB
    mp3_fffb = b"\xff\xfb" + b"\x00" * 30
    result = sniff(mp3_fffb)
    assert result.mime == "audio/mpeg"
    assert result.kind == AttachmentKind.audio

    # MP3 0xFFxF3
    mp3_fff3 = b"\xff\xf3" + b"\x00" * 30
    result = sniff(mp3_fff3)
    assert result.mime == "audio/mpeg"
    assert result.kind == AttachmentKind.audio

    # WebP via RIFF
    webp = b"RIFF" + b"\x00" * 4 + b"WEBP" + b"\x00" * 20
    result = sniff(webp)
    assert result.mime == "image/webp"
    assert result.kind == AttachmentKind.photo

    # HEIC via ftyp
    heic = b"\x00\x00\x00\x20ftyp" + b"heic" + b"\x00" * 16
    result = sniff(heic)
    assert result.mime == "image/heic"
    assert result.kind == AttachmentKind.photo

    # M4A via ftyp
    m4a = b"\x00\x00\x00\x20ftyp" + b"M4A " + b"\x00" * 16
    result = sniff(m4a)
    assert result.mime == "audio/mp4"
    assert result.kind == AttachmentKind.audio

    # WAV via RIFF
    wav = b"RIFF" + b"\x00" * 4 + b"WAVE" + b"\x00" * 20
    result = sniff(wav)
    assert result.mime == "audio/wav"
    assert result.kind == AttachmentKind.audio

    # WebM
    webm = b"\x1a\x45\xdf\xa3" + b"\x00" * 28
    result = sniff(webm)
    assert result.mime == "audio/webm"
    assert result.kind == AttachmentKind.audio


def test_sniff_refuses_html_declared_as_jpeg() -> None:
    """Sniff refuses HTML even if declared as JPEG."""
    html_head = b"<!DOCTYPE html>" + b"\x00" * 17
    with pytest.raises(UnsupportedMediaError):
        sniff(html_head)


def test_sniff_refuses_svg() -> None:
    """SVG is explicitly not supported."""
    svg = b"<svg xmlns=" + b"\x00" * 21
    with pytest.raises(UnsupportedMediaError):
        sniff(svg)


def test_sniff_refuses_short_file() -> None:
    """A file too short to contain any magic bytes is refused."""
    short = b"\xff"
    with pytest.raises(UnsupportedMediaError):
        sniff(short)


def test_sniff_stream_restreams_head() -> None:
    chunks = [b"\xff\xd8", b"\xff" + 40 * b"x", b"tail"]

    media, stream = sniff_stream(iter(chunks))

    assert media.mime == "image/jpeg"
    assert b"".join(stream) == b"".join(chunks)


def test_sniff_stream_empty_is_unsupported() -> None:
    with pytest.raises(UnsupportedMediaError):
        sniff_stream([])
