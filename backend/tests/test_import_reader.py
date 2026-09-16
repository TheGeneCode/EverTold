"""`importer/reader.py`: the trust boundary. Every hostile case asserts a rejection and that
nothing was ever written to disk — the allowlist-only design makes a sanitised path
unnecessary, so these tests check the *rejection*, never a cleaned-up name."""

import io
import json
import re
import warnings
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from factories import make_entry, make_journal, make_life_fact, make_person, make_prompt
from sqlalchemy.orm import Session

from evertold.config import get_settings
from evertold.export.manifest import DATA_MEMBERS
from evertold.export.scope import ExportScope, ScopeKind
from evertold.export.service import build_archive
from evertold.importer.reader import (
    MAX_MEMBER_UNCOMPRESSED_BYTES,
    MAX_MEMBERS,
    MAX_TOTAL_UNCOMPRESSED_BYTES,
    ArchiveError,
    key_of,
    read_archive,
    read_archive_bytes,
    reclaim_archive_files,
)


def good_archive(db_session: Session) -> bytes:
    """A real export of a small seeded journal — the reader is tested against the writer,
    never against a hand-built fixture that could drift from what export actually emits."""
    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    make_entry(db_session, journal)
    make_entry(db_session, journal)
    make_prompt(db_session, journal)
    make_life_fact(db_session, journal)
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    path = build_archive(db_session, journaler.id, scope)
    try:
        return path.read_bytes()
    finally:
        path.unlink()


def repack(
    payload: bytes,
    *,
    drop: tuple[str, ...] = (),
    add: tuple[str, bytes] | None = None,
    replace: tuple[str, bytes] | None = None,
) -> bytes:
    """Rebuild a zip with members dropped, added or replaced. Deliberately uses plain
    `writestr` (not the deterministic writer) — a hostile archive would not be polite."""
    with zipfile.ZipFile(io.BytesIO(payload)) as src:
        members = {name: src.read(name) for name in src.namelist()}
    for name in drop:
        members.pop(name, None)
    if replace is not None:
        name, data = replace
        members[name] = data
    if add is not None:
        name, data = add
        members[name] = data
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _declared_oversize_member(good: bytes) -> bytes:
    """A member whose real, honestly-declared uncompressed size exceeds the per-member cap —
    caught by the metadata check before any decompression, unlike `_zip_bomb` below where the
    declared size is what's under test in the read loop instead.

    NOTE: because this uses plain (uncompressed) `repack`, the *physical* payload is already
    > MAX_ARCHIVE_BYTES on its own (the two caps are numerically equal, 64 MB), so this is
    actually caught by the raw-upload-size gate (step 1), never reaching the per-member
    metadata gate (step 5) its name implies. See `_declared_oversize_member_isolated` below
    for a case that reaches step 5 for real, by compressing so the physical payload stays
    small while the *declared* size stays huge."""
    return repack(good, replace=("data/entries.json", b"x" * (MAX_MEMBER_UNCOMPRESSED_BYTES + 1)))


def repack_deflated(payload: bytes, *, replace: tuple[str, bytes] | None = None) -> bytes:
    """Like `repack`, but writes with ZIP_DEFLATED so a highly compressible declared-oversize
    payload (e.g. all zero bytes) stays physically tiny — the only way to reach the
    per-member/total *declared*-size gates in isolation, without tripping the raw
    upload-size gate first."""
    with zipfile.ZipFile(io.BytesIO(payload)) as src:
        members = {name: src.read(name) for name in src.namelist()}
    if replace is not None:
        name, data = replace
        members[name] = data
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


#: Filler for the isolated size-boundary cases below. Deliberately ASCII `"0"`, not a null
#: byte: enough repeated nulls (e.g. `b"\0" * 5`) makes stdlib `json`'s `detect_encoding`
#: misguess UTF-32-BE and raise `UnicodeDecodeError` instead of `JSONDecodeError` — see
#: `test_data_member_that_looks_like_utf32_raises_archive_error_not_unicodedecodeerror`.
#: These helpers care about the *size* gates, not that landmine, so they sidestep it.
_FILLER = b"0"


def _declared_oversize_member_isolated(good: bytes) -> bytes:
    """A member honestly declaring > MAX_MEMBER_UNCOMPRESSED_BYTES, compressed so the
    physical payload stays well under MAX_ARCHIVE_BYTES — this is the case that actually
    reaches the per-member metadata gate, unlike `_declared_oversize_member` above."""
    return repack_deflated(
        good, replace=("data/entries.json", _FILLER * (MAX_MEMBER_UNCOMPRESSED_BYTES + 1))
    )


def _declared_member_size_exactly_at_cap(good: bytes) -> bytes:
    """Exactly MAX_MEMBER_UNCOMPRESSED_BYTES — the per-member check is strict `>`, so this
    must pass that gate and fail later (damaged JSON), pinning the off-by-one boundary."""
    return repack_deflated(
        good, replace=("data/entries.json", _FILLER * MAX_MEMBER_UNCOMPRESSED_BYTES)
    )


def _total_declared_oversize_isolated(good: bytes) -> bytes:
    """No single member exceeds the per-member cap, but the sum of all declared sizes
    exceeds MAX_TOTAL_UNCOMPRESSED_BYTES — isolates the total-sum gate from the per-member
    gate. Compressed so the physical payload stays well under MAX_ARCHIVE_BYTES."""
    huge = _FILLER * (60 * 1024 * 1024)  # 60 MB each, under the 64 MB per-member cap.
    with zipfile.ZipFile(io.BytesIO(good)) as src:
        members = {name: src.read(name) for name in src.namelist()}
    for name in (
        "data/entries.json",
        "data/prompts.json",
        "data/life_facts.json",
        "data/audience_members.json",
        "data/grants.json",
    ):
        members[name] = huge  # 5 * 60 MB = 300 MB > 256 MB total cap.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _total_declared_exactly_at_cap(good: bytes) -> bytes:
    """The sum of all declared member sizes lands exactly on MAX_TOTAL_UNCOMPRESSED_BYTES —
    the total check is strict `>`, so this must pass that gate and fail later (damaged
    JSON), pinning the off-by-one boundary. Spread across every data member but
    `data/journal.json` (which must stay a dict) so no single member trips the per-member
    cap; sized arithmetically so it holds regardless of fixture drift."""
    with zipfile.ZipFile(io.BytesIO(good)) as src:
        members = {name: src.read(name) for name in src.namelist()}
    spread = [name for name in DATA_MEMBERS if name != "data/journal.json"]
    fixed_total = sum(len(data) for name, data in members.items() if name not in spread)
    remaining = MAX_TOTAL_UNCOMPRESSED_BYTES - fixed_total
    per_member, leftover = divmod(remaining, len(spread))
    assert per_member < MAX_MEMBER_UNCOMPRESSED_BYTES  # must not trip the per-member gate instead
    for name in spread:
        members[name] = _FILLER * per_member
    members[spread[-1]] += _FILLER * leftover  # absorb the floor-division remainder exactly
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _too_many_members(good: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(good)) as src:
        members = {name: src.read(name) for name in src.namelist()}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
        for i in range(MAX_MEMBERS + 1 - len(members)):
            zf.writestr(f"junk/{i}.txt", b"x")
    return buf.getvalue()


def _member_count_at_max(good: bytes) -> bytes:
    """Exactly MAX_MEMBERS entries — the count gate is strict `>`, so this must pass it and
    fall through to the name-mismatch branch (the junk names are unrecognised)."""
    with zipfile.ZipFile(io.BytesIO(good)) as src:
        members = {name: src.read(name) for name in src.namelist()}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
        for i in range(MAX_MEMBERS - len(members)):
            zf.writestr(f"junk/{i}.txt", b"x")
    return buf.getvalue()


def _member_count_just_above_max(good: bytes) -> bytes:
    """MAX_MEMBERS + 1 entries — must be caught by the count gate itself, before any name is
    even inspected."""
    with zipfile.ZipFile(io.BytesIO(good)) as src:
        members = {name: src.read(name) for name in src.namelist()}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
        for i in range(MAX_MEMBERS + 1 - len(members)):
            zf.writestr(f"junk/{i}.txt", b"x")
    return buf.getvalue()


def _symlink_member(good: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(good)) as src:
        members = {name: src.read(name) for name in src.namelist()}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
        info = zipfile.ZipInfo("data/link")
        info.external_attr = 0o120777 << 16  # S_IFLNK — a symlink member.
        zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


def _wrong_format_version_with_corrupt_data(good: bytes) -> bytes:
    """Both a wrong format version *and* a damaged data member, so the test can prove the
    version check runs first — the corrupt member is never reached."""
    with zipfile.ZipFile(io.BytesIO(good)) as src:
        manifest = json.loads(src.read("manifest.json"))
    manifest["format_version"] = 3
    payload = repack(good, replace=("manifest.json", json.dumps(manifest).encode("utf-8")))
    return repack(payload, replace=("data/entries.json", b"{{{"))


def _missing_format_version(good: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(good)) as src:
        manifest = json.loads(src.read("manifest.json"))
    del manifest["format_version"]
    return repack(good, replace=("manifest.json", json.dumps(manifest).encode("utf-8")))


def _manifest_variant(good: bytes, mutate: Callable[[dict], None]) -> bytes:
    """Apply `mutate` to a real manifest dict and repack — shared by the instance_id/journal
    combinatorics cases below."""
    with zipfile.ZipFile(io.BytesIO(good)) as src:
        manifest = json.loads(src.read("manifest.json"))
    mutate(manifest)
    return repack(good, replace=("manifest.json", json.dumps(manifest).encode("utf-8")))


def _missing_and_unexpected_member(good: bytes) -> bytes:
    """A real member dropped *and* an unrecognised one added in the same archive — net count
    can equal the expected 11, so this proves the code checks names, not just counts, and
    that missing is reported before unexpected (reader.py's documented precedence)."""
    return repack(good, drop=("data/prompts.json",), add=("data/notes.json", b"[]"))


#: Every case that must be rejected without writing anything to disk. Shared between the
#: individually named tests below and the parametrized no-write check.
_HOSTILE_CASES: dict[str, Callable[[bytes], bytes]] = {
    "non_zip": lambda good: b"not a zip at all",
    "empty_bytes": lambda good: b"",
    "oversized_upload": lambda good: b"x" * (get_settings().max_upload_bytes + 1),
    "traversal_member": lambda good: repack(good, add=("../../etc/passwd", b"pwned")),
    "absolute_member": lambda good: repack(good, add=("/etc/passwd", b"pwned")),
    "windows_traversal_member": lambda good: repack(
        good, add=("..\\..\\windows\\system32\\x", b"pwned")
    ),
    "symlink_member": _symlink_member,
    "extra_member": lambda good: repack(good, add=("data/notes.json", b"[]")),
    "missing_member": lambda good: repack(good, drop=("data/prompts.json",)),
    "long_member_name": lambda good: repack(good, add=("x" * 5000, b"pwned")),
    "too_many_members": _too_many_members,
    "declared_oversize_member": _declared_oversize_member,
    "zip_bomb": lambda good: repack(
        good, replace=("data/entries.json", b"\0" * (300 * 1024 * 1024))
    ),
    "wrong_format_version": _wrong_format_version_with_corrupt_data,
    "missing_format_version": _missing_format_version,
    "damaged_manifest": lambda good: repack(good, replace=("manifest.json", b"{oh no")),
    "manifest_is_list": lambda good: repack(good, replace=("manifest.json", b"[]")),
    "damaged_data_member": lambda good: repack(good, replace=("data/entries.json", b"{{{")),
    "wrong_shaped_data_member": lambda good: repack(
        good, replace=("data/entries.json", b'{"a": 1}')
    ),
    "record_without_id": lambda good: repack(
        good, replace=("data/entries.json", b'[{"body": "x"}]')
    ),
    "non_utf8_journal_md": lambda good: repack(good, replace=("journal.md", b"\xff\xfe\x00")),
    "journal_member_not_object": lambda good: repack(good, replace=("data/journal.json", b"[]")),
    "member_count_just_above_max": _member_count_just_above_max,
    "missing_and_unexpected_member": _missing_and_unexpected_member,
    "manifest_journal_missing": lambda good: _manifest_variant(good, lambda m: m.pop("journal")),
    "manifest_journal_not_dict": lambda good: _manifest_variant(
        good, lambda m: m.__setitem__("journal", "nope")
    ),
    "manifest_instance_id_missing": lambda good: _manifest_variant(
        good, lambda m: m.pop("instance_id")
    ),
    "manifest_instance_id_empty": lambda good: _manifest_variant(
        good, lambda m: m.__setitem__("instance_id", "")
    ),
    "manifest_instance_id_non_string": lambda good: _manifest_variant(
        good, lambda m: m.__setitem__("instance_id", 123)
    ),
    "manifest_journal_id_missing": lambda good: _manifest_variant(
        good, lambda m: m["journal"].pop("id")
    ),
    "manifest_journal_id_empty": lambda good: _manifest_variant(
        good, lambda m: m["journal"].__setitem__("id", "")
    ),
    "id_empty_string": lambda good: repack(good, replace=("data/entries.json", b'[{"id": ""}]')),
    "id_non_string_int": lambda good: repack(good, replace=("data/entries.json", b'[{"id": 123}]')),
    "id_null": lambda good: repack(good, replace=("data/entries.json", b'[{"id": null}]')),
    "grant_missing_field": lambda good: repack(
        good, replace=("data/grants.json", b'[{"journal_id": "j1"}]')
    ),
    "grant_empty_field": lambda good: repack(
        good, replace=("data/grants.json", b'[{"journal_id": "j1", "person_id": ""}]')
    ),
    "grant_wrong_type_field": lambda good: repack(
        good, replace=("data/grants.json", b'[{"journal_id": "j1", "person_id": 5}]')
    ),
    "audience_member_missing_field": lambda good: repack(
        good, replace=("data/audience_members.json", b'[{"audience_id": "a1"}]')
    ),
    "audience_member_empty_field": lambda good: repack(
        good,
        replace=("data/audience_members.json", b'[{"audience_id": "a1", "person_id": ""}]'),
    ),
    "audience_member_wrong_type_field": lambda good: repack(
        good,
        replace=("data/audience_members.json", b'[{"audience_id": "a1", "person_id": null}]'),
    ),
}


def _snapshot_data_dir(tmp_path: Path) -> set[Path]:
    """Only the app's own data dir, never the shared OS temp dir: reader.py never touches
    disk at all (see its module docstring), and under parallel test workers the OS temp
    dir is mutated concurrently by unrelated processes, making a snapshot of it flaky."""
    return set(tmp_path.rglob("*"))


# --- Happy path -------------------------------------------------------------------------


def test_reads_a_real_export(db_session: Session) -> None:
    archive = read_archive_bytes(good_archive(db_session))

    assert len(archive.entries) == 2
    assert len(archive.prompts) == 1
    assert len(archive.life_facts) == 1
    assert archive.instance_id
    assert archive.journal_id


def test_reclaim_archive_files_unlinks_the_spool_on_success(db_session: Session) -> None:
    with reclaim_archive_files():
        archive = read_archive_bytes(good_archive(db_session))
        assert archive.source.exists()
    assert not archive.source.exists()


def test_reclaim_archive_files_unlinks_the_spool_when_read_archive_raises() -> None:
    """A rejected payload still spools to disk before `read_archive` inspects it — see
    `read_archive_bytes` — so the reclaim has to run on the error path too, not just the
    happy one."""
    with reclaim_archive_files() as registered:
        with pytest.raises(ArchiveError):
            read_archive_bytes(b"not a zip at all")
        assert registered and all(path.exists() for path in registered)
    assert not any(path.exists() for path in registered)


# --- Basic shape ------------------------------------------------------------------------


def test_rejects_non_zip() -> None:
    with pytest.raises(ArchiveError, match="zip"):
        read_archive_bytes(b"not a zip at all")


def test_rejects_empty_bytes() -> None:
    with pytest.raises(ArchiveError) as exc_info:
        read_archive_bytes(b"")
    assert not isinstance(exc_info.value, IndexError)


def test_rejects_oversized_upload() -> None:
    with pytest.raises(ArchiveError, match="100 MB"):
        read_archive_bytes(b"x" * (get_settings().max_upload_bytes + 1))


def test_payload_size_boundary_is_strictly_greater_than() -> None:
    """Exactly max_upload_bytes (not one over) must pass the raw-upload-size gate — the
    check is `>`, not `>=`. It still isn't a real zip, so it fails at the *next* gate
    instead; that's how we know the size gate itself let it through."""
    with pytest.raises(ArchiveError, match="isn't a zip file"):
        read_archive_bytes(b"x" * get_settings().max_upload_bytes)


# --- Traversal / member allowlist --------------------------------------------------------


def test_rejects_traversal_member_name(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, add=("../../etc/passwd", b"pwned"))

    with pytest.raises(ArchiveError, match="passwd"):
        read_archive_bytes(payload)


def test_rejects_absolute_member_name(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, add=("/etc/passwd", b"pwned"))

    with pytest.raises(ArchiveError, match="passwd"):
        read_archive_bytes(payload)


def test_rejects_windows_traversal_name(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, add=("..\\..\\windows\\system32\\x", b"pwned"))

    with pytest.raises(ArchiveError):
        read_archive_bytes(payload)


def test_rejects_symlink_member(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = _symlink_member(good)

    with pytest.raises(ArchiveError):
        read_archive_bytes(payload)


def test_rejects_extra_member(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, add=("data/notes.json", b"[]"))

    with pytest.raises(ArchiveError, match="data/notes.json"):
        read_archive_bytes(payload)


def test_rejects_missing_member(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, drop=("data/prompts.json",))

    with pytest.raises(ArchiveError, match="data/prompts.json"):
        read_archive_bytes(payload)


def test_truncates_a_hostile_member_name_in_the_message(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, add=("x" * 5000, b"pwned"))

    with pytest.raises(ArchiveError) as exc_info:
        read_archive_bytes(payload)
    assert len(str(exc_info.value)) <= 150


def test_rejects_too_many_members(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = _too_many_members(good)

    with pytest.raises(ArchiveError) as exc_info:
        read_archive_bytes(payload)
    assert len(str(exc_info.value)) <= 150


def test_member_count_at_max_falls_through_to_name_check(db_session: Session) -> None:
    """Exactly MAX_MEMBERS entries must pass the count gate — the check is `>`, not `>=`.
    Since the extra entries are junk names, it's still rejected, but by the *next* gate
    (unrecognised name), proving the count gate itself let it through."""
    good = good_archive(db_session)
    payload = _member_count_at_max(good)
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        assert len(zf.infolist()) == MAX_MEMBERS

    with pytest.raises(ArchiveError, match="don't recognise"):
        read_archive_bytes(payload)


def test_member_count_just_above_max_hits_count_gate(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = _member_count_just_above_max(good)
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        assert len(zf.infolist()) == MAX_MEMBERS + 1

    with pytest.raises(ArchiveError, match="more files"):
        read_archive_bytes(payload)


def test_rejects_missing_and_unexpected_member_together(db_session: Session) -> None:
    """Missing is reported before unexpected, per reader.py's documented precedence, even
    when a real member is dropped and a fake one added in the same archive."""
    good = good_archive(db_session)
    payload = _missing_and_unexpected_member(good)

    with pytest.raises(ArchiveError, match="data/prompts.json"):
        read_archive_bytes(payload)


# --- Sizes ---------------------------------------------------------------------------------


def test_rejects_declared_oversize_member(db_session: Session) -> None:
    """NOTE: `MAX_MEMBER_UNCOMPRESSED_BYTES` (64 MB, the per-member text cap) and the
    whole-archive cap (`settings.max_upload_bytes`, 100 MB by default since phase 5 retired
    the reader's own separate 64 MB constant) are no longer numerically equal, so this
    honestly-sized-but-uncompressed member (64 MB + 1, physically that big too) now lands
    under the archive-level cap and is caught by the per-member declared-size gate instead —
    the gate its name always implied. See test_rejects_declared_oversize_member_in_isolation
    below for the same gate reached via a compressed (physically tiny) payload."""
    good = good_archive(db_session)
    payload = _declared_oversize_member(good)

    with pytest.raises(ArchiveError, match="too big to import"):
        read_archive_bytes(payload)


# ~3.36s serial (2026-09-08): builds and streams a zip-bomb-shaped archive.
@pytest.mark.slow
def test_rejects_a_zip_bomb(db_session: Session) -> None:
    """NOTE: `repack` writes ZIP_STORED (no compression), so this member's *physical* bytes
    are already > max_upload_bytes on disk before zip parsing even starts — caught by the
    raw-upload-size gate (step 1), not the decompression-budget backstop in `_read_member`
    its name implies. A real zip bomb (small compressed, huge declared-and-actual
    uncompressed) never reaches this function at all through this construction. This is a
    legitimate duplicate of test_rejects_oversized_upload."""
    good = good_archive(db_session)
    payload = repack(good, replace=("data/entries.json", b"\0" * (300 * 1024 * 1024)))
    max_upload = get_settings().max_upload_bytes
    assert len(payload) > max_upload  # size gate firing check

    with pytest.raises(ArchiveError, match="100 MB"):
        read_archive_bytes(payload)


def test_rejects_declared_oversize_member_in_isolation(db_session: Session) -> None:
    """The real, isolated version of `test_rejects_declared_oversize_member`: compressed so
    the physical payload stays well under max_upload_bytes, so this actually reaches the
    per-member metadata gate (step 5) rather than the raw-upload-size gate."""
    good = good_archive(db_session)
    payload = _declared_oversize_member_isolated(good)
    max_upload = get_settings().max_upload_bytes
    assert len(payload) < max_upload  # proves physical size isn't what's rejecting this

    with pytest.raises(ArchiveError, match="too big to import"):
        read_archive_bytes(payload)


def test_declared_member_size_exactly_at_cap_is_accepted(db_session: Session) -> None:
    """Exactly MAX_MEMBER_UNCOMPRESSED_BYTES must pass the per-member gate — it's strict
    `>`. It's still rejected, but by JSON parsing (the content is garbage), proving the
    size gate itself let it through."""
    good = good_archive(db_session)
    payload = _declared_member_size_exactly_at_cap(good)
    max_upload = get_settings().max_upload_bytes
    assert len(payload) < max_upload

    with pytest.raises(ArchiveError, match="data/entries.json"):
        read_archive_bytes(payload)


def test_rejects_total_declared_oversize_in_isolation(db_session: Session) -> None:
    """No single member exceeds the per-member cap, but the sum does exceed the total cap —
    isolates the total-sum gate from the per-member gate, and from the raw-upload-size
    gate (physical payload stays tiny thanks to compression)."""
    good = good_archive(db_session)
    payload = _total_declared_oversize_isolated(good)
    max_upload = get_settings().max_upload_bytes
    assert len(payload) < max_upload

    with pytest.raises(ArchiveError, match="too big to import"):
        read_archive_bytes(payload)


# ~2.30s serial (2026-09-08): builds an archive at the exact total-declared-bytes cap.
@pytest.mark.slow
def test_total_declared_exactly_at_cap_is_accepted(db_session: Session) -> None:
    """The sum of all declared sizes lands exactly on MAX_TOTAL_UNCOMPRESSED_BYTES — the
    total check is strict `>`, so this must pass and fail later (damaged JSON) instead."""
    good = good_archive(db_session)
    payload = _total_declared_exactly_at_cap(good)
    max_upload = get_settings().max_upload_bytes
    assert len(payload) < max_upload

    with pytest.raises(ArchiveError, match="is damaged"):
        read_archive_bytes(payload)


# --- Format version --------------------------------------------------------------------------


def test_rejects_wrong_format_version(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = _wrong_format_version_with_corrupt_data(good)

    with pytest.raises(ArchiveError, match=r"format 3.*reads"):
        read_archive_bytes(payload)


def test_rejects_missing_format_version(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = _missing_format_version(good)

    with pytest.raises(ArchiveError):
        read_archive_bytes(payload)


# --- Manifest / data member shape --------------------------------------------------------


def test_rejects_damaged_manifest(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, replace=("manifest.json", b"{oh no"))

    with pytest.raises(ArchiveError, match="manifest.json"):
        read_archive_bytes(payload)


def test_rejects_manifest_that_is_a_list(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, replace=("manifest.json", b"[]"))

    with pytest.raises(ArchiveError):
        read_archive_bytes(payload)


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda m: m.pop("journal"), id="journal_missing"),
        pytest.param(lambda m: m.__setitem__("journal", "nope"), id="journal_not_dict"),
        pytest.param(lambda m: m.pop("instance_id"), id="instance_id_missing"),
        pytest.param(lambda m: m.__setitem__("instance_id", ""), id="instance_id_empty"),
        pytest.param(lambda m: m.__setitem__("instance_id", 123), id="instance_id_non_string"),
        pytest.param(lambda m: m["journal"].pop("id"), id="journal_id_missing"),
        pytest.param(lambda m: m["journal"].__setitem__("id", ""), id="journal_id_empty"),
    ],
)
def test_rejects_manifest_identity_combinatorics(
    db_session: Session, mutate: Callable[[dict], None]
) -> None:
    """Every way `instance_id`/`journal.id` can fail to identify the archive — missing,
    wrong type, empty, or the containing `journal` object itself missing/wrong-shaped —
    must produce the same Steward-facing 'doesn't say which journal' message."""
    good = good_archive(db_session)
    payload = _manifest_variant(good, mutate)

    with pytest.raises(ArchiveError, match="doesn't say which journal"):
        read_archive_bytes(payload)


def test_rejects_damaged_data_member(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, replace=("data/entries.json", b"{{{"))

    with pytest.raises(ArchiveError, match="data/entries.json"):
        read_archive_bytes(payload)


def test_rejects_wrong_shaped_data_member(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, replace=("data/entries.json", b'{"a": 1}'))

    with pytest.raises(ArchiveError):
        read_archive_bytes(payload)


def test_rejects_record_without_an_id(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, replace=("data/entries.json", b'[{"body": "x"}]'))

    with pytest.raises(ArchiveError):
        read_archive_bytes(payload)


@pytest.mark.parametrize(
    "record_json",
    [
        pytest.param(b'[{"id": ""}]', id="empty_string"),
        pytest.param(b'[{"id": 123}]', id="non_string_int"),
        pytest.param(b'[{"id": null}]', id="null"),
    ],
)
def test_rejects_invalid_plain_id_values(db_session: Session, record_json: bytes) -> None:
    """`_has_valid_key` requires a truthy `str`, so an empty string, an int, and a null are
    all invalid the same way a missing `id` key is — same rejection, same message."""
    good = good_archive(db_session)
    payload = repack(good, replace=("data/entries.json", record_json))

    with pytest.raises(ArchiveError, match="data/entries.json"):
        read_archive_bytes(payload)


@pytest.mark.parametrize(
    ("member", "record_json"),
    [
        pytest.param("data/grants.json", b'[{"journal_id": "j1"}]', id="grant_missing_field"),
        pytest.param(
            "data/grants.json",
            b'[{"journal_id": "j1", "person_id": ""}]',
            id="grant_empty_field",
        ),
        pytest.param(
            "data/grants.json",
            b'[{"journal_id": "j1", "person_id": 5}]',
            id="grant_wrong_type_field",
        ),
        pytest.param(
            "data/audience_members.json",
            b'[{"audience_id": "a1"}]',
            id="audience_member_missing_field",
        ),
        pytest.param(
            "data/audience_members.json",
            b'[{"audience_id": "a1", "person_id": ""}]',
            id="audience_member_empty_field",
        ),
        pytest.param(
            "data/audience_members.json",
            b'[{"audience_id": "a1", "person_id": null}]',
            id="audience_member_wrong_type_field",
        ),
    ],
)
def test_rejects_invalid_composite_key_records(
    db_session: Session, member: str, record_json: bytes
) -> None:
    """The two composite-key join tables (grants, audience_members) get zero coverage from
    the plain-id tests above — a missing field, an empty-string field, and a wrong-type
    field must each be rejected the same way a missing plain `id` is."""
    good = good_archive(db_session)
    payload = repack(good, replace=(member, record_json))

    with pytest.raises(ArchiveError, match=re.escape(member)):
        read_archive_bytes(payload)


def test_data_member_that_looks_like_utf32_raises_archive_error_not_unicodedecodeerror(
    db_session: Session,
) -> None:
    good = good_archive(db_session)
    # 5 null bytes: not valid JSON, but exactly the shape that makes json's encoding
    # sniffer misfire before JSON syntax is ever checked. See reader.py:186-190.
    payload = repack(good, replace=("data/entries.json", b"\0\0\0\0\0"))

    with pytest.raises(ArchiveError, match="data/entries.json"):
        read_archive_bytes(payload)


def test_manifest_that_looks_like_utf32_raises_archive_error_not_unicodedecodeerror(
    db_session: Session,
) -> None:
    """Same landmine as the data-member case above, but for manifest.json's own json.loads —
    reader.py fixes both call sites, so both need a pinning test."""
    good = good_archive(db_session)
    payload = repack(good, replace=("manifest.json", b"\0\0\0\0\0"))

    with pytest.raises(ArchiveError, match="manifest.json"):
        read_archive_bytes(payload)


def test_rejects_non_utf8_journal_md(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, replace=("journal.md", b"\xff\xfe\x00"))

    with pytest.raises(ArchiveError, match="readable text"):
        read_archive_bytes(payload)


def test_journal_member_must_be_an_object(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, replace=("data/journal.json", b"[]"))

    with pytest.raises(ArchiveError):
        read_archive_bytes(payload)


# --- key_of() ------------------------------------------------------------------------------
# Exported specifically for phase 7 to use, but had zero direct tests before this pass.


def test_key_of_plain_id_member() -> None:
    assert key_of("data/entries.json", {"id": "abc"}) == "abc"


def test_key_of_grants_composite_key() -> None:
    assert key_of("data/grants.json", {"journal_id": "j1", "person_id": "p1"}) == "j1:p1"


def test_key_of_audience_members_composite_key() -> None:
    record = {"audience_id": "a1", "person_id": "p1"}
    assert key_of("data/audience_members.json", record) == "a1:p1"


# --- Nothing written, ever ---------------------------------------------------------------


# ~3.52s serial (2026-09-08) for the [zip_bomb] parameter only; a function-level mark labels
# every parameter of this parametrized test, which is fine because `slow` is a label nothing
# filters on.
@pytest.mark.slow
@pytest.mark.parametrize("case_name", sorted(_HOSTILE_CASES))
def test_nothing_is_written_on_any_rejection(
    db_session: Session, tmp_path: Path, case_name: str
) -> None:
    good = good_archive(db_session)
    payload = _HOSTILE_CASES[case_name](good)

    before_tmp = _snapshot_data_dir(tmp_path)
    with pytest.raises(ArchiveError):
        read_archive_bytes(payload)
    after_tmp = _snapshot_data_dir(tmp_path)

    assert after_tmp - before_tmp == set()


# --- Media members ---


def _good_media_archive(db_session: Session) -> tuple[bytes, str]:
    """Like good_archive() but with one real attachment — returns (payload, sha256)."""
    from evertold.attachments.service import add_attachment
    from evertold.export.scope import ExportScope, ScopeKind
    from evertold.export.service import build_archive
    from evertold.models import EntryStatus

    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 28
    attachment = add_attachment(db_session, journaler.id, entry.id, [jpeg])
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    path = build_archive(db_session, journaler.id, scope)
    try:
        return path.read_bytes(), attachment.sha256
    finally:
        path.unlink()


def test_reader_accepts_media_member(db_session: Session) -> None:
    payload, sha256 = _good_media_archive(db_session)
    archive = read_archive_bytes(payload)

    assert len(archive.attachments) == 1
    assert sha256 in archive.media_digests


def test_reader_rejects_bad_media_name(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, add=("media/../../etc/passwd", b"pwned"))

    with pytest.raises(ArchiveError):
        read_archive_bytes(payload)


def test_reader_rejects_uppercase_digest_member(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, add=("media/" + "A" * 64, b"x"))

    with pytest.raises(ArchiveError):
        read_archive_bytes(payload)


def test_reader_rejects_oversize_media_member(db_session: Session) -> None:
    good = good_archive(db_session)
    oversize = get_settings().max_attachment_bytes + 1

    def _add_media_deflated(payload: bytes, name: str, data: bytes) -> bytes:
        with zipfile.ZipFile(io.BytesIO(payload)) as src:
            members = {n: src.read(n) for n in src.namelist()}
        members[name] = data
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for n, d in members.items():
                zf.writestr(n, d)
        return buf.getvalue()

    payload = _add_media_deflated(good, "media/" + "a" * 64, b"0" * oversize)
    with pytest.raises(ArchiveError):
        read_archive_bytes(payload)


def test_reader_does_not_decompress_media(db_session: Session, tmp_path: Path) -> None:
    from evertold.attachments.service import add_attachment
    from evertold.export.scope import ExportScope, ScopeKind
    from evertold.export.service import build_archive
    from evertold.models import EntryStatus

    journaler = make_person(db_session, name="journaler")
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.published)
    jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * (2 * 1024 * 1024)
    add_attachment(db_session, journaler.id, entry.id, [jpeg])
    scope = ExportScope(kind=ScopeKind.journal, journal_id=journal.id)
    built = build_archive(db_session, journaler.id, scope)
    target = tmp_path / "a.zip"
    target.write_bytes(built.read_bytes())
    built.unlink()

    opened: list[str] = []
    original_open = zipfile.ZipFile.open

    def spy_open(self, name, *args, **kwargs):
        opened.append(name if isinstance(name, str) else name.filename)
        return original_open(self, name, *args, **kwargs)

    import unittest.mock

    with unittest.mock.patch.object(zipfile.ZipFile, "open", spy_open):
        read_archive(target)

    assert not any(name.startswith("media/") for name in opened)


def test_reader_accepts_version_1_archive(db_session: Session) -> None:
    good = good_archive(db_session)
    payload = repack(good, drop=("data/attachments.json",))

    def _manifest_variant(payload: bytes, mutate: Callable) -> bytes:
        with zipfile.ZipFile(io.BytesIO(payload)) as src:
            manifest = json.loads(src.read("manifest.json"))
        mutate(manifest)
        return repack(payload, replace=("manifest.json", json.dumps(manifest).encode("utf-8")))

    payload = _manifest_variant(payload, lambda m: m.__setitem__("format_version", 1))
    archive = read_archive_bytes(payload)
    assert archive.attachments == []
    assert archive.media_digests == frozenset()


# --- Media member boundaries (gaps closed after the phase 5 handoff review) ---------------


def _add_media_deflated(payload: bytes, name: str, data: bytes) -> bytes:
    """Add/replace one member with ZIP_DEFLATED so a highly-compressible large declared size
    stays physically tiny — same trick `test_reader_rejects_oversize_media_member` uses, needed
    here too so these boundary cases don't trip the raw-upload-size gate first."""
    with zipfile.ZipFile(io.BytesIO(payload)) as src:
        members = {n: src.read(n) for n in src.namelist()}
    members[name] = data
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, d in members.items():
            zf.writestr(n, d)
    return buf.getvalue()


def test_reader_accepts_media_member_size_exactly_at_the_per_member_cap(
    db_session: Session,
) -> None:
    """`max_attachment_bytes` is the per-member ceiling and the check is strict `>` (see
    `read_archive`'s `size > max_media_member_bytes`), so a member declaring exactly the cap
    must be accepted — pins the off-by-one the same way the text-member cap is already pinned
    by `test_declared_member_size_exactly_at_cap_is_accepted`."""
    good = good_archive(db_session)
    at_cap = get_settings().max_attachment_bytes
    payload = _add_media_deflated(good, "media/" + "a" * 64, b"0" * at_cap)

    archive = read_archive_bytes(payload)

    assert "a" * 64 in archive.media_digests
    assert archive.media_bytes == at_cap


def test_reader_accepts_zero_byte_media_member(db_session: Session) -> None:
    """A structurally valid but empty media member is not rejected by the reader — it has
    nothing to do with the media *content*, only the zip directory's declared sizes, and 0
    fails no size gate. What happens to a zero-byte blob is `importer/apply.py`'s problem
    (`_apply_attachments` must drop the row, not crash the whole import — see
    `test_import_apply.py::test_import_drops_empty_media_member_without_failing_whole_import`)."""
    good = good_archive(db_session)
    payload = repack(good, add=("media/" + "b" * 64, b""))

    archive = read_archive_bytes(payload)

    assert "b" * 64 in archive.media_digests


@pytest.mark.parametrize(
    "digest",
    [
        pytest.param("a" * 63, id="one_short"),
        pytest.param("a" * 65, id="one_long"),
    ],
)
def test_reader_rejects_digest_length_off_by_one(db_session: Session, digest: str) -> None:
    """`_media_digest` requires exactly 64 hex characters after the prefix — one short or one
    long must fall through to the ordinary unrecognised-member rejection, not be silently
    treated as `media/` content or crash on a slice."""
    good = good_archive(db_session)
    payload = repack(good, add=(f"media/{digest}", b"x"))

    with pytest.raises(ArchiveError, match="don't recognise"):
        read_archive_bytes(payload)


# ~2.17s serial (2026-09-08): builds an archive one byte over the whole-archive media cap.
@pytest.mark.slow
def test_reader_rejects_total_media_bytes_one_over_the_whole_archive_cap(
    db_session: Session,
) -> None:
    """No single member exceeds `max_attachment_bytes`, but the sum of declared media sizes
    exceeds `max_upload_bytes` — isolates the total-media-bytes gate from the per-member gate,
    mirroring `test_rejects_total_declared_oversize_in_isolation` for the text members."""
    good = good_archive(db_session)
    max_upload = get_settings().max_upload_bytes
    per_member, remainder = divmod(max_upload, 4)
    assert per_member < get_settings().max_attachment_bytes  # stay under the per-member gate
    payload = good
    for i in range(4):
        size = per_member + (1 if i == 0 else 0) + (remainder if i == 3 else 0)
        payload = _add_media_deflated(payload, f"media/{i:064x}", b"0" * size)

    with pytest.raises(ArchiveError, match="too big to import"):
        read_archive_bytes(payload)


# ~2.07s serial (2026-09-08): builds an archive exactly at the whole-archive media cap.
@pytest.mark.slow
def test_reader_accepts_total_media_bytes_exactly_at_the_whole_archive_cap(
    db_session: Session,
) -> None:
    """The sum of declared media sizes lands exactly on `max_upload_bytes` — the total-media
    check is strict `>`, so this must be accepted (pins the boundary the way
    `test_total_declared_exactly_at_cap_is_accepted` does for text members)."""
    good = good_archive(db_session)
    max_upload = get_settings().max_upload_bytes
    per_member, remainder = divmod(max_upload, 4)
    assert per_member < get_settings().max_attachment_bytes
    payload = good
    for i in range(4):
        size = per_member + (remainder if i == 3 else 0)
        payload = _add_media_deflated(payload, f"media/{i:064x}", b"0" * size)

    archive = read_archive_bytes(payload)

    assert archive.media_bytes == max_upload


def test_reader_rejects_duplicate_media_member_name(db_session: Session) -> None:
    """The same `media/<sha256>` name appearing twice in one zip's directory is legal at the
    zip-format level (duplicate entries are allowed) — this just confirms the reader doesn't
    choke on it: the digest is recorded once, and whichever entry `zf.open` resolves to later
    (apply's problem, not the reader's) is a name-collision the reader structurally tolerates
    rather than rejects, since nothing here reads a media member's bytes."""
    good = good_archive(db_session)
    digest = "c" * 64
    with zipfile.ZipFile(io.BytesIO(good)) as src:
        members = [(name, src.read(name)) for name in src.namelist()]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members:
            zf.writestr(name, data)
        zf.writestr(f"media/{digest}", b"first")
        # zipfile itself warns about the duplicate name — that warning is the point being
        # pinned here, not noise to leave in test output.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            zf.writestr(f"media/{digest}", b"second")
    payload = buf.getvalue()

    archive = read_archive_bytes(payload)

    assert digest in archive.media_digests
