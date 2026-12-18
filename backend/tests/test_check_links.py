"""Tests for scripts/check_links.py (Markdown link + anchor checker)."""

from __future__ import annotations

import subprocess
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
from repo_docs import REPO_ROOT, check_links


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return tmp_path


def _check(tmp_path: Path, files: dict[str, str], target: str = "a.md") -> list[Any]:
    root = _repo(tmp_path, files)
    return check_links.check_file(root, root / target, {})


@pytest.mark.parametrize(
    ("heading", "slug"),
    [
        ("Sync API", "sync-api"),
        ("`EVERTOLD_DATA_DIR`", "evertold_data_dir"),
        ("Installing it (PWA)", "installing-it-pwa"),
        ("A  b", "a--b"),
        ("Héllo wörld", "héllo-wörld"),
        ("Title ##", "title"),
        ("[Link](x.md) text", "link-text"),
    ],
)
def test_slug_matches_github(heading: str, slug: str) -> None:
    assert check_links.github_slug(heading) == slug


def test_duplicate_headings_get_numbered() -> None:
    assert {"notes", "notes-1", "notes-2"} <= check_links.anchors("## Notes\n## Notes\n## Notes\n")


def test_headings_in_fences_are_not_anchors() -> None:
    found = check_links.anchors("# real\n```\n# fake\n```\n")
    assert "real" in found and "fake" not in found


def test_html_anchor_ids_count() -> None:
    assert "top" in check_links.anchors('<a id="top"></a>\n')


def test_ok_relative_link_and_anchor(tmp_path: Path) -> None:
    assert _check(tmp_path, {"a.md": "[x](b.md#intro)\n", "b.md": "## Intro\n"}) == []


def test_broken_file_link(tmp_path: Path) -> None:
    (p,) = _check(tmp_path, {"a.md": "[x](missing.md)\n"})
    assert (p.line, p.message) == (1, "broken link: missing.md")


def test_broken_anchor_same_file(tmp_path: Path) -> None:
    (p,) = _check(tmp_path, {"a.md": "[x](#nope)\n"})
    assert p.message == "missing anchor: #nope"


def test_broken_anchor_other_file(tmp_path: Path) -> None:
    (p,) = _check(tmp_path, {"a.md": "[x](b.md#nope)\n", "b.md": "# B\n"})
    assert p.message == "missing anchor: b.md#nope"


def test_wrong_case_path_is_broken(tmp_path: Path) -> None:
    (p,) = _check(tmp_path, {"a.md": "[x](docs/Api.md)\n", "docs/API.md": "# A\n"})
    assert p.message.startswith("broken link")


def test_external_and_mailto_skipped(tmp_path: Path) -> None:
    text = "[a](https://x.test/y) [b](mailto:a@b.test) [c](//cdn.test/x)\n"
    assert _check(tmp_path, {"a.md": text}) == []


def test_links_in_code_are_ignored(tmp_path: Path) -> None:
    text = "```\n[x](nope.md)\n```\n`[x](nope.md)` and <!-- [y](nope.md) -->\n"
    assert _check(tmp_path, {"a.md": text}) == []


def test_line_numbers_survive_fences(tmp_path: Path) -> None:
    text = "```\na\nb\n```\n\n\n[x](nope.md)\n"
    (p,) = _check(tmp_path, {"a.md": text})
    assert p.line == 7


def test_root_relative_and_parent_links(tmp_path: Path) -> None:
    files = {"README.md": "# R\n", "docs/x.md": "[a](/README.md) [b](../README.md)\n"}
    assert _check(tmp_path, files, "docs/x.md") == []


def test_link_escaping_root_is_broken(tmp_path: Path) -> None:
    (p,) = _check(tmp_path, {"a.md": "[x](../../outside.md)\n"})
    assert p.message.startswith("broken link")


def test_percent_encoded_space(tmp_path: Path) -> None:
    assert _check(tmp_path, {"a.md": "[x](my%20doc.md)\n", "my doc.md": "# D\n"}) == []


def test_directory_link_ok(tmp_path: Path) -> None:
    assert _check(tmp_path, {"a.md": "[x](docs/)\n", "docs/b.md": "# B\n"}) == []


def test_fragment_on_non_markdown_unchecked(tmp_path: Path) -> None:
    assert _check(tmp_path, {"a.md": "[x](justfile#L10)\n", "justfile": "x:\n"}) == []


def test_reference_definition_checked(tmp_path: Path) -> None:
    (p,) = _check(tmp_path, {"a.md": "[x]: missing.md\n"})
    assert p.message.startswith("broken link")


def test_image_without_alt_flagged(tmp_path: Path) -> None:
    files = {"a.md": '![](pic.png)\n<img src="pic.png">\n', "pic.png": "x"}
    problems = _check(tmp_path, files)
    assert [p.message for p in problems] == ["image has no alt text: pic.png"] * 2


def test_image_with_alt_ok(tmp_path: Path) -> None:
    files = {"a.md": '![A cat](pic.png)\n<img src="pic.png" alt="A cat">\n', "pic.png": "x"}
    assert _check(tmp_path, files) == []


@pytest.mark.parametrize(
    ("text", "target"),
    [('[x](b.md "a title")', "b.md"), ("[x](<my doc.md>)", "my doc.md")],
)
def test_links_strips_title_and_angle_brackets(text: str, target: str) -> None:
    assert [link.target for link in check_links.links(text)] == [target]


def test_fence_not_closed_by_other_fence_char() -> None:
    text = "~~~\n```\n[x](nope.md)\n~~~\n[y](after.md)\n"
    assert [(link.line, link.target) for link in check_links.links(text)] == [(5, "after.md")]


def test_exists_exact_case_dot_components(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/x.md": "# X\n"})
    assert check_links.exists_exact_case(tmp_path, PurePosixPath("docs/../docs/x.md"))
    assert not check_links.exists_exact_case(tmp_path, PurePosixPath("../x.md"))


def test_excluded_prefix_not_scanned(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"plans/complete/a.md": "[x](nope.md)\n", "ok.md": "# Ok\n"})
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    names = [p.relative_to(root).as_posix() for p in check_links.markdown_files(root)]
    assert names == ["ok.md"]
    assert check_links.check_repo(root) == []


def _git_repo(tmp_path: Path, files: dict[str, str], ignore: str) -> Path:
    root = _repo(tmp_path, {**files, ".gitignore": ignore})
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def test_link_to_gitignored_file_is_broken(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, {"a.md": "[x](secret.md)\n", "secret.md": "# S\n"}, "secret.md\n")
    assert [p.message for p in check_links.check_repo(root)] == ["broken link: secret.md"]


def test_link_to_untracked_unignored_file_resolves(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, {"a.md": "[x](new.md)\n", "new.md": "# N\n"}, "")
    assert check_links.check_repo(root) == []


def test_directory_link_needs_a_published_file_inside(tmp_path: Path) -> None:
    files = {
        "a.md": "[ok](pub/) [bad](priv/)\n",
        "pub/x.md": "# X\n",
        "priv/y.md": "# Y\n",
    }
    root = _git_repo(tmp_path, files, "priv/y.md\n")
    assert [p.message for p in check_links.check_repo(root)] == ["broken link: priv/"]


def test_index_link_with_wrong_case_is_broken(tmp_path: Path) -> None:
    root = _git_repo(tmp_path, {"a.md": "[x](Docs/x.md)\n", "docs/x.md": "# X\n"}, "")
    assert [p.message for p in check_links.check_repo(root)] == ["broken link: Docs/x.md"]


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        (["a/b/c.md"], {"a/b/c.md", "a/b", "a"}),
        (["top.md"], {"top.md"}),
        ([], set()),
    ],
)
def test_clone_paths_adds_ancestors_without_dot(files: list[str], expected: set[str]) -> None:
    assert check_links.clone_paths(files) == expected


def test_markdown_files_fallback_without_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, {"ok.md": "# Ok\n", "node_modules/x.md": "# X\n"})

    def boom(*_a: object, **_k: object) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(check_links.subprocess, "run", boom)
    assert [p.name for p in check_links.markdown_files(root)] == ["ok.md"]


def test_main_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    clean = _repo(tmp_path / "clean", {"a.md": "# A\n"})
    assert check_links.main([str(clean)]) == 0
    assert capsys.readouterr().out.strip().splitlines()[-1] == "0 broken links"
    bad = _repo(tmp_path / "bad", {"a.md": "[x](nope.md)\n"})
    assert check_links.main([str(bad)]) == 1
    assert capsys.readouterr().out.strip().splitlines()[-1] == "1 broken links"


def test_repository_markdown_has_no_broken_links() -> None:
    problems = check_links.check_repo(REPO_ROOT)
    assert problems == [], "\n".join(str(p) for p in problems)


def test_image_inside_link_and_parenthesised_target() -> None:
    found = check_links.links("[![](p.png)](b.md) [x](a_(b).md)\n")
    assert [(link.target, link.alt) for link in found] == [
        ("b.md", None),
        ("a_(b).md", None),
        ("p.png", ""),
    ]
