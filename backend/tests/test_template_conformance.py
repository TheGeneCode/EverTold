"""Both engines, one fixture. The only defence against the Python and TypeScript template
engines drifting apart.

The fixture lives outside `backend/` on purpose (`shared/template-cases.json`), so neither
stack owns it. If this file cannot find it, that is a hard failure, never a skip — a
silently-skipped conformance suite is worse than none.
"""

import json
from pathlib import Path

import pytest

from evertold.prompts import template
from evertold.prompts.facts import FactContext, FactRef
from evertold.prompts.template import expand, render

FIXTURE = Path(__file__).resolve().parents[2] / "shared" / "template-cases.json"


def _load() -> dict:
    assert FIXTURE.exists(), f"conformance fixture missing at {FIXTURE}"
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


_FIXTURE = _load()


def _context(spec: dict) -> FactContext:
    """Rebuild a `FactContext` from one fixture context entry."""
    collections = {
        relation: tuple(
            FactRef(id=member["id"], name=member["name"], birth_year=member.get("birth_year"))
            for member in members
        )
        for relation, members in spec.get("collections", {}).items()
    }
    return FactContext(
        name=spec.get("name"),
        birth_year=spec.get("birth_year"),
        hometown=spec.get("hometown"),
        spouse=spec.get("spouse"),
        self_fact_id=spec.get("self_fact_id"),
        hometown_fact_id=spec.get("hometown_fact_id"),
        spouse_fact_id=spec.get("spouse_fact_id"),
        collections=collections,
    )


def _era(case: dict) -> tuple[int, int] | None:
    band = case.get("era")
    return None if band is None else (band[0], band[1])


def _context_for(case: dict) -> FactContext:
    return _context(_FIXTURE["contexts"][case["context"]])


@pytest.mark.parametrize(
    "case", _FIXTURE["render_cases"], ids=[case["name"] for case in _FIXTURE["render_cases"]]
)
def test_render_case(case: dict) -> None:
    result = render(case["template"], _context_for(case), era=_era(case))
    assert result.text == case["expect_text"]
    assert result.resolved is case["expect_resolved"]
    assert result.missing == frozenset(case["expect_missing"])


@pytest.mark.parametrize(
    "case", _FIXTURE["fanout_cases"], ids=[case["name"] for case in _FIXTURE["fanout_cases"]]
)
def test_fanout_case(case: dict) -> None:
    plan = expand(case["template"], _context_for(case), era=_era(case))
    assert plan.relation == case["expect_relation"]
    assert plan.resolved is case["expect_resolved"]
    assert plan.missing == frozenset(case["expect_missing"])

    expected = case["expect_instances"]
    assert plan.count == len(expected)
    for instance, want in zip(plan.instances, expected, strict=True):
        assert instance.fact_id == want["fact_id"]
        assert instance.text == want["text"]


def test_fixture_covers_every_grammar_token() -> None:
    """Adding a grammar token without a conformance case fails here, not in phase 7."""
    templates = [case["template"] for case in _FIXTURE["render_cases"]]
    templates += [case["template"] for case in _FIXTURE["fanout_cases"]]

    seen_scalars: set[str] = set()
    seen_functions: set[str] = set()
    seen_each = False
    for text in templates:
        for match in template._TOKEN.finditer(text):
            if match.group("relation") is not None:
                seen_each = True
                continue
            name = match.group("name")
            if name in template.SCALAR_NAMES:
                seen_scalars.add(name)
            if name in template.FUNCTION_NAMES:
                seen_functions.add(name)

    assert seen_scalars >= template.SCALAR_NAMES, (
        f"scalars with no conformance case: {template.SCALAR_NAMES - seen_scalars}"
    )
    assert seen_functions >= template.FUNCTION_NAMES, (
        f"functions with no conformance case: {template.FUNCTION_NAMES - seen_functions}"
    )
    assert seen_each, "no fan-out `{each …}` case in the fixture"
    assert any("[[" in text for text in templates), "no optional-clause `[[…]]` case in the fixture"
