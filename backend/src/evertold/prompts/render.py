"""Personalization inputs and frozen provenance — the render half of the prompt service.

Split out of `prompts/service.py` because both the draw (`prompts/lifecycle.py`) and the
composers (`prompts/composition.py`) need `journal_context` and `_provenance`; keeping them in
either seam would make the two import each other.
"""

from typing import Any

from sqlalchemy.orm import Session

from evertold.facts.service import confirmed_facts
from evertold.models import ReservoirPrompt
from evertold.prompts.agemath import era_range, is_plausible_birth_year
from evertold.prompts.facts import FactContext, build_context
from evertold.prompts.template import RenderResult, is_fanout, render

# `requires_facts` vocabulary in reservoir_seed.json -> the context attribute that satisfies
# it. Kept as a map rather than matching attribute names directly so the seed's human-facing
# wording ("spouse_name") never has to track a refactor of `FactContext`.
_REQUIRED_FACT_FIELDS: dict[str, str] = {
    "name": "name",
    "birth_year": "birth_year",
    "hometown": "hometown",
    "spouse": "spouse",
    "spouse_name": "spouse",
}
_REQUIRED_FACT_COLLECTIONS: dict[str, str] = {
    "sibling": "sibling",
    "siblings": "sibling",
    "child": "child",
    "children": "child",
}


def _fact_present(token: str, context: FactContext) -> bool:
    """Whether a `requires_facts` token is satisfied by this journal's context.

    An unknown token is treated as *unsatisfied* rather than raising: the seed lint pins the
    vocabulary (`test_seed_requires_facts_vocabulary`), so a token that reaches here at all is
    a fixture bug, and quietly dropping the prompt from the draw beats a 500 mid-draw.
    """
    field = _REQUIRED_FACT_FIELDS.get(token)
    if field is not None:
        return getattr(context, field) is not None
    collection = _REQUIRED_FACT_COLLECTIONS.get(token)
    if collection is not None:
        return bool(context.collection(collection))
    return False


def journal_context(session: Session, journal_id: str) -> FactContext:
    """The `FactContext` for one journal. The single place facts become a render input.

    Every render in this module goes through here — the draw, the plain composer, and the
    fan-out preview alike — so "which facts may personalize a prompt" is decided once, by
    `confirmed_facts` (a Viewer's unconfirmed suggestion never reaches an elder's question).
    """
    return build_context(confirmed_facts(session, journal_id))


def _era_for(reservoir: ReservoirPrompt, context: FactContext) -> tuple[int, int] | None:
    """The calendar band this prompt's age tags name for this journal, if computable."""
    if context.birth_year is None or not is_plausible_birth_year(context.birth_year):
        return None
    return era_range(context.birth_year, reservoir.era_min_age, reservoir.era_max_age)


def _drawable(reservoir: ReservoirPrompt, context: FactContext) -> RenderResult | None:
    """The render to queue, or None when this prompt is not drawable for this journal.

    Three gates, cheapest first:

    1. Every name in `requires_facts` is satisfied by the context. This is the seed author's
       explicit declaration and it is checked even when the text happens to render without
       it — "tell me about your sisters" needs sisters whether or not it interpolates one.
    2. A `{era}` token needs a computable band. An era-tagged row without a birth year to
       anchor it stays out of the draw rather than shedding its band to a bare question.
    3. A trial render comes back `resolved`. This is the honest gate: it runs the exact code
       that will produce the stored text, so nothing can pass here and render badly later.

    Fan-out templates never appear in the reservoir and are refused outright — a draw offers
    one question, not four.
    """
    if is_fanout(reservoir.text):
        return None
    if not all(_fact_present(token, context) for token in reservoir.requires_facts):
        return None
    era = _era_for(reservoir, context)
    if "{era}" in reservoir.text and era is None:
        return None
    result = render(reservoir.text, context, era=era)
    if not result.resolved:
        return None
    return result


def _provenance(result: RenderResult, era: tuple[int, int] | None) -> dict[str, Any]:
    """The frozen `render_context`: what fed the text, what stayed unresolved, the era band.

    Written once at queue time and never rewritten, so a fact edited later changes future
    draws and nothing already asked. `engine` is the render engine version, bumped if the
    grammar ever changes in a way a re-render would need to reason about.
    """
    return {
        "fact_ids": list(result.used_fact_ids),
        "missing": sorted(result.missing),
        "era": list(era) if era is not None else None,
        "engine": 1,
    }
