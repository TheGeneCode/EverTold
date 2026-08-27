"""Phase 5: personalized, era-aware reservoir draws and rendered-at-queue-time freezing.

Every test runs against a migrated `db_session` whose reservoir table is empty (the boot
loader only runs for the app fixture), so each builds exactly the reservoir rows it needs.
The through-line is the "memories are sacred" invariant applied to personalization: a fact
edited later changes future draws and nothing already asked, and an elder is never shown a
raw `{token}` or asked about a relation they do not have.
"""

from datetime import timedelta

import pytest
from factories import (
    make_journal,
    make_life_fact,
    make_person,
    make_prompt,
    make_reservoir_prompt,
)
from sqlalchemy.orm import Session

from evertold.facts import service as facts_service
from evertold.journals.service import ConflictStateError
from evertold.models import LifeFactKind, PromptSource, PromptState, Relation, utcnow
from evertold.prompts import service

# The en dash `agemath.format_era` renders a band with; spelled out so a test never depends on
# a literal that is easy to mistype for a hyphen.
_EN_DASH = "–"

_RAW_MARKERS = ("{", "}", "[[", "]]")


def _self_fact(session: Session, journal, *, birth_year: int = 1942):
    return make_life_fact(
        session, journal, kind=LifeFactKind.person, name="Nan", role="self", birth_year=birth_year
    )


def _hometown_fact(session: Session, journal, *, name: str = "Dayton"):
    return make_life_fact(session, journal, kind=LifeFactKind.place, name=name, role="hometown")


# --- eligibility gates -------------------------------------------------------------------


def test_draw_skips_prompt_needing_absent_hometown(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session,
        id="res-childhood-home",
        category="childhood",
        text="Tell me about {hometown}.",
        requires_facts=["hometown"],
    )

    # The only candidate declares a fact the journal does not have, so nothing is drawable.
    assert service.draw_reservoir(db_session, journal.id) is None


def test_draw_offers_prompt_once_hometown_exists(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session,
        id="res-childhood-home",
        category="childhood",
        text="Tell me about {hometown}.",
        requires_facts=["hometown"],
    )
    _hometown_fact(db_session, journal)

    drawn = service.draw_reservoir(db_session, journal.id)

    assert drawn is not None
    assert drawn.rendered_text == "Tell me about Dayton."


def test_draw_never_emits_a_raw_token(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    # A partial fact set: name + birth year present, hometown and siblings absent.
    _self_fact(db_session, journal)
    make_reservoir_prompt(db_session, id="res-childhood-plain", category="childhood", text="Plain?")
    make_reservoir_prompt(
        db_session,
        id="res-family-name",
        category="family",
        text="What did {name} love?",
    )
    make_reservoir_prompt(
        db_session,
        id="res-places-home",
        category="places",
        text="Tell me about {hometown}.",
        requires_facts=["hometown"],
    )
    make_reservoir_prompt(
        db_session,
        id="res-wisdom-era",
        category="wisdom",
        text="What mattered[[ — around {era} —]]?",
        era_min_age=13,
        era_max_age=19,
    )

    seen: list[str] = []
    while (drawn := service.draw_reservoir(db_session, journal.id)) is not None:
        seen.append(drawn.rendered_text)

    assert seen  # at least the drawable ones surfaced
    for text in seen:
        for marker in _RAW_MARKERS:
            assert marker not in text, f"raw marker {marker!r} escaped in {text!r}"


def test_draw_renders_era_clause(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    _self_fact(db_session, journal, birth_year=1942)
    make_reservoir_prompt(
        db_session,
        id="res-childhood-era",
        category="childhood",
        text="What music mattered[[ — around {era} —]]?",
        era_min_age=13,
        era_max_age=19,
    )

    drawn = service.draw_reservoir(db_session, journal.id)

    assert drawn is not None
    assert f"around 1955{_EN_DASH}1961" in drawn.rendered_text


def test_draw_skips_era_clause_row_without_birth_year(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    # No self fact, so no birth year: an era-tagged row cannot resolve its band and stays out
    # of the draw rather than shedding its clause to a bare question.
    make_reservoir_prompt(
        db_session,
        id="res-childhood-era",
        category="childhood",
        text="What music mattered[[ — around {era} —]]?",
        era_min_age=13,
        era_max_age=19,
    )

    assert service.draw_reservoir(db_session, journal.id) is None


# --- freezing and provenance -------------------------------------------------------------


def test_draw_freezes_rendered_text(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session,
        id="res-places-home",
        category="places",
        text="Tell me about {hometown}.",
        requires_facts=["hometown"],
    )
    fact = _hometown_fact(db_session, journal, name="Dayton")

    drawn = service.draw_reservoir(db_session, journal.id)
    assert drawn is not None and drawn.rendered_text == "Tell me about Dayton."

    # Edit the hometown fact years later — the already-drawn question must not change.
    facts_service.update_fact(
        db_session, journaler.id, journal.id, fact.id, fields={"name": "Springfield"}
    )
    db_session.refresh(drawn)

    assert drawn.rendered_text == "Tell me about Dayton."


def test_draw_records_provenance(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session,
        id="res-places-home",
        category="places",
        text="Tell me about {hometown}.",
        requires_facts=["hometown"],
    )
    fact = _hometown_fact(db_session, journal)

    drawn = service.draw_reservoir(db_session, journal.id)

    assert drawn is not None
    assert fact.id in drawn.render_context["fact_ids"]
    assert drawn.render_context["engine"] == 1
    assert drawn.render_context["missing"] == []


def test_draw_records_era_in_provenance(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    _self_fact(db_session, journal, birth_year=1942)
    make_reservoir_prompt(
        db_session,
        id="res-childhood-era",
        category="childhood",
        text="What music mattered[[ — around {era} —]]?",
        era_min_age=13,
        era_max_age=19,
    )

    drawn = service.draw_reservoir(db_session, journal.id)

    assert drawn is not None
    assert drawn.render_context["era"] == [1955, 1961]


# --- rotation / no-repeat / exhaustion parity (fact-free journal behaves as before) ------


def test_draw_keeps_category_rotation(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(db_session, id="res-a-0001", category="childhood", text="A?")
    make_reservoir_prompt(db_session, id="res-b-0001", category="family", text="B?")
    make_reservoir_prompt(db_session, id="res-c-0001", category="wisdom", text="C?")

    drawn = [service.draw_reservoir(db_session, journal.id) for _ in range(3)]

    assert all(prompt is not None for prompt in drawn)
    categories = {prompt.category for prompt in drawn if prompt is not None}
    assert len(categories) == 3


def test_draw_keeps_no_repeat_rule(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(db_session, id="res-a-0001", category="childhood", text="A?")
    make_reservoir_prompt(db_session, id="res-b-0001", category="family", text="B?")

    first = service.draw_reservoir(db_session, journal.id)
    second = service.draw_reservoir(db_session, journal.id)

    assert first is not None and second is not None
    assert first.reservoir_prompt_id != second.reservoir_prompt_id


def test_draw_returns_none_when_nothing_drawable(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)

    assert service.draw_reservoir(db_session, journal.id) is None


# --- compose_custom: render, keep unresolvable words, reject fan-out ----------------------


def test_compose_custom_renders_variables(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    _hometown_fact(db_session, journal)

    prompt = service.compose_custom(
        db_session,
        journaler.id,
        journal.id,
        text="What was {hometown} like?",
        author_person_id=journaler.id,
    )

    assert prompt.template_text == "What was {hometown} like?"
    assert prompt.rendered_text == "What was Dayton like?"


def test_compose_custom_keeps_unresolvable_words(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)

    prompt = service.compose_custom(
        db_session,
        journaler.id,
        journal.id,
        text="What was {hometown} like?",
        author_person_id=journaler.id,
    )

    # The words the Steward typed are preserved in template_text, and the gap is recorded —
    # never thrown away, never refused.
    assert prompt.id is not None
    assert prompt.template_text == "What was {hometown} like?"
    assert prompt.render_context["missing"] == ["hometown"]


def test_compose_custom_rejects_fanout_template(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)

    with pytest.raises(ConflictStateError):
        service.compose_custom(
            db_session,
            journaler.id,
            journal.id,
            text="Tell me about {each sibling}.",
            author_person_id=journaler.id,
        )


# --- template parents: hidden everywhere, inert to journaler actions ----------------------


def _template_parent(session: Session, journal):
    return make_prompt(
        session,
        journal,
        source=PromptSource.custom,
        state=PromptState.template,
        template_text="Tell me about {each sibling}.",
    )


def test_template_state_hidden_from_admin_list(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    parent = _template_parent(db_session, journal)
    visible = make_prompt(db_session, journal, source=PromptSource.custom)

    listed = {p.id for p in service.list_all_prompts(db_session, journal.id).items}

    assert visible.id in listed
    assert parent.id not in listed


def test_template_state_hidden_from_pile(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    parent = _template_parent(db_session, journal)

    assert parent.id not in {p.id for p in service.list_pile(db_session, journal.id)}


def test_template_state_never_offered(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    _template_parent(db_session, journal)

    # No pile question and an empty reservoir, so offer_next has nothing to surface — and it
    # must never reach for the template parent as a fallback.
    assert service.offer_next(db_session, journal.id) is None


def test_journaler_action_on_template_is_refused(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    parent = _template_parent(db_session, journal)

    with pytest.raises(ConflictStateError):
        service.skip_prompt(db_session, journaler.id, journal.id, parent.id)


def test_answer_prompt_on_template_is_refused(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    parent = _template_parent(db_session, journal)

    with pytest.raises(ConflictStateError, match="template"):
        service.answer_prompt(db_session, journaler.id, journal.id, parent.id, "entry-0001")


def test_snooze_prompt_on_template_is_refused(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    parent = _template_parent(db_session, journal)

    with pytest.raises(ConflictStateError, match="template"):
        service.snooze_prompt(
            db_session, journaler.id, journal.id, parent.id, until=utcnow() + timedelta(hours=1)
        )


def test_return_to_pile_on_template_is_refused(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    parent = _template_parent(db_session, journal)

    with pytest.raises(ConflictStateError, match="template"):
        service.return_to_pile(db_session, journaler.id, journal.id, parent.id)


def test_reorder_custom_on_template_is_refused(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    parent = _template_parent(db_session, journal)

    with pytest.raises(ConflictStateError, match="template"):
        service.reorder_custom(db_session, journaler.id, journal.id, parent.id, position=0)


# --- requires_facts collection tokens (sibling/child) and defensive unknown-token handling ----


def test_draw_skips_prompt_requiring_absent_sibling(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session,
        id="res-family-sibling",
        category="family",
        text="Tell me about your brothers and sisters.",
        requires_facts=["sibling"],
    )

    assert service.draw_reservoir(db_session, journal.id) is None


def test_draw_offers_prompt_once_sibling_exists(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session,
        id="res-family-sibling",
        category="family",
        text="Tell me about your brothers and sisters.",
        requires_facts=["sibling"],
    )
    make_life_fact(
        db_session, journal, kind=LifeFactKind.person, name="Ruth", relation=Relation.sibling
    )

    assert service.draw_reservoir(db_session, journal.id) is not None


def test_draw_offers_prompt_via_plural_collection_alias(db_session: Session) -> None:
    # The seed vocabulary only ever uses the singular "sibling"/"child", but the service's
    # `_REQUIRED_FACT_COLLECTIONS` map also accepts the plural spelling — pin that the alias
    # still resolves so a future seed row (or hand-authored template) using it does not
    # silently exclude itself from every draw.
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session,
        id="res-family-siblings-plural",
        category="family",
        text="Tell me about your brothers and sisters.",
        requires_facts=["siblings"],
    )
    make_life_fact(
        db_session, journal, kind=LifeFactKind.person, name="Ruth", relation=Relation.sibling
    )

    assert service.draw_reservoir(db_session, journal.id) is not None


def test_draw_skips_prompt_with_unknown_requires_facts_token(db_session: Session) -> None:
    # A fixture bug (a token outside the seed lint's known vocabulary) must silently shrink
    # the reservoir rather than raising mid-draw — `_fact_present` treats an unknown token as
    # unsatisfied.
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session,
        id="res-family-typo",
        category="family",
        text="Tell me about your maiden name.",
        requires_facts=["surname"],
    )

    assert service.draw_reservoir(db_session, journal.id) is None


# --- fan-out + requires_facts combination: fan-out gate must win regardless of facts ---------


def test_draw_never_offers_fanout_even_when_requires_facts_satisfied(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session,
        id="res-family-fanout",
        category="family",
        text="Tell me about {each sibling}.",
        requires_facts=["sibling"],
    )
    # Satisfy the declared requires_facts so the *only* remaining reason to exclude this row
    # is the fan-out gate itself — a draw offers one question, not one per sibling.
    make_life_fact(
        db_session, journal, kind=LifeFactKind.person, name="Ruth", relation=Relation.sibling
    )

    assert service.draw_reservoir(db_session, journal.id) is None


# --- era band boundaries beyond the seed lint (inverted/one-sided/negative/age ceiling) ------


def test_draw_skips_era_clause_with_one_sided_band(db_session: Session) -> None:
    # era_max_age missing: era_range refuses to invent the other bound even though a birth
    # year is present. The row stays out entirely rather than shedding its era clause.
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    _self_fact(db_session, journal, birth_year=1942)
    make_reservoir_prompt(
        db_session,
        id="res-childhood-onesided",
        category="childhood",
        text="What mattered[[ — around {era} —]]?",
        era_min_age=13,
        era_max_age=None,
    )

    assert service.draw_reservoir(db_session, journal.id) is None


def test_draw_skips_era_clause_with_inverted_band(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    _self_fact(db_session, journal, birth_year=1942)
    make_reservoir_prompt(
        db_session,
        id="res-childhood-inverted",
        category="childhood",
        text="What mattered[[ — around {era} —]]?",
        era_min_age=19,
        era_max_age=13,
    )

    assert service.draw_reservoir(db_session, journal.id) is None


def test_draw_skips_era_clause_with_negative_bound(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    _self_fact(db_session, journal, birth_year=1942)
    make_reservoir_prompt(
        db_session,
        id="res-childhood-negative",
        category="childhood",
        text="What mattered[[ — around {era} —]]?",
        era_min_age=-1,
        era_max_age=19,
    )

    assert service.draw_reservoir(db_session, journal.id) is None


def test_draw_renders_era_at_max_plausible_age_boundary(db_session: Session) -> None:
    # era_min_age == era_max_age == 130 (agemath.MAX_PLAUSIBLE_AGE) is the last age
    # `year_when_age` accepts — a single-year band, so `format_era` renders one bare year
    # with no en dash.
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    _self_fact(db_session, journal, birth_year=1900)
    make_reservoir_prompt(
        db_session,
        id="res-childhood-ceiling",
        category="childhood",
        text="What mattered[[ — around {era} —]]?",
        era_min_age=130,
        era_max_age=130,
    )

    drawn = service.draw_reservoir(db_session, journal.id)

    assert drawn is not None
    assert "around 2030" in drawn.rendered_text
    assert _EN_DASH not in drawn.rendered_text


def test_draw_skips_era_clause_just_above_max_plausible_age(db_session: Session) -> None:
    # One tick past the ceiling `year_when_age` accepts: the band collapses to None even
    # though it is a single-year (non-inverted) band with a perfectly plausible birth year.
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    _self_fact(db_session, journal, birth_year=1900)
    make_reservoir_prompt(
        db_session,
        id="res-childhood-past-ceiling",
        category="childhood",
        text="What mattered[[ — around {era} —]]?",
        era_min_age=131,
        era_max_age=131,
    )

    assert service.draw_reservoir(db_session, journal.id) is None


# --- freezing beyond hometown: spouse and era must be equally immune to later fact edits -----


def test_draw_freezes_rendered_text_after_spouse_edit(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    make_reservoir_prompt(
        db_session,
        id="res-love-spouse",
        category="love_and_marriage",
        text="Tell me about {spouse}.",
        requires_facts=["spouse_name"],
    )
    spouse = make_life_fact(
        db_session, journal, kind=LifeFactKind.person, name="Bob", relation=Relation.spouse
    )

    drawn = service.draw_reservoir(db_session, journal.id)
    assert drawn is not None and drawn.rendered_text == "Tell me about Bob."

    facts_service.update_fact(
        db_session, journaler.id, journal.id, spouse.id, fields={"name": "Robert"}
    )
    db_session.refresh(drawn)

    assert drawn.rendered_text == "Tell me about Bob."


def test_draw_freezes_era_after_birth_year_edit(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    self_fact = _self_fact(db_session, journal, birth_year=1942)
    make_reservoir_prompt(
        db_session,
        id="res-childhood-era",
        category="childhood",
        text="What music mattered[[ — around {era} —]]?",
        era_min_age=13,
        era_max_age=19,
    )

    drawn = service.draw_reservoir(db_session, journal.id)
    assert drawn is not None
    assert f"around 1955{_EN_DASH}1961" in drawn.rendered_text

    # A later correction to the birth year must change future draws and nothing already asked.
    facts_service.update_fact(
        db_session, journaler.id, journal.id, self_fact.id, fields={"birth_year": 1950}
    )
    db_session.refresh(drawn)

    assert f"around 1955{_EN_DASH}1961" in drawn.rendered_text
    assert drawn.render_context["era"] == [1955, 1961]


# --- compose_custom: empty renders, mixed resolution, provenance dedup, {era} unavailability --


def test_compose_custom_bare_token_renders_empty_string(db_session: Session) -> None:
    # No text surrounds the token and the fact is absent, so the render degrades to "" —
    # `rendered_text` is NOT NULL but "" satisfies it. Documented here as current behaviour;
    # a Steward composing exactly this would see a blank pile question, which is worth product
    # follow-up even though nothing here violates "never lose the typed words" (the token
    # itself is preserved verbatim in `template_text`).
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)

    prompt = service.compose_custom(
        db_session,
        journaler.id,
        journal.id,
        text="{hometown}",
        author_person_id=journaler.id,
    )

    assert prompt.template_text == "{hometown}"
    assert prompt.rendered_text == ""
    assert prompt.render_context["missing"] == ["hometown"]


def test_compose_custom_multi_token_mixed_resolution(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    _hometown_fact(db_session, journal, name="Dayton")
    # No spouse fact: {spouse} stays unresolved alongside the resolved {hometown}.

    prompt = service.compose_custom(
        db_session,
        journaler.id,
        journal.id,
        text="Ask about {hometown} and {spouse}.",
        author_person_id=journaler.id,
    )

    assert prompt.template_text == "Ask about {hometown} and {spouse}."
    assert prompt.rendered_text == "Ask about Dayton and."
    assert prompt.render_context["missing"] == ["spouse"]


def test_compose_custom_dedupes_repeated_fact_id_in_provenance(db_session: Session) -> None:
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    self_fact = _self_fact(db_session, journal, birth_year=1975)

    prompt = service.compose_custom(
        db_session,
        journaler.id,
        journal.id,
        text="{name} was born in {birth_year}, right {name}?",
        author_person_id=journaler.id,
    )

    # Three tokens, all keyed on the same self fact -- provenance dedupes to one id.
    assert prompt.render_context["fact_ids"] == [self_fact.id]


def test_compose_custom_era_token_always_missing(db_session: Session) -> None:
    # `render_context`'s `era` is a property of a *reservoir prompt's* age band, never of a
    # hand-written question — `compose_custom` never supplies an `era`, so `{era}` degrades
    # every time, with no fact combination able to satisfy it. Documented design behaviour,
    # not a bug: a Steward typing `{era}` gets a plain-language gap recorded, not a crash or a
    # raw token.
    journaler = make_person(db_session, name="Journaler")
    journal = make_journal(db_session, journaler)
    _self_fact(db_session, journal, birth_year=1942)

    prompt = service.compose_custom(
        db_session,
        journaler.id,
        journal.id,
        text="It was around {era}.",
        author_person_id=journaler.id,
    )

    assert prompt.rendered_text == "It was around."
    assert prompt.render_context["missing"] == ["era"]
    assert prompt.render_context["era"] is None
