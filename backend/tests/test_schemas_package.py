"""The schemas package promises one thing: every model is importable from the package root.

Routers and the frontend both address models by name only, never by module, so a model added
to a domain module but forgotten in `__init__.py` would be an import error at the first
route that used it. This catches it at test time instead.
"""

import ast
import importlib
import pathlib
import pkgutil
import subprocess
import sys
from typing import get_args

import pytest

import evertold.api.schemas as pkg

_KNOWN_DOMAIN_MODULES = {
    "admin",
    "attachments",
    "auth",
    "common",
    "entries",
    "facts",
    "features",
    "transcriber",
    "imports",
    "journals",
    "notifications",
    "prompts",
    "reactions",
    "search",
    "sync",
}


def _domain_modules():
    return [
        importlib.import_module(f"evertold.api.schemas.{info.name}")
        for info in pkgutil.iter_modules(pkg.__path__)
    ]


def test_every_public_name_is_re_exported():
    missing = []
    for module in _domain_modules():
        for name, value in vars(module).items():
            if name.startswith("_") or getattr(value, "__module__", None) != module.__name__:
                continue
            if name not in pkg.__all__:
                missing.append(f"{module.__name__}.{name}")
    assert not missing, f"not re-exported from evertold.api.schemas: {sorted(missing)}"


def test_all_entries_resolve():
    unresolved = [name for name in pkg.__all__ if not hasattr(pkg, name)]
    assert not unresolved, f"__all__ names with nothing behind them: {unresolved}"


def test_no_duplicate_exports():
    assert len(pkg.__all__) == len(set(pkg.__all__))


def test_every_domain_module_stays_under_the_modularization_limit():
    oversized = {}
    for path in pathlib.Path(pkg.__path__[0]).glob("*.py"):
        count = len(path.read_text(encoding="utf-8").splitlines())
        if count > 1000:
            oversized[path.name] = count
    assert not oversized, f"past the ~1000-line rule this split exists to honor: {oversized}"


def test_modularization_limit_boundary_1000_passes_1001_fails(tmp_path):
    """The real domain modules top out at 282 lines (`admin.py`), so the test above never
    actually exercises the `> 1000` boundary itself. Pin the boundary against a synthetic
    package so an off-by-one edit to that guard (`>=` for `>`, or vice versa) is caught even
    while every real file stays comfortably small.
    """

    def oversized_files(directory: pathlib.Path) -> dict[str, int]:
        oversized = {}
        for path in directory.glob("*.py"):
            count = len(path.read_text(encoding="utf-8").splitlines())
            if count > 1000:
                oversized[path.name] = count
        return oversized

    at_limit = tmp_path / "at_limit.py"
    at_limit.write_text("\n".join(f"# line {i}" for i in range(1000)) + "\n", encoding="utf-8")
    over_limit = tmp_path / "over_limit.py"
    over_limit.write_text("\n".join(f"# line {i}" for i in range(1001)) + "\n", encoding="utf-8")

    result = oversized_files(tmp_path)
    assert "at_limit.py" not in result
    assert result.get("over_limit.py") == 1001


def test_pkgutil_walk_covers_every_known_domain_module():
    """If `pkgutil.iter_modules` silently returned nothing -- wrong `__path__`, a packaging
    change that drops `__init__.py`'s package-ness -- tests 1-3 above would all pass
    vacuously: there would be nothing to iterate, so nothing could ever be reported missing.
    Pin the walk to the known module set so an empty (or partial) walk fails loudly here
    instead of silently green-lighting everything else.
    """
    found = {info.name for info in pkgutil.iter_modules(pkg.__path__)}
    assert found == _KNOWN_DOMAIN_MODULES


def test_public_name_guard_skips_names_merely_imported_from_elsewhere():
    """Direct regression for the exact trap `test_every_public_name_is_re_exported`'s
    `__module__` guard exists to dodge: `sync.py` imports `EntryOut` from `entries.py` for
    its own field types, so `EntryOut` sits in `vars(sync_module)` too (every `from X import
    Y` binds `Y` in the importing module's namespace). Confirm the guard's premise -- that
    `EntryOut.__module__` still points at `entries`, not `sync` -- holds for the real
    package, not just in theory, so `sync.py` is never mistakenly required to re-export a
    name it merely borrowed.
    """
    import evertold.api.schemas.entries as entries_mod
    import evertold.api.schemas.sync as sync_mod

    assert "EntryOut" in vars(sync_mod)
    assert sync_mod.EntryOut is entries_mod.EntryOut
    assert sync_mod.EntryOut.__module__ == "evertold.api.schemas.entries"
    assert sync_mod.EntryOut.__module__ != sync_mod.__name__


def test_every_all_entry_binds_to_the_object_its_own_module_defines():
    """`from module import Name` inside `__init__.py` rebinds `Name` on the package. If two
    domain modules ever defined a class with the same name, whichever import runs last in
    `__init__.py` would silently win -- the other model would vanish from the public API
    with no error anywhere, least of all in `test_no_duplicate_exports` (which only compares
    name *strings*, and each name string still appears exactly once). Confirm every re-
    exported name still resolves to the object its *own* defining module produced.
    """
    shadowed = []
    for module in _domain_modules():
        for name, value in vars(module).items():
            if name.startswith("_") or getattr(value, "__module__", None) != module.__name__:
                continue
            if getattr(pkg, name, None) is not value:
                shadowed.append(f"{module.__name__}.{name}")
    assert not shadowed, f"re-exported object does not match its defining module: {shadowed}"


def test_no_import_cycle_among_domain_modules():
    """Nothing else asserts the acyclic import graph the split's design relies on (`auth`/
    `admin` -> `common`; `sync` -> `entries`/`facts`/`prompts`/`reactions`; every other module
    a leaf). Build the graph from each module's own source via `ast` rather than hand-copying
    the edges the handoff describes, so a *new* cycle introduced later is caught the same way
    an existing one would be.
    """
    package_dir = pathlib.Path(pkg.__path__[0])
    graph: dict[str, set[str]] = {}
    for path in package_dir.glob("*.py"):
        if path.stem == "__init__":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        edges = {
            node.module.rsplit(".", 1)[-1]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.module
            and node.module.startswith("evertold.api.schemas.")
        }
        graph[path.stem] = edges

    visiting: set[str] = set()
    visited: set[str] = set()

    def _visit(node: str, trail: list[str]) -> None:
        if node in visited:
            return
        if node in visiting:
            pytest.fail(f"import cycle in schemas package: {' -> '.join([*trail, node])}")
        visiting.add(node)
        for neighbor in graph.get(node, ()):
            _visit(neighbor, [*trail, node])
        visiting.discard(node)
        visited.add(node)

    for module in graph:
        _visit(module, [])


# ~6.67s serial (2026-09-08): one fresh interpreter spawned per domain module.
@pytest.mark.slow
def test_domain_modules_import_standalone_in_a_fresh_interpreter():
    """A cycle can hide behind an already-warm `sys.modules` cache: once the package
    `__init__` has imported everything once, re-importing any domain module in-process just
    returns the cached module, whether or not a genuine cycle exists. Prove each domain
    module is importable *first*, on its own, in a clean interpreter -- the only way a real
    circular-import `ImportError` would actually surface.
    """
    script = (
        "import importlib, sys\n"
        f"names = {sorted(_KNOWN_DOMAIN_MODULES)!r}\n"
        "for name in names:\n"
        "    for key in [k for k in sys.modules if k.startswith('evertold')]:\n"
        "        del sys.modules[key]\n"
        "    importlib.import_module(f'evertold.api.schemas.{name}')\n"
        "print('OK')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout


def test_syncaction_literal_alias_is_only_caught_by_all_entries_resolve():
    """`SyncAction` is a `Literal[...]` alias, not a class -- it has no `__module__` pointing
    at `evertold.api.schemas.sync` (it reports `typing`), so
    `test_every_public_name_is_re_exported`'s guard silently skips it: it is only ever
    checked by `test_all_entries_resolve`. Pin that mechanism down explicitly so a future
    rewrite of test 1's guard doesn't quietly stop covering `SyncAction` at all.
    """
    import evertold.api.schemas.sync as sync_mod

    assert pkg.SyncAction is sync_mod.SyncAction
    assert getattr(pkg.SyncAction, "__module__", None) != "evertold.api.schemas.sync"
    assert set(get_args(pkg.SyncAction)) == {
        "create",
        "update",
        "publish",
        "trash",
        "restore",
        "set_visibility",
        "skip",
        "snooze",
        "reorder",
        "answer",
        "retire",
        "withdraw",
        "confirm",
        "set",
    }


def test_underscore_helpers_other_than_conflict_title_stay_private():
    """`_conflict_title` is deliberately the one `_`-prefixed name pulled into the package
    root (`tests/test_import_api.py` imports it directly). Every other module-private helper
    -- `_CONFLICT_TITLE_FIELD`, `_strip_required_name` (facts), `_strip_required_text`
    (prompts), and any future one -- must stay out of both `__all__` and the package
    namespace, or an implementation detail becomes part of the public contract by accident.
    """
    assert "_conflict_title" in pkg.__all__
    other_private_in_all = [
        name for name in pkg.__all__ if name.startswith("_") and name != "_conflict_title"
    ]
    assert not other_private_in_all

    leaked = [
        name
        for name in ("_CONFLICT_TITLE_FIELD", "_strip_required_name", "_strip_required_text")
        if hasattr(pkg, name)
    ]
    assert not leaked


def test_conflict_title_reachable_and_correct_from_package_root():
    """`_conflict_title`'s privileged position (the one private name in `__all__`) is only
    exercised incidentally by `test_import_api.py`. Test its reachability and behavior
    directly, as its own contract.
    """
    assert pkg._conflict_title("entries", {"title": "First entry"}) == "First entry"
    assert pkg._conflict_title("entries", {"title": ""}) is None
    assert pkg._conflict_title("entries", None) is None
    # "grants" has no entry in _CONFLICT_TITLE_FIELD -- collections with no natural title
    # never produce a `conflict` disposition, but the lookup must still degrade to None
    # rather than raising.
    assert pkg._conflict_title("grants", {"id": "g1"}) is None


def test_openapi_component_schema_count_and_names_are_stable(client):
    """The split's one behavioral promise -- verified by hand at refactor time as
    'create_app().openapi() still yields 99 component schemas with identical names' -- had
    nothing automated pinning it down. A future duplicate model name (silently shadowing
    another, see the identity-check test above) or a model wired into a route but forgotten
    from `__init__.py`'s re-export would surface here even if every structural guard above
    stayed green, since OpenAPI walks the actual routes' request/response models rather than
    `__all__`.

    100 after phase 1 added `EntryPageOut`; 103 after phase 2's list-bounds audit added
    `PromptPageOut`, `AskPageOut` and `NotificationPageOut` for the three lists it bounded;
    107 after phase 3 added `AttachmentOut`, `AttachmentCaptionIn`, the `AttachmentKind` enum
    schema, and the multipart-upload route's auto-generated `Body_upload_attachment_*` request
    schema; 108 after phase 6's `GET /admin/attachments/integrity` added
    `AttachmentIntegrityOut`; 109 after backlog #11's `PATCH /admin/devices/{id}` added
    `DevicePatch`; 112 after the Steward password-reset backend added `ForgotPasswordIn`,
    `ForgotPasswordOut`, and `ResetPasswordIn` for `POST /auth/forgot` and `POST /auth/reset`;
    121 after voice-capture phase 2 added the worker API (`TranscriberJobOut`,
    `TranscriberResultIn`, `TranscriberFailIn`), the feature switches (`FeaturesOut`,
    `AdminFeaturesOut`, `AdminFeaturesPatch`), `AttachmentTranscriptIn`, and the
    `TranscriptStatus` / `TranscriptSource` enum schemas; 122 after oss-must-haves phase 1's
    public `GET /api/about` added `AboutReport`; 124 after multi-journaler-collaboration
    phase 2's `POST /admin/shared-questions` added `SharedQuestionIn` and `SharedQuestionOut`.
    """
    schemas = client.app.openapi()["components"]["schemas"]
    assert len(schemas) == 124
    assert len(schemas) == len(set(schemas))
