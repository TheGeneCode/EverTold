"""Search must never widen who reads what — checked against the phase-2 permission oracle.

`World` / `build_random_world` / `oracle_visible` are imported from `test_visibility_property`
**unchanged**. That oracle is a second implementation of ARCHITECTURE.md §Visibility
resolution, written from the prose rather than from `visibility.py`, so pointing it at the
*endpoint* tests the whole stack — route, schema, service, both candidate passes, the trash
rule — against something that was not derived from the code it is judging. A search-specific
matrix written here instead would be derived from exactly that code.

The assertion is a **subset**, not an equality. Search is allowed to withhold: it hides trash
from everybody including the Journaler, and an entry that simply does not contain the term is
not a hit. What it may never do is add. `test_search_finds_something_in_every_world` is the
guard against the subset check passing vacuously — without it, `return []` in `service.search`
would leave this file green.
"""

import random

import pytest
from factories import login_as
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_visibility_property import World, build_random_world, oracle_visible

#: Shortest term worth querying. `match_expression` only appends its trailing `*` at this
#: length, so anything shorter would exercise a different code path than a real search does.
MIN_TERM_LEN = 2


def _corpus_terms(world: World) -> list[str]:
    """Words that genuinely appear in this world's entries.

    Drawn from the generated bodies rather than hard-coded: a query matching nothing proves
    nothing, and the strongest version of this test is the one where *every* entry is a
    candidate so the visibility check is the only thing standing between the caller and the
    whole table.
    """
    return sorted(
        {
            word.lower()
            for entry in world.entries
            for word in entry.body.split()
            if len(word) >= MIN_TERM_LEN
        }
    )


def _returned_entry_ids(client: TestClient, terms: list[str]) -> set[str]:
    """Every entry id the endpoint hands the currently signed-in caller, across all terms."""
    found: set[str] = set()
    for term in terms:
        response = client.get("/api/search", params={"q": term})
        assert response.status_code == 200, response.text
        found.update(
            hit["entry_id"] for group in response.json()["groups"] for hit in group["hits"]
        )
    return found


@pytest.mark.parametrize("seed", range(15))
def test_search_never_returns_an_entry_the_oracle_forbids(
    client: TestClient, app_db: Session, seed: int
) -> None:
    """The phase-2 oracle, pointed at `GET /api/search`.

    For every generated world, every person in it, and every term drawn from the actual
    corpus: the set of entry ids search returns must be a subset of what the oracle permits.
    """
    world = build_random_world(app_db, random.Random(seed))
    terms = _corpus_terms(world)
    trashed = {entry.id for entry in world.entries if entry.deleted_at is not None}

    for person in world.people:
        login_as(client, app_db, person)
        returned = _returned_entry_ids(client, terms)
        allowed = {entry.id for entry in world.entries if oracle_visible(world, person.id, entry)}

        leaked = returned - allowed
        assert not leaked, (
            f"seed={seed} person={person.id}\n"
            f"  search returned entries the oracle forbids: {sorted(leaked)}"
        )
        # Separate from the subset check on purpose: the oracle *does* hand a Journaler their
        # own trashed entries (that is what makes the 30-day restore window usable), so a
        # trash leak to the writer would sail straight through the assertion above.
        assert not (returned & trashed), (
            f"seed={seed} person={person.id}\n"
            f"  search offered back trashed entries: {sorted(returned & trashed)}"
        )


# ~2.06s serial (2026-09-08): searches across every seeded world.
@pytest.mark.slow
def test_search_finds_something_in_every_world(client: TestClient, app_db: Session) -> None:
    """The subset assertion above passes trivially if search returns nothing, ever.

    So: across the same 15 seeds, somebody somewhere must get a non-empty result for a term
    known to be in an entry they can read. The worlds share one database here — they are
    disjoint person graphs, so nobody can reach another world's journal, and non-emptiness is
    all this test claims.
    """
    non_empty = 0
    for seed in range(15):
        world = build_random_world(app_db, random.Random(seed))
        terms = _corpus_terms(world)
        for person in world.people:
            login_as(client, app_db, person)
            if _returned_entry_ids(client, terms):
                non_empty += 1

    assert non_empty > 0, "search returned nothing for anybody in any world — it is dead, not safe"


def test_search_returns_everything_readable_that_contains_the_term(
    client: TestClient, app_db: Session
) -> None:
    """The other direction, on a world small enough to demand exact equality.

    The subset test cannot assert equality — trash and the candidate cap both let search
    withhold legitimately. Here the world is one seed with every body carrying the same word
    and far fewer entries than `MAX_HITS`, so the only permitted omission is trash, and
    anything else missing is over-hiding rather than a leak.
    """
    world = build_random_world(app_db, random.Random(3))
    terms = _corpus_terms(world)
    assert terms, "the generator must produce searchable bodies for this test to mean anything"

    for person in world.people:
        login_as(client, app_db, person)
        returned = _returned_entry_ids(client, terms)
        expected = {
            entry.id
            for entry in world.entries
            if entry.deleted_at is None
            and oracle_visible(world, person.id, entry)
            and any(term in entry.body.lower() for term in terms)
        }

        assert returned == expected, (
            f"person={person.id}\n"
            f"  leaked: {sorted(returned - expected)}\n"
            f"  over-hidden: {sorted(expected - returned)}"
        )
