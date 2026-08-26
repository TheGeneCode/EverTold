"""Anti-drift guard for the GitHub Actions workflows.

No application code is under test here (same shape as `test_ops_compose.py`): the thing worth
regression-protecting is an *invariant about the build itself* — **CI and `just check` run the
same commands**. That only holds because every workflow step shells a `just` recipe instead of
re-typing `uv run ruff check src tests alembic` or `npx playwright test --project=…` into YAML.
Nothing in GitHub Actions enforces that; the next person to add a step will reach for the raw
command unless something fails when they do. This module is that something.

Parsing is deliberately **text-based, with `re` only**. The backend carries no YAML parser
(`pyproject.toml` has no `pyyaml` in `[project].dependencies` or `[dependency-groups].dev`), and
adding a dependency so a guard can read two files is a bad trade. Two of the assertions here
(`just ${{ matrix.recipe }}` staying verbatim, no raw command appearing *anywhere* in the file
including comments) are string-level facts anyway, which a parsed document would have thrown away.

The load-bearing test is `test_justfile_recipes_parse`: every other assertion in this file is
built on `_justfile_recipes()`, so a regex that stops matching would make them all trivially
true and delete the drift protection without turning a single test red.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"
JUSTFILE = REPO_ROOT / "justfile"

# Recipe declarations sit at column 0: a name, optional parameters, then a colon. `set`
# lines (`set positional-arguments := true`) match the same shape, so they are excluded by
# name rather than by a more fragile pattern.
_RECIPE = re.compile(r"^(?P<name>[a-z][a-z0-9-]*)(?:\s+[^:\n]*)?:", re.MULTILINE)

# `just <recipe>` as it appears in a workflow `run:` line.
_JUST_CALL = re.compile(r"\bjust\s+(?P<name>[a-z][a-z0-9-]*)")

# e2e.yml reaches its recipe through the matrix, so the literal recipe names live on
# `recipe:` lines in the matrix block instead of next to the word `just`.
_MATRIX_RECIPE = re.compile(r"^\s*-?\s*recipe:\s*(?P<name>[a-z][a-z0-9-]*)\s*$", re.MULTILINE)

# The only indirection through `just` that is allowed to be non-literal.
_MATRIX_CALL = "just ${{ matrix.recipe }}"

# Commands a workflow must never run directly — each one has a `just` recipe that is the single
# source of truth for its exact flags. `npm ci`, `uv sync --locked` and `npx playwright install`
# are setup, not checks, and are deliberately absent.
_FORBIDDEN_DIRECT_COMMANDS = (
    "uv run pytest",
    "uv run ruff",
    "npm run lint",
    "npm run check",
    "npm run build",
    "npm run test",
    "npm test",
    "npx playwright test",
)


def _justfile_recipes() -> set[str]:
    """Every recipe name declared in the repo-root `justfile`."""
    text = JUSTFILE.read_text(encoding="utf-8")
    return {match["name"] for match in _RECIPE.finditer(text)} - {"set"}


def _workflow_files() -> list[Path]:
    """Every workflow file, sorted so parametrized test ids are stable."""
    return sorted(WORKFLOW_DIR.glob("*.yml"))


def _uncommented_lines(text: str) -> list[str]:
    """The workflow's lines with full-line YAML comments dropped.

    Needed because `ci.yml`'s own comments say "`just check` cannot drift" and "mirroring
    `just check`'s order" — prose that `_JUST_CALL` reads as an invocation of the `check`
    recipe. Comments are still searched verbatim by
    `test_workflows_never_invoke_a_check_command_directly`; it is only the *invocation* scans
    that must ignore them.
    """
    return [line for line in text.splitlines() if not line.strip().startswith("#")]


def _invoked_recipes(text: str) -> set[str]:
    """Literal `just <recipe>` names invoked by a workflow, comments excluded."""
    return {
        match["name"] for line in _uncommented_lines(text) for match in _JUST_CALL.finditer(line)
    }


def test_workflow_files_exist() -> None:
    """The guard is worthless if it silently finds no workflows to check — an empty glob
    would make every parametrized test below collect zero cases and pass."""
    assert WORKFLOW_DIR.is_dir(), f"{WORKFLOW_DIR} is missing"

    names = {path.name for path in _workflow_files()}
    assert {"ci.yml", "e2e.yml"} <= names, f"expected ci.yml and e2e.yml, found {sorted(names)}"


def test_justfile_recipes_parse() -> None:
    """The anti-vacuity guard for this whole module.

    Every other test here asks "is this recipe real?" against `_justfile_recipes()`. If
    `_RECIPE` ever stops matching (a justfile reformat, a `just` syntax change, a bad edit to
    the pattern), that set goes empty or near-empty — `test_ci_workflow_runs_the_local_gate`'s
    subset checks and `test_every_just_invocation_resolves`'s membership checks would start
    failing loudly, but the failure would read as "CI is broken" rather than "the parser is".
    Worse, a partial match that keeps the handful of names those tests happen to name would
    hide real drift entirely. So this asserts a *floor* (the justfile has ~50 recipes today)
    rather than merely a non-empty set, and pins the eight recipes the gate is built from.
    """
    recipes = _justfile_recipes()

    assert len(recipes) >= 30, (
        f"only {len(recipes)} recipes parsed out of {JUSTFILE} — the recipe regex has stopped "
        f"matching and every other test in this module is now vacuous: {sorted(recipes)}"
    )
    assert "set" not in recipes, (
        "`set windows-shell := …` / `set positional-arguments := true` are justfile settings, "
        "not recipes — the exclusion in _justfile_recipes() has stopped working"
    )
    assert {
        "lint-api",
        "test-api",
        "lint-web",
        "test-web",
        "build-web",
        "test-e2e",
        "test-matrix",
        "check",
    } <= recipes, f"a gate recipe is missing from the justfile: {sorted(recipes)}"


def test_ci_workflow_runs_the_local_gate() -> None:
    """`ci.yml` must run exactly the five gate recipes — no more (a slow recipe sneaking into
    the push gate) and no fewer (a check quietly dropped from CI while `just check` keeps
    running it locally, which is the drift this plan exists to prevent)."""
    text = (WORKFLOW_DIR / "ci.yml").read_text(encoding="utf-8")
    invoked = _invoked_recipes(text)
    recipes = _justfile_recipes()

    unknown = invoked - recipes
    assert not unknown, f"ci.yml invokes recipes the justfile does not define: {sorted(unknown)}"
    assert invoked == {"lint-api", "test-api", "lint-web", "test-web", "build-web"}, (
        f"ci.yml's recipe set changed: {sorted(invoked)}"
    )


def test_e2e_workflow_runs_both_playwright_suites() -> None:
    """Both Playwright halves must stay in the nightly workflow, on separate matrix legs.
    `playwright.config.ts` documents why they cannot share one uvicorn + SQLite server, so a
    leg dropped from the matrix silently stops testing a whole device set."""
    text = (WORKFLOW_DIR / "e2e.yml").read_text(encoding="utf-8")
    recipes = _justfile_recipes()

    matrix_recipes = {match["name"] for match in _MATRIX_RECIPE.finditer(text)}
    assert matrix_recipes == {"test-e2e", "test-matrix"}, (
        f"e2e.yml's matrix legs changed: {sorted(matrix_recipes)}"
    )
    assert matrix_recipes <= recipes, (
        f"e2e.yml names recipes the justfile does not define: {sorted(matrix_recipes - recipes)}"
    )

    literal = _invoked_recipes(text)
    unknown = literal - recipes
    assert not unknown, f"e2e.yml invokes recipes the justfile does not define: {sorted(unknown)}"


@pytest.mark.parametrize("workflow", _workflow_files(), ids=lambda p: p.name)
def test_every_just_invocation_resolves(workflow: Path) -> None:
    """No workflow may name a recipe that does not exist. `just` fails with a non-obvious
    error for an unknown recipe, and only on the runner — a renamed recipe would otherwise be
    discovered by a red nightly build rather than by the local gate."""
    recipes = _justfile_recipes()

    for line in _uncommented_lines(workflow.read_text(encoding="utf-8")):
        if not re.search(r"\bjust\s", line):
            continue
        if _MATRIX_CALL in line:
            # The one sanctioned indirection; its recipe names are checked as literals by
            # test_e2e_workflow_runs_both_playwright_suites.
            continue
        match = _JUST_CALL.search(line)
        assert match is not None, (
            f"{workflow.name}: `just` invocation is neither a literal recipe nor the verbatim "
            f"`{_MATRIX_CALL}`: {line.strip()!r}"
        )
        assert match["name"] in recipes, (
            f"{workflow.name}: `just {match['name']}` names a recipe the justfile does not "
            f"define: {line.strip()!r}"
        )


@pytest.mark.parametrize("workflow", _workflow_files(), ids=lambda p: p.name)
def test_workflows_never_invoke_a_check_command_directly(workflow: Path) -> None:
    """The drift guard itself.

    The moment a workflow types the underlying command instead of the recipe, CI and
    `just check` are two independent copies of the same intent and they start diverging on the
    next flag change. Comments are searched too, deliberately: a commented-out raw command is
    the thing the next editor uncomments.
    """
    text = workflow.read_text(encoding="utf-8")

    for command in _FORBIDDEN_DIRECT_COMMANDS:
        assert command not in text, (
            f"{workflow.name} invokes `{command}` directly - use the `just` recipe instead, so "
            f"CI and `just check` cannot drift apart"
        )


def test_node_pin_is_a_single_major() -> None:
    """`frontend/.nvmrc` is the one Node pin that both `actions/setup-node` and a local
    `nvm use` read. A workflow that hardcodes `node-version:` alongside it would let CI and
    the dev box run different majors while both look pinned."""
    nvmrc = REPO_ROOT / "frontend" / ".nvmrc"
    assert nvmrc.is_file(), f"{nvmrc} is missing"

    pin = nvmrc.read_text(encoding="utf-8").strip()
    assert pin.isdigit(), f".nvmrc should hold a bare major version, got {pin!r}"
    assert int(pin) >= 24, f"README documents Node 24+, .nvmrc pins {pin}"

    for workflow in _workflow_files():
        text = workflow.read_text(encoding="utf-8")
        if "setup-node" not in text:
            continue
        assert "node-version-file: frontend/.nvmrc" in text, (
            f"{workflow.name} sets up Node without reading frontend/.nvmrc — a hardcoded "
            "`node-version:` can drift from the pin file"
        )


# --- Regex-boundary coverage --------------------------------------------------------------
# The tests above only ever exercise this module's regexes against the real justfile and the
# real workflow files, which cover the happy path they were written against. The helpers
# below feed the same regexes synthetic text to pin the edge cases the implementer flagged
# as unverified risk: does `_RECIPE` exclude "set" by exact name rather than by prefix, does
# it survive a colon inside a quoted default, does `_JUST_CALL` false-positive on English
# prose, does `_uncommented_lines` handle indented comments, does `_MATRIX_RECIPE` require
# the value alone on its line, is the forbidden-command check substring- or token-based, and
# does the Node-pin check actually verify `setup-node` scoping (it does not).


def test_recipe_regex_excludes_set_by_name_not_by_prefix() -> None:
    """`_justfile_recipes()` drops the literal name `"set"`, not anything merely starting
    with it. A recipe genuinely named e.g. `settings:` must still be picked up — the
    existing exclusion is `- {"set"}` (exact-match), but nothing exercised that it is
    precise rather than an accidental prefix check."""
    text = "settings:\n    echo hi\n\nset positional-arguments := true\n"
    names = {match["name"] for match in _RECIPE.finditer(text)} - {"set"}
    assert names == {"settings"}


def test_recipe_regex_matches_across_quoted_default_containing_a_colon() -> None:
    """A recipe parameter default that itself contains a colon (e.g. a URL) still leaves a
    literal `:` later on the line for the regex to anchor on, so the recipe is still found.
    The real justfile has no such recipe today, so nothing else exercises this path — a
    future recipe like `drill target="http://host:port":` must still parse."""
    text = 'drill target="http://example.com":\n    echo run\n'
    names = {match["name"] for match in _RECIPE.finditer(text)}
    assert names == {"drill"}


def test_recipe_regex_ignores_indented_lines() -> None:
    """A tab-indented recipe-body line that happens to start with a lowercase word and a
    colon (e.g. an `echo` referencing a URL) must never be mistaken for a recipe
    declaration — real recipe declarations only ever sit at column 0."""
    text = "real-recipe:\n\techo 'see https://example.com:8080 for details'\n"
    names = {match["name"] for match in _RECIPE.finditer(text)}
    assert names == {"real-recipe"}


def test_just_call_regex_false_positive_on_english_prose() -> None:
    """Documents the false-positive risk named in this module's own header: `_JUST_CALL`
    cannot distinguish the command word "just" from the English adverb. A `run:` line or
    unstripped inline comment reading "...this is just fine..." is read as an invocation of
    a recipe named `fine`. This currently only ever *fails loud* — an unknown-recipe or
    exact-set assertion trips downstream — never silently, so it is a known, accepted
    sharp edge rather than a drift hole. Pinned so a future regex change doesn't quietly
    alter this behavior one way or the other without a test noticing."""
    match = _JUST_CALL.search("this message is just fine for everyone")
    assert match is not None
    assert match["name"] == "fine"


def test_invoked_recipes_captures_multiple_calls_on_one_line() -> None:
    """A chained shell line (`just lint-api && just test-api`) must surface both recipe
    names, not just the first. `_invoked_recipes` iterates `finditer` per line — this pins
    that behavior so a future refactor to `.search()` (first match only) would be caught
    here instead of silently dropping the second recipe from every drift check built on
    this helper."""
    invoked = _invoked_recipes("run: just lint-api && just test-api\n")
    assert invoked == {"lint-api", "test-api"}


def test_uncommented_lines_strips_indented_comments_but_keeps_inline_trailing_ones() -> None:
    """`_uncommented_lines` drops any line whose *stripped* content starts with `#`
    (indented full-line comments included), and deliberately leaves a trailing inline
    comment on a real `run:` line untouched — per the module docstring, only full-line
    comments are prose the invocation scanner should ignore."""
    text = "    # a full-line comment, indented\nrun: just test-api  # -x mirrors just check\n"
    lines = _uncommented_lines(text)
    assert lines == ["run: just test-api  # -x mirrors just check"]


def test_matrix_recipe_regex_requires_recipe_value_alone_on_its_line() -> None:
    r"""`_MATRIX_RECIPE` anchors on `\s*$`, so a `recipe:` line that later grows an inline
    trailing comment (a plausible future edit) stops matching entirely rather than matching
    a truncated name. That failure is loud — `test_e2e_workflow_runs_both_playwright_suites`
    would see a shrunken matrix-recipe set and its equality assertion would trip — but
    nothing previously pinned *why*, so this documents the exact regex boundary."""
    clean = "          - recipe: test-e2e\n"
    commented = "          - recipe: test-e2e  # note\n"
    assert {m["name"] for m in _MATRIX_RECIPE.finditer(clean)} == {"test-e2e"}
    assert {m["name"] for m in _MATRIX_RECIPE.finditer(commented)} == set()


def test_forbidden_direct_command_check_is_substring_based() -> None:
    """The forbidden-command guard (`test_workflows_never_invoke_a_check_command_directly`)
    is a plain substring search, so it also catches a raw command that *extends* a
    forbidden one (`uv run pytest --version`, `npm run test:unit`) — a stricter
    exact-token check would miss these. That over-breadth is intentional (any raw
    invocation of the underlying tool is exactly what the guard exists to forbid), but it
    was undocumented by a test; this pins it for every entry in the tuple."""
    for command in _FORBIDDEN_DIRECT_COMMANDS:
        assert command in f"{command} --extra-flag"


def test_node_pin_substring_check_does_not_verify_setup_node_with_block_scoping() -> None:
    """Highest-risk gap named in the implementation handoff: `test_node_pin_is_a_single_major`
    only checks that `node-version-file: frontend/.nvmrc` appears *somewhere* in a workflow
    file that also mentions `setup-node` — not that the substring sits inside that specific
    step's `with:` block. This builds a workflow where a `setup-node` step hardcodes
    `node-version: '18'` and the pin file is only referenced in an unrelated comment
    elsewhere in the same text, and shows the production check's exact logic (`"setup-node"
    in text` and `"node-version-file: frontend/.nvmrc" in text`, mirrored here since it is
    inlined in `test_node_pin_is_a_single_major` rather than factored into a helper) would
    currently accept it. This is a known, currently-accepted gap in the guard, not a defect
    this test fixes — it exists so the gap stays visible instead of silently trusted."""
    bogus_workflow = (
        "jobs:\n"
        "  frontend:\n"
        "    steps:\n"
        "      - uses: actions/setup-node@v6\n"
        "        with:\n"
        "          node-version: '18'\n"
        "      # unrelated comment mentioning node-version-file: frontend/.nvmrc\n"
    )
    assert "setup-node" in bogus_workflow
    assert "node-version-file: frontend/.nvmrc" in bogus_workflow
