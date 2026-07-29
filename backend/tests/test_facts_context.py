"""Tests for `build_context`: eligibility, singleton roles, and collection ordering.

Facts are built in memory — the models are plain declarative classes, so no session or
fixture is needed. `role` and `status` become real columns in phase 3; until then
`build_context` reads them via `getattr`, so these tests attach them as plain instance
attributes after construction.
"""

from evertold.models import LifeFact, LifeFactKind, Relation
from evertold.prompts.facts import build_context


def make_fact(
    fact_id: str,
    name: str,
    *,
    kind: LifeFactKind = LifeFactKind.person,
    relation: Relation | None = None,
    birth_year: int | None = None,
    role: str | None = None,
    status: str = "confirmed",
    deleted_at: object | None = None,
) -> LifeFact:
    fact = LifeFact(
        id=fact_id,
        journal_id="j1",
        kind=kind,
        relation=relation,
        name=name,
        birth_year=birth_year,
        deleted_at=deleted_at,
    )
    # Phase-3 columns, read defensively via getattr for now.
    if role is not None:
        fact.role = role
    fact.status = status
    return fact


def test_context_reads_self_role():
    context = build_context([make_fact("self1", "Marjorie", role="self", birth_year=1942)])
    assert context.name == "Marjorie"
    assert context.birth_year == 1942
    assert context.self_fact_id == "self1"


def test_context_reads_hometown_role():
    context = build_context(
        [make_fact("home1", "Dayton", kind=LifeFactKind.place, role="hometown")]
    )
    assert context.hometown == "Dayton"
    assert context.hometown_fact_id == "home1"


def test_context_spouse_from_relation():
    context = build_context([make_fact("sp1", "Harold", relation=Relation.spouse)])
    assert context.spouse == "Harold"
    assert context.spouse_fact_id == "sp1"
    spouses = context.collection("spouse")
    assert len(spouses) == 1
    assert spouses[0].name == "Harold"


def test_context_orders_collection_oldest_first():
    facts = [
        make_fact("s1", "Ruth", relation=Relation.sibling, birth_year=1944),
        make_fact("s2", "Alice", relation=Relation.sibling, birth_year=1938),
        make_fact("s3", "Unknown", relation=Relation.sibling, birth_year=None),
    ]
    siblings = build_context(facts).collection("sibling")
    assert [ref.birth_year for ref in siblings] == [1938, 1944, None]
    assert [ref.name for ref in siblings] == ["Alice", "Ruth", "Unknown"]


def test_context_excludes_tombstoned_facts():
    facts = [
        make_fact("s1", "Ruth", relation=Relation.sibling, birth_year=1944),
        make_fact("s2", "Gone", relation=Relation.sibling, birth_year=1940, deleted_at=object()),
    ]
    siblings = build_context(facts).collection("sibling")
    assert [ref.name for ref in siblings] == ["Ruth"]


def test_context_excludes_unconfirmed_facts():
    context = build_context(
        [make_fact("s1", "Maybe", role="self", birth_year=1950, status="suggested")]
    )
    assert context.name is None
    assert context.birth_year is None
    assert context.self_fact_id is None
    assert context.collection("sibling") == ()


def test_context_empty_input_is_empty_context():
    context = build_context([])
    assert context.name is None
    assert context.birth_year is None
    assert context.hometown is None
    assert context.spouse is None
    for relation in Relation:
        assert context.collection(relation.value) == ()


# --- Boundary additions: singleton "first wins" is order-independent, not input-order -----


def test_context_two_self_facts_oldest_wins_regardless_of_input_order():
    # "First eligible fact in sort order" means oldest-first-by-birth-year, NOT
    # first-in-the-iterable. Two self facts must resolve to the same winner no matter which
    # one the caller happens to list first.
    younger = make_fact("self_young", "Young Self", role="self", birth_year=1960)
    older = make_fact("self_old", "Old Self", role="self", birth_year=1942)

    forward = build_context([younger, older])
    backward = build_context([older, younger])

    assert forward.name == "Old Self"
    assert forward.self_fact_id == "self_old"
    assert backward.name == forward.name
    assert backward.self_fact_id == forward.self_fact_id


def test_context_two_hometown_facts_oldest_wins():
    newer = make_fact(
        "home_new", "New Town", kind=LifeFactKind.place, role="hometown", birth_year=1970
    )
    older = make_fact(
        "home_old", "Old Town", kind=LifeFactKind.place, role="hometown", birth_year=1930
    )
    context = build_context([newer, older])
    assert context.hometown == "Old Town"
    assert context.hometown_fact_id == "home_old"


def test_context_self_fact_with_relation_is_not_double_counted():
    # A fact that is BOTH role="self" and has a relation set (e.g. a data-entry mistake) is
    # consumed as the singleton only — it must not also appear in a collection.
    fact = make_fact("sr1", "Marjorie", relation=Relation.sibling, role="self", birth_year=1942)
    context = build_context([fact])
    assert context.name == "Marjorie"
    assert context.self_fact_id == "sr1"
    assert context.collection("sibling") == ()


def test_context_fact_without_role_or_relation_is_dropped():
    # Eligible (confirmed, not tombstoned) but neither a singleton role nor a relation member:
    # it belongs nowhere and must vanish from the context entirely, not raise or default in.
    orphan = make_fact("o1", "Nobody", birth_year=1950)
    context = build_context([orphan])
    assert context.name is None
    for relation in Relation:
        assert context.collection(relation.value) == ()


def test_context_multiple_spouses_scalar_is_first_but_collection_has_all():
    # `.spouse` is the singleton convenience (oldest spouse), but `collection("spouse")` is a
    # true collection — the "winning" spouse is not removed from it, unlike self/hometown.
    older_spouse = make_fact("sp_old", "Alice", relation=Relation.spouse, birth_year=1935)
    younger_spouse = make_fact("sp_young", "Harold", relation=Relation.spouse, birth_year=1940)
    context = build_context([younger_spouse, older_spouse])

    assert context.spouse == "Alice"
    assert context.spouse_fact_id == "sp_old"
    spouses = context.collection("spouse")
    assert [ref.id for ref in spouses] == ["sp_old", "sp_young"]


def test_context_collection_tie_broken_by_id_when_casefolded_names_are_equal():
    # Same birth_year AND names equal under casefold: the deterministic tiebreak is `id`.
    facts = [
        make_fact("z_id", "alice", relation=Relation.sibling, birth_year=1940),
        make_fact("a_id", "ALICE", relation=Relation.sibling, birth_year=1940),
    ]
    siblings = build_context(facts).collection("sibling")
    assert [ref.id for ref in siblings] == ["a_id", "z_id"]


def test_context_accepts_a_generator_not_just_a_list():
    # `Iterable[LifeFact]` must not be silently assumed to be a re-iterable sequence.
    def facts():
        yield make_fact("g1", "Gen", role="self", birth_year=1950)

    context = build_context(facts())
    assert context.name == "Gen"


def test_context_status_comparison_is_case_sensitive():
    # Current behaviour: `_is_eligible` compares `str(status) == "confirmed"` exactly.
    # A differently-cased status value (e.g. from a future phase-3 caller) is excluded, not
    # normalised — documented here so a casing mismatch introduced later is a loud regression
    # rather than a silent one.
    fact = make_fact("s1", "Maybe", role="self", birth_year=1950, status="Confirmed")
    context = build_context([fact])
    assert context.name is None
    assert context.self_fact_id is None
