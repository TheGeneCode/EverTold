"""Fan-out composition: previewing a template, and queueing one question per collection member.

Service-level (`db_session`), because the interesting rules are transactional rather than
HTTP: a fan-out is atomic across N rows, its children freeze their text at queue time, and its
parent is scaffolding that must stay out of every list. The REST surface over these is
asserted in `test_prompt_api.py` and `test_admin_prompts.py`.
"""

import threading

import pytest
import sqlalchemy as sa
from factories import make_grant, make_journal, make_life_fact, make_person, make_prompt
from sqlalchemy.orm import Session

from evertold import db as db_module
from evertold.journals.service import ConflictStateError, ForbiddenError, NotFoundError
from evertold.models import (
    Journal,
    LifeFact,
    LifeFactKind,
    Person,
    Prompt,
    PromptSource,
    PromptState,
    Relation,
)
from evertold.prompts import composition as composition_module
from evertold.prompts.service import (
    compose_fanout,
    list_all_prompts,
    list_pile,
    preview_fanout,
    retire_prompt,
)

SIBLING_TEMPLATE = "A memory of {each sibling}?"

# Oldest first, so `facts._sort_key`'s ordering is visible in every assertion below rather
# than being an accident of insertion order.
SIBLING_NAMES = ("Ada", "Bram", "Cleo", "Dov")


def _journal(session: Session) -> tuple[Person, Journal]:
    journaler = make_person(session, name="Rosa")
    return journaler, make_journal(session, journaler)


def _siblings(session: Session, journal: Journal, names: tuple[str, ...] = SIBLING_NAMES) -> None:
    """One sibling per name, birth years ascending so the fan-out order is pinned."""
    for offset, name in enumerate(names):
        make_life_fact(
            session, journal, name=name, relation=Relation.sibling, birth_year=1930 + offset
        )


def _prompt_count(session: Session) -> int:
    return session.execute(sa.select(sa.func.count()).select_from(Prompt)).scalar_one()


# --- preview: reads only -----------------------------------------------------------------


def test_preview_reports_count_and_instances(db_session: Session) -> None:
    _, journal = _journal(db_session)
    _siblings(db_session, journal)

    preview = preview_fanout(db_session, journal.id, template_text=SIBLING_TEMPLATE)

    assert preview.is_fanout is True
    assert preview.relation == "sibling"
    assert preview.count == 4
    assert [one.text for one in preview.instances] == [
        f"A memory of {name}?" for name in SIBLING_NAMES
    ]
    assert [one.fact_name for one in preview.instances] == list(SIBLING_NAMES)


def test_preview_writes_nothing(db_session: Session) -> None:
    """The whole point of a preview: a composer may call it on every keystroke."""
    _, journal = _journal(db_session)
    _siblings(db_session, journal)
    before = _prompt_count(db_session)

    for _ in range(3):
        preview_fanout(db_session, journal.id, template_text=SIBLING_TEMPLATE)

    assert _prompt_count(db_session) == before
    assert list_all_prompts(db_session, journal.id).items == []


def test_preview_non_fanout_returns_rendered_text(db_session: Session) -> None:
    _, journal = _journal(db_session)
    make_life_fact(db_session, journal, kind=LifeFactKind.place, name="Dayton", role="hometown")

    preview = preview_fanout(db_session, journal.id, template_text="What was {hometown} like?")

    assert preview.is_fanout is False
    assert preview.relation is None
    assert preview.count == 0
    assert preview.instances == ()
    assert preview.rendered_text == "What was Dayton like?"
    assert preview.resolved is True


def test_preview_non_fanout_reports_its_own_unresolved_tokens(db_session: Session) -> None:
    """A plain template with no fact behind it is `resolved=False` with the token named —
    not `expand`'s "there is no `{each …}` here" false, which would read to the composer as a
    broken template rather than an ordinary question missing a detail."""
    _, journal = _journal(db_session)

    preview = preview_fanout(db_session, journal.id, template_text="What was {hometown} like?")

    assert preview.is_fanout is False
    assert preview.resolved is False
    assert preview.missing == frozenset({"hometown"})
    # The words were still typed deliberately, so the degraded text comes back rather than "".
    assert preview.rendered_text == "What was like?"


def test_preview_empty_collection_reports_missing(db_session: Session) -> None:
    _, journal = _journal(db_session)

    preview = preview_fanout(db_session, journal.id, template_text=SIBLING_TEMPLATE)

    assert preview.is_fanout is True
    assert preview.count == 0
    assert preview.resolved is False
    assert preview.missing == frozenset({"sibling"})


def test_preview_two_collections_reports_multiple(db_session: Session) -> None:
    _, journal = _journal(db_session)
    _siblings(db_session, journal)
    make_life_fact(db_session, journal, name="Pat", relation=Relation.child)

    preview = preview_fanout(
        db_session, journal.id, template_text="{each sibling} and {each child}?"
    )

    assert preview.is_fanout is True
    assert preview.relation is None
    assert preview.missing == frozenset({"multiple_collections"})
    assert preview.count == 0


# --- compose: the writing half -----------------------------------------------------------


def test_compose_fanout_queues_one_prompt_per_sibling(db_session: Session) -> None:
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal)

    composed = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    parent, *children = composed
    assert parent.state is PromptState.template
    assert len(children) == 4
    assert all(child.state is PromptState.pile for child in children)
    assert [child.rendered_text for child in children] == [
        f"A memory of {name}?" for name in SIBLING_NAMES
    ]


def test_compose_fanout_links_source_fact(db_session: Session) -> None:
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal)
    by_name = {
        fact.name: fact.id
        for fact in db_session.execute(sa.select(LifeFact)).scalars()
        if fact.relation is Relation.sibling
    }

    _, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    assert [child.source_fact_id for child in children] == [by_name[name] for name in SIBLING_NAMES]


def test_compose_fanout_links_parent(db_session: Session) -> None:
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal)

    parent, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    assert all(child.parent_prompt_id == parent.id for child in children)
    assert parent.parent_prompt_id is None
    assert parent.render_context == {"relation": "sibling", "count": 4, "engine": 1}


def test_compose_fanout_parent_is_template_state(db_session: Session) -> None:
    """The parent holds the template; it is never a question anyone is asked. It must
    therefore be absent from the Journaler's pile *and* the Steward's full list."""
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal)

    parent, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    assert parent.state is PromptState.template
    assert parent.id not in {prompt.id for prompt in list_pile(db_session, journal.id)}
    assert parent.id not in {prompt.id for prompt in list_all_prompts(db_session, journal.id).items}
    # The children it produced are visible in their own right — only the scaffolding hides.
    assert {child.id for child in children} <= {
        prompt.id for prompt in list_pile(db_session, journal.id)
    }


def test_compose_fanout_positions_are_sequential(db_session: Session) -> None:
    journaler, journal = _journal(db_session)
    make_prompt(db_session, journal, template_text="Already here", position=0)
    make_prompt(db_session, journal, template_text="Also here", position=1)
    _siblings(db_session, journal)

    _, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    assert [child.position for child in children] == [2, 3, 4, 5]
    # Oldest sibling first: the elder meets them in a natural sequence, not a random one.
    assert [child.rendered_text for child in children] == [
        f"A memory of {name}?" for name in SIBLING_NAMES
    ]


def test_compose_fanout_freezes_text(db_session: Session) -> None:
    """ "Collections update later fan-outs, not already-queued ones" — by construction, since
    nothing ever re-renders a queued child."""
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal)
    _, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )
    before = [child.rendered_text for child in children]

    renamed = db_session.execute(sa.select(LifeFact).where(LifeFact.name == "Ada")).scalar_one()
    renamed.name = "Adelaide"
    db_session.commit()
    db_session.expire_all()

    after = [db_session.get(Prompt, child.id).rendered_text for child in children]
    assert after == before
    assert "A memory of Adelaide?" not in after


def test_compose_fanout_later_run_picks_up_new_sibling(db_session: Session) -> None:
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal)
    first_parent, *first_children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )
    first_texts = [child.rendered_text for child in first_children]

    make_life_fact(db_session, journal, name="Esme", relation=Relation.sibling, birth_year=1940)
    second_parent, *second_children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    assert len(second_children) == 5
    assert second_parent.id != first_parent.id
    assert "A memory of Esme?" in [child.rendered_text for child in second_children]
    # The first run's questions are untouched — a re-run adds, it never rewrites.
    db_session.expire_all()
    assert [db_session.get(Prompt, child.id).rendered_text for child in first_children] == (
        first_texts
    )


def test_compose_fanout_is_atomic(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """Four questions or none. A half-queued fan-out is a pile an elder cannot make sense of
    and a Steward cannot repair, so the parent must not survive a failure part-way through."""
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal)
    before = _prompt_count(db_session)

    real_add = db_session.add
    calls = {"n": 0}

    def flaky_add(instance: object, _warn: bool = True) -> None:
        calls["n"] += 1
        # 1 = the parent, 2..5 = the children; blow up on the third child.
        if calls["n"] == 4:
            raise RuntimeError("disk went away mid-fan-out")
        real_add(instance)

    monkeypatch.setattr(db_session, "add", flaky_add)

    with pytest.raises(RuntimeError):
        compose_fanout(
            db_session,
            journaler.id,
            journal.id,
            template_text=SIBLING_TEMPLATE,
            author_person_id=journaler.id,
        )

    monkeypatch.undo()
    db_session.expire_all()
    assert _prompt_count(db_session) == before
    assert list_all_prompts(db_session, journal.id).items == []


def test_compose_fanout_empty_collection_refused(db_session: Session) -> None:
    journaler, journal = _journal(db_session)
    before = _prompt_count(db_session)

    with pytest.raises(ConflictStateError):
        compose_fanout(
            db_session,
            journaler.id,
            journal.id,
            template_text=SIBLING_TEMPLATE,
            author_person_id=journaler.id,
        )

    assert _prompt_count(db_session) == before


def test_compose_fanout_two_collections_refused(db_session: Session) -> None:
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal)
    make_life_fact(db_session, journal, name="Pat", relation=Relation.child)
    before = _prompt_count(db_session)

    with pytest.raises(ConflictStateError):
        compose_fanout(
            db_session,
            journaler.id,
            journal.id,
            template_text="{each sibling} and {each child}?",
            author_person_id=journaler.id,
        )

    assert _prompt_count(db_session) == before


def test_compose_fanout_falls_through_for_plain_text(db_session: Session) -> None:
    """The composer types into one text box and calls one endpoint; a plain question must
    compose normally rather than hitting a boundary that raises on the common case."""
    journaler, journal = _journal(db_session)

    composed = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text="What was 1972 like?",
        author_person_id=journaler.id,
    )

    assert len(composed) == 1
    only = composed[0]
    assert only.state is PromptState.pile
    assert only.parent_prompt_id is None
    assert only.source_fact_id is None
    assert only.rendered_text == "What was 1972 like?"


def test_compose_fanout_requires_journaler(db_session: Session) -> None:
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal)
    stranger = make_person(db_session, name="Nosy")

    # No grant at all: 404-as-nonexistent, so a journal id cannot be probed.
    with pytest.raises(NotFoundError):
        compose_fanout(
            db_session,
            stranger.id,
            journal.id,
            template_text=SIBLING_TEMPLATE,
            author_person_id=stranger.id,
        )

    # A Viewer already knows the journal exists, so they are told plainly they may not write.
    viewer = make_person(db_session, name="Vera")
    make_grant(db_session, journal, viewer)
    with pytest.raises(ForbiddenError):
        compose_fanout(
            db_session,
            viewer.id,
            journal.id,
            template_text=SIBLING_TEMPLATE,
            author_person_id=viewer.id,
        )

    assert list_all_prompts(db_session, journal.id).items == []


def test_compose_fanout_rows_get_distinct_revs(db_session: Session) -> None:
    """The parent is flushed before the children are added so every row is stamped its own
    rev — otherwise a shared rev would make the sync cursor skip rows while paging."""
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal)

    composed = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    revs = [prompt.rev for prompt in composed]
    assert len(revs) == 5
    assert len(set(revs)) == 5


def test_compose_fanout_records_provenance_on_each_child(db_session: Session) -> None:
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal)

    _, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    for child in children:
        assert child.render_context["engine"] == 1
        assert child.render_context["missing"] == []
        # The sibling the question is about is the fact that fed it.
        assert child.render_context["fact_ids"] == [child.source_fact_id]


# --- QA boundary-pass additions --------------------------------------------------------
#
# Layered on top of the 20 tests above, targeting the risk areas the implementer flagged as
# under-tested: the `is_fanout`/`expand` branch split on an unknown or repeated relation token,
# position arithmetic against a non-trivial pile, name sanitisation proven through
# `compose_fanout` itself (not just `expand()` in isolation), the 280-char template cap vs. an
# unbounded child `rendered_text`, whether a rolled-back session is still usable afterward, and
# a concurrency gap around `_next_custom_position` that has no lock analogous to
# `ensure_offered`'s `_journal_offer_lock`.


def test_preview_unknown_relation_reports_it_as_missing(db_session: Session) -> None:
    """`{each X}` is fan-out syntax for *any* lowercase word after `each`, not only the seven
    real `Relation` values. `expand()` already refuses gracefully when `relation not in
    FANOUT_RELATIONS` (template.py), but nothing previously exercised that branch through
    `preview_fanout` -- the layer the composer actually calls."""
    _, journal = _journal(db_session)

    preview = preview_fanout(db_session, journal.id, template_text="{each nonsense}?")

    assert preview.is_fanout is True
    assert preview.relation == "nonsense"
    assert preview.count == 0
    assert preview.resolved is False
    assert preview.missing == frozenset({"nonsense"})
    assert preview.instances == ()


def test_compose_fanout_unknown_relation_is_refused_not_written(db_session: Session) -> None:
    """Falls into the same `count == 0` branch as a real, empty collection -- the copy ("We
    don't know about anyone in that group yet") reads a little oddly for a typo'd relation name
    rather than a genuinely empty one, but the property that matters holds: it refuses cleanly
    and writes nothing, never crashes, and never composes a template row with no children."""
    journaler, journal = _journal(db_session)
    before = _prompt_count(db_session)

    with pytest.raises(ConflictStateError):
        compose_fanout(
            db_session,
            journaler.id,
            journal.id,
            template_text="{each nonsense}?",
            author_person_id=journaler.id,
        )

    assert _prompt_count(db_session) == before


def test_preview_duplicate_relation_token_expands_once_per_member_not_squared(
    db_session: Session,
) -> None:
    """The same `{each sibling}` token appearing twice in one template must bind to one
    instance per sibling (both occurrences filled with that sibling's name), not one instance
    per *combination* of token and sibling."""
    _, journal = _journal(db_session)
    _siblings(db_session, journal)

    preview = preview_fanout(
        db_session,
        journal.id,
        template_text="A memory of {each sibling}, and one more about {each sibling}?",
    )

    assert preview.count == 4
    assert preview.instances[0].text == "A memory of Ada, and one more about Ada?"


def test_compose_fanout_duplicate_relation_token_persists_the_same_expansion(
    db_session: Session,
) -> None:
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal, names=("Ada", "Bram"))

    _, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text="A memory of {each sibling}, and one more about {each sibling}?",
        author_person_id=journaler.id,
    )

    assert len(children) == 2
    assert [child.rendered_text for child in children] == [
        "A memory of Ada, and one more about Ada?",
        "A memory of Bram, and one more about Bram?",
    ]


def test_preview_fanout_with_unresolved_scalar_token_reports_it_missing(
    db_session: Session,
) -> None:
    """A fan-out template can carry an ordinary scalar token alongside `{each ...}`. The
    fan-out still expands -- one instance per sibling -- but the scalar's own gap is reported,
    and the grammar invariant (never a raw token in the output) holds for this compound case
    exactly as it does for a plain scalar template."""
    _, journal = _journal(db_session)
    _siblings(db_session, journal, names=("Ada", "Bram"))

    preview = preview_fanout(
        db_session, journal.id, template_text="A memory of {each sibling} from {hometown}?"
    )

    assert preview.is_fanout is True
    assert preview.count == 2
    assert preview.resolved is False
    assert preview.missing == frozenset({"hometown"})
    assert all(
        "{" not in instance.text and "}" not in instance.text for instance in preview.instances
    )


def test_compose_fanout_children_share_the_same_missing_list(db_session: Session) -> None:
    """`render_context["missing"]` is computed once from the whole plan and copied onto every
    child by design (per the plan doc) -- verifying it is identical across all of them, not
    just present on one."""
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal, names=("Ada", "Bram", "Cleo"))

    _, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text="A memory of {each sibling} from {hometown}?",
        author_person_id=journaler.id,
    )

    assert len(children) == 3
    assert all(child.render_context["missing"] == ["hometown"] for child in children)


def test_compose_fanout_position_ignores_gaps_uses_max_plus_one(db_session: Session) -> None:
    """`_next_custom_position` is `max(position) + 1`, not "the next free slot" -- a pile with
    gapped positions (e.g. from reordering or a retired-and-regapped row) must still land new
    children past the highest live one, not fill the gap."""
    journaler, journal = _journal(db_session)
    make_prompt(db_session, journal, template_text="A", position=0)
    make_prompt(db_session, journal, template_text="B", position=100)
    _siblings(db_session, journal, names=("Ada", "Bram"))

    _, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    assert [child.position for child in children] == [101, 102]


def test_compose_fanout_position_ignores_a_soft_deleted_custom_prompt(
    db_session: Session,
) -> None:
    """A journal whose only custom prompt is soft-deleted must be treated as an empty pile:
    `_next_custom_position` filters `deleted_at IS NULL`, so the trashed row's position (7)
    must not be counted toward "the bottom"."""
    journaler, journal = _journal(db_session)
    retired = make_prompt(db_session, journal, template_text="Old", position=7)
    retire_prompt(db_session, journaler.id, journal.id, retired.id)
    _siblings(db_session, journal, names=("Ada",))

    _, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    assert [child.position for child in children] == [0]


def test_compose_fanout_sanitizes_metacharacter_names_through_to_the_stored_row(
    db_session: Session,
) -> None:
    """`test_template_fanout_edge_cases.py` proves name sanitisation at the `expand()` layer in
    isolation. This is the same guarantee checked at the layer that actually matters -- the row
    `compose_fanout` commits and a Journaler is shown -- so a future refactor that moved
    sanitisation out of `expand()` (or bypassed it before persisting) would fail a fan-out test,
    not just a template-engine test."""
    journaler, journal = _journal(db_session)
    make_life_fact(db_session, journal, name="{name}", relation=Relation.sibling, birth_year=1930)
    make_life_fact(
        db_session, journal, name="Bob]] EXTRA [[", relation=Relation.sibling, birth_year=1931
    )

    _, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    texts = [child.rendered_text for child in children]
    assert texts == ["A memory of name?", "A memory of Bob EXTRA?"]
    # Never the journal owner's own name (which a re-templated "{name}" would have become)
    # and never a raw clause delimiter reaching the stored row.
    assert not any("Rosa" in text for text in texts)
    assert not any("[" in text or "]" in text for text in texts)


def test_compose_fanout_rollback_leaves_session_usable_for_next_call(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The explicit `rollback()` in `compose_fanout`'s except-block must not leave the caller's
    session unusable afterward -- a Steward retrying the same request right after a transient
    failure needs the *same* session to work cleanly, not a poisoned one."""
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal, names=("Ada",))

    real_add = db_session.add
    calls = {"n": 0}

    def fail_on_first_child(instance: object, _warn: bool = True) -> None:
        calls["n"] += 1
        if calls["n"] == 2:  # 1 = the parent, 2 = the first (only) child
            raise RuntimeError("transient failure")
        real_add(instance)

    monkeypatch.setattr(db_session, "add", fail_on_first_child)
    with pytest.raises(RuntimeError):
        compose_fanout(
            db_session,
            journaler.id,
            journal.id,
            template_text=SIBLING_TEMPLATE,
            author_person_id=journaler.id,
        )
    monkeypatch.undo()

    # Retried on the very same session: must succeed cleanly.
    parent, *children = compose_fanout(
        db_session,
        journaler.id,
        journal.id,
        template_text=SIBLING_TEMPLATE,
        author_person_id=journaler.id,
    )

    assert parent.state is PromptState.template
    assert len(children) == 1
    assert children[0].rendered_text == "A memory of Ada?"
    live = list_all_prompts(db_session, journal.id).items
    assert [prompt.id for prompt in live] == [children[0].id]


def test_compose_fanout_concurrent_calls_can_collide_on_position(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unlike `ensure_offered`, which serializes its own check-then-act gap behind
    `_journal_offer_lock` (see `prompts/service.py`'s module docstring explaining why that lock
    exists), `compose_fanout` has no equivalent guard around `_next_custom_position`. Two
    composes on the same journal that both read "the bottom of the pile" before either has
    written can land two custom prompts on the identical position.

    A first attempt at this test tried to fake the interleaving with a single thread (run a
    second session's compose to completion, then let this session read) -- that did *not*
    reproduce it: pysqlite only opens an implicit transaction on the first DML statement, not
    on a bare SELECT, so a plain sequential read after another session's commit simply sees
    the fresh data. Real threads racing on a shared `threading.Barrier` are what force both
    reads to happen before either write, which is the actual interleaving with no lock.
    """
    journaler, journal = _journal(db_session)
    _siblings(db_session, journal, names=("Ada",))

    barrier = threading.Barrier(2)
    patched_calls = 0
    calls_lock = threading.Lock()
    real_next_position = composition_module._next_custom_position

    def synced_next_position(session: Session, journal_id: str) -> int:
        # Force both threads to finish "how full is the pile" before either is allowed to
        # proceed to its own write -- the exact interleaving that has no lock. The barrier
        # has to sit *after* the read, never before it: waiting first only proves both
        # threads arrived at the read, leaving one of them free to read, insert and commit
        # in full before the other's SELECT ever runs. That is a scheduling coin-flip -- it
        # lands on "collide" on an idle dev box and on "serialize" on a loaded CI runner,
        # which is exactly how this test flaked. Waiting *after* the read makes the
        # interleaving a property of the barrier rather than of the scheduler: neither
        # thread can return a position until both have already read one.
        nonlocal patched_calls
        position = real_next_position(session, journal_id)
        with calls_lock:
            patched_calls += 1
        barrier.wait(timeout=5)
        return position

    monkeypatch.setattr(composition_module, "_next_custom_position", synced_next_position)

    outcomes: dict[str, list[Prompt] | BaseException] = {}

    def run(label: str, template_text: str) -> None:
        try:
            with db_module.session_scope() as session:
                outcomes[label] = compose_fanout(
                    session,
                    journaler.id,
                    journal.id,
                    template_text=template_text,
                    author_person_id=journaler.id,
                )
        except BaseException as error:  # noqa: BLE001 -- surfaced across a thread boundary
            outcomes[label] = error

    thread_a = threading.Thread(target=run, args=("a", SIBLING_TEMPLATE))
    thread_b = threading.Thread(target=run, args=("b", "A second memory of {each sibling}?"))
    thread_a.start()
    thread_b.start()
    thread_a.join(timeout=10)
    thread_b.join(timeout=10)
    assert patched_calls == 2, (
        f"the barrier stand-in ran {patched_calls}x, expected 2 — "
        "`_next_custom_position` moved and the monkeypatch target is stale"
    )
    monkeypatch.undo()

    for label, outcome in outcomes.items():
        assert not isinstance(outcome, BaseException), f"thread {label} raised: {outcome!r}"

    db_session.expire_all()
    live_custom_positions = [
        prompt.position
        for prompt in db_session.execute(
            sa.select(Prompt).where(
                Prompt.journal_id == journal.id, Prompt.source == PromptSource.custom
            )
        ).scalars()
        if prompt.state is not PromptState.template
    ]
    # CONFIRMED gap: both composes' children land at position 0. If this assertion ever fails,
    # compose_fanout has gained a lock for this gap -- update this test (and the finding it
    # documents) to match, rather than loosening it.
    assert len(live_custom_positions) != len(set(live_custom_positions)), (
        "expected the known TOCTOU gap around _next_custom_position to collide two custom "
        "prompts onto the same position when two composes race with no lock guarding it"
    )


def test_fanout_compose_out_from_empty_list_raises_value_error() -> None:
    """`compose_fanout` never returns `[]` in practice today -- the fall-through path composes
    exactly one prompt and a real fan-out at least one child plus its parent -- but
    `from_prompts` is a public classmethod on the wire schema and deserves its own contract
    test regardless of whether the service can currently reach it that way. Confirms it fails
    cleanly (`ValueError` from the unpack) rather than an `IndexError` or silently wrong data."""
    from evertold.api.schemas import FanoutComposeOut

    with pytest.raises(ValueError, match="not enough values to unpack"):
        FanoutComposeOut.from_prompts([])
