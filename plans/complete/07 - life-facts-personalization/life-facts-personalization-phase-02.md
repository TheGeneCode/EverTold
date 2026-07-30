# Plan: Life facts & personalization — Phase 2: Fan-out & the shared conformance fixture

## Notes for future plans (from phase 1)

- **Malformed brackets are scrubbed, not leaked.** `render()` now strips any unpaired `[[`/`]]`
  left after clause resolution (`template.py::_STRAY_CLAUSE_DELIM`), so grammar rule 3 (no raw
  `[[`/`]]` in output) holds on adversarial input too. The **conformance fixture must include**
  these cases with bracket-free expected text, and phase 7's TS `render` must replicate the
  scrub: `"Hello [[unclosed {hometown}"`→`"Hello unclosed Dayton"`; `"x ]] y"`→delimiter gone;
  `"Start [[a[[b]]c]] End"`→`"Start abc End"`.
- **`render()` does not re-validate the `era` tuple.** It trusts the caller's ordering (only
  `agemath.era_range` produces one in production). Phase 5/6 callers must pass an ordered tuple.
- **`normalize()` dash-trim is end-of-string only** (`\Z`); a dangling dash left *mid-sentence*
  by a dropped clause is not repaired. Phase 5 era seed copy keeps the dash *inside* the
  `[[…]]` clause so it drops as a unit (as the reservoir rows already do).
- **Eligibility is `str(status) == "confirmed"`, case-sensitive**, and `role`/`status` are read
  via `getattr` until phase 3 adds the columns. The phase-3 migration must store exactly
  `"self"`, `"hometown"`, `"confirmed"` (see `facts.py::ROLE_SELF`/`ROLE_HOMETOWN`); a differently
  cased status silently excludes a fact.
- **Collection order is frozen**: oldest birth_year first, unknown years last, then casefold(name),
  then id (`facts.py::_sort_key`). Fan-out queues one prompt per member in exactly this order, so
  the fixture pins the sequence.

## Phase Context

Phase 2 of 8. Phase 1 established `agemath.py`, `facts.py` (`FactContext`, `build_context`)
and `template.py`'s scalar `render()` with `[[…]]` graceful degradation.

This phase adds the collection half — `{each sibling}` expanded into one concrete question per
matching life fact — and freezes the whole grammar into `shared/template-cases.json`, the
golden fixture that phase 7's TypeScript port must also satisfy.

Run this after `life-facts-personalization-phase-01.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `plans/life-facts-personalization/strategy-life-facts-personalization.md` for the frozen
grammar.

## Context

Fan-out is what turns "a memory of each sibling" into four questions instead of one vague one.
It is also the piece with the most ways to be subtly wrong — zero-member collections, a
template naming two different collections, ordering that changes between renders — so it is
specified as a plan (`FanoutPlan`) that a caller previews before anything is queued.

The fixture exists because the engine ships twice. Writing it now, while the Python side is
the only implementation, means phase 7's port is a mechanical translation validated against a
contract rather than a re-derivation.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Scalar renderer, `_TOKEN`/`_CLAUSE` patterns, `normalize`, `RenderResult` | `backend/src/evertold/prompts/template.py` (phase 1) |
| `FactContext`, `FactRef`, `build_context`, `EMPTY_CONTEXT` | `backend/src/evertold/prompts/facts.py` (phase 1) |
| Relation vocabulary | `from evertold.models import Relation` — `sibling, child, spouse, parent, friend, pet, other` |
| Deterministic collection ordering | `facts.py::_sort_key` (oldest first, unknown years last) |
| Frozen-dataclass domain-record style | `backend/src/evertold/sync/service.py::Tombstone`, `PullPage` |

## Approach

`expand()` is a thin wrapper over phase 1's `render()`: it finds the single `{each <relation>}`
token, and for each member of that collection substitutes the member's name for the token and
renders the rest normally. That keeps one substitution engine rather than two, so every
degradation rule proved in phase 1 holds identically inside a fan-out instance.

A template naming two different collections is refused rather than cross-producted: "a memory
of each sibling with each child" would generate `n×m` questions nobody asked for, and there is
no sensible copy for it. A template naming a collection that is empty returns
`instances=()` with `resolved=False` and the relation in `missing`, which is exactly what the
composer needs to say "You haven't told us about any brothers or sisters yet."

The fixture is a flat JSON array of self-describing cases so both runners share one loader
shape and a new case never needs code in two languages.

## Implementation Steps

### Step 1 — Extend `backend/src/evertold/prompts/template.py` with the fan-out half
**Model:** opus — the single-relation rule, empty-collection semantics, and instance ordering are the phase's judgment calls.

Append to the module created in phase 1 (imports gain `FactRef` and `Relation`):

```python
@dataclass(frozen=True)
class FanoutInstance:
    """One concrete question a fan-out will queue, and the fact it came from."""

    fact_id: str
    fact_name: str
    text: str
    used_fact_ids: tuple[str, ...]


@dataclass(frozen=True)
class FanoutPlan:
    """What composing a template over a collection *would* do, before anything is queued.

    `relation is None` means this is not a fan-out template at all — the caller should fall
    back to a plain `render()`. An empty `instances` with `relation` set means the template
    is a fan-out but the journal has nobody in that collection yet, which is a thing to say
    kindly rather than an error.
    """

    relation: str | None
    instances: tuple[FanoutInstance, ...]
    resolved: bool
    missing: frozenset[str]

    @property
    def count(self) -> int:
        return len(self.instances)


# Every collection a template may fan out over. `other` is deliberately included: a Steward
# who filed "the neighbours" under `other` should still be able to ask about each of them.
FANOUT_RELATIONS = frozenset(relation.value for relation in Relation)


def fanout_relations(template_text: str) -> frozenset[str]:
    """Every distinct `{each …}` relation named in a template, in no particular order."""
    return frozenset(
        match.group("relation")
        for match in _TOKEN.finditer(template_text)
        if match.group("relation") is not None
    )


def is_fanout(template_text: str) -> bool:
    """Whether this template queues one question per collection member."""
    return bool(fanout_relations(template_text))


def expand(
    template_text: str, context: FactContext, *, era: tuple[int, int] | None = None
) -> FanoutPlan:
    """Plan the concrete questions a fan-out template produces. Queues nothing.

    Every `{each X}` occurrence in one instance renders as that member's name, so
    "Tell me about {each sibling} — what made {each sibling} laugh?" reads correctly.
    All other tokens resolve against the journal context exactly as in `render`, which is
    why per-instance sub-variables (a sibling's *own* birth year) are out of scope for v1:
    the instance contributes a name, not a nested context.
    """
    relations = fanout_relations(template_text)
    if not relations:
        return FanoutPlan(relation=None, instances=(), resolved=False, missing=frozenset())
    if len(relations) > 1:
        # Refused, not cross-producted. There is no honest preview for n×m questions.
        return FanoutPlan(
            relation=None,
            instances=(),
            resolved=False,
            missing=frozenset({"multiple_collections"}),
        )

    relation = next(iter(relations))
    if relation not in FANOUT_RELATIONS:
        return FanoutPlan(
            relation=relation, instances=(), resolved=False, missing=frozenset({relation})
        )

    members = context.collection(relation)
    if not members:
        return FanoutPlan(
            relation=relation, instances=(), resolved=False, missing=frozenset({relation})
        )

    instances: list[FanoutInstance] = []
    missing: set[str] = set()
    for member in members:
        # Substituting the name *before* rendering keeps one engine: from here on the text
        # is an ordinary scalar template, so clause dropping and normalisation are
        # identical to a non-fan-out prompt.
        bound = _TOKEN.sub(
            lambda match, name=member.name: (
                name if match.group("relation") == relation else match.group(0)
            ),
            template_text,
        )
        rendered = render(bound, context, era=era)
        missing.update(rendered.missing)
        instances.append(
            FanoutInstance(
                fact_id=member.id,
                fact_name=member.name,
                text=rendered.text,
                used_fact_ids=tuple(sorted({member.id, *rendered.used_fact_ids})),
            )
        )

    return FanoutPlan(
        relation=relation,
        instances=tuple(instances),
        resolved=not missing,
        missing=frozenset(missing),
    )
```

> Note for the implementer: the `lambda match, name=member.name:` default-argument binding is
> deliberate — a bare closure over `member` would capture the loop variable and every instance
> would render with the last sibling's name. Ruff's `B023` catches this; do not silence it.

### Step 2 — Create `shared/template-cases.json`
**Model:** haiku — bulk fixture data transcribed from the Tests table; every row is executed by a named test in Step 4.

New directory `shared/` at the repo root (sibling of `backend/` and `frontend/`), with a
`shared/README.md` one-paragraph note explaining that everything in it is consumed by both
language stacks and must never gain a language-specific dependency.

The fixture is a JSON object so it can carry a version alongside the cases:

```json
{
  "version": 1,
  "note": "Golden cases for the personalization engine. Executed by backend/tests/test_template_conformance.py AND frontend/src/lib/prompts/template.conformance.test.ts. Both must pass. Do not edit one implementation to match the other -- edit this file, then make both pass.",
  "contexts": {
    "full": {
      "name": "Marjorie",
      "birth_year": 1942,
      "hometown": "Dayton",
      "spouse": "Harold",
      "self_fact_id": "fact-self",
      "hometown_fact_id": "fact-hometown",
      "spouse_fact_id": "fact-harold",
      "collections": {
        "sibling": [
          { "id": "fact-alan", "name": "Alan", "birth_year": 1938 },
          { "id": "fact-ruth", "name": "Ruth", "birth_year": 1944 }
        ],
        "child": [],
        "spouse": [{ "id": "fact-harold", "name": "Harold", "birth_year": 1940 }],
        "parent": [], "friend": [], "pet": [], "other": []
      }
    },
    "empty": { "collections": {} },
    "no_birth_year": { "...": "full, minus birth_year and its dependants" },
    "twelve_siblings": { "...": "full, with a 12-member sibling collection" }
  },
  "render_cases": [
    {
      "name": "enrichment_clause_renders_when_all_facts_present",
      "context": "full",
      "template": "What was 1972 like?[[ You were {age_in(1972)} that year, living in {hometown}.]]",
      "era": null,
      "expect_text": "What was 1972 like? You were 30 that year, living in Dayton.",
      "expect_resolved": true,
      "expect_missing": []
    }
  ],
  "fanout_cases": [
    {
      "name": "fanout_over_two_siblings",
      "context": "full",
      "template": "Tell me a memory of {each sibling}.",
      "expect_relation": "sibling",
      "expect_resolved": true,
      "expect_missing": [],
      "expect_instances": [
        { "fact_id": "fact-alan", "text": "Tell me a memory of Alan." },
        { "fact_id": "fact-ruth", "text": "Tell me a memory of Ruth." }
      ]
    }
  ]
}
```

Populate `render_cases` with **every** row from phase 1's render table plus this phase's
degradation matrix, and `fanout_cases` with the 0/1/2/4/12-member cases from the Tests table
below. Every `expect_text` must be the literal string, en dash and all — this file is the
contract, so no case may be written as a regex or a substring check.

### Step 3 — Create `backend/tests/test_template_fanout.py`
**Model:** sonnet — well-specified single-file test suite; every case is enumerated in the Tests table.

Builds `FactContext` objects directly (they are frozen dataclasses — no ORM needed) via a
local `context_with(siblings: int)` helper that mints `FactRef("fact-1", "Sibling 1", …)`
through `FactRef("fact-12", …)`.

### Step 4 — Create `backend/tests/test_template_conformance.py`
**Model:** opus — the loader has to resolve a path outside the package and rebuild `FactContext` from JSON; getting the resolution wrong makes the whole cross-language guarantee vacuous.

```python
"""Both engines, one fixture. The only defence against the Python and TypeScript template
engines drifting apart.

The fixture lives outside `backend/` on purpose (`shared/template-cases.json`), so neither
stack owns it. If this file cannot find it, that is a hard failure, never a skip — a
silently-skipped conformance suite is worse than none.
"""

import json
from pathlib import Path

import pytest

from evertold.prompts.facts import FactContext, FactRef
from evertold.prompts.template import expand, render

FIXTURE = Path(__file__).resolve().parents[2] / "shared" / "template-cases.json"


def _load() -> dict:
    assert FIXTURE.exists(), f"conformance fixture missing at {FIXTURE}"
    return json.loads(FIXTURE.read_text(encoding="utf-8"))
```

Two parametrised tests, `test_render_case` and `test_fanout_case`, ids taken from each case's
`name` so a failure names the case. A third test, `test_fixture_covers_every_grammar_token`,
asserts every token in `template.SCALAR_NAMES | template.FUNCTION_NAMES` plus `each` and `[[`
appears in at least one case — so adding a variable without a conformance case fails here
rather than in phase 7.

### Step 5 — Guard the fixture path from both stacks
**Model:** haiku — two short config/doc edits, verified by Step 4 running green.

- `backend/pyproject.toml`: nothing to change (`testpaths = ["tests"]` already picks this up).
- Add `shared/` to the repo's `.gitignore` **exception** check — confirm nothing in the
  existing `.gitignore` excludes it; if a broad rule would swallow it, add
  `!shared/` explicitly.
- `backend/tests/test_reservoir_seed.py`: extend the existing seed-lint test with a
  `test_seed_requires_facts_vocabulary` case asserting every `requires_facts` entry is in
  `{"name", "birth_year", "hometown", "spouse", "spouse_name", "sibling", "child"}` — the
  vocabulary phase 5 maps onto context fields. A typo in the seed is caught here, not at draw
  time.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_fanout_over_zero_siblings` | full context, sibling collection emptied, `"Tell me about {each sibling}."` | `relation == "sibling"`, `instances == ()`, `resolved=False`, `missing == {"sibling"}` |
| `test_fanout_over_one_sibling` | one sibling "Ruth" | one instance, `text == "Tell me about Ruth."`, `resolved=True` |
| `test_fanout_over_four_siblings` | four siblings | `count == 4`, four distinct `fact_id`s, four distinct texts |
| `test_fanout_over_twelve_siblings` | twelve siblings | `count == 12`, texts in oldest-first order, no duplicates |
| `test_fanout_instance_order_is_deterministic` | four siblings, `expand` called twice | identical instance tuples both times |
| `test_fanout_repeats_name_at_every_occurrence` | `"Tell me about {each sibling} — what made {each sibling} laugh?"` | each instance names that sibling twice |
| `test_fanout_two_relations_is_refused` | `"{each sibling} and {each child}"` | `relation is None`, `missing == {"multiple_collections"}`, `instances == ()` |
| `test_fanout_unknown_relation_is_unresolved` | `"{each neighbour}"` | `resolved=False`, `missing == {"neighbour"}` |
| `test_fanout_non_fanout_template_returns_none_relation` | `"What was 1972 like?"` | `relation is None`, `missing` empty — caller falls back to `render` |
| `test_fanout_instance_drops_optional_clause` | `"Tell me about {each sibling}.[[ You were {age_in(1972)} then.]]"`, context without birth year | every instance ends at the full stop, `resolved=True` |
| `test_fanout_instance_unresolved_token_propagates` | `"Tell me about {each sibling} in {hometown}."`, no hometown | `resolved=False`, `missing == {"hometown"}`, `count` still equals the collection size |
| `test_fanout_used_fact_ids_include_the_source_fact` | `"{each sibling} in {hometown}"`, full context | each instance's `used_fact_ids` contains its own `fact_id` and `fact-hometown` |
| `test_fanout_instances_are_idempotent` | re-`render` each instance's text against the same context | text unchanged |
| `test_fanout_text_never_contains_braces` | every fan-out case | no `{`, `}`, `[[`, `]]` in any instance text |
| `test_is_fanout_detects_each_token` | `"{each child}"` / `"{name}"` | `True` / `False` |
| `test_render_case[<name>]` (parametrised) | every entry in `render_cases` | text, `resolved`, and `missing` match exactly |
| `test_fanout_case[<name>]` (parametrised) | every entry in `fanout_cases` | relation, `resolved`, `missing`, and each instance's `fact_id` + `text` match exactly |
| `test_fixture_covers_every_grammar_token` | the fixture | every scalar, every function, `each`, and `[[` appear in ≥1 case |
| `test_seed_requires_facts_vocabulary` | `reservoir_seed.json` | every `requires_facts` entry is in the known vocabulary |

Shared fixture path: `backend/tests/conftest.py` needs no change — every test in this phase
constructs plain frozen dataclasses and reads one JSON file.

## Verification

```powershell
cd backend
uv run pytest tests/test_template_fanout.py tests/test_template_conformance.py tests/test_reservoir_seed.py -x -q
uv run ruff check src/evertold/prompts tests
uv run ruff format --check src/evertold/prompts tests
uv run pytest -q
```

Manual check that the fixture is reachable from the *other* stack before phase 7 depends on
it:

```powershell
cd frontend
node -e "console.log(Object.keys(require('../shared/template-cases.json')))"
```
