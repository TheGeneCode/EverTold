"""Tests for `render`: scalar substitution, clause dropping, and whitespace repair.

The `ctx` helper starts with every fact present; each degradation case removes exactly the
fact it is about, so the truth table reads as one line per missing fact.
"""

import time

import pytest

from evertold.prompts.facts import FactContext
from evertold.prompts.template import normalize, render

TEMPLATE_ENRICH = "What was 1972 like?[[ You were {age_in(1972)} that year, living in {hometown}.]]"


def ctx(**overrides) -> FactContext:
    """A FactContext with everything present, minus whatever the case removes."""
    base = {
        "name": "Marjorie",
        "birth_year": 1942,
        "hometown": "Dayton",
        "spouse": "Harold",
        "self_fact_id": "self1",
        "hometown_fact_id": "home1",
        "spouse_fact_id": "spouse1",
        "collections": {},
    }
    base.update(overrides)
    return FactContext(**base)


def test_render_all_facts_present():
    result = render(TEMPLATE_ENRICH, ctx())
    assert result.text == "What was 1972 like? You were 30 that year, living in Dayton."
    assert result.resolved is True


def test_render_drops_clause_when_birth_year_missing():
    result = render(TEMPLATE_ENRICH, ctx(birth_year=None, self_fact_id=None))
    assert result.text == "What was 1972 like?"
    assert result.resolved is True
    assert result.missing == frozenset()


def test_render_drops_clause_when_hometown_missing():
    result = render(TEMPLATE_ENRICH, ctx(hometown=None, hometown_fact_id=None))
    assert result.text == "What was 1972 like?"
    assert result.resolved is True


def test_render_keeps_clause_when_only_unused_fact_missing():
    result = render(TEMPLATE_ENRICH, ctx(spouse=None, spouse_fact_id=None))
    assert result.text == "What was 1972 like? You were 30 that year, living in Dayton."
    assert result.resolved is True


def test_render_unresolved_top_level_token_marks_unresolved():
    result = render("Tell me about {hometown}.", ctx(hometown=None, hometown_fact_id=None))
    assert result.resolved is False
    assert result.missing == frozenset({"hometown"})
    assert "{" not in result.text and "}" not in result.text


def test_render_never_emits_raw_braces():
    templates = [
        TEMPLATE_ENRICH,
        "Tell me about {hometown}.",
        "Who was there[[ in {hometown}]]?",
        "A [[{spouse}]] B",
        "Tell me about music[[ — around {era} —]]",
        "[[Around {era}]] what music mattered?",
        "[[In {year_when_age(30)}]] where did you live?",
        "Tell me about {each sibling}.",
        "{name} from {hometown}",
    ]
    contexts = [
        ctx(),
        ctx(birth_year=None, self_fact_id=None),
        ctx(hometown=None, hometown_fact_id=None),
        ctx(spouse=None, spouse_fact_id=None),
        ctx(name=None, self_fact_id=None),
    ]
    for template in templates:
        for context in contexts:
            for era in (None, (1956, 1962)):
                text = render(template, context, era=era).text
                assert "{" not in text
                assert "}" not in text
                assert "[[" not in text
                assert "]]" not in text


def test_render_repairs_space_before_punctuation():
    result = render("Who was there[[ in {hometown}]]?", ctx(hometown=None, hometown_fact_id=None))
    assert result.text == "Who was there?"


def test_render_collapses_double_space():
    result = render("A [[{spouse}]] B", ctx(spouse=None, spouse_fact_id=None))
    assert result.text == "A B"


def test_render_trims_dangling_em_dash():
    result = render("Tell me about music[[ — around {era} —]]", ctx(), era=None)
    assert result.text == "Tell me about music"


def test_render_era_token_uses_supplied_band():
    result = render("[[Around {era}]] what music mattered?", ctx(), era=(1956, 1962))
    assert result.text == "Around 1956–1962 what music mattered?"


def test_render_era_token_without_band_drops_clause():
    result = render("[[Around {era}]] what music mattered?", ctx(), era=None)
    assert result.text == "what music mattered?"


def test_render_year_when_age():
    result = render("[[In {year_when_age(30)}]] where did you live?", ctx())
    assert result.text == "In 1972 where did you live?"


def test_render_is_idempotent():
    first = render(TEMPLATE_ENRICH, ctx())
    again = render(first.text, ctx())
    assert again.text == first.text


def test_render_reports_used_fact_ids_sorted():
    result = render("{name} from {hometown}", ctx())
    assert result.used_fact_ids == ("home1", "self1")


def test_render_fanout_token_is_unresolved_here():
    result = render("Tell me about {each sibling}.", ctx())
    assert result.resolved is False
    assert result.missing == frozenset({"each sibling"})


def test_render_empty_template_is_empty():
    result = render("", ctx())
    assert result.text == ""
    assert result.resolved is True


# --- Boundary additions: tokenizer edge cases ------------------------------------------------


def test_render_token_with_surrounding_whitespace_resolves():
    result = render("Hi {  name  }!", ctx())
    assert result.text == "Hi Marjorie!"
    assert result.resolved is True


def test_render_unknown_token_name_is_unresolved_not_a_crash():
    result = render("Hi {bogus}!", ctx())
    assert result.resolved is False
    assert result.missing == frozenset({"bogus"})
    assert "{" not in result.text and "}" not in result.text


def test_render_negative_function_arg_is_unresolved_not_a_crash():
    # The tokenizer's arg pattern (`-?\d+`) accepts a leading minus; `age_in` handles it via
    # its own `year < birth_year` guard rather than the tokenizer rejecting the token.
    result = render("{age_in(-5)}", ctx())
    assert result.resolved is False
    assert result.missing == frozenset({"age_in(-5)"})


def test_render_huge_function_arg_is_unresolved_not_a_crash():
    # Arbitrary-precision int() means no overflow; `year_when_age`'s MAX_PLAUSIBLE_AGE guard
    # is what turns this into a clean "unresolved" rather than a nonsense year.
    result = render("{year_when_age(999999999999999999999)}", ctx())
    assert result.resolved is False
    assert result.missing == frozenset({"year_when_age(999999999999999999999)"})


def test_render_adjacent_clauses_all_resolve_independently():
    result = render("A[[ {hometown}]][[ {spouse}]] Z", ctx())
    assert result.text == "A Dayton Harold Z"


def test_render_adjacent_clauses_only_the_failing_one_drops():
    result = render("A[[ {hometown}]][[ {spouse}]] Z", ctx(spouse=None, spouse_fact_id=None))
    assert result.text == "A Dayton Z"


def test_render_empty_clause_body_is_kept_not_dropped():
    # A clause with no tokens inside has nothing to fail to resolve, so it is always emitted
    # (as empty text) rather than treated as a degenerate "missing" case.
    result = render("A[[]]B", ctx())
    assert result.text == "AB"


# --- Boundary additions: used_fact_ids dedup (risk area: same fact feeding 2 tokens) ---------


def test_render_dedupes_used_fact_ids_across_multiple_tokens_of_same_fact():
    result = render("{birth_year} {age_in(1972)}", ctx())
    assert result.used_fact_ids == ("self1",)


# --- Boundary additions: idempotence scope clarification -------------------------------------


def test_render_is_idempotent_after_a_clause_drop():
    context = ctx(birth_year=None, self_fact_id=None)
    first = render(TEMPLATE_ENRICH, context)
    again = render(first.text, context)
    assert again.text == first.text


def test_rendering_an_unresolved_result_again_is_text_stable_but_resolved_flips_true():
    # The frozen idempotence rule ("re-rendering a RESOLVED text is a no-op") does not cover
    # this case: an unresolved token is stripped from `text` on the first pass, so a second
    # render of that already-degraded text finds no tokens left and reports `resolved=True`.
    # The text itself is stable across both passes; only the flag changes. Documented so a
    # caller never assumes `resolved` is recoverable by re-rendering the returned text.
    context = ctx(hometown=None, hometown_fact_id=None)
    first = render("Tell me about {hometown}.", context)
    assert first.resolved is False

    second = render(first.text, context)
    assert second.text == first.text
    assert second.resolved is True


# --- Boundary additions: `era` tuple is caller-supplied and NOT re-validated here -------------


def test_render_era_token_single_year_band():
    result = render("[[Around {era}]] what music mattered?", ctx(), era=(1962, 1962))
    assert result.text == "Around 1962 what music mattered?"


def test_render_does_not_validate_era_tuple_ordering():
    # `render`/`format_era` trust the caller (production always supplies an `agemath.era_range`
    # result, which is always ordered). Passed a reversed tuple directly, nothing catches it —
    # noted here as a documented trust boundary, not a bug in this phase's contract.
    result = render("[[Around {era}]] party", ctx(), era=(1962, 1956))
    assert result.text == "Around 1962–1956 party"


# --- Boundary additions: dangling punctuation NOT in the repaired set (`,.;:!?—–`) -----------


def test_render_mid_sentence_dangling_dash_is_not_repaired():
    # `_SPACE_BEFORE_DASH` only trims a dash anchored at the very end of the text (`\Z`).
    # A dash left dangling mid-sentence by a dropped clause is a real, currently-unrepaired
    # gap in `normalize()` — narrower than the handoff's "trim dangling em/en dash" note,
    # which covers only the end-of-string case. Not a violation of the frozen grammar rules
    # (rule 4 lists only `,.;:!?` for punctuation pull-back), so documented rather than xfailed.
    result = render("Before —[[ {era}]] and after.", ctx(), era=None)
    assert result.text == "Before — and after."


# --- Malformed-bracket safety: rule 3 (no raw `[[`/`]]`) holds even on adversarial input -----
#
# Grammar rule 3 (strategy-life-facts-personalization.md) states unconditionally that
# `render()` output contains no `{`, `}`, `[[`, or `]]`. Malformed template text — an unclosed
# `[[`, a lone `]]` with no opener, or a nested `[[a[[b]]c]]` — leaves stray delimiters the
# clause regex cannot pair; `render` scrubs them (`_STRAY_CLAUSE_DELIM`) so a Journaler never
# sees a raw delimiter. The stray delimiters are removed as a unit; the surrounding text stays.


def test_render_unclosed_open_bracket_does_not_leak_into_output():
    result = render("Hello [[unclosed {hometown}", ctx())
    assert "[[" not in result.text
    assert result.text == "Hello unclosed Dayton"


def test_render_lone_close_bracket_does_not_leak_into_output():
    result = render("Hello ]] world {hometown}", ctx())
    assert "]]" not in result.text
    assert result.text == "Hello world Dayton"


def test_render_nested_clause_does_not_leak_brackets_into_output():
    result = render("Start [[a[[b]]c]] End", ctx())
    assert "[[" not in result.text
    assert "]]" not in result.text
    assert result.text == "Start abc End"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A run mixing newlines and spaces is pulled back whole, not just its last character.
        ("Hello \n \t, there", "Hello, there"),
        ("a , . b", "a,. b"),
        # Only the final dash dangles; each whitespace run is considered on its own.
        ("Dayton \u2014 \u2014 ", "Dayton \u2014"),
        ("Dayton \n\u2013\n ", "Dayton"),
        ("Dayton \u2014 Ohio", "Dayton \u2014 Ohio"),
    ],
)
def test_normalize_repairs_whole_whitespace_runs(text: str, expected: str) -> None:
    assert normalize(text) == expected


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("[[]]x", "x"),
        ("[[[a]]x", "[ax"),
        ("[[a]]]x", "a]x"),
        ("[[a\nb]]", "a\nb"),
        ("[]]x", "[x"),
    ],
)
def test_render_pairs_an_opening_delimiter_with_the_nearest_close(
    template: str, expected: str
) -> None:
    assert render(template, ctx()).text == expected


@pytest.mark.parametrize(
    "hostile",
    ["a" + "\n" * 50_000 + "a", "[[a" * 50_000],
    ids=["whitespace-run", "unclosed-clauses"],
)
def test_render_is_linear_on_hostile_text(hostile: str) -> None:
    """Quadratic matching takes well over ten seconds here, linear a few milliseconds.

    Far past the template cap on purpose: fact values are spliced in before whitespace repair,
    so the repaired text is longer than anything a request may send.
    """
    started = time.perf_counter()
    render(hostile, ctx())
    assert time.perf_counter() - started < 2
