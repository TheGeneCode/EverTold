"""Tests for scripts/privacy_scan.py. Fixtures use fictional values only."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest
from script_support import commit, git, init_repo

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "privacy_scan.py"
_spec = importlib.util.spec_from_file_location("privacy_scan", _PATH)
assert _spec is not None and _spec.loader is not None
privacy_scan = importlib.util.module_from_spec(_spec)
sys.modules["privacy_scan"] = privacy_scan  # dataclasses resolve cls.__module__ via sys.modules
_spec.loader.exec_module(privacy_scan)

SIBLING = "zz-private-sibling"
IP = "198.51.100.7"
EMAIL = "person@private.invalid"


# ---------------------------------------------------------------- pure cells


def test_parse_skips_blank_and_comment_lines() -> None:
    entries = privacy_scan.parse_denylist(f"\n# x\n  # y\n{SIBLING}\n")
    assert len(entries) == 1
    assert entries[0].line_no == 4


def test_parse_literal_is_case_insensitive() -> None:
    (entry,) = privacy_scan.parse_denylist(SIBLING)
    assert entry.pattern.search("ZZ-Private-Sibling")


def test_parse_regex_is_used_as_written() -> None:
    (entry,) = privacy_scan.parse_denylist(r"regex:\bFixture\b")
    assert entry.pattern.search("Fixture")
    assert not entry.pattern.search("fixture")
    assert not entry.pattern.search("Fixtures")


def test_parse_strips_replacement_suffix() -> None:
    (entry,) = privacy_scan.parse_denylist(f"{IP}==>nas.local")
    assert entry.pattern.search(IP)
    assert not entry.pattern.search("nas.local")


def test_parse_rejects_short_literal_by_entry_number() -> None:
    with pytest.raises(privacy_scan.DenylistError) as exc:
        privacy_scan.parse_denylist(f"# c\n{SIBLING}\nab\n")
    assert "3" in str(exc.value)
    assert "ab" not in str(exc.value)


def test_parse_rejects_bad_regex_by_entry_number() -> None:
    with pytest.raises(privacy_scan.DenylistError) as exc:
        privacy_scan.parse_denylist("\nregex:(unclosed\n")
    assert "2" in str(exc.value)
    assert "unclosed" not in str(exc.value)


@pytest.mark.parametrize(("value", "expected"), [("", ""), ("x", "*"), ("secret", "s***")])
def test_mask_cells(value: str, expected: str) -> None:
    assert privacy_scan.mask(value) == expected


def test_scan_source_reports_line_and_entry() -> None:
    entries = privacy_scan.parse_denylist(f"# c\n{SIBLING}\n{IP}\n")
    source = privacy_scan.Source("content", "a.txt", f"clean\n{SIBLING} {SIBLING}\n{IP}\n")
    hits = privacy_scan.scan_source(source, entries)
    on_line_2 = [h for h in hits if h.line == 2]
    assert len(on_line_2) == 2
    assert {h.entry for h in on_line_2} == {2}
    assert [h.entry for h in hits if h.line == 3] == [3]


def test_hit_text_never_contains_value() -> None:
    entries = privacy_scan.parse_denylist(SIBLING)
    source = privacy_scan.Source("path", f"docs/{SIBLING}.md", f"docs/{SIBLING}.md")
    (hit,) = privacy_scan.scan_source(source, entries)
    text = privacy_scan.format_hit(hit)
    assert SIBLING not in text
    assert "z***" in text


# ---------------------------------------------------------------- git fixtures


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    return init_repo(tmp_path / "repo")


def _denylist(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "denylist"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _run(
    repo: Path, denylist: Path, *extra: str, capsys: pytest.CaptureFixture[str]
) -> tuple[int, str, str]:
    code = privacy_scan.main(["--repo", str(repo), "--denylist", str(denylist), *extra])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_tracked_content_hit_exits_1(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(git_repo, {"notes.txt": f"ok\nhost {IP}\n"}, "add")
    code, out, _ = _run(git_repo, _denylist(tmp_path, IP), capsys=capsys)
    assert code == 1
    assert "content notes.txt:2" in out
    assert IP not in out


def test_tracked_path_hit_exits_1(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(git_repo, {f"docs/{SIBLING}.md": "clean\n"}, "add")
    code, out, _ = _run(git_repo, _denylist(tmp_path, SIBLING), capsys=capsys)
    assert code == 1
    assert "path docs/z***.md" in out
    assert SIBLING not in out


def test_clean_repo_exits_0(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(git_repo, {"a.txt": "nothing here\n"}, "add")
    code, out, _ = _run(git_repo, _denylist(tmp_path, SIBLING), capsys=capsys)
    assert code == 0
    assert "0 hits" in out


def test_history_finds_deleted_blob_head_does_not(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    deny = _denylist(tmp_path, IP, SIBLING)
    commit(git_repo, {f"{SIBLING}.txt": f"ip {IP}\n"}, "add")
    git(git_repo, "rm", "-q", f"{SIBLING}.txt")
    git(git_repo, "commit", "-q", "-m", "remove")
    code, _, _ = _run(git_repo, deny, capsys=capsys)
    assert code == 0
    code, out, _ = _run(git_repo, deny, "--history", capsys=capsys)
    assert code == 1
    assert "content" in out and "path" in out
    assert IP not in out and SIBLING not in out


def test_history_finds_commit_message(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(git_repo, {"a.txt": "clean\n"}, f"mention {SIBLING}")
    deny = _denylist(tmp_path, SIBLING)
    assert _run(git_repo, deny, capsys=capsys)[0] == 0
    code, out, _ = _run(git_repo, deny, "--history", capsys=capsys)
    assert code == 1
    assert "message commit" in out
    assert SIBLING not in out


@pytest.mark.parametrize(
    ("var", "kind"),
    [("GIT_AUTHOR_EMAIL", "author"), ("GIT_COMMITTER_EMAIL", "committer")],
)
def test_history_finds_author_and_committer(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], var: str, kind: str
) -> None:
    commit(git_repo, {"a.txt": "clean\n"}, "add", env={var: EMAIL})
    code, out, _ = _run(git_repo, _denylist(tmp_path, EMAIL), "--history", capsys=capsys)
    assert code == 1
    assert f"{kind} commit" in out
    assert EMAIL not in out


def test_staged_scans_index_not_worktree(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    deny = _denylist(tmp_path, IP)
    commit(git_repo, {"a.txt": "base\n"}, "base")
    (git_repo / "b.txt").write_text("clean\n", encoding="utf-8")
    git(git_repo, "add", "b.txt")
    (git_repo / "b.txt").write_text(f"ip {IP}\n", encoding="utf-8")
    assert _run(git_repo, deny, "--staged", capsys=capsys)[0] == 0
    git(git_repo, "add", "b.txt")
    code, out, _ = _run(git_repo, deny, "--staged", capsys=capsys)
    assert code == 1
    assert IP not in out


def test_message_file_ignores_git_comment_lines(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    deny = _denylist(tmp_path, SIBLING)
    msg = tmp_path / "msg"
    msg.write_text(f"subject\n# {SIBLING}\n", encoding="utf-8")
    assert _run(git_repo, deny, "--message-file", str(msg), capsys=capsys)[0] == 0
    msg.write_text(f"subject\n\nbody {SIBLING}\n", encoding="utf-8")
    code, out, _ = _run(git_repo, deny, "--message-file", str(msg), capsys=capsys)
    assert code == 1
    assert SIBLING not in out


@pytest.mark.parametrize("case", ["missing", "comments-only"])
def test_missing_or_empty_denylist_skips(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], case: str
) -> None:
    deny = tmp_path / "nope" if case == "missing" else _denylist(tmp_path, "# only a comment")
    code, out, _ = _run(git_repo, deny, capsys=capsys)
    assert code == 0
    assert "SKIPPED" in out


def test_bad_denylist_exits_2(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = _run(git_repo, _denylist(tmp_path, "# c", "regex:("), capsys=capsys)
    assert code == 2
    assert "2" in err


def test_repo_and_denylist_flags_target_another_clone(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = init_repo(tmp_path / "other")
    commit(other, {"a.txt": f"ip {IP}\n"}, "add")
    deny = _denylist(tmp_path, IP)
    assert _run(git_repo, deny, capsys=capsys)[0] == 0
    code, out, _ = _run(other, deny, capsys=capsys)
    assert code == 1
    assert "content a.txt:1" in out


# ---------------------------------------------------------------- phase-01 QA additions


def test_redact_merges_overlapping_matches_without_leaking_tail() -> None:
    entries = privacy_scan.parse_denylist("abcdef\ncdefgh")
    assert privacy_scan.redact("x abcdefgh y", entries) == "x a*** y"


@pytest.mark.parametrize("entry", ["glob:*.private", "regex:", "regex:a*"])
def test_parse_rejects_unsupported_or_empty_matching_entries(entry: str) -> None:
    with pytest.raises(privacy_scan.DenylistError) as exc:
        privacy_scan.parse_denylist(f"# c\n{entry}\n")
    assert "#2" in str(exc.value)
    assert entry.split(":", 1)[1] not in str(exc.value) or entry == "regex:"


def test_bom_prefixed_denylist_first_entry_still_matches(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(git_repo, {"a.txt": f"ip {IP}\n"}, "add")
    deny = tmp_path / "bom-denylist"
    deny.write_bytes(b"\xef\xbb\xbf" + IP.encode() + b"\n")
    code, out, _ = _run(git_repo, deny, capsys=capsys)
    assert code == 1
    assert IP not in out


def test_tracked_scans_path_with_spaces_and_unicode(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(git_repo, {"dir one/caf\u00e9 notes.txt": f"ip {IP}\n"}, "add")
    code, out, _ = _run(git_repo, _denylist(tmp_path, IP), capsys=capsys)
    assert code == 1
    assert "content dir one/caf\u00e9 notes.txt:1" in out


def test_history_finds_annotated_tag_message_and_tagger(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(git_repo, {"a.txt": "clean\n"}, "add")
    git(
        git_repo,
        "tag",
        "-a",
        "v1",
        "-m",
        f"release for {SIBLING}",
        env={"GIT_COMMITTER_EMAIL": EMAIL},
    )
    deny = _denylist(tmp_path, SIBLING, EMAIL)
    assert _run(git_repo, deny, capsys=capsys)[0] == 0
    code, out, _ = _run(git_repo, deny, "--history", capsys=capsys)
    assert code == 1
    assert "tag refs/tags/v1:1" in out
    assert "tag refs/tags/v1 tagger" in out
    assert SIBLING not in out and EMAIL not in out


def test_history_finds_ref_name(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(git_repo, {"a.txt": "clean\n"}, "add")
    git(git_repo, "branch", f"feature/{SIBLING}")
    deny = _denylist(tmp_path, SIBLING)
    assert _run(git_repo, deny, capsys=capsys)[0] == 0
    code, out, _ = _run(git_repo, deny, "--history", capsys=capsys)
    assert code == 1
    assert "ref refs/heads/feature/z***" in out
    assert SIBLING not in out


def test_staged_ignores_unchanged_tracked_file_with_hit(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(git_repo, {"old.txt": f"ip {IP}\n"}, "base")
    (git_repo / "new.txt").write_text("clean\n", encoding="utf-8")
    git(git_repo, "add", "new.txt")
    code, out, _ = _run(git_repo, _denylist(tmp_path, IP), "--staged", capsys=capsys)
    assert code == 0
    assert "1 sources" in out or "2 sources" in out


def test_message_file_ignores_below_scissors_line(
    git_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    msg = tmp_path / "msg"
    msg.write_text(
        f"subject\n# ------------------------ >8 ------------------------\n+{SIBLING}\n",
        encoding="utf-8",
    )
    code, _, _ = _run(
        git_repo, _denylist(tmp_path, SIBLING), "--message-file", str(msg), capsys=capsys
    )
    assert code == 0


def test_non_repo_exits_2_without_leaking_value(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    code, out, err = _run(plain, _denylist(tmp_path, SIBLING), capsys=capsys)
    assert code == 2
    assert "ERROR" in err
    assert SIBLING not in out + err


# ---------------------------------------------------------------- --emit-replace-text


def test_replace_text_literal_becomes_case_insensitive_regex() -> None:
    assert privacy_scan.to_replace_text("198.51.100.7\n") == "regex:(?i)198\\.51\\.100\\.7\n"


def test_replace_text_keeps_and_escapes_literal_replacement() -> None:
    (line,) = privacy_scan.to_replace_text("literal:a\\b==>x\\y\n").splitlines()
    body, repl = line.rsplit("==>", 1)
    assert repl == "x\\\\y"
    assert body == "regex:(?i)a\\\\b"


def test_replace_text_passes_regex_entry_through() -> None:
    assert (
        privacy_scan.to_replace_text("regex:host-\\d+==>host-N\n") == "regex:host-\\d+==>host-N\n"
    )


def test_replace_text_drops_comments_and_blanks() -> None:
    out = privacy_scan.to_replace_text(f"# c\n\n  {SIBLING}  \n")
    assert out == f"regex:(?i){re.escape(SIBLING)}\n"
    assert len(out.splitlines()) == 1


def test_replace_text_rejects_invalid_entry_by_line_number() -> None:
    with pytest.raises(privacy_scan.DenylistError) as exc:
        privacy_scan.to_replace_text(f"{IP}\nab\n")
    assert "#2" in str(exc.value)
    assert "ab" not in str(exc.value).replace("#2", "").replace("entry", "").replace("line", "")


def test_replace_text_removes_everything_the_scanner_finds() -> None:
    noreply = "1+F@users.noreply.github.com"
    denylist = f"{IP}\nliteral:{EMAIL}==>{noreply}\nregex:host-\\d+\n"
    sample = f"see {IP}, {EMAIL.upper()} and host-12".encode()
    for line in privacy_scan.to_replace_text(denylist).splitlines():
        pattern, sep, repl = line.rpartition("==>") if "==>" in line else (line, "", "")
        pattern = pattern.removeprefix("regex:")
        replacement = repl.encode() if sep else b"***REMOVED***"
        sample = re.compile(pattern.encode()).sub(replacement, sample)
    text = sample.decode()
    entries = privacy_scan.parse_denylist(denylist)
    assert privacy_scan.scan_source(privacy_scan.Source("content", "x", text), entries) == []
    assert noreply in text


def test_emit_replace_text_writes_lf_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out.txt"
    code = privacy_scan.main(
        [
            "--denylist",
            str(_denylist(tmp_path, IP, f"{SIBLING}==>x")),
            "--emit-replace-text",
            str(out),
        ]
    )
    stdout = capsys.readouterr().out
    assert code == 0
    assert b"\r" not in out.read_bytes()
    assert "2 expression" in stdout
    assert IP not in stdout and SIBLING not in stdout


def test_emit_replace_text_without_denylist_is_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out.txt"
    code = privacy_scan.main(
        ["--denylist", str(tmp_path / "missing"), "--emit-replace-text", str(out)]
    )
    assert code == 2
    assert "ERROR" in capsys.readouterr().err
    assert not out.exists()


def test_emit_replace_text_excludes_other_modes(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        privacy_scan.main(["--history", "--emit-replace-text", str(tmp_path / "x")])
