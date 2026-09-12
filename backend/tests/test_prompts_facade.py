"""`prompts/service.py` is a facade over seven sibling modules -- these pin the import surface.

Pure import-time assertions, no database: they guard the two ways a mechanical re-split can
silently rot. `__all__` can name something the facade no longer imports (an `AttributeError`
only the caller that needed it would ever see), and a submodule can grow a public name the
facade never re-exports (routers, `sync/service.py`, `jobs/cadence.py` and the suite all import
through the facade, so an un-re-exported name is invisible until someone needs it).

Note the deliberate asymmetry with monkeypatching: the facade's names are re-export *bindings*,
so patching `evertold.prompts.service` does not change what the implementations call. Tests
that stand in for an implementation detail must patch the defining module -- see
`test_prompt_fanout.py` and `test_viewer_asks.py`, which patch
`evertold.prompts.composition._next_custom_position` and assert their stand-in actually ran.
"""

import ast
import inspect
from dataclasses import is_dataclass
from pathlib import Path
from types import ModuleType

from evertold.prompts import (
    actions,
    authoring,
    composition,
    guards,
    lifecycle,
    pile,
    render,
    service,
)

SUBMODULES: tuple[ModuleType, ...] = (
    guards,
    render,
    pile,
    actions,
    composition,
    lifecycle,
    authoring,
)

# The one-way layering `prompts/service.py`'s module docstring diagrams: which siblings each
# module may import from. Keyed by short name (the part after the last dot) so the table reads
# the same as the docstring's ASCII diagram.
_ALLOWED_INTERNAL_IMPORTS: dict[str, frozenset[str]] = {
    "guards": frozenset(),
    "render": frozenset(),
    "pile": frozenset({"guards"}),
    "actions": frozenset({"guards"}),
    "composition": frozenset({"guards", "render"}),
    "lifecycle": frozenset({"actions", "render"}),
    "authoring": frozenset({"composition", "guards", "render"}),
}


def test_facade_reexports_every_name_in_all() -> None:
    """Every name `__all__` advertises actually resolves, and the two re-exported dataclasses
    are still dataclasses -- a move that drops `@dataclass(frozen=True)` still imports cleanly
    and would otherwise only surface at the first attribute access in a router."""
    missing = [name for name in service.__all__ if not hasattr(service, name)]

    assert missing == [], f"`__all__` names the facade does not re-export: {missing}"
    assert is_dataclass(service.Ask), "`Ask` lost its dataclass decorator in the move"
    assert is_dataclass(service.FanoutPreview), (
        "`FanoutPreview` lost its dataclass decorator in the move"
    )


def test_facade_covers_every_public_submodule_name() -> None:
    """Anything public *defined* in a sibling has to be reachable from the facade.

    `__module__` filtering is what makes this meaningful: without it, every name a submodule
    merely imports (`Session`, `NotFoundError`, sibling helpers) would count as its own public
    surface and the assertion would demand the facade re-export the world.
    """
    exported = set(service.__all__)
    unexported: dict[str, list[str]] = {}
    for module in SUBMODULES:
        defined_here = sorted(
            name
            for name, obj in inspect.getmembers(
                module, lambda obj: inspect.isfunction(obj) or inspect.isclass(obj)
            )
            if not name.startswith("_")
            and getattr(obj, "__module__", None) == module.__name__
            and name not in exported
        )
        if defined_here:
            unexported[module.__name__] = defined_here

    assert unexported == {}, (
        f"public names defined in a prompts submodule but absent from "
        f"`service.__all__`: {unexported}"
    )


def _internal_prompt_imports(module: ModuleType) -> set[str]:
    """Sibling `prompts/*` short names a module imports from, via static AST inspection.

    Static rather than a runtime dependency walk: importing a module already pulled every
    *transitive* dependency into `sys.modules` too, which would make a lateral or reversed
    import (e.g. `pile` importing `composition` directly) indistinguishable from a legitimate
    transitive one reached through `guards`. Reading the source's own `from evertold.prompts.X
    import ...` statements only counts what this module names directly.
    """
    assert module.__file__ is not None
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"), filename=module.__file__)
    own_short_name = module.__name__.rsplit(".", 1)[-1]
    # Restricted to the seven layered siblings: `agemath.py`/`facts.py`/`template.py` are plain
    # leaf helpers outside this refactor's DAG, imported by several of the seven on purpose, and
    # not part of the layering this test pins.
    return {
        short
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.module is not None
        and node.module.startswith("evertold.prompts.")
        and (short := node.module.rsplit(".", 1)[-1]) != own_short_name
        and short in _ALLOWED_INTERNAL_IMPORTS
    }


def test_no_reverse_or_lateral_imports_between_prompt_submodules() -> None:
    """Pins the one-way layering `prompts/service.py`'s docstring diagrams.

    A future addition that reaches sideways or backwards (e.g. `pile` importing something from
    `composition`, or `guards` importing from any of the four seams it is shared by) would not
    necessarily raise `ImportError` -- Python only refuses a *circular* import, and a lateral or
    backward-but-acyclic import silently works. That is exactly the shape the handoff's own
    highest-risk note warns about: a future addition that "should" go in a shared module but
    gets wired directly to a sibling instead, reintroducing the duplication the split was meant
    to prevent without failing loudly. This test makes that failure loud.
    """
    violations = {}
    for module in SUBMODULES:
        short = module.__name__.rsplit(".", 1)[-1]
        extra = _internal_prompt_imports(module) - _ALLOWED_INTERNAL_IMPORTS[short]
        if extra:
            violations[short] = sorted(extra)

    assert violations == {}, (
        f"prompt submodule(s) import a sibling outside the documented layering: {violations}"
    )


def test_shared_guards_are_the_same_function_object_everywhere() -> None:
    """`_require_prompt`/`_require_reader` must be one function each, not a copy in every seam.

    `guards.py` exists specifically so `actions.py` and `pile.py` (for `_require_prompt`) don't
    each carry their own copy -- a passing behavioral test can't tell a shared import from a
    pasted duplicate that happens to agree today and drift tomorrow. Identity (`is`), not just
    equal behavior, is what actually proves it is still one function.
    """
    assert actions._require_prompt is guards._require_prompt
    assert pile._require_prompt is guards._require_prompt
    assert service._require_prompt is guards._require_prompt
    assert composition._require_reader is guards._require_reader
    assert service._require_reader is guards._require_reader


def test_shared_render_helpers_are_the_same_function_object_everywhere() -> None:
    """`render.py`'s exports must be one function each across `composition.py`/`lifecycle.py`.

    Same duplication risk as the guards, on the other shared seam: `journal_context` is used by
    both composers and the draw, and `_provenance` is used by `compose_custom`/
    `compose_viewer_prompt` (via `composition`) and `draw_reservoir` (via `lifecycle`).
    """
    assert composition.journal_context is render.journal_context
    assert lifecycle.journal_context is render.journal_context
    assert service.journal_context is render.journal_context
    assert composition._provenance is render._provenance
    assert lifecycle._provenance is render._provenance
    assert lifecycle._drawable is render._drawable
    assert lifecycle._era_for is render._era_for
