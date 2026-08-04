"""`GET /api/search` over HTTP: the wire shape phases 3 and 4 are built against, and the
permission line the endpoint draws.

The wire assertions are not decoration. `title_marks` and `snippet.marks` are integer offset
pairs *because* the client must never render a family member's own prose through `{@html}`,
and `occurred_*` ships raw *because* the fuzzy memory date is authored copy that lives in
`strings.ts`. A test that only checked "some hits came back" would let either of those quietly
become a rendered string and take the security argument with it.

Freshness is covered too — trash, restore, edit — because search reads the entry table
directly and an FTS index that fails to follow a write would otherwise hand back a memory
somebody just put away.
"""

from datetime import date

import pytest
import sqlalchemy as sa
from factories import (
    login_as,
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.api.search import MAX_QUERY_LEN
from evertold.models import (
    Entry,
    EntryStatus,
    Grant,
    GrantRole,
    Journal,
    OccurredPrecision,
    Person,
    Visibility,
)
from evertold.search.service import MAX_HITS
from evertold.sync.revision import soft_delete

#: Exactly what one result card carries. Pinned as a set so a later field addition is a
#: deliberate edit here rather than an accident on the wire — and so a rendered date string
#: (`occurred_summary`, `memory_date`, …) cannot appear without this test failing.
HIT_KEYS = {
    "entry_id",
    "journal_id",
    "title",
    "title_marks",
    "snippet",
    "matched_names",
    "status",
    "occurred_precision",
    "occurred_start",
    "occurred_end",
    "era_label",
    "created_at",
}


def _mary(session: Session) -> tuple[Person, Journal]:
    """The Journaler and her journal. The baseline every search test starts from."""
    mary = make_person(session, name="Mary")
    journal = make_journal(session, mary, title="Mary's journal")
    return mary, journal


def _search(client: TestClient, query: str):
    return client.get("/api/search", params={"q": query})


def _hits(payload: dict) -> list[dict]:
    """Every hit across every group, so a test that does not care about grouping needn't."""
    return [hit for group in payload["groups"] for hit in group["hits"]]


def test_search_requires_a_session(client: TestClient) -> None:
    """No cookie, no results — before any query parsing happens."""
    assert client.get("/api/search", params={"q": "ruth"}).status_code == 401


def test_search_returns_grouped_hits(client: TestClient, app_db: Session) -> None:
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, title="The wedding", body="we all went to Ruth's wedding")
    make_entry(app_db, journal, body="a completely unrelated afternoon")
    login_as(client, app_db, mary)

    response = _search(client, "Ruth")

    assert response.status_code == 200
    payload = response.json()
    assert payload["query"] == "Ruth"
    assert len(payload["groups"]) == 1
    group = payload["groups"][0]
    assert group["journal_id"] == journal.id
    assert group["journal_title"] == "Mary's journal"
    assert group["journaler_display_name"] == "Mary"
    assert len(group["hits"]) == 1
    assert set(group["hits"][0]) == HIT_KEYS


def test_search_hit_carries_snippet_marks(client: TestClient, app_db: Session) -> None:
    """Offsets, and offsets that actually land on the word — not merely a non-empty list."""
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, body="It rained but we all went to Ruth's wedding anyway")
    login_as(client, app_db, mary)

    hit = _hits(_search(client, "ruth").json())[0]

    snippet = hit["snippet"]
    assert snippet["marks"], "a body match must report where it matched"
    for start, end in snippet["marks"]:
        assert snippet["text"][start:end].lower() == "ruth"


def test_search_marks_on_the_wire_are_utf16_code_units(client: TestClient, app_db: Session) -> None:
    """An emoji in a body must not shift the client's highlight off the word.

    The only consumer of these offsets is JavaScript `String.slice`, which counts UTF-16 code
    units — an emoji is two of them, where Python counts one code point. `_build_hit` converts
    before serialising, so the check here slices the way the browser will, not the way Python
    would. `$lib/search/highlight.ts` pins the same case on the device side.
    """
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, title="🎂 Ruth's birthday", body="🎂🎉 we all went to Ruth's party")
    login_as(client, app_db, mary)

    hit = _hits(_search(client, "ruth").json())[0]

    def js_slice(text: str, start: int, end: int) -> str:
        return text.encode("utf-16-le")[start * 2 : end * 2].decode("utf-16-le")

    assert hit["snippet"]["marks"], "a body match must report where it matched"
    for start, end in hit["snippet"]["marks"]:
        assert js_slice(hit["snippet"]["text"], start, end).lower() == "ruth"
    assert hit["title_marks"], "a title match must report where it matched"
    assert hit["title"] is not None
    for start, end in hit["title_marks"]:
        assert js_slice(hit["title"], start, end).lower() == "ruth"


def test_search_title_marks_empty_when_title_untouched(client: TestClient, app_db: Session) -> None:
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, title="A quiet Sunday", body="Ruth came over for tea")
    login_as(client, app_db, mary)

    hit = _hits(_search(client, "ruth").json())[0]

    assert hit["title"] == "A quiet Sunday"
    assert hit["title_marks"] == []
    assert hit["snippet"]["marks"]


def test_search_marks_the_title_when_it_matches(client: TestClient, app_db: Session) -> None:
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, title="Ruth's wedding", body="a long day, a good one")
    login_as(client, app_db, mary)

    hit = _hits(_search(client, "ruth").json())[0]

    assert hit["title_marks"] == [[0, 4]]
    assert hit["title"] is not None
    for start, end in hit["title_marks"]:
        assert hit["title"][start:end].lower() == "ruth"


def test_search_untitled_entry_has_no_title_marks(client: TestClient, app_db: Session) -> None:
    """A null title must not become `""` on the wire, and must not crash the marker."""
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, title=None, body="Ruth taught me to bake")
    login_as(client, app_db, mary)

    hit = _hits(_search(client, "ruth").json())[0]

    assert hit["title"] is None
    assert hit["title_marks"] == []
    assert hit["snippet"]["text"]


def test_search_hit_carries_occurred_fields(client: TestClient, app_db: Session) -> None:
    """The raw quartet round-trips; no prose date is rendered server-side."""
    mary, journal = _mary(app_db)
    entry = make_entry(app_db, journal, body="Ruth's wedding was that summer")
    entry.occurred_precision = OccurredPrecision.year
    entry.occurred_start = date(1972, 1, 1)
    app_db.commit()
    login_as(client, app_db, mary)

    response = _search(client, "ruth")
    hit = _hits(response.json())[0]

    assert hit["occurred_precision"] == "year"
    assert hit["occurred_start"] == "1972-01-01"
    assert hit["occurred_end"] is None
    assert hit["era_label"] is None
    assert set(hit) == HIT_KEYS


def test_search_source_is_server(client: TestClient, app_db: Session) -> None:
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, body="Ruth")
    login_as(client, app_db, mary)

    assert _search(client, "ruth").json()["source"] == "server"


@pytest.mark.parametrize("query", ["", "   ", "!!!", "…", "-", "_"])
def test_search_empty_or_punctuation_q_returns_empty_groups(
    client: TestClient, app_db: Session, query: str
) -> None:
    """An elder mid-keystroke is not a bad request, and is not a "show me everything" either."""
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, body="Ruth")
    login_as(client, app_db, mary)

    response = _search(client, query)

    assert response.status_code == 200
    payload = response.json()
    assert payload["groups"] == []
    assert payload["truncated"] is False


def test_search_missing_q_defaults_to_empty(client: TestClient, app_db: Session) -> None:
    """No `q` at all is the first render of the search screen, not a 422."""
    mary, _ = _mary(app_db)
    login_as(client, app_db, mary)

    response = client.get("/api/search")

    assert response.status_code == 200
    assert response.json()["groups"] == []


def test_search_overlong_q_is_rejected(client: TestClient, app_db: Session) -> None:
    mary, _ = _mary(app_db)
    login_as(client, app_db, mary)

    assert _search(client, "r" * MAX_QUERY_LEN).status_code == 200
    assert _search(client, "r" * (MAX_QUERY_LEN + 1)).status_code == 422


@pytest.mark.parametrize("query", ["-ruth", "ruth*", "NEAR(a b)", '"', "a:b", "^x", "ruth AND"])
def test_search_fts_operators_do_not_500(client: TestClient, app_db: Session, query: str) -> None:
    """FTS5 has its own injectable grammar. Every one of these is a sentence somebody could
    plausibly type, and none of them may reach the user as a crash."""
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, body="Ruth and a b and x")
    login_as(client, app_db, mary)

    assert _search(client, query).status_code == 200


def test_search_viewer_sees_only_permitted(client: TestClient, app_db: Session) -> None:
    """The whole point of the endpoint, in one case: same journal, same word, two entries."""
    mary, journal = _mary(app_db)
    viewer = make_person(app_db, name="Ruth")
    make_audience(app_db, journal, [viewer], name="family", default=True)
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    shared = make_entry(app_db, journal, body="Ruth's wedding, shared with everyone")
    private = make_entry(
        app_db, journal, body="Ruth's wedding, kept back", visibility=Visibility.private
    )
    login_as(client, app_db, viewer)

    hits = _hits(_search(client, "ruth").json())

    assert [hit["entry_id"] for hit in hits] == [shared.id]
    assert private.id not in {hit["entry_id"] for hit in hits}
    assert "kept back" not in _search(client, "ruth").text


def test_search_ungranted_person_sees_nothing(client: TestClient, app_db: Session) -> None:
    """No grant is not a narrower result set; it is no result set."""
    _, journal = _mary(app_db)
    stranger = make_person(app_db, name="Eve")
    make_entry(app_db, journal, body="Ruth's wedding")
    login_as(client, app_db, stranger)

    response = _search(client, "ruth")

    assert response.status_code == 200
    assert response.json()["groups"] == []


def test_search_trashed_entry_disappears_and_restore_returns_it(
    client: TestClient, app_db: Session
) -> None:
    """Trash is withheld from the Journaler too. Offering back a memory somebody put away is
    the app second-guessing them — and the 30-day trash screen is where it belongs instead."""
    mary, journal = _mary(app_db)
    entry = make_entry(app_db, journal, body="Ruth's wedding")
    login_as(client, app_db, mary)
    assert _hits(_search(client, "ruth").json())

    assert client.post(f"/api/entries/{entry.id}/trash").status_code == 200
    assert _search(client, "ruth").json()["groups"] == []

    assert client.post(f"/api/entries/{entry.id}/restore").status_code == 200
    assert [hit["entry_id"] for hit in _hits(_search(client, "ruth").json())] == [entry.id]


def test_search_edited_body_updates_results(client: TestClient, app_db: Session) -> None:
    """The FTS index has to follow an UPDATE, not only an INSERT — otherwise a corrected
    entry stays findable under the word it no longer contains."""
    mary, journal = _mary(app_db)
    entry = make_entry(app_db, journal, body="the wedding was in June")
    login_as(client, app_db, mary)
    assert _hits(_search(client, "wedding").json())

    patched = client.patch(f"/api/entries/{entry.id}", json={"body": "the harvest was in June"})
    assert patched.status_code == 200, patched.text

    assert _search(client, "wedding").json()["groups"] == []
    assert [hit["entry_id"] for hit in _hits(_search(client, "harvest").json())] == [entry.id]


def test_search_spans_two_journals_for_one_viewer(client: TestClient, app_db: Session) -> None:
    """A Viewer holding two grants searches their whole family at once — that is why there is
    no `journal_id` parameter — and each group names its own journaler."""
    viewer = make_person(app_db, name="Ann")
    for name in ("Mary", "Ruth"):
        journaler = make_person(app_db, name=name)
        journal = make_journal(app_db, journaler, title=f"{name}'s journal")
        make_audience(app_db, journal, [viewer], name="family", default=True)
        make_grant(app_db, journal, viewer, role=GrantRole.viewer)
        make_entry(app_db, journal, body="the summer of the wedding")
    login_as(client, app_db, viewer)

    payload = _search(client, "wedding").json()

    assert len(payload["groups"]) == 2
    assert {group["journaler_display_name"] for group in payload["groups"]} == {"Mary", "Ruth"}
    assert all(len(group["hits"]) == 1 for group in payload["groups"])


def test_search_hit_does_not_ship_the_body(client: TestClient, app_db: Session) -> None:
    """A result list is not a reading view. `body` is absent by design; the snippet is the
    window, and a 50-hit page of full bodies would be the wrong trade on an elder's phone."""
    mary, journal = _mary(app_db)
    tail = "and then a great deal more happened that day. " * 12
    make_entry(app_db, journal, body=f"Ruth's wedding. {tail}")
    login_as(client, app_db, mary)

    hit = _hits(_search(client, "ruth").json())[0]

    assert "body" not in hit
    assert len(hit["snippet"]["text"]) < len(tail)


def test_search_matches_a_life_fact_name(client: TestClient, app_db: Session) -> None:
    """The literal pass, end to end: an entry found through a life-fact name says which name
    put it there, so the card can explain itself rather than looking like a mismatch."""
    mary, journal = _mary(app_db)
    make_life_fact(app_db, journal, name="Ruth Ellen")
    make_entry(app_db, journal, body="Ruth Ellen taught me to bake bread")
    login_as(client, app_db, mary)

    hit = _hits(_search(client, "Ruth").json())[0]

    assert hit["matched_names"] == ["Ruth Ellen"]


def test_search_draft_is_findable_by_its_writer_only(client: TestClient, app_db: Session) -> None:
    """An unfinished story is exactly what its writer is hunting for. Nobody else may see it."""
    mary, journal = _mary(app_db)
    viewer = make_person(app_db, name="Ann")
    make_audience(app_db, journal, [viewer], name="family", default=True)
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    draft = make_entry(app_db, journal, body="Ruth's wedding", status=EntryStatus.draft)

    login_as(client, app_db, mary)
    mary_hits = _hits(_search(client, "ruth").json())
    login_as(client, app_db, viewer)
    viewer_hits = _hits(_search(client, "ruth").json())

    assert [hit["entry_id"] for hit in mary_hits] == [draft.id]
    assert mary_hits[0]["status"] == "draft"
    assert viewer_hits == []


def test_search_marks_are_integer_pairs_not_markup(client: TestClient, app_db: Session) -> None:
    """The injection guard, asserted rather than assumed: nothing in a hit is HTML, and a body
    containing a tag comes back as the characters the writer typed."""
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, body="Ruth said <b>hello</b> & left")
    login_as(client, app_db, mary)

    hit = _hits(_search(client, "ruth").json())[0]

    assert all(isinstance(bound, int) for mark in hit["snippet"]["marks"] for bound in mark), (
        "marks must stay integer offsets — markup on the wire would force {@html} on the client"
    )
    assert "<mark>" not in hit["snippet"]["text"]
    assert "<b>hello</b>" in hit["snippet"]["text"]


def test_search_wrapped_in_markup_finds_what_the_words_find(
    client: TestClient, app_db: Session
) -> None:
    """A query pasted with formatting searches the words inside it, and says that it did.

    The reported bug, end to end: `<b>blah</b>` tokenised to ["b", "blah", "b"], the implicit
    AND demanded a standalone "b" no entry contains, and a memory holding the word was reported
    missing — while typing it plainly found it.
    """
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, body="A day of blah and quiet.")
    login_as(client, app_db, mary)

    wrapped = _search(client, "<b>blah</b>").json()
    plain = _search(client, "blah").json()

    assert [hit["entry_id"] for hit in _hits(wrapped)] == [hit["entry_id"] for hit in _hits(plain)]
    assert _hits(wrapped) != []
    # The echoed query is what was searched, so the screen can name it instead of the markup.
    assert wrapped["query"] == "blah"
    # And the marks are the word, not every stray "b" the tag name used to match.
    assert wrapped["groups"][0]["hits"][0]["snippet"]["marks"] == [[9, 13]]


def test_search_markup_only_query_returns_empty_groups(client: TestClient, app_db: Session) -> None:
    """Markup and nothing else is like punctuation and nothing else: nothing to search for."""
    mary, journal = _mary(app_db)
    make_entry(app_db, journal, body="A day of blah and quiet.")
    login_as(client, app_db, mary)

    body = _search(client, "<b></b>").json()

    assert body["groups"] == []
    assert body["query"] == ""


def test_search_orphan_entry_row_is_never_returned(client: TestClient, app_db: Session) -> None:
    """A signed-in person with no journal at all gets a clean empty answer, not a 500 from a
    group lookup that assumed there was something to group."""
    lonely = make_person(app_db, name="Sam")
    login_as(client, app_db, lonely)

    response = _search(client, "anything")

    assert response.status_code == 200
    assert response.json() == {
        "query": "anything",
        "source": "server",
        "groups": [],
        "truncated": False,
    }


def test_search_reports_truncation_past_the_cap(client: TestClient, app_db: Session) -> None:
    """`truncated` is how the UI says "showing the first 50" instead of silently lying about
    how much a family remembers."""
    mary, journal = _mary(app_db)
    for index in range(MAX_HITS + 3):
        make_entry(app_db, journal, body=f"Ruth was there, day {index}")
    login_as(client, app_db, mary)

    payload = _search(client, "ruth").json()

    assert len(_hits(payload)) == MAX_HITS
    assert payload["truncated"] is True


def test_search_entry_ids_are_unique_across_groups(client: TestClient, app_db: Session) -> None:
    """Two passes feed one result set; an entry matched by both must appear once, not twice."""
    from factories import make_life_fact

    mary, journal = _mary(app_db)
    make_life_fact(app_db, journal, name="Ruth")
    make_entry(app_db, journal, title="Ruth", body="Ruth, Ruth, and Ruth again")
    login_as(client, app_db, mary)

    ids = [hit["entry_id"] for hit in _hits(_search(client, "ruth").json())]

    assert len(ids) == len(set(ids)) == 1


def test_search_never_returns_a_trashed_entry_to_anyone(
    client: TestClient, app_db: Session
) -> None:
    """Belt and braces on the trash rule, straight at the row rather than through the API, so
    a future trash endpoint change cannot quietly make this pass for the wrong reason."""
    mary, journal = _mary(app_db)
    entry = make_entry(app_db, journal, body="Ruth's wedding")
    soft_delete(entry)
    app_db.commit()
    login_as(client, app_db, mary)

    assert _search(client, "ruth").json()["groups"] == []
    assert app_db.get(Entry, entry.id) is not None, "soft delete, never a hard one"


def test_search_percent_sign_is_literal_not_wildcard(client: TestClient, app_db: Session) -> None:
    """`_escape_like` must neutralise `%`, or a person typing "100%" gets the SQL wildcard
    reading — "100 followed by anything" — and silently sees entries they never asked for.

    Both bodies below are FTS-invisible for the query "100%": `match_expression` tokenises it
    to a single `"100"*` prefix search, and neither "zqvx100%zqvx" nor "zqvx100" contains an
    FTS token that *starts with* "100" (the token is "zqvx100…", not "100…"). So only the
    literal LIKE pass can produce a result here, which is what makes this test sensitive to
    the escaping bug rather than incidentally passing via the other pass.
    """
    mary, journal = _mary(app_db)
    exact = make_entry(app_db, journal, body="zqvx100%zqvx battery reading logged")
    decoy = make_entry(app_db, journal, body="zqvx100 zqvx battery reading logged, no percent")
    login_as(client, app_db, mary)

    ids = {hit["entry_id"] for hit in _hits(_search(client, "100%").json())}

    assert ids == {exact.id}, "an unescaped % turns 'contains 100%' into 'contains 100'"
    assert decoy.id not in ids


def test_search_underscore_is_literal_not_wildcard(client: TestClient, app_db: Session) -> None:
    """`_escape_like` must neutralise `_`, or a person typing "vx_9k" gets the SQL wildcard
    reading — "vx", any single character, "9k" — and matches text they never typed.

    The FTS pass alone would already find `exact` (tokenising splits on the underscore), so
    this test's real assertion is that `decoy` — which the FTS pass correctly does not match —
    does not sneak in through a LIKE pass that treats `_` as "any one character" instead of a
    literal underscore.
    """
    mary, journal = _mary(app_db)
    exact = make_entry(app_db, journal, body="reference code vx_9k was archived")
    decoy = make_entry(app_db, journal, body="reference code vxZ9k was archived")
    login_as(client, app_db, mary)

    ids = {hit["entry_id"] for hit in _hits(_search(client, "vx_9k").json())}

    assert ids == {exact.id}, "an unescaped _ matches any single character in that position"
    assert decoy.id not in ids


def test_search_stops_returning_entry_after_grant_revoked_mid_session(
    client: TestClient, app_db: Session
) -> None:
    """The predicate is evaluated per request, not cached per session — the search analogue
    of `test_revoked_grant_hides_the_entry_mid_session` in test_viewer_read_api.py. A Viewer's
    second search on the same client must stop finding an entry the moment their grant is
    revoked, not merely at next login."""
    mary, journal = _mary(app_db)
    viewer = make_person(app_db, name="Ruth")
    make_audience(app_db, journal, [viewer], name="family", default=True)
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    entry = make_entry(app_db, journal, body="Ruth's wedding, shared with everyone")
    login_as(client, app_db, viewer)

    assert [hit["entry_id"] for hit in _hits(_search(client, "ruth").json())] == [entry.id]

    app_db.execute(
        sa.delete(Grant).where(Grant.journal_id == journal.id, Grant.person_id == viewer.id)
    )
    app_db.commit()

    assert _search(client, "ruth").json()["groups"] == []


def test_search_200_char_query_with_many_short_words_caps_at_max_tokens(
    client: TestClient, app_db: Session
) -> None:
    """A 200-char query that is one huge word (already covered by
    `test_search_overlong_q_is_rejected`) and a 200-char query made of many short words take
    different paths through `match_expression`: the latter tokenises into up to MAX_TOKENS=12
    words, quoted and AND-ed together, with everything past the 12th token silently dropped
    rather than required. The padding here is chosen so the entry does not contain it — proving
    the tail is genuinely dropped, not merely tolerated."""
    mary, journal = _mary(app_db)
    keywords = [f"kw{i}" for i in range(12)]
    query = (" ".join(keywords) + " " + "x" * MAX_QUERY_LEN)[:MAX_QUERY_LEN]
    assert len(query) == MAX_QUERY_LEN
    make_entry(app_db, journal, body=" ".join(keywords) + " logged")
    login_as(client, app_db, mary)

    response = _search(client, query)

    assert response.status_code == 200
    assert len(_hits(response.json())) == 1


def test_search_query_length_boundary_counts_code_points_not_bytes(
    client: TestClient, app_db: Session
) -> None:
    """`Query(max_length=MAX_QUERY_LEN)` counts Python string length — code points — not
    UTF-8 bytes. 200 multi-byte characters must still land exactly on the boundary the same
    way 200 ASCII characters do, and 201 must still 422."""
    mary, _ = _mary(app_db)
    login_as(client, app_db, mary)

    at_max = "café" * (MAX_QUERY_LEN // 4)
    assert len(at_max) == MAX_QUERY_LEN

    assert _search(client, at_max).status_code == 200
    assert _search(client, at_max + "é").status_code == 422
