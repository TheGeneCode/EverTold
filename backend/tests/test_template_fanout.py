"""Tests for `expand`: fan-out over a relation collection.

`context_with(n)` builds a `FactContext` holding `n` siblings, oldest-first (birth years
ascending, so `fact-1` is the eldest). `FactContext` is a frozen dataclass, so no ORM and no
database are needed — every case is plain values in, a `FanoutPlan` out.
"""

from evertold.prompts.facts import FactContext, FactRef
from evertold.prompts.template import expand, is_fanout, render


def context_with(siblings: int, **overrides) -> FactContext:
    """A journal context with `siblings` siblings in oldest-first order."""
    refs = tuple(
        FactRef(id=f"fact-{i}", name=f"Sibling {i}", birth_year=1930 + i)
        for i in range(1, siblings + 1)
    )
    base = {
        "name": "Marjorie",
        "birth_year": 1942,
        "hometown": "Dayton",
        "spouse": "Harold",
        "self_fact_id": "fact-self",
        "hometown_fact_id": "fact-hometown",
        "spouse_fact_id": "fact-harold",
        "collections": {"sibling": refs},
    }
    base.update(overrides)
    return FactContext(**base)


def test_fanout_over_zero_siblings():
    plan = expand("Tell me about {each sibling}.", context_with(0))
    assert plan.relation == "sibling"
    assert plan.instances == ()
    assert plan.resolved is False
    assert plan.missing == frozenset({"sibling"})


def test_fanout_over_one_sibling():
    plan = expand("Tell me about {each sibling}.", context_with(1))
    assert plan.count == 1
    assert plan.instances[0].text == "Tell me about Sibling 1."
    assert plan.resolved is True


def test_fanout_over_four_siblings():
    plan = expand("Tell me about {each sibling}.", context_with(4))
    assert plan.count == 4
    assert len({instance.fact_id for instance in plan.instances}) == 4
    assert len({instance.text for instance in plan.instances}) == 4


def test_fanout_over_twelve_siblings():
    plan = expand("Tell me about {each sibling}.", context_with(12))
    assert plan.count == 12
    assert [instance.fact_id for instance in plan.instances] == [f"fact-{i}" for i in range(1, 13)]
    assert len({instance.text for instance in plan.instances}) == 12


def test_fanout_instance_order_is_deterministic():
    context = context_with(4)
    first = expand("Tell me about {each sibling}.", context)
    second = expand("Tell me about {each sibling}.", context)
    assert first.instances == second.instances


def test_fanout_repeats_name_at_every_occurrence():
    plan = expand("Tell me about {each sibling} — what made {each sibling} laugh?", context_with(2))
    assert plan.instances[0].text == "Tell me about Sibling 1 — what made Sibling 1 laugh?"
    assert plan.instances[1].text == "Tell me about Sibling 2 — what made Sibling 2 laugh?"


def test_fanout_two_relations_is_refused():
    plan = expand("{each sibling} and {each child}", context_with(2))
    assert plan.relation is None
    assert plan.missing == frozenset({"multiple_collections"})
    assert plan.instances == ()


def test_fanout_unknown_relation_is_unresolved():
    plan = expand("{each neighbour}", context_with(2))
    assert plan.relation == "neighbour"
    assert plan.resolved is False
    assert plan.missing == frozenset({"neighbour"})
    assert plan.instances == ()


def test_fanout_non_fanout_template_returns_none_relation():
    plan = expand("What was 1972 like?", context_with(2))
    assert plan.relation is None
    assert plan.missing == frozenset()
    assert plan.instances == ()


def test_fanout_instance_drops_optional_clause():
    plan = expand(
        "Tell me about {each sibling}.[[ You were {age_in(1972)} then.]]",
        context_with(2, birth_year=None, self_fact_id=None),
    )
    assert plan.resolved is True
    assert [instance.text for instance in plan.instances] == [
        "Tell me about Sibling 1.",
        "Tell me about Sibling 2.",
    ]


def test_fanout_instance_unresolved_token_propagates():
    plan = expand(
        "Tell me about {each sibling} in {hometown}.",
        context_with(2, hometown=None, hometown_fact_id=None),
    )
    assert plan.resolved is False
    assert plan.missing == frozenset({"hometown"})
    assert plan.count == 2


def test_fanout_used_fact_ids_include_the_source_fact():
    plan = expand("{each sibling} in {hometown}", context_with(2))
    for instance in plan.instances:
        assert instance.fact_id in instance.used_fact_ids
        assert "fact-hometown" in instance.used_fact_ids


def test_fanout_instances_are_idempotent():
    context = context_with(2)
    plan = expand("Tell me about {each sibling} in {hometown}.", context)
    for instance in plan.instances:
        again = render(instance.text, context)
        assert again.text == instance.text


def test_fanout_text_never_contains_braces():
    context = context_with(3)
    templates = [
        "Tell me about {each sibling}.",
        "Tell me about {each sibling} — what made {each sibling} laugh?",
        "Tell me about {each sibling} in {hometown}.[[ Around {era}.]]",
    ]
    for template in templates:
        for instance in expand(template, context).instances:
            assert "{" not in instance.text
            assert "}" not in instance.text
            assert "[[" not in instance.text
            assert "]]" not in instance.text


def test_is_fanout_detects_each_token():
    assert is_fanout("{each child}") is True
    assert is_fanout("{name}") is False
