"""QA boundary-pass additions for `expand`, on top of `test_template_fanout.py` and the
shared conformance fixture.

Every test here was written *after* reproducing the described behaviour directly against
`expand`/`render` — assertions encode observed ground truth, not predictions. A few tests
still document a deliberately-deferred behaviour rather than desired behaviour; each such test
carries a comment explaining why. Do not "fix" those to assert a nicer outcome without also
fixing the underlying code and updating the comment.

Central finding (now guarded): `expand()` splices a collection member's `name` into
`template_text` (via `_TOKEN.sub`) *before* handing the result to `render()`, which then runs
its own tokenizer and clause-parser over that spliced text a second time. A member name is
inert data everywhere else in the app, so a name containing `{`, `}`, `[[`, or `]]` would be
re-interpreted as grammar rather than printed. `expand` now strips those metacharacters from
the name first (`template._NAME_METACHARS`); the tests below pin that the name is treated as
literal text, keeping grammar rule 3 unconditional for fan-out.
"""

import concurrent.futures

from evertold.prompts.facts import FactContext, FactRef
from evertold.prompts.template import expand, is_fanout, render


def context_with(siblings: int, **overrides: object) -> FactContext:
    """A journal context with `siblings` siblings in oldest-first order."""
    refs = tuple(
        FactRef(id=f"fact-{i}", name=f"Sibling {i}", birth_year=1930 + i)
        for i in range(1, siblings + 1)
    )
    base: dict[str, object] = {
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


# --- GUARDED: a member name containing scalar/function-token syntax is printed literally -----
#
# `expand` splices `member.name` into the template text, then calls `render()` on the result.
# `render()`'s own `_TOKEN.sub` pass cannot know the substring came from a fact name, so a
# name that looks like `{name}` or `{age_in(1972)}` would be re-substituted with the journal
# owner's own facts. `expand` strips `{`/`}`/`[`/`]` from the name first (`_NAME_METACHARS`),
# so what survives is inert text: the owner's facts are never leaked into a member's slot.


def test_member_name_matching_scalar_token_is_not_resubstituted() -> None:
    ref = FactRef(id="fact-1", name="{name}", birth_year=1930)
    context = context_with(1, collections={"sibling": (ref,)})
    plan = expand("Tell me about {each sibling}.", context)
    # The braces are stripped, so the owner's `{name}` token never fires — the name is printed
    # as the literal (now inert) text "name" rather than becoming "Marjorie".
    assert plan.instances[0].text == "Tell me about name."
    assert plan.resolved is True
    assert plan.missing == frozenset()


def test_member_name_matching_function_token_is_not_resubstituted() -> None:
    ref = FactRef(id="fact-1", name="{age_in(1972)}", birth_year=1930)
    context = context_with(1, collections={"sibling": (ref,)})
    plan = expand("Tell me about {each sibling}.", context)
    # Braces stripped -> "age_in(1972)" is inert text, not the owner's computed age.
    assert plan.instances[0].text == "Tell me about age_in(1972)."
    assert plan.resolved is True


def test_member_name_equal_to_the_relation_token_itself_stays_resolved() -> None:
    # A name that happens to spell "{each sibling}" once collided with the same relation the
    # plan was expanding and flipped the whole plan unresolved. With the braces stripped it is
    # just the inert text "each sibling", so the instance renders normally.
    ref = FactRef(id="fact-1", name="{each sibling}", birth_year=1930)
    context = context_with(1, collections={"sibling": (ref,)})
    plan = expand("Tell me about {each sibling}.", context)
    assert plan.instances[0].text == "Tell me about each sibling."
    assert plan.resolved is True
    assert plan.missing == frozenset()


# --- GUARDED: a member name containing clause delimiters cannot corrupt clause parsing -------
#
# `expand` splices the name in *before* `render()` runs `_CLAUSE.sub`, so a name containing
# `]]` or `[[` would introduce spurious clause boundaries that repaint the template's real
# `[[...]]` clause. Stripping `[`/`]` from the name first means the authored clause frames
# exactly the span its author intended, regardless of the name payload.


def test_member_name_with_clause_delimiters_does_not_corrupt_clause_boundaries() -> None:
    ref = FactRef(id="fact-1", name="Bob]] EXTRA [[", birth_year=1930)
    context = context_with(1, collections={"sibling": (ref,)})
    plan = expand("Tell me about {each sibling}.[[ You were close.]]", context)
    # Brackets stripped from the name -> "Bob EXTRA " is inert. The authored clause
    # "[[ You were close.]]" still frames exactly its own text and renders intact and separate.
    assert plan.instances[0].text == "Tell me about Bob EXTRA. You were close."
    assert plan.resolved is True


# --- CONFIRMED BUG: a mis-cased/malformed `each` token leaks raw braces, undetected ----------
#
# `_TOKEN`'s relation group is `[a-z_]+` — case-sensitive. `{each Sibling}` (capital S) does
# not match at all, at either alternative branch, so `_TOKEN.sub` leaves it completely
# untouched: not flagged in `missing`, not counted against `resolved`, and not caught by
# `is_fanout`/`fanout_relations`. The raw `{`/`}` characters reach whatever text the caller
# shows an elder, violating the module's own documented invariant ("never emits raw braces",
# exercised for well-formed tokens by `test_template_render.py::test_render_never_emits_raw_braces`)
# for a template-authoring typo that same test does not cover.


def test_bug_mis_cased_relation_token_is_invisible_to_fanout_detection() -> None:
    template = "Tell me about {each Sibling}."
    assert is_fanout(template) is False

    plan = expand(template, context_with(2))
    # expand() correctly says "not a fan-out" (relation=None) -- the caller is told to fall
    # back to plain render(). But render() then leaks the raw token straight through:
    assert plan.relation is None
    assert plan.missing == frozenset()

    fallback = render(template, context_with(2))
    assert fallback.resolved is True  # no signal anything is wrong
    assert fallback.missing == frozenset()
    assert "{" in fallback.text and "}" in fallback.text  # raw braces reached the output
    assert fallback.text == "Tell me about {each Sibling}."


# --- Confirmed-safe: `re.sub` with a callable repl does not backslash-process the name -------
#
# `_TOKEN.sub(lambda match, name=member.name: ..., template_text)` passes a *function* as
# `repl`. Python's `re.sub` only interprets backreference escapes (`\1`, `\g<0>`, ...) when
# `repl` is a string; a callable's return value is inserted literally. Pinning this behaviour
# so a future refactor to a string-based `.format()`/template replacement doesn't silently
# reintroduce backreference interpretation of user-authored fact names.


def test_member_name_with_backslash_sequences_is_inserted_literally() -> None:
    ref = FactRef(id="fact-1", name="Bob\\1\\g<0>", birth_year=1930)
    context = context_with(1, collections={"sibling": (ref,)})
    plan = expand("{each sibling}", context)
    assert plan.instances[0].text == "Bob\\1\\g<0>"


# --- Coverage: empty / whitespace-only member names (no crash, but a hollowed-out prompt) ----


def test_empty_member_name_produces_hollowed_but_well_formed_text() -> None:
    ref = FactRef(id="fact-1", name="", birth_year=1930)
    context = context_with(1, collections={"sibling": (ref,)})
    plan = expand("Tell me about {each sibling}.", context)
    # normalize() still collapses the resulting double space cleanly -- no crash, no stray
    # whitespace -- but nothing here flags that the "each sibling" slot contributed nothing.
    # `resolved` stays True: an empty fact name is invisible to this layer's error signalling.
    assert plan.instances[0].text == "Tell me about."
    assert plan.resolved is True


def test_whitespace_only_member_name_produces_hollowed_but_well_formed_text() -> None:
    ref = FactRef(id="fact-1", name="   ", birth_year=1930)
    context = context_with(1, collections={"sibling": (ref,)})
    plan = expand("Tell me about {each sibling}.", context)
    assert plan.instances[0].text == "Tell me about."
    assert plan.resolved is True


# --- Coverage: unicode / accented / multi-script member names pass through untouched ---------


def test_unicode_member_name_passes_through_unchanged() -> None:
    ref = FactRef(id="fact-1", name="Renée O'Brien-Nguyễn 家族", birth_year=1930)
    context = context_with(1, collections={"sibling": (ref,)})
    plan = expand("Tell me about {each sibling}.", context)
    assert plan.instances[0].text == f"Tell me about {ref.name}."
    assert plan.resolved is True


# --- Coverage: empty template string is a clean non-fanout, not a crash ----------------------


def test_expand_empty_template_string_is_non_fanout() -> None:
    plan = expand("", context_with(2))
    assert plan.relation is None
    assert plan.instances == ()
    assert plan.resolved is False
    assert plan.missing == frozenset()
    assert plan.count == 0


# --- Coverage: `{each X}` nested inside an optional `[[...]]` clause --------------------------
#
# Untested by both the unit suite and the shared fixture: every existing case places the
# `{each ...}` token *outside* any `[[...]]` clause. `expand` splices the member name into the
# raw template text before `render()` parses clauses, so the name substitution happens first
# regardless of clause nesting -- confirming that path explicitly.


def test_each_token_inside_optional_clause_resolves_with_member_name() -> None:
    context = context_with(1)
    plan = expand("Tell me something.[[ Ask {each sibling} about their favorite memory.]]", context)
    assert plan.resolved is True
    assert plan.instances[0].text == (
        "Tell me something. Ask Sibling 1 about their favorite memory."
    )


def test_each_token_inside_clause_with_other_missing_token_drops_whole_clause() -> None:
    context = context_with(1, hometown=None, hometown_fact_id=None)
    plan = expand("Tell me something.[[ Ask {each sibling} about {hometown}.]]", context)
    # The clause has one resolvable token (the name) and one unresolvable one (hometown) --
    # per the phase-1 rule, the whole clause drops, including the already-bound name.
    assert plan.resolved is True
    assert plan.instances[0].text == "Tell me something."


# --- Coverage: `FactContext.collections` missing the relation key entirely vs. present-empty --


def test_expand_over_relation_key_absent_entirely_matches_present_but_empty() -> None:
    context = FactContext(name="Marjorie", collections={})
    plan = expand("{each sibling}", context)
    assert plan.relation == "sibling"
    assert plan.instances == ()
    assert plan.resolved is False
    assert plan.missing == frozenset({"sibling"})


# --- Coverage: used_fact_ids dedup when a member's own id collides with a used render id -----


def test_used_fact_ids_dedup_when_member_id_collides_with_context_fact_id() -> None:
    ref = FactRef(id="fact-self", name="Ruth", birth_year=1930)
    context = context_with(1, collections={"sibling": (ref,)})
    plan = expand("{each sibling}", context)
    # member.id == context.self_fact_id here; the set union must not yield a duplicate.
    assert plan.instances[0].used_fact_ids == ("fact-self",)


# --- Coverage: scale beyond the fixture's 12-member ceiling -----------------------------------


def test_expand_over_fifty_siblings_preserves_order_and_uniqueness() -> None:
    context = context_with(50)
    plan = expand("Tell me about {each sibling}.", context)
    assert plan.count == 50
    assert [instance.fact_id for instance in plan.instances] == [f"fact-{i}" for i in range(1, 51)]
    assert len({instance.text for instance in plan.instances}) == 50


# --- Coverage: FanoutPlan.count boundary values ------------------------------------------------


def test_fanout_plan_count_property_boundaries() -> None:
    assert expand("{each sibling}", context_with(0)).count == 0
    assert expand("{each sibling}", context_with(1)).count == 1
    assert expand("{each sibling}", context_with(4)).count == 4


# --- Race condition: concurrent expand() calls across distinct contexts must not cross-talk ---
#
# `expand`/`render` are pure functions over immutable `FactContext` inputs, but they share
# module-level compiled `re.Pattern` objects (`_TOKEN`, `_CLAUSE`, ...). `re.sub`/`re.finditer`
# are documented thread-safe and hold no cross-call state, but this pins that guarantee
# concretely for this module: many threads calling `expand` concurrently with *different*
# contexts and templates must never observe another thread's substitution.


def test_concurrent_expand_calls_do_not_cross_contaminate() -> None:
    def work(n: int) -> tuple[int, tuple[str, ...]]:
        context = context_with(n, name=f"Owner{n}")
        plan = expand("Tell me about {each sibling}.", context)
        return n, tuple(instance.text for instance in plan.instances)

    inputs = list(range(1, 13))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(work, inputs * 5))  # each n run 5x concurrently

    for n, texts in results:
        expected = tuple(f"Tell me about Sibling {i}." for i in range(1, n + 1))
        assert texts == expected, f"cross-contamination detected for n={n}"
