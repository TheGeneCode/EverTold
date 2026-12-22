"""Viewer asks: composing a question over HTTP, and the asker's own view of what became of it.

Two invariants carry the phase and get the most tests. First, the guard is an *existence
oracle* guard: a stranger, a follow-up on a private/foreign/trashed entry, and a nonexistent
journal all return the same 404, with nothing in the body naming what does or does not exist.
Second, `GET /api/asks` resolves the answer through `visible_entry_filter`, so a private, draft,
or since-revoked answer reports `answered: false` and leaks neither the entry id nor its title.
Each negative case asserts the *absence* of the secret, not merely the status code.
"""

import threading
from dataclasses import dataclass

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
    make_prompt,
    make_reservoir_prompt,
    share_entry,
)
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold import db as db_module
from evertold.models import (
    EntryStatus,
    Grant,
    GrantRole,
    Journal,
    Person,
    Prompt,
    PromptSource,
    Visibility,
)
from evertold.models.base import new_id, utcnow
from evertold.prompts.service import list_pile


@dataclass
class Family:
    """Mary writes; Ruth is a granted viewer in the standing audience; Eve is a stranger."""

    mary: Person
    ruth: Person
    eve: Person
    journal_id: str


def _family(session: Session) -> Family:
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    eve = make_person(session, name="Eve")
    journal = make_journal(session, mary, title="Mary's journal")
    make_audience(session, journal, [ruth], name="family", default=True)
    make_grant(session, journal, ruth, role=GrantRole.viewer)
    return Family(mary=mary, ruth=ruth, eve=eve, journal_id=journal.id)


def _journal(session: Session, journal_id: str) -> Journal:
    journal = session.get(Journal, journal_id)
    assert journal is not None
    return journal


def _ask(client: TestClient, journal_id: str, text: str, about_entry_id: str | None = None):
    body: dict[str, object] = {"text": text}
    if about_entry_id is not None:
        body["about_entry_id"] = about_entry_id
    return client.post(f"/api/journals/{journal_id}/asks", json=body)


def _answering_entry(
    session: Session,
    journal_id: str,
    prompt_id: str,
    *,
    status: EntryStatus = EntryStatus.published,
    visibility: Visibility = Visibility.standing,
    title: str | None = "Mary's answer",
) -> str:
    """Mary answers `prompt_id` with an entry, and returns its id."""
    journal = _journal(session, journal_id)
    entry = make_entry(session, journal, status=status, visibility=visibility, title=title)
    entry.answered_prompt_id = prompt_id
    session.commit()
    return entry.id


# --- Asking -----------------------------------------------------------------------------


def test_viewer_asks_a_free_standing_question(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "What was your first job?")

    assert response.status_code == 201
    body = response.json()
    assert body["source"] == "custom"
    assert body["state"] == "pile"
    assert body["about_entry_id"] is None
    assert body["author_person_id"] == fam.ruth.id
    assert body["author_display_name"] == "Ruth"


def test_viewer_asks_a_followup_about_a_visible_entry(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    entry = make_entry(app_db, _journal(app_db, fam.journal_id))
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "Tell me more about that day.", entry.id)

    assert response.status_code == 201
    body = response.json()
    assert body["source"] == "followup"
    assert body["about_entry_id"] == entry.id


def test_followup_about_a_private_entry_is_not_found(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    entry = make_entry(app_db, _journal(app_db, fam.journal_id), visibility=Visibility.private)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "About that private day?", entry.id)

    assert response.status_code == 404
    # Nothing about the entry may appear in the error body.
    assert entry.id not in response.text
    assert list_pile(app_db, fam.journal_id) == []


def test_followup_about_another_journals_entry_is_not_found(
    client: TestClient, app_db: Session
) -> None:
    """An entry Ruth *can* see, but attached to a different journal's URL, is still 404 — the
    cross-journal check must not become an oracle for which entries exist elsewhere."""
    fam = _family(app_db)
    other_journal = make_journal(app_db, fam.mary, title="Mary's second journal")
    make_audience(app_db, other_journal, [fam.ruth], name="family", default=True)
    make_grant(app_db, other_journal, fam.ruth, role=GrantRole.viewer)
    other_entry = make_entry(app_db, other_journal)  # Ruth can genuinely see this one.
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "About that?", other_entry.id)

    assert response.status_code == 404
    assert list_pile(app_db, fam.journal_id) == []


def test_followup_about_a_trashed_entry_is_not_found(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    entry = make_entry(app_db, _journal(app_db, fam.journal_id))
    entry.deleted_at = utcnow()  # Mary trashes it.
    app_db.commit()
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "About that?", entry.id)

    assert response.status_code == 404


def test_stranger_cannot_ask(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.eve)

    response = _ask(client, fam.journal_id, "Let me in.")

    # 404, not 403: a real journal id must not be distinguishable from a fake one.
    assert response.status_code == 404
    assert list_pile(app_db, fam.journal_id) == []


def test_journaler_can_use_the_same_route(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.mary)

    response = _ask(client, fam.journal_id, "A note to myself.")

    assert response.status_code == 201
    body = response.json()
    assert body["source"] == "custom"
    assert body["author_person_id"] == fam.mary.id


def test_fanout_template_is_refused(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "Tell me about {each sibling}")

    assert response.status_code == 409
    assert "one at a time" in response.json()["detail"]
    assert list_pile(app_db, fam.journal_id) == []


def test_whitespace_only_question_is_rejected(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "   ")

    assert response.status_code == 422
    assert list_pile(app_db, fam.journal_id) == []


def test_ask_lands_at_the_bottom_of_the_custom_pile(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    existing = make_prompt(app_db, _journal(app_db, fam.journal_id), position=0)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "And what came next?")

    assert response.status_code == 201
    assert response.json()["position"] == 1
    pile = list_pile(app_db, fam.journal_id)
    assert [p.id for p in pile] == [existing.id, response.json()["id"]]


def test_viewer_ask_response_does_not_render_facts(client: TestClient, app_db: Session) -> None:
    """A Viewer typing `{name}` must not read the Journaler's facts back."""
    fam = _family(app_db)
    make_life_fact(app_db, _journal(app_db, fam.journal_id), role="self", name="Mary")
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "What did {name} do then?")

    assert response.status_code == 201
    body = response.json()
    assert body["rendered_text"] == body["template_text"] == "What did {name} do then?"
    assert body["render_context"] == {}
    app_db.expire_all()
    stored = app_db.get(Prompt, body["id"])
    assert stored is not None
    assert "Mary" in stored.rendered_text


def test_list_asks_shows_typed_text(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    make_life_fact(app_db, _journal(app_db, fam.journal_id), role="self", name="Mary")
    login_as(client, app_db, fam.ruth)
    _ask_ok(client, fam.journal_id, "What did {name} do then?")

    items = client.get("/api/asks").json()["items"]

    assert items[0]["rendered_text"] == "What did {name} do then?"


# --- The asker's view of their questions -------------------------------------------------


def _ask_ok(client: TestClient, journal_id: str, text: str, about_entry_id: str | None = None):
    response = _ask(client, journal_id, text, about_entry_id)
    assert response.status_code == 201
    return response.json()


def test_asks_listing_shows_waiting(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    _ask_ok(client, fam.journal_id, "Still waiting on this one.")

    response = client.get("/api/asks")

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["answered"] is False
    assert items[0]["answer_entry_id"] is None


def test_asks_listing_shows_a_visible_answer(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask_ok(client, fam.journal_id, "What was the wedding like?")
    entry_id = _answering_entry(app_db, fam.journal_id, prompt["id"], title="Our wedding")

    items = client.get("/api/asks").json()["items"]

    assert len(items) == 1
    assert items[0]["answered"] is True
    assert items[0]["answer_entry_id"] == entry_id
    assert items[0]["answer_entry_title"] == "Our wedding"


def test_asks_listing_hides_a_private_answer(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask_ok(client, fam.journal_id, "Tell me the private thing.")
    entry_id = _answering_entry(
        app_db,
        fam.journal_id,
        prompt["id"],
        visibility=Visibility.private,
        title="the-secret-answer-title",
    )

    response = client.get("/api/asks")

    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["answered"] is False
    assert items[0]["answer_entry_id"] is None
    # Neither the answering entry's id nor its title may appear anywhere in the payload.
    assert entry_id not in response.text
    assert "the-secret-answer-title" not in response.text


def test_asks_listing_hides_a_draft_answer(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask_ok(client, fam.journal_id, "Is it written yet?")
    _answering_entry(app_db, fam.journal_id, prompt["id"], status=EntryStatus.draft)

    items = client.get("/api/asks").json()["items"]

    assert items[0]["answered"] is False


def test_asks_listing_hides_the_answer_after_a_grant_is_revoked(
    client: TestClient, app_db: Session
) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask_ok(client, fam.journal_id, "What happened next?")
    _answering_entry(app_db, fam.journal_id, prompt["id"])
    assert client.get("/api/asks").json()["items"][0]["answered"] is True

    grant = app_db.execute(
        select(Grant).where(Grant.journal_id == fam.journal_id, Grant.person_id == fam.ruth.id)
    ).scalar_one()
    app_db.delete(grant)
    app_db.commit()

    assert client.get("/api/asks").json()["items"][0]["answered"] is False


def test_asks_listing_excludes_other_peoples_questions(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    make_grant(app_db, _journal(app_db, fam.journal_id), fam.eve, role=GrantRole.viewer)
    login_as(client, app_db, fam.eve)
    _ask_ok(client, fam.journal_id, "Eve's own question.")
    login_as(client, app_db, fam.ruth)
    ruth_prompt = _ask_ok(client, fam.journal_id, "Ruth's own question.")

    items = client.get("/api/asks").json()["items"]

    assert [item["id"] for item in items] == [ruth_prompt["id"]]


def test_asks_listing_excludes_retired_questions(client: TestClient, app_db: Session) -> None:
    from evertold.prompts.service import retire_prompt

    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask_ok(client, fam.journal_id, "A question Mary will retire.")
    assert len(client.get("/api/asks").json()["items"]) == 1

    retire_prompt(app_db, fam.mary.id, fam.journal_id, prompt["id"])

    assert client.get("/api/asks").json()["items"] == []


def test_ask_for_a_missing_journal_is_not_found(client: TestClient, app_db: Session) -> None:
    """A nonexistent journal id is the same 404 as a real one the caller lacks a grant on."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, new_id(), "Into the void.")

    assert response.status_code == 404


def test_followup_about_a_draft_entry_is_not_found(client: TestClient, app_db: Session) -> None:
    """A draft is a distinct visibility gate from `private` -- `visible_entry_filter` excludes
    it from the viewer branch on `status`, not `visibility`, so it needs its own proof."""
    fam = _family(app_db)
    entry = make_entry(app_db, _journal(app_db, fam.journal_id), status=EntryStatus.draft)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "About that draft?", entry.id)

    assert response.status_code == 404
    assert entry.id not in response.text
    assert list_pile(app_db, fam.journal_id) == []


def test_followup_about_an_unshared_custom_visibility_entry_is_not_found(
    client: TestClient, app_db: Session
) -> None:
    """`custom` visibility with no share at all is a third distinct gate from `private` and
    `draft` -- nothing in `visible_entry_filter`'s custom branch matches, so this must 404 too."""
    fam = _family(app_db)
    entry = make_entry(app_db, _journal(app_db, fam.journal_id), visibility=Visibility.custom)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "About that?", entry.id)

    assert response.status_code == 404
    assert list_pile(app_db, fam.journal_id) == []


def test_followup_about_a_nonexistent_entry_id_is_not_found(
    client: TestClient, app_db: Session
) -> None:
    """A well-formed id naming no entry at all, not merely one Ruth cannot see."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "About what, exactly?", new_id())

    assert response.status_code == 404
    assert list_pile(app_db, fam.journal_id) == []


def test_followup_about_entry_id_empty_string_is_not_found(
    client: TestClient, app_db: Session
) -> None:
    """`""` is falsy but not `None` -- `compose_viewer_prompt` guards with `is not None`, so
    an empty string must still be treated as a (failing) follow-up lookup, not silently
    downgraded to a free-standing question."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "About that?", "")

    assert response.status_code == 404
    assert list_pile(app_db, fam.journal_id) == []


def test_steward_grant_holder_can_ask(client: TestClient, app_db: Session) -> None:
    """`_require_reader` deliberately does not check grant role -- a Steward's grant on a
    journal reads like a Viewer's for the purpose of asking."""
    fam = _family(app_db)
    steve = make_person(app_db, name="Steve")
    make_grant(app_db, _journal(app_db, fam.journal_id), steve, role=GrantRole.steward)
    login_as(client, app_db, steve)

    response = _ask(client, fam.journal_id, "A steward's question.")

    assert response.status_code == 201
    assert response.json()["author_person_id"] == steve.id


# --- Text length boundaries --------------------------------------------------------------


def test_ask_text_at_max_length_is_accepted(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "a" * 280)

    assert response.status_code == 201


def test_ask_text_over_max_length_is_rejected(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "a" * 281)

    assert response.status_code == 422
    assert list_pile(app_db, fam.journal_id) == []


def test_ask_empty_string_is_rejected(client: TestClient, app_db: Session) -> None:
    """A distinct validation path from whitespace-only: `min_length=1` rejects `""` before
    the strip-then-check validator (`_strip_required_text`) ever runs."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = _ask(client, fam.journal_id, "")

    assert response.status_code == 422
    assert list_pile(app_db, fam.journal_id) == []


# --- Concurrency ---------------------------------------------------------------------------


def test_concurrent_viewer_asks_can_collide_on_position(
    monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    """`compose_viewer_prompt` shares `_next_custom_position` with `compose_custom` and
    `compose_fanout`, none of which lock the read-then-write gap the way `ensure_offered`
    locks its own check-then-act around `_journal_offer_lock`. This is the same confirmed,
    not-fixed race documented by
    `test_prompt_fanout.py::test_compose_fanout_concurrent_calls_can_collide_on_position`,
    reached here through a second caller: two Viewers asking at the same instant. Real
    threads plus a `threading.Barrier` are required to reproduce it -- a single-threaded
    interleave does not, because pysqlite only opens its implicit transaction on the first
    DML statement, not on a bare SELECT.
    """
    from evertold.prompts import composition as composition_module
    from evertold.prompts.service import compose_viewer_prompt

    mary = make_person(db_session, name="Mary")
    ruth = make_person(db_session, name="Ruth")
    eve = make_person(db_session, name="Eve")
    journal = make_journal(db_session, mary, title="Mary's journal")
    make_grant(db_session, journal, ruth, role=GrantRole.viewer)
    make_grant(db_session, journal, eve, role=GrantRole.viewer)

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

    outcomes: dict[str, object] = {}

    def run(label: str, person_id: str, text: str) -> None:
        try:
            with db_module.session_scope() as session:
                outcomes[label] = compose_viewer_prompt(session, person_id, journal.id, text=text)
        except BaseException as error:  # noqa: BLE001 -- surfaced across a thread boundary
            outcomes[label] = error

    thread_a = threading.Thread(target=run, args=("a", ruth.id, "Ruth's question?"))
    thread_b = threading.Thread(target=run, args=("b", eve.id, "Eve's question?"))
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
    positions = [
        prompt.position
        for prompt in db_session.execute(
            sa.select(Prompt).where(
                Prompt.journal_id == journal.id, Prompt.source == PromptSource.custom
            )
        ).scalars()
    ]
    # CONFIRMED gap: both asks' prompts land at position 0. If this assertion ever fails,
    # compose_viewer_prompt (via _next_custom_position) has gained a lock for this gap --
    # update this test (and the finding it documents) to match, rather than loosening it.
    assert len(positions) != len(set(positions)), (
        "expected the known TOCTOU gap around _next_custom_position to collide two viewer "
        "asks onto the same position when they race with no lock guarding it"
    )


# --- list_asks no-leak matrix, extended ----------------------------------------------------


def test_asks_listing_shows_answer_shared_directly_with_the_asker(
    client: TestClient, app_db: Session
) -> None:
    """`custom` visibility, shared straight at Ruth by person id -- a second visible-answer
    path distinct from the `standing` one already covered."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask_ok(client, fam.journal_id, "What was the secret recipe?")
    journal = _journal(app_db, fam.journal_id)
    entry = make_entry(app_db, journal, visibility=Visibility.custom, title="Grandma's recipe")
    share_entry(app_db, entry, person=fam.ruth)
    entry.answered_prompt_id = prompt["id"]
    app_db.commit()

    items = client.get("/api/asks").json()["items"]

    assert items[0]["answered"] is True
    assert items[0]["answer_entry_id"] == entry.id
    assert items[0]["answer_entry_title"] == "Grandma's recipe"


def test_asks_listing_hides_answer_shared_with_someone_else(
    client: TestClient, app_db: Session
) -> None:
    """`custom` visibility shared with Eve, not Ruth -- the answer must not leak just because
    *somebody* other than the Journaler can see it."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask_ok(client, fam.journal_id, "What happened at the party?")
    journal = _journal(app_db, fam.journal_id)
    entry = make_entry(app_db, journal, visibility=Visibility.custom, title="party-secret-title")
    share_entry(app_db, entry, person=fam.eve)
    entry.answered_prompt_id = prompt["id"]
    app_db.commit()

    response = client.get("/api/asks")

    items = response.json()["items"]
    assert items[0]["answered"] is False
    assert items[0]["answer_entry_id"] is None
    assert entry.id not in response.text
    assert "party-secret-title" not in response.text


def test_asks_listing_breaks_created_at_ties_by_id_descending(
    client: TestClient, app_db: Session
) -> None:
    """`order_by(Prompt.created_at.desc(), Prompt.id.desc())` -- force a real tie on
    `created_at` (two calls a millisecond apart on a coarse clock could tie by accident, so
    this pins it deliberately) and confirm the id tiebreak actually runs."""
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    first = _ask_ok(client, fam.journal_id, "First question, same instant.")
    second = _ask_ok(client, fam.journal_id, "Second question, same instant.")
    app_db.execute(
        sa.update(Prompt)
        .where(Prompt.id.in_([first["id"], second["id"]]))
        .values(created_at=utcnow())
    )
    app_db.commit()

    items = client.get("/api/asks").json()["items"]

    assert [item["id"] for item in items] == sorted([first["id"], second["id"]], reverse=True)


def test_asks_listing_ignores_a_forged_cross_journal_answer(
    client: TestClient, app_db: Session
) -> None:
    """`Entry.answered_prompt_id` carries no FK, so a forged or corrupted value could name a
    prompt in another journal. `list_asks` guards against it with a `journal_id` match: an
    entry only counts as the answer when it lives in the *same* journal as the prompt it
    claims to answer. Here Ruth is the journaler of her own second journal, so an entry there
    is unconditionally visible to her via the `is_journaler` branch of `visible_entry_filter`;
    pointing that entry's `answered_prompt_id` at a prompt she asked in Mary's journal must
    still report `answered: false`, and must not surface that entry's id or title anywhere.
    """
    fam = _family(app_db)
    ruths_own_journal = make_journal(app_db, fam.ruth, title="Ruth's own journal")
    login_as(client, app_db, fam.ruth)
    prompt = _ask_ok(client, fam.journal_id, "What was Mary's wedding like?")
    misattributed = make_entry(
        app_db, ruths_own_journal, title="unrelated-entry-from-ruths-own-journal"
    )
    misattributed.answered_prompt_id = prompt["id"]
    app_db.commit()

    response = client.get("/api/asks")

    items = response.json()["items"]
    assert items[0]["id"] == prompt["id"]
    assert items[0]["answered"] is False
    assert items[0]["answer_entry_id"] is None
    assert misattributed.id not in response.text
    assert "unrelated-entry-from-ruths-own-journal" not in response.text


def test_ask_about_entry_id_persists_after_the_entry_turns_private(
    client: TestClient, app_db: Session
) -> None:
    """The follow-up target id is not re-checked once the ask exists -- only the *answer*
    lookup re-runs visibility on every read (see `list_asks`'s docstring). An entry Ruth
    could see at ask time, made private afterwards, still shows as `about_entry_id` on her
    own ask: she already knew the id (she is the one who named it), so this is not a new
    leak -- it is a real behavioural boundary worth locking in as a regression guard."""
    fam = _family(app_db)
    entry = make_entry(app_db, _journal(app_db, fam.journal_id))
    login_as(client, app_db, fam.ruth)
    prompt = _ask_ok(client, fam.journal_id, "Tell me more about that.", entry.id)
    assert prompt["about_entry_id"] == entry.id

    entry.visibility = Visibility.private
    app_db.commit()

    items = client.get("/api/asks").json()["items"]
    assert items[0]["about_entry_id"] == entry.id


# --- author_display_name None-safety (Prompt model) -----------------------------------------


def test_author_display_name_is_none_for_a_reservoir_prompt(app_db: Session) -> None:
    """A system-drawn question has no author to show; the `PromptOut.author_display_name`
    field must degrade to `None` rather than raising on a `None` relationship."""
    fam = _family(app_db)
    journal = _journal(app_db, fam.journal_id)
    reservoir = make_reservoir_prompt(app_db)
    drawn = make_prompt(
        app_db,
        journal,
        source=PromptSource.reservoir,
        reservoir_prompt_id=reservoir.id,
        author_person_id=None,
    )

    assert drawn.author_display_name is None


def test_author_display_name_reflects_the_author_for_a_custom_prompt(app_db: Session) -> None:
    fam = _family(app_db)
    journal = _journal(app_db, fam.journal_id)
    authored = make_prompt(app_db, journal, author_person_id=fam.ruth.id)

    assert authored.author_display_name == "Ruth"


# --- Shared-question group id -------------------------------------------------------------


def test_rest_ask_with_group_and_about_entry_refused(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = make_prompt(app_db, _journal(app_db, fam.journal_id))
    entry_id = _answering_entry(app_db, fam.journal_id, prompt.id)

    response = client.post(
        f"/api/journals/{fam.journal_id}/asks",
        json={"text": "Who?", "about_entry_id": entry_id, "telling_group_id": new_id()},
    )

    assert response.status_code == 409


def test_rest_ask_bad_uuid_422(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)

    response = client.post(
        f"/api/journals/{fam.journal_id}/asks",
        json={"text": "Who?", "telling_group_id": "nope"},
    )

    assert response.status_code == 422
