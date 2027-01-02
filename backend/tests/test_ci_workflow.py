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

import itertools
import re
import tomllib
from pathlib import Path

import pytest
from repo_docs import JUSTFILE, REPO_ROOT
from repo_docs import RECIPE as _RECIPE
from repo_docs import justfile_recipes as _justfile_recipes

WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"
UV_LOCK = REPO_ROOT / "backend" / "uv.lock"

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

# A recipe declaration split into its parameters (before the `:`) and its dependencies (after).
# `check-e2e-smoke +specs: build-web` therefore yields deps `["build-web"]`, not `["+specs"]`.
# Only bare dependency names are understood: `just` also allows `(dep arg)` call syntax, which
# nothing in this justfile uses — test_recipe_dependencies_parse pins that assumption.
_RECIPE_LINE = re.compile(
    r"^(?P<name>[a-z][a-z0-9-]*)(?:\s+[^:\n]*)?:(?P<deps>[^\n]*)$",
    re.MULTILINE,
)

# Recipes no agent-run tier may reach, transitively or otherwise. Each is minutes long on its
# own (test-e2e 15m18s, test-matrix 8m12s as of 2026-09-05) and `implement_guard.py` kills any
# single Bash command at 600s while a plan checkpoint is in flight.
#
# `test-matrix-fast` is deliberately absent: two profiles at 39 tests each is a fraction of
# `test-matrix`'s five, comfortably inside the ceiling, so a plan touching shared layout or the
# bottom bar is meant to be able to name it in its `## Verification` block. It is still not
# reachable from `check-fast` — only `check-full` depends on it, and that is in this set.
_OVER_CEILING = frozenset({"test-e2e", "test-matrix", "check", "check-full", "drill-onboarding"})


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


def _recipe_deps() -> dict[str, list[str]]:
    """Every recipe name in the justfile mapped to its declared dependencies, in order."""
    text = JUSTFILE.read_text(encoding="utf-8")
    return {
        match["name"]: match["deps"].split()
        for match in _RECIPE_LINE.finditer(text)
        if match["name"] != "set"
    }


def _recipe_body(name: str) -> str:
    """The indented body lines of one justfile recipe, verbatim."""
    text = JUSTFILE.read_text(encoding="utf-8")
    match = re.search(
        rf"^{re.escape(name)}(?:\s+[^:\n]*)?:[^\n]*\n(?P<body>(?:^[ \t].*\n?)+)",
        text,
        re.MULTILINE,
    )
    assert match is not None, f"recipe body for `{name}` not found in {JUSTFILE}"
    return match["body"]


def _transitive_deps(name: str, deps: dict[str, list[str]]) -> set[str]:
    """Every recipe reachable from `name`, excluding `name` itself. Cycle-safe."""
    seen: set[str] = set()
    stack = list(deps.get(name, []))
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(deps.get(current, []))
    return seen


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
    rather than merely a non-empty set, and pins the recipes the gate is built from.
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
        "test-api-fast",
        "test-api-ops",
        "lint-web",
        "test-web",
        "build-web",
        "test-e2e",
        "test-matrix",
        "test-matrix-fast",
        "check",
    } <= recipes, f"a gate recipe is missing from the justfile: {sorted(recipes)}"


def test_ci_workflow_runs_the_local_gate() -> None:
    """`ci.yml` must run exactly the gate recipes plus the secret scan — no more (a slow recipe
    sneaking into the push gate) and no fewer (a check quietly dropped from CI while `just check`
    keeps running it locally, which is the drift this plan exists to prevent)."""
    text = (WORKFLOW_DIR / "ci.yml").read_text(encoding="utf-8")
    invoked = _invoked_recipes(text)
    recipes = _justfile_recipes()

    unknown = invoked - recipes
    assert not unknown, f"ci.yml invokes recipes the justfile does not define: {sorted(unknown)}"
    assert invoked == {
        "lint-api",
        "test-api",
        "lint-worker",
        "test-worker",
        "lint-web",
        "test-web",
        "build-web",
        "secret-scan",
    }, f"ci.yml's recipe set changed: {sorted(invoked)}"


def test_worker_image_workflow_runs_the_smoke_recipe_on_worker_changes() -> None:
    """`ci.yml` tests the transcriber against a fake engine, so this workflow is the only thing
    that builds the image. Losing a path filter would skip the pushes or the PRs it exists for."""
    text = (WORKFLOW_DIR / "worker-image.yml").read_text(encoding="utf-8")

    assert _invoked_recipes(text) == {"smoke-worker"}
    for path in ("worker/transcriber/**", ".github/workflows/worker-image.yml"):
        assert text.count(f"- '{path}'") == 2, f"`{path}` must filter both push and pull_request"


def test_compose_smoke_workflow_runs_both_smoke_recipes() -> None:
    """The only CI job that builds the app image and follows the quickstart; both recipes must
    run, and on pull requests (it is unfiltered on purpose)."""
    path = WORKFLOW_DIR / "compose-smoke.yml"
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    assert {"smoke", "quickstart-smoke"} <= _invoked_recipes(text)
    assert re.search(r"^\s*pull_request:", text, re.MULTILINE)


def test_release_image_workflow_publishes_only_from_version_tags() -> None:
    """Each assertion pins a way a release goes wrong: a publish from a pull request or a fork
    (the `PUBLISH` gate), a pre-release moving `latest`, a cache-poisoned release image, or an
    image whose tag disagrees with the version `/api/health` reports or `frontend/package.json`
    declares."""
    text = (WORKFLOW_DIR / "release-image.yml").read_text(encoding="utf-8")

    assert "tags: ['v*']" in text
    publish = next(line for line in text.splitlines() if line.strip().startswith("PUBLISH:"))
    assert "github.event_name == 'push'" in publish
    assert "startsWith(github.ref, 'refs/tags/v')" in publish
    assert "github.repository == 'TheGeneCode/EverTold'" in publish
    assert "push: ${{ env.PUBLISH == 'true' }}" in text
    assert "if: env.PUBLISH == 'true'" in _step_block(text, "Login to GHCR")
    assert "flavor: latest=false" in text
    latest = next(line for line in text.splitlines() if "value=latest" in line)
    assert "!contains(github.ref_name, '-')" in latest
    assert "platforms: linux/amd64,linux/arm64" in text
    assert "cache-from" not in text
    assert "cache-to" not in text
    assert "backend/src/evertold/__init__.py" in text
    assert "frontend/package.json" in _step_block(text, "Tag matches the app version")


def test_release_image_workflow_builds_on_image_input_changes() -> None:
    """arm64 is built nowhere else, so a change to anything the image is built from must run the
    two-platform build on the pull request. Filter on `pull_request` only (a tag push is never
    path-filtered), so each path appears once."""
    text = (WORKFLOW_DIR / "release-image.yml").read_text(encoding="utf-8")
    for path in (
        "Dockerfile",
        ".dockerignore",
        "backend/uv.lock",
        "frontend/package-lock.json",
        "scripts/entrypoint.sh",
        ".github/workflows/release-image.yml",
    ):
        assert text.count(f"- '{path}'") == 1, f"`{path}` must filter pull_request exactly once"


_USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(\S+)")
_PINNED_ACTION = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


@pytest.mark.parametrize("workflow", _workflow_files(), ids=lambda p: p.name)
def test_every_third_party_action_is_pinned_to_a_commit_sha(workflow: Path) -> None:
    """A moving tag lets an upstream retag change what runs with this repo's token, and the
    release workflow holds `packages: write`."""
    for line in _uncommented_lines(workflow.read_text(encoding="utf-8")):
        match = _USES.match(line)
        if match is None or match[1].startswith("./"):
            continue
        assert _PINNED_ACTION.match(match[1]), f"{workflow.name}: `{match[1]}` is not SHA-pinned"


@pytest.mark.parametrize("workflow", _workflow_files(), ids=lambda p: p.name)
def test_every_checkout_drops_the_job_token(workflow: Path) -> None:
    """By default `actions/checkout` leaves the job token in the git config, where any later step
    (an npm install script, a test) can read it. No step here needs git credentials."""
    lines = _uncommented_lines(workflow.read_text(encoding="utf-8"))
    for index, line in enumerate(lines):
        if "uses: actions/checkout@" not in line:
            continue
        step = list(
            itertools.takewhile(
                lambda text: text.strip() and not text.lstrip().startswith("- "),
                lines[index + 1 :],
            )
        )
        assert "persist-credentials: false" in [text.strip() for text in step], (
            f"{workflow.name}: checkout without `persist-credentials: false`"
        )


def test_dependabot_auto_merge_waits_on_every_pull_request_workflow() -> None:
    """The auto-merge gives up while any check is pending, so every workflow that can still be
    running on a PR has to trigger it again, or the PR stays open forever."""
    pull_request_names = {
        match["name"].strip()
        for path in _workflow_files()
        if re.search(r"^  pull_request:", text := path.read_text(encoding="utf-8"), re.MULTILINE)
        and (match := re.search(r"^name:(?P<name>.*)$", text, re.MULTILINE))
    }
    auto_merge = (WORKFLOW_DIR / "dependabot-auto-merge.yml").read_text(encoding="utf-8")
    listed = re.search(r"^\s*workflows:\s*\[(?P<names>[^\]]*)\]", auto_merge, re.MULTILINE)
    assert listed is not None, "auto-merge no longer has an inline `workflows: [...]` list"
    triggers = {name.strip() for name in listed["names"].split(",")}

    assert {"CI", "Worker image"} <= pull_request_names, (
        f"the pull_request scan found only {sorted(pull_request_names)}"
    )
    assert pull_request_names <= triggers, (
        f"auto-merge never re-triggers on: {sorted(pull_request_names - triggers)}"
    )


def test_no_check_tier_requires_docker_for_the_worker() -> None:
    """`smoke-worker` needs a running Docker, so the local gates must not reach it."""
    deps = _recipe_deps()

    assert "smoke-worker" in deps
    for tier in ("check-fast", "check-full"):
        assert "smoke-worker" not in _transitive_deps(tier, deps), f"{tier} reaches smoke-worker"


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


_BROWSER_INSTALL = re.compile(r"npx playwright install (?P<browsers>[a-z][a-z ]*?)\s*$", re.M)


def test_setup_downloads_the_browsers_the_e2e_workflow_downloads() -> None:
    """Each @playwright/test version pins its own browser build. CI downloads it every run, so
    a Dependabot bump stays green there while every local `test-e2e` test fails at launch with
    "Executable doesn't exist" unless `just setup` downloads the same browsers."""
    workflow = _BROWSER_INSTALL.findall((WORKFLOW_DIR / "e2e.yml").read_text(encoding="utf-8"))
    setup = _BROWSER_INSTALL.findall(_recipe_body("setup"))
    assert workflow, "e2e.yml no longer runs `npx playwright install`; update this test"
    assert setup, "`just setup` no longer downloads the Playwright browsers"
    assert {frozenset(b.split()) for b in setup} == {frozenset(b.split()) for b in workflow}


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
    assert int(pin) >= 24, f"CONTRIBUTING documents the .nvmrc Node pin; it pins {pin}"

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


# --- Verification-tier guards --------------------------------------------------------------
# `just check` used to be a single ~30-minute recipe, unrunnable inside /implement-plan's 600s
# ceiling (docs/TEST-PERFORMANCE.md §T2). It is now three tiers — check-fast, check-e2e-smoke,
# check-full — plus `check` as a back-compat alias. These tests keep the split from drifting:
# check-fast must never grow a slow dependency, check-full must never lose one, and check must
# keep meaning check-full.


def test_recipe_dependencies_parse() -> None:
    """The anti-vacuity guard for `_RECIPE_LINE`, mirroring `test_justfile_recipes_parse`'s
    role for `_RECIPE`. Every tier test below is built on `_recipe_deps()`; if the regex ever
    stops matching, those tests would go vacuously true instead of failing loudly."""
    deps = _recipe_deps()

    assert len(deps) >= 30, (
        f"only {len(deps)} recipes parsed out of {JUSTFILE} — _RECIPE_LINE has stopped "
        f"matching and every dependency test in this module is now vacuous: {sorted(deps)}"
    )
    assert set(deps) == _justfile_recipes(), (
        "_RECIPE_LINE and _RECIPE disagree on which names are recipes: "
        f"{set(deps) ^ _justfile_recipes()}"
    )
    assert deps["check-ops"] == ["compose-check", "prod-profile-check", "smoke", "quickstart-smoke"]
    assert deps["test-e2e"] == ["build-web"]


def test_verification_tiers_exist() -> None:
    """The three tiers plus the back-compat alias must all be real justfile recipes."""
    assert {"check-fast", "check-e2e-smoke", "check-full", "check"} <= _justfile_recipes()


def test_check_is_an_alias_for_check_full() -> None:
    """`check` must keep meaning exactly `check-full` — docs/DEVELOPMENT.md, docs/UX-AUDIT.md and
    completed plans under plans/complete/ all say `just check` and rely on that meaning."""
    assert _recipe_deps()["check"] == ["check-full"]


def test_check_full_still_runs_the_whole_gate() -> None:
    """Tiering was allowed to change *where* coverage runs, never to drop any of it — a
    recipe quietly missing from check-full would silently shrink the human pre-push gate.

    The device-matrix leg is `test-matrix-fast`, not `test-matrix` (docs/TEST-PERFORMANCE.md
    §T5): the three profiles it leaves out have no recorded finding between them and are still
    run every night by e2e.yml. That narrowing is legitimate *only* while the nightly leg stays
    at the full five and the local set stays a subset of it, which is what the two tests below
    enforce; without them this equality alone would let the trim widen into a real loss.
    """
    assert _recipe_deps()["check-full"] == [
        "lint-api",
        "test-api",
        "lint-web",
        "test-web",
        "lint-worker",
        "test-worker",
        "test-e2e",
        "test-matrix-fast",
        "audit",
    ]


def _matrix_projects(recipe: str) -> set[str]:
    """The `--project=` names a device-matrix recipe passes to Playwright."""
    return set(re.findall(r"--project=([a-z0-9-]+)", _recipe_body(recipe)))


def test_the_local_device_matrix_is_a_subset_of_the_nightly_one() -> None:
    """`test-matrix-fast` may only ever *narrow* `test-matrix`, never diverge from it.

    T5 traded local duplication for nightly-only coverage of `android-pixel`, `ipad` and
    `laptop-small`, and that trade is honest exactly as long as every profile a developer
    stops running is still run by the nightly leg. A project added to `test-matrix-fast` but
    not to `test-matrix` would be a profile CI never sees; the subset check is what makes the
    "no coverage is lost" claim in the justfile and docs/TEST-PERFORMANCE.md structural rather
    than remembered.
    """
    full = _matrix_projects("test-matrix")
    local = _matrix_projects("test-matrix-fast")

    assert full == {
        "iphone-200pct",
        "android-pixel",
        "android-pixel-200pct",
        "ipad",
        "laptop-small",
    }, f"the nightly device matrix changed shape: {sorted(full)}"
    assert local, "test-matrix-fast pins no --project= at all, so it runs all seven projects"
    assert local < full, (
        f"test-matrix-fast must be a strict subset of test-matrix; it names "
        f"{sorted(local - full)} which the nightly five-profile leg never runs"
    )


def test_the_local_device_matrix_keeps_both_font_scale_profiles() -> None:
    """The 200% profiles are the trim's whole justification and may not be trimmed away.

    They are the only two device-matrix profiles with a finding on record (docs/UX-AUDIT.md
    findings 2 and 4, both reproducible only at `fontScale: 2`). Finding 2's regression lock,
    `ux-rules.spec.ts`'s "every tab stays on screen and clear of the content at any font
    scale", runs on every project but only reaches the layout state that failed at 200%.
    Keeping one of each engine is load-bearing too: `perf.spec.ts` and `a11y.spec.ts`'s
    focus-ring walk both skip on WebKit, so dropping the Chromium half would quietly take them
    out of the local pass.
    """
    local = _matrix_projects("test-matrix-fast")
    assert local == {"iphone-200pct", "android-pixel-200pct"}, (
        f"test-matrix-fast's profile set changed: {sorted(local)} — the 200% font-scale pair "
        "is the evidence-backed reason this recipe exists at all (docs/TEST-PERFORMANCE.md §T5)"
    )


def test_check_fast_stays_inside_the_600s_ceiling() -> None:
    """check-fast is what /implement-plan Step 4 runs synchronously; `implement_guard.py`
    denies backgrounding while a plan checkpoint is in flight and caps a Bash call at 600s.
    Nothing in _OVER_CEILING may be reachable from check-fast, directly or transitively — a
    transitively added test-e2e (e.g. through a future shared dependency) must be caught just
    as loudly as a direct one. The backend leg is deliberately `test-api-fast`, not `test-api`
    — the `ops`-deselecting variant (docs/TEST-PERFORMANCE.md §T4) — so this gate cannot hit
    the MSYS/xdist `bash -n` timeout flake the unfiltered suite reproduced on this box."""
    deps = _recipe_deps()

    assert deps["check-fast"] == [
        "lint-api",
        "test-api-fast",
        "lint-web",
        "test-web",
        "lint-worker",
        "test-worker",
    ]

    reachable = _transitive_deps("check-fast", deps)
    over_ceiling = reachable & _OVER_CEILING
    assert not over_ceiling, (
        f"check-fast can reach {sorted(over_ceiling)}, which implement_guard.py's 600s cap on "
        "a synchronous Bash call during /implement-plan cannot survive — narrow the dependency "
        "instead of raising this ceiling"
    )


def test_check_e2e_smoke_requires_a_spec_and_pins_both_projects() -> None:
    """A bare `just check-e2e-smoke` must fail fast (`+specs`, not `*specs`) rather than
    silently running the entire 15-minute Playwright suite, and the recipe must pin the same
    two functional projects `test-e2e` pins rather than letting a spec fan out across the
    five-profile device matrix too."""
    text = JUSTFILE.read_text(encoding="utf-8")
    assert "check-e2e-smoke +specs: build-web" in text
    assert "--project=desktop-chromium" in text
    assert "--project=mobile-iphone" in text
    assert '"$@"' in text


def test_recipe_line_regex_reads_params_and_deps_apart() -> None:
    """`+specs` is a parameter, not a dependency, and the indented body line must never be
    mistaken for a declaration — proving `_RECIPE_LINE` splits `check-e2e-smoke +specs:
    build-web` the same way a human reading `name params: dependencies` would."""
    text = 'check-e2e-smoke +specs: build-web\n    cd frontend && npx playwright test "$@"\n'
    matches = list(_RECIPE_LINE.finditer(text))
    assert len(matches) == 1
    assert matches[0]["name"] == "check-e2e-smoke"
    assert matches[0]["deps"].split() == ["build-web"]


def test_recipe_line_regex_deps_corrupted_by_a_quoted_colon_default() -> None:
    """Known, currently-harmless gap in `_RECIPE_LINE`'s deps capture group, named as
    unverified risk #1 in the implementation handoff: `_RECIPE`'s params-vs-rest split stops
    at the *first* colon on the line (proven by
    `test_recipe_regex_matches_across_quoted_default_containing_a_colon`), and `_RECIPE_LINE`
    shares that exact same greedy-up-to-first-colon structure for its own params group. So a
    hypothetical future recipe with a quoted default containing a colon (that sibling test's
    own docstring names this shape: `drill target="http://host:port":`) has its `deps` group
    truncated at the colon *inside* the quoted string, not the recipe's real trailing colon —
    capturing a garbage fragment of the URL as a bogus "dependency" instead of the recipe's
    actual (here, absent) dependency list.

    This is harmless today only because no real justfile recipe has such a default, and
    because the resulting garbage string can never coincidentally equal a real recipe name, so
    it can never falsely satisfy or falsely trip an `_OVER_CEILING` membership check. It is
    pinned here, not fixed, because fixing it (e.g. requiring the params group to balance
    quotes) is out of scope for a guard whose only current job is three specific recipes that
    don't hit this shape — see `_RECIPE_LINE`'s own comment: "Only bare dependency names are
    understood."
    """
    text = 'drill target="http://example.com:8080":\n    echo run\n'
    matches = list(_RECIPE_LINE.finditer(text))
    assert len(matches) == 1
    assert matches[0]["name"] == "drill"
    # The correct answer would be an empty deps list; this pins what actually comes out.
    assert matches[0]["deps"].split() == ['//example.com:8080":']


def test_transitive_deps_catches_an_indirectly_reachable_over_ceiling_recipe() -> None:
    """Unverified risk #1 (second half) from the implementation handoff: every test built on
    `_OVER_CEILING` so far only ever exercises it against the real justfile, where every
    currently-slow recipe happens to be a *direct* dependency of whatever names it. That
    leaves the actual claim behind `_transitive_deps` — that a slow recipe hidden two or more
    hops away is caught just as loudly as a direct one — unproven. A synthetic, hand-built
    deps dict closes that gap without touching the real justfile at all.
    """
    deps = {
        "check-fast": ["helper-a"],
        "helper-a": ["helper-b"],
        "helper-b": ["test-e2e"],
        "test-e2e": [],
    }
    reachable = _transitive_deps("check-fast", deps)
    assert reachable == {"helper-a", "helper-b", "test-e2e"}
    assert reachable & _OVER_CEILING == {"test-e2e"}, (
        "a transitively (not directly) reachable over-ceiling recipe must still trip the "
        "intersection check"
    )


def test_check_fast_transitive_deps_are_free_of_audit() -> None:
    """Unverified risk #3 from the implementation handoff: `audit` is deliberately absent from
    `_OVER_CEILING` (it is network-bound and advisory-database-backed, not merely slow — see
    the `audit` recipe's own comment), so the intersection check in
    `test_check_fast_stays_inside_the_600s_ceiling` would not catch `audit` sneaking into
    check-fast's transitive closure through some future shared dependency; that test's direct
    `deps["check-fast"] == [...]` equality only catches `audit` being added *directly*. This is
    a separate, explicit assertion against the literal name, proving check-fast is free of
    `audit` beyond the direct four-recipe list already asserted elsewhere.
    """
    deps = _recipe_deps()
    reachable = _transitive_deps("check-fast", deps)
    assert "audit" not in reachable, (
        "check-fast can reach `audit` transitively — a network-bound, advisory-database-backed "
        "check has no business running inside /implement-plan's synchronous 600s gate"
    )


def test_check_e2e_smoke_forwards_extra_args_after_both_pinned_projects() -> None:
    """Unverified risk #2 from the implementation handoff: `check-e2e-smoke`'s header comment
    claims an extra `--project=` flag the caller passes *adds* a project rather than replacing
    the two pinned ones. That is Playwright's own CLI argument-parsing behavior (every
    `--project` flag accumulates into one filter list), and this text-based, no-subprocess
    module cannot invoke `npx playwright test` to independently confirm it — doing so is
    explicitly out of scope here (the plan's own live proof used
    `check-e2e-smoke e2e/revoke.spec.ts`, one spec, no extra `--project=`, and is not repeated
    by this suite).

    What this DOES prove at the text level is the structural precondition the claim depends
    on: the two pinned `--project=` flags sit *before* `"$@"` on the same command line, as
    literal tokens Playwright sees ahead of anything the caller forwards — not inside a string
    the shell could re-split, and not after a `--` that would make Playwright stop parsing
    options. If a future edit moved `"$@"` ahead of the pinned flags, or interposed a `--`
    between them, the reasoning behind the "adds" claim would change even though the comment
    might not — this test would catch that structural drift, though not a change in
    Playwright's own multi-`--project` semantics.
    """
    text = JUSTFILE.read_text(encoding="utf-8")
    match = re.search(
        r"^check-e2e-smoke \+specs: build-web\n(?P<body>(?:^[ \t].*\n?)+)",
        text,
        re.MULTILINE,
    )
    assert match is not None, "check-e2e-smoke recipe body not found in justfile"
    body = match["body"]
    assert body.count("npx playwright test") == 1, (
        f"expected exactly one playwright invocation in check-e2e-smoke's body, got: {body!r}"
    )
    project_a = body.index("--project=desktop-chromium")
    project_b = body.index("--project=mobile-iphone")
    args_forward = body.index('"$@"')
    assert project_a < project_b < args_forward, (
        'the pinned --project flags must precede "$@" on check-e2e-smoke\'s command line so '
        f"forwarded args land after both, not between or before them: {body!r}"
    )


# --- Marker-slicing guards -----------------------------------------------------------------
# `ops` and `slow` markers (docs/TEST-PERFORMANCE.md §T4) split the backend suite into a
# `test-api-fast` tier check-fast runs and a `test-api-ops` tier it does not. These tests keep
# the three recipes (`test-api`, `test-api-fast`, `test-api-ops`) and their flags from
# drifting apart from that split.


def test_recipe_body_helper_reads_a_known_body() -> None:
    """Anti-vacuity: `_recipe_body("test-api")` contains `uv run pytest` and does not bleed
    into the following `test-api-fast` recipe's `-m "not ops"` — proving the regex anchors on
    the exact name and stops at the next declaration."""
    body = _recipe_body("test-api")
    assert "uv run pytest" in body
    assert '-m "not ops"' not in body


def test_test_api_runs_the_whole_backend_suite_unfiltered() -> None:
    """The recipe `check-full`, `ci-api` and `ci.yml` all reach must never grow a marker
    filter — a `-m` flag here would silently shrink the human pre-push gate and CI."""
    assert " -m " not in _recipe_body("test-api")


def test_test_api_fast_deselects_exactly_ops() -> None:
    """`test-api-fast` is check-fast's backend leg: it must deselect the `ops` marker and
    keep running under xdist for speed."""
    body = _recipe_body("test-api-fast")
    assert '-m "not ops"' in body
    assert "-n auto" in body


def test_test_api_ops_selects_ops_and_runs_serially() -> None:
    """Pins the serial choice against the MSYS/xdist flake: someone "optimising" the ops
    recipe with `-n auto` would reintroduce the documented `bash -n` timeout flake."""
    body = _recipe_body("test-api-ops")
    assert "-m ops" in body
    assert "-n " not in body


def test_ci_runs_the_unfiltered_backend_suite() -> None:
    """The push gate must stay unconditional: `ci.yml` runs `test-api`, never the
    `ops`-deselecting `test-api-fast`."""
    text = (WORKFLOW_DIR / "ci.yml").read_text(encoding="utf-8")
    invoked = _invoked_recipes(text)
    assert "test-api-fast" not in invoked
    assert "test-api" in invoked


def test_ci_api_reproducer_stays_unfiltered() -> None:
    """The Linux reproducer must reproduce the full CI run, not the ops-deselecting tier."""
    body = _recipe_body("ci-api")
    assert 'just lint-api test-api"' in body
    assert "test-api-fast" not in body


def test_e2e_workflow_disables_core_dump_capture_before_the_suite() -> None:
    """A browser subprocess that crashes mid-suite must not be able to fill the runner's disk.

    `ubuntu-24.04` pipes cores to systemd-coredump with the rlimit argument hard-coded to
    unlimited (`core_pattern` ends `... 9223372036854775808 %h %d`), so `ulimit -c 0` does
    nothing. Each WebKit/Chromium subprocess crash then writes its ~6 GB raw core to `/`
    (≈11.5 GB free) before compressing it, and one large or two overlapping cores killed the
    nightly run with ENOSPC while every test was green (2026-09-11, 2026-09-27). The dumps are
    never read — the VM is discarded — so collection must be off before `Run the suite`, and the
    crashes themselves must still be listed afterwards rather than silently vanish.
    """
    text = (WORKFLOW_DIR / "e2e.yml").read_text(encoding="utf-8")
    code = "\n".join(_uncommented_lines(text))

    suite = code.find(f"run: {_MATRIX_CALL}")
    assert suite != -1, "e2e.yml's `Run the suite` step is missing"
    before, after = code[:suite], code[suite:]

    for setting in ("Storage=none", "ProcessSizeMax=0"):
        assert setting in before, (
            f"e2e.yml must write systemd-coredump's `{setting}` before the suite runs"
        )
    assert "/etc/systemd/coredump.conf.d/" in before, (
        "the coredump settings must land in a coredump.conf drop-in, where systemd-coredump "
        "reads them on every crash"
    )
    assert "coredumpctl list" in after, (
        "e2e.yml must list the crashes after the suite so disabling collection hides nothing"
    )


# --- Nightly-minutes guards -----------------------------------------------------------------
# EverTold is a private repo, so Actions minutes are billed. In October 2026 the nightly E2E
# run was 82% of all minutes used: it re-tested an unchanged HEAD 24 nights out of 27, and one
# hung browser install burned a whole 60-minute job. These pin the two fixes.


def _step_block(text: str, name: str) -> str:
    """The lines of the workflow step whose `name:` is exactly `name`, verbatim.

    Runs from the step's `- name:` line to the next list item. Comment lines between steps are
    swept in, which is harmless for key lookups.
    """
    match = re.search(
        rf"^[ \t]*- name: {re.escape(name)}[ \t]*\n(?P<body>(?:(?![ \t]*- ).*\n?)*)",
        text,
        re.MULTILINE,
    )
    assert match is not None, f"step `{name}` not found"
    return match["body"]


def test_step_block_helper_stops_at_the_next_step() -> None:
    """Anti-vacuity for `_step_block`: a helper that swallowed the following step would let the
    timeout test pass on some other step's `timeout-minutes`."""
    text = (
        "      - name: First\n"
        "        timeout-minutes: 3\n"
        "        run: echo a\n"
        "      - name: Second\n"
        "        run: echo b\n"
    )
    body = _step_block(text, "First")
    assert "timeout-minutes: 3" in body
    assert "Second" not in body and "echo b" not in body


def test_e2e_suite_waits_on_the_unchanged_head_gate() -> None:
    """The nightly suites must not re-run a commit that already passed.

    24 of 27 scheduled runs in October 2026 re-tested `5160659`, ~56 billed minutes each, which
    ran the month's Actions allowance dry. The `changed` job compares HEAD with the last
    *successful* run only — comparing against any status would let a red or cancelled night
    suppress the retry — and a manual dispatch must always run.
    """
    text = (WORKFLOW_DIR / "e2e.yml").read_text(encoding="utf-8")
    code = "\n".join(_uncommented_lines(text))

    required = {
        "  changed:\n": "the gate job is missing",
        "needs: changed": "the Playwright job must wait on the gate",
        "needs.changed.outputs.run != 'false'": (
            "the Playwright job must skip only on the gate's explicit `false`; `== 'true'` "
            "would also skip when the gate itself fails or times out"
        ),
        "!cancelled()": (
            "the `if` needs `!cancelled()`: without a status function a failed gate skips "
            "its dependants before the output is even compared"
        ),
        "gh run list": "the gate must ask Actions for the previous run",
        "-w e2e.yml": "the gate must look only at this workflow's runs",
        "-s success": (
            "the gate must compare against the last *successful* run; any other status would "
            "let a red night suppress the retry"
        ),
        '"$GITHUB_EVENT_NAME" = "workflow_dispatch"': "a manual dispatch must always run",
        "actions: read": "the gate's token needs `actions: read` to list runs",
        "GH_TOKEN: ${{ github.token }}": "gh authenticates from GH_TOKEN",
    }
    for needle, why in required.items():
        assert needle in code, f"e2e.yml: {why} (missing `{needle.strip()}`)"
    assert code.index("  changed:\n") < code.index("  playwright:\n")
    gate = code[code.index("  changed:\n") : code.index("  playwright:\n")]
    assert re.search(r"^\s*timeout-minutes:\s*\d+\s*$", gate, re.MULTILINE), (
        "the gate needs its own `timeout-minutes`; a hung `gh` would otherwise bill the "
        "default 360 minutes, the failure this gate exists to prevent"
    )


def test_e2e_gate_fails_open_when_gh_errors() -> None:
    """A gate that errors must run the suite, not skip it.

    Actions' default shell is `bash -e`, so an unguarded failing `$(gh ...)` fails the gate job,
    and a failed `needs` skips every dependent job — one API hiccup would silently drop a
    night's coverage. `|| last=""` leaves `last` empty, which never equals a SHA, so it runs.
    """
    text = (WORKFLOW_DIR / "e2e.yml").read_text(encoding="utf-8")
    code = "\n".join(_uncommented_lines(text))
    assert '|| last=""' in code, (
        "the gate's `gh run list` must fall back to an empty `last` so an API error runs the "
        "suite instead of skipping it under `bash -e`"
    )


def test_e2e_playwright_job_keeps_a_contents_only_token() -> None:
    """The job that runs third-party npm code must never hold an Actions-scoped token.

    Job-level `permissions` replaces the workflow block, so `actions: read` lives on the gate
    job alone and `playwright` keeps the workflow's `contents: read`.
    """
    text = (WORKFLOW_DIR / "e2e.yml").read_text(encoding="utf-8")
    code = "\n".join(_uncommented_lines(text))
    playwright = code[code.index("  playwright:\n") :]
    assert "actions: read" not in playwright, (
        "grant `actions: read` on the `changed` job only, not on `playwright`"
    )


_DEPS_STEP = "Install browser system libraries"
_DOWNLOAD_STEP = "Download Playwright browsers"


@pytest.mark.parametrize(
    ("step", "command"),
    [
        (_DEPS_STEP, "npx playwright install-deps chromium webkit"),
        (_DOWNLOAD_STEP, "npx playwright install chromium webkit"),
    ],
)
def test_e2e_browser_install_steps_have_their_own_timeout(step: str, command: str) -> None:
    """Each half of the browser install must be bounded well below the job's 60 minutes.

    It normally takes ~1 minute; on 2026-10-27 `npx playwright install` hung for 55 and the job
    timeout cancelled the run, wasting the minutes and the night's signal. A bound anywhere near
    60 recreates that.
    """
    text = (WORKFLOW_DIR / "e2e.yml").read_text(encoding="utf-8")
    body = _step_block(text, step)
    assert command in body, f"`{command}` did not land on the `{step}` step"
    match = re.search(r"^\s*timeout-minutes:\s*(\d+)\s*$", body, re.MULTILINE)
    assert match is not None, f"the `{step}` step needs its own `timeout-minutes`"
    assert 1 <= int(match[1]) <= 15, (
        f"the `{step}` timeout must stay far below the job's 60 minutes (normal ~1 min; "
        "the 2026-10-27 hang ran 55)"
    )


def test_e2e_apt_install_runs_inside_the_attempt_timeout() -> None:
    """A timed-out attempt must take its apt-get down with it, or every retry dies on the lock.

    Playwright escalates with `sudo -- sh -c "apt-get ..."`. On the runner (sudo-rs, `use_pty`)
    that puts apt-get in its own session, out of reach of a `timeout` started *outside* sudo:
    on 2026-12-04 attempt 1 crawled on a slow mirror, `timeout 4m npx playwright install
    --with-deps` fired, the orphaned apt-get kept the dpkg lock, and attempts 2 and 3 failed in
    2 s each with "Could not get lock ... held by process 2404 (apt-get)". Running `timeout` as
    root inside sudo makes apt-get part of its process group, so the TERM reaches it (replayed
    in an ubuntu:26.04 container with a throttled real apt-get). `--with-deps` must not come
    back: it re-nests sudo inside the non-root timeout.
    """
    text = (WORKFLOW_DIR / "e2e.yml").read_text(encoding="utf-8")
    code = "\n".join(_uncommented_lines(text))
    assert "--with-deps" not in code, (
        "`playwright install --with-deps` runs apt-get under its own sudo, outside any timeout "
        "wrapped around it; install the libraries with `sudo ... timeout ... install-deps`"
    )
    body = _step_block(text, _DEPS_STEP)
    assert re.search(r"^\s*sudo\b[^\n]*\btimeout \d+m npx playwright install-deps ", body, re.M), (
        "`timeout` must run inside `sudo` so apt-get is in the process group it signals"
    )


def test_e2e_browser_install_retries_each_attempt_under_its_own_timeout() -> None:
    """One slow apt mirror must cost one bounded attempt, not the leg.

    The install pulls 119 MB of apt packages. On 2026-10-27 the same step, in the same run, took
    1 minute on one runner and crawled at ~40 KB/s on another until the 10-minute step cap killed
    it: the mirror's throughput is a property of the runner, not of the repo. Each attempt is
    bounded by `timeout`, up to three are made (apt keeps the .debs it already fetched), and
    `dpkg --configure -a` repairs what the killed attempt left half-unpacked. The step timeout
    must still cover the worst case of all attempts, or it cuts the last retry short.
    """
    text = (WORKFLOW_DIR / "e2e.yml").read_text(encoding="utf-8")
    body = _step_block(text, _DEPS_STEP)

    attempt = re.search(r"timeout (\d+)m npx playwright install-deps ", body)
    assert attempt is not None, "each install attempt must run under its own `timeout <n>m`"
    tries = re.search(r"for attempt in ((?:\d ?)+);", body)
    assert tries is not None, "the install must be wrapped in a bounded `for attempt in ...` loop"
    attempts = len(tries[1].split())
    assert attempts >= 2, "a single attempt is the no-retry shape this test exists to prevent"
    assert "dpkg --configure -a" in body, (
        "a `timeout`-killed install can leave dpkg half-configured and locked against the retry"
    )

    step_cap = re.search(r"^\s*timeout-minutes:\s*(\d+)\s*$", body, re.MULTILINE)
    assert step_cap is not None
    assert int(step_cap[1]) >= int(attempt[1]) * attempts, (
        "the step timeout must cover every attempt, or it truncates the last retry"
    )


def test_e2e_browser_libraries_come_from_the_deb_cache_not_the_mirror() -> None:
    """A slow apt mirror must not decide whether the nightly suite runs.

    On 2026-12-21 the functional leg fetched the ~140 MB webkit library set at ~120 KB/s — an
    18-minute download — and all three 4-minute attempts timed out, while the device-matrix leg
    fetched the same set in 29 s. Retries only help when the mirror stalls briefly, not when it
    is slow for the whole step, so the .debs are restored from the Actions cache into apt's
    archive dir before install-deps and saved straight after it. The save must be the explicit
    `cache/save` step: the plain `actions/cache` post-job hook skips saving on any red job.
    """
    text = (WORKFLOW_DIR / "e2e.yml").read_text(encoding="utf-8")
    code = "\n".join(_uncommented_lines(text))

    key_step = _step_block(text, "Key the browser-library .deb cache")
    assert "$ImageVersion" in key_step and "playwright --version" in key_step, (
        "the cache key must track the runner image and the Playwright version, the two inputs "
        "that decide which .debs install-deps wants"
    )
    restore = _step_block(text, "Restore cached browser-library .debs")
    assert "actions/cache/restore@" in restore and "restore-keys:" in restore, (
        "restore with a prefix fallback, so a new image seeds apt with the previous set"
    )
    seed = _step_block(text, "Seed apt with the cached .debs")
    assert "/var/cache/apt/archives" in seed, "the restored .debs must land where apt looks"
    collect = _step_block(text, "Collect browser-library .debs for the cache")
    assert "apt-get autoclean" in collect, (
        "without autoclean each runner image adds a full package set to the cache"
    )
    save = _step_block(text, "Save browser-library .debs")
    assert "actions/cache/save@" in save
    assert "steps.debs-restore.outputs.cache-hit != 'true'" in save

    order = [
        "- name: Restore cached browser-library .debs",
        "- name: Seed apt with the cached .debs",
        f"- name: {_DEPS_STEP}",
        "- name: Save browser-library .debs",
        "- name: Run the suite",
    ]
    positions = [code.index(step) for step in order]
    assert positions == sorted(positions), (
        "restore -> seed -> install-deps -> save -> suite: seeding after the install downloads "
        "anyway, and saving after the suite loses the cache whenever the suite goes red"
    )


def test_audit_export_omits_every_package_pypi_cannot_resolve() -> None:
    """`pip-audit --strict` looks every exported requirement up on PyPI and treats "could not
    be audited" as fatal, so a lockfile package from anywhere but the registry (the editable
    project itself, a git or path dependency such as genekit) fails the whole audit. Each must
    be left out of the export by name; its own dependencies are still emitted and audited.
    A new non-registry dependency fails here, where the fix is obvious, instead of in the
    weekly audit job."""
    lock = tomllib.loads(UV_LOCK.read_text(encoding="utf-8"))
    off_index = {
        package["name"]: package["source"]
        for package in lock["package"]
        if "registry" not in package["source"]
    }
    body = _recipe_body("audit")

    for name, source in off_index.items():
        if source == {"editable": "."}:
            assert "--no-emit-project" in body, "the editable project must not reach pip-audit"
        else:
            assert f"--no-emit-package {name}" in body, (
                f"`{name}` comes from {source}, not PyPI; `audit` must pass "
                f"`--no-emit-package {name}` to `uv export`"
            )
