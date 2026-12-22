"""The Steward's `/api/admin/.../prompts` control panel.

Two things distinguish these routes from the Journaler's own prompt surface, and both are
asserted here: the caller is a Steward writing into *someone else's* journal (so the
service's journaler guard has to be satisfied without being bypassed), and the view is the
full pile in every state rather than only what is still waiting.
"""

from factories import (
    login_as,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
    make_prompt,
    steward_client,
)
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from evertold.models import (
    GrantRole,
    Journal,
    Person,
    Prompt,
    PromptSource,
    PromptState,
    Relation,
)
from evertold.models.base import utcnow

SIBLING_TEMPLATE = "A memory of {each sibling}?"


def _journaler_with_journal(app_db: Session, name: str = "Grandma") -> tuple[Person, Journal]:
    person = make_person(app_db, name=name)
    return person, make_journal(app_db, person)


def _steward_id(client: TestClient) -> str:
    return client.get("/api/auth/me").json()["id"]


# --- listing --------------------------------------------------------------------------


def test_list_prompts_shows_every_state(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    make_prompt(app_db, journal, template_text="Waiting", state=PromptState.pile)
    make_prompt(app_db, journal, template_text="Live", state=PromptState.offered)
    make_prompt(app_db, journal, template_text="Done", state=PromptState.answered)
    make_prompt(app_db, journal, template_text="Passed", state=PromptState.skipped)

    response = client.get(f"/api/admin/journals/{journal.id}/prompts")

    assert response.status_code == 200
    body = response.json()["items"]
    assert {row["template_text"] for row in body} == {"Waiting", "Live", "Done", "Passed"}
    # The Journaler's own `list_pile` deliberately hides all but the first; the Steward's
    # control panel would be useless without the rest.
    assert {row["state"] for row in body} == {"pile", "offered", "answered", "skipped"}


def test_list_prompts_puts_custom_questions_first(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    make_prompt(app_db, journal, source=PromptSource.reservoir, template_text="From the library")
    make_prompt(app_db, journal, source=PromptSource.custom, template_text="Ours")

    body = client.get(f"/api/admin/journals/{journal.id}/prompts").json()["items"]

    assert [row["source"] for row in body] == ["custom", "reservoir"]


def test_list_prompts_hides_retired_questions(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    kept = make_prompt(app_db, journal, template_text="Kept")
    retired = make_prompt(app_db, journal, template_text="Retired")
    client.post(f"/api/admin/prompts/{retired.id}/retire")

    body = client.get(f"/api/admin/journals/{journal.id}/prompts").json()["items"]

    assert [row["id"] for row in body] == [kept.id]


def test_list_prompts_for_an_unknown_journal_is_404(client: TestClient) -> None:
    steward_client(client)

    assert client.get("/api/admin/journals/nope/prompts").status_code == 404


def test_list_prompts_rejects_the_journaler_themselves(client: TestClient, app_db: Session) -> None:
    """Even the journal's own writer cannot read this: it is the Steward's panel, and the
    Journaler has `/journals/{id}/prompts/today` plus their synced mirror instead."""
    steward_client(client)
    grandma, journal = _journaler_with_journal(app_db)
    login_as(client, app_db, grandma)

    assert client.get(f"/api/admin/journals/{journal.id}/prompts").status_code == 403


def test_list_prompts_rejects_a_viewer(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    viewer = make_person(app_db, name="Uncle Ray")
    make_grant(app_db, journal, viewer, role=GrantRole.viewer)
    login_as(client, app_db, viewer)

    assert client.get(f"/api/admin/journals/{journal.id}/prompts").status_code == 403


# --- composing ------------------------------------------------------------------------


def test_compose_adds_a_custom_pile_prompt_authored_by_the_steward(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    steward_id = _steward_id(client)
    _, journal = _journaler_with_journal(app_db)

    response = client.post(
        f"/api/admin/journals/{journal.id}/prompts",
        json={"text": "What was your first job?"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["source"] == "custom"
    assert body["state"] == "pile"
    assert body["rendered_text"] == "What was your first job?"
    row = app_db.get(Prompt, body["id"])
    assert row is not None
    # The journal belongs to the elder; the *question* belongs to whoever asked it.
    assert row.journal_id == journal.id
    assert row.author_person_id == steward_id


def test_compose_appends_to_the_bottom_of_the_custom_pile(
    client: TestClient, app_db: Session
) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)

    first = client.post(f"/api/admin/journals/{journal.id}/prompts", json={"text": "First?"})
    second = client.post(f"/api/admin/journals/{journal.id}/prompts", json={"text": "Second?"})

    assert second.json()["position"] > first.json()["position"]


# Exhaustive text-validation cells live in test_schemas_prompts.py (docs/TEST-PERFORMANCE.md §T6);
# what stays here is one case per branch, incl. the strip case proving the validator is wired.
def test_compose_strips_surrounding_whitespace(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)

    body = client.post(
        f"/api/admin/journals/{journal.id}/prompts", json={"text": "  Tell me about Nan.  "}
    ).json()

    assert body["template_text"] == "Tell me about Nan."


def test_compose_rejects_blank_text(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)

    blank = client.post(f"/api/admin/journals/{journal.id}/prompts", json={"text": "   "})
    empty = client.post(f"/api/admin/journals/{journal.id}/prompts", json={"text": ""})

    assert blank.status_code == 422
    assert empty.status_code == 422


def test_compose_rejects_a_non_steward(client: TestClient, app_db: Session) -> None:
    """The composing route is `StewardDep`-guarded like the listing and fan-out routes, but
    had no test saying so. Under the layering rule the endpoint keeps one case per branch —
    validation rejection, authorisation refusal, success — and this was the missing one."""
    steward_client(client)
    grandma, journal = _journaler_with_journal(app_db)
    login_as(client, app_db, grandma)

    response = client.post(
        f"/api/admin/journals/{journal.id}/prompts", json={"text": "Tell me about Nan."}
    )

    assert response.status_code == 403


def test_compose_for_an_unknown_journal_is_404(client: TestClient) -> None:
    steward_client(client)

    response = client.post("/api/admin/journals/nope/prompts", json={"text": "A question?"})

    assert response.status_code == 404


# --- fan-out preview / queue ----------------------------------------------------------


def _siblings(app_db: Session, journal: Journal, names: tuple[str, ...]) -> None:
    for offset, name in enumerate(names):
        make_life_fact(
            app_db, journal, name=name, relation=Relation.sibling, birth_year=1930 + offset
        )


def test_api_admin_preview_and_fanout(client: TestClient, app_db: Session) -> None:
    """The Steward writes into *someone else's* journal: the questions belong to the elder,
    the authorship belongs to whoever asked them."""
    steward_client(client)
    steward_id = _steward_id(client)
    _, journal = _journaler_with_journal(app_db)
    _siblings(app_db, journal, ("Ada", "Bram", "Cleo", "Dov"))

    previewed = client.post(
        f"/api/admin/journals/{journal.id}/prompts/preview",
        json={"template_text": SIBLING_TEMPLATE},
    )
    assert previewed.status_code == 200
    assert previewed.json()["count"] == 4
    assert app_db.query(Prompt).filter(Prompt.journal_id == journal.id).count() == 0

    queued = client.post(
        f"/api/admin/journals/{journal.id}/prompts/fanout",
        json={"template_text": SIBLING_TEMPLATE},
    )
    assert queued.status_code == 201
    body = queued.json()
    assert body["parent"] is not None
    assert len(body["prompts"]) == 4
    assert all(one["journal_id"] == journal.id for one in body["prompts"])
    app_db.expire_all()
    rows = [app_db.get(Prompt, one["id"]) for one in body["prompts"]]
    assert all(row.author_person_id == steward_id for row in rows)


def test_api_admin_fanout_parent_stays_out_of_the_control_panel(
    client: TestClient, app_db: Session
) -> None:
    """The parent is scaffolding, not a question a Steward curates — its children show in the
    listing, it never does."""
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    _siblings(app_db, journal, ("Ada", "Bram"))

    body = client.post(
        f"/api/admin/journals/{journal.id}/prompts/fanout",
        json={"template_text": SIBLING_TEMPLATE},
    ).json()

    listed = client.get(f"/api/admin/journals/{journal.id}/prompts").json()["items"]
    listed_ids = {row["id"] for row in listed}
    assert body["parent"]["id"] not in listed_ids
    assert {one["id"] for one in body["prompts"]} <= listed_ids


def test_api_admin_fanout_rejects_non_steward(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma, journal = _journaler_with_journal(app_db)
    _siblings(app_db, journal, ("Ada",))
    login_as(client, app_db, grandma)

    previewed = client.post(
        f"/api/admin/journals/{journal.id}/prompts/preview",
        json={"template_text": SIBLING_TEMPLATE},
    )
    queued = client.post(
        f"/api/admin/journals/{journal.id}/prompts/fanout",
        json={"template_text": SIBLING_TEMPLATE},
    )

    assert previewed.status_code == 403
    assert queued.status_code == 403


def test_api_admin_fanout_for_an_unknown_journal_is_404(client: TestClient) -> None:
    steward_client(client)

    previewed = client.post(
        "/api/admin/journals/nope/prompts/preview", json={"template_text": SIBLING_TEMPLATE}
    )
    queued = client.post(
        "/api/admin/journals/nope/prompts/fanout", json={"template_text": SIBLING_TEMPLATE}
    )

    assert previewed.status_code == 404
    assert queued.status_code == 404


def test_api_admin_fanout_two_collections_is_409(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    _siblings(app_db, journal, ("Ada",))
    make_life_fact(app_db, journal, name="Pat", relation=Relation.child)

    response = client.post(
        f"/api/admin/journals/{journal.id}/prompts/fanout",
        json={"template_text": "{each sibling} and {each child}?"},
    )

    assert response.status_code == 409
    assert "one group at a time" in response.json()["detail"]
    assert app_db.query(Prompt).filter(Prompt.journal_id == journal.id).count() == 0


# --- reorder / retire -----------------------------------------------------------------


def test_reorder_moves_a_custom_prompt(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    first = client.post(f"/api/admin/journals/{journal.id}/prompts", json={"text": "First?"}).json()
    client.post(f"/api/admin/journals/{journal.id}/prompts", json={"text": "Second?"})

    response = client.patch(f"/api/admin/prompts/{first['id']}", json={"position": 5})

    assert response.status_code == 200
    assert response.json()["position"] == 5
    app_db.expire_all()
    assert app_db.get(Prompt, first["id"]).position == 5


def test_reorder_refuses_a_reservoir_prompt(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    drawn = make_prompt(app_db, journal, source=PromptSource.reservoir, template_text="Library")

    response = client.patch(f"/api/admin/prompts/{drawn.id}", json={"position": 1})

    assert response.status_code == 409


def test_reorder_rejects_a_negative_position(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    prompt = make_prompt(app_db, journal)

    assert client.patch(f"/api/admin/prompts/{prompt.id}", json={"position": -1}).status_code == 422


def test_reorder_accepts_position_zero(client: TestClient, app_db: Session) -> None:
    """`ge=0` boundary: -1 is refused (above) but 0 -- "at min" -- must not be."""
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    prompt = make_prompt(app_db, journal, position=5)

    response = client.patch(f"/api/admin/prompts/{prompt.id}", json={"position": 0})

    assert response.status_code == 200
    assert response.json()["position"] == 0


def test_reorder_of_an_unknown_prompt_is_404(client: TestClient) -> None:
    steward_client(client)

    assert client.patch("/api/admin/prompts/nope", json={"position": 0}).status_code == 404


def test_reorder_refuses_a_retired_prompt(client: TestClient, app_db: Session) -> None:
    """`_require_prompt` inside `reorder_custom` does not pass `allow_trashed`, unlike
    `retire_prompt` -- a Steward should not be able to silently resurrect a trashed
    question's ordering. Untested previously; `retire`'s own idempotency test does not
    exercise this branch because it never calls reorder afterwards."""
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    prompt = make_prompt(app_db, journal)
    client.post(f"/api/admin/prompts/{prompt.id}/retire")

    response = client.patch(f"/api/admin/prompts/{prompt.id}", json={"position": 3})

    assert response.status_code == 409


def test_retire_soft_deletes_and_stays_queryable(client: TestClient, app_db: Session) -> None:
    """Memories are sacred (CLAUDE.md): retiring is a 30-day trash, never a DELETE."""
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    prompt = make_prompt(app_db, journal, template_text="Retire me")

    response = client.post(f"/api/admin/prompts/{prompt.id}/retire")

    assert response.status_code == 200
    assert response.json()["deleted_at"] is not None
    app_db.expire_all()
    row = app_db.get(Prompt, prompt.id)
    assert row is not None
    assert row.deleted_at is not None


def test_retire_stamps_the_journaler_not_the_steward(client: TestClient, app_db: Session) -> None:
    """A Steward's retire counts as the writer's, so the asker cannot undo it."""
    steward_client(client)
    journaler, journal = _journaler_with_journal(app_db)
    prompt = make_prompt(app_db, journal)

    client.post(f"/api/admin/prompts/{prompt.id}/retire")

    app_db.expire_all()
    row = app_db.get(Prompt, prompt.id)
    assert row is not None
    assert row.deleted_by_person_id == journaler.id


def test_retire_is_idempotent(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    prompt = make_prompt(app_db, journal)

    first = client.post(f"/api/admin/prompts/{prompt.id}/retire").json()
    second = client.post(f"/api/admin/prompts/{prompt.id}/retire").json()

    # The second call must not restamp the trash clock, or a question could sit in the trash
    # forever while a Steward keeps tapping the button.
    assert second["deleted_at"] == first["deleted_at"]


def test_retire_of_an_unknown_prompt_is_404(client: TestClient) -> None:
    steward_client(client)

    assert client.post("/api/admin/prompts/nope/retire").status_code == 404


def test_retire_of_a_prompt_whose_journal_row_is_gone_is_404(
    client: TestClient, app_db: Session
) -> None:
    """`journal_for_prompt`'s second guard clause (`docs`: "NotFoundError for an unknown
    prompt id **and** for a prompt whose journal row is gone") is otherwise unreachable:
    `Prompt.journal_id` is a real FK and this app runs SQLite with `PRAGMA foreign_keys=ON`,
    so no normal write can leave a dangling reference. Bypass the constraint for one delete
    to prove the defensive branch actually works, the same pattern `test_auth.py` uses for
    a dangling `Person` reference."""
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    prompt = make_prompt(app_db, journal, template_text="Orphaned")

    app_db.execute(text("PRAGMA foreign_keys=OFF"))
    app_db.query(Journal).filter(Journal.id == journal.id).delete()
    app_db.commit()
    app_db.execute(text("PRAGMA foreign_keys=ON"))
    app_db.commit()

    assert client.post(f"/api/admin/prompts/{prompt.id}/retire").status_code == 404


# --- cadence, reached from the same screen --------------------------------------------


def test_get_journal_exposes_the_current_cadence(client: TestClient, app_db: Session) -> None:
    """`GET /journals` is scoped to journals the caller writes or is granted, which never
    includes a Steward's — so the admin screen needs its own read to pre-select the control."""
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)
    client.patch(
        f"/api/admin/journals/{journal.id}/cadence",
        json={"cadence": "weekly", "timezone": "Europe/London"},
    )

    response = client.get(f"/api/admin/journals/{journal.id}")

    assert response.status_code == 200
    assert response.json()["cadence"] == "weekly"
    assert response.json()["timezone"] == "Europe/London"


def test_get_journal_for_an_unknown_id_is_404(client: TestClient) -> None:
    steward_client(client)

    assert client.get("/api/admin/journals/nope").status_code == 404


def test_cadence_can_be_set_alongside_the_pile(client: TestClient, app_db: Session) -> None:
    """The admin prompts screen carries the cadence control, so the pair is asserted together."""
    steward_client(client)
    _, journal = _journaler_with_journal(app_db)

    response = client.patch(
        f"/api/admin/journals/{journal.id}/cadence",
        json={"cadence": "every_n_days", "cadence_n": 3, "timezone": "Europe/London"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["cadence"] == "every_n_days"
    assert body["cadence_n"] == 3
    assert body["timezone"] == "Europe/London"


# --- shared questions -----------------------------------------------------------------


def _shared_rows(app_db: Session) -> list[Prompt]:
    return list(app_db.query(Prompt).filter(Prompt.telling_group_id.is_not(None)))


def test_admin_shared_question_creates_linked_prompts(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    steward_id = _steward_id(client)
    _, first = _journaler_with_journal(app_db, "Grandma")
    _, second = _journaler_with_journal(app_db, "Grandpa")
    make_life_fact(app_db, first, name="Ada", relation=Relation.spouse)
    make_life_fact(app_db, second, name="Bram", relation=Relation.spouse)

    response = client.post(
        "/api/admin/shared-questions",
        json={"text": "How did you meet {spouse}?", "journal_ids": [first.id, second.id]},
    )

    assert response.status_code == 201
    prompts = response.json()["prompts"]
    assert [p["journal_id"] for p in prompts] == [first.id, second.id]
    assert len({p["telling_group_id"] for p in prompts}) == 1
    assert prompts[0]["telling_group_id"] is not None
    assert {p["author_person_id"] for p in prompts} == {steward_id}
    assert prompts[0]["rendered_text"] != prompts[1]["rendered_text"]


def test_admin_shared_question_fanout_refused(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, first = _journaler_with_journal(app_db, "Grandma")
    _, second = _journaler_with_journal(app_db, "Grandpa")

    response = client.post(
        "/api/admin/shared-questions",
        json={"text": SIBLING_TEMPLATE, "journal_ids": [first.id, second.id]},
    )

    assert response.status_code == 409
    assert _shared_rows(app_db) == []


def test_admin_shared_question_duplicate_ids_422(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, first = _journaler_with_journal(app_db, "Grandma")

    response = client.post(
        "/api/admin/shared-questions",
        json={"text": "Hello?", "journal_ids": [first.id, first.id]},
    )

    assert response.status_code == 422


def test_admin_shared_question_retired_journal_404(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    _, first = _journaler_with_journal(app_db, "Grandma")
    _, second = _journaler_with_journal(app_db, "Grandpa")
    second.retired_at = utcnow()
    app_db.commit()

    response = client.post(
        "/api/admin/shared-questions",
        json={"text": "Hello?", "journal_ids": [first.id, second.id]},
    )

    assert response.status_code == 404
    assert _shared_rows(app_db) == []


def test_admin_shared_question_rejects_non_steward(client: TestClient, app_db: Session) -> None:
    steward_client(client)
    grandma, first = _journaler_with_journal(app_db, "Grandma")
    _, second = _journaler_with_journal(app_db, "Grandpa")
    login_as(client, app_db, grandma)

    response = client.post(
        "/api/admin/shared-questions",
        json={"text": "Hello?", "journal_ids": [first.id, second.id]},
    )

    assert response.status_code == 403
    assert _shared_rows(app_db) == []
