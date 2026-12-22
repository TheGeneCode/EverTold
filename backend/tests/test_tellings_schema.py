"""Shared questions, phase 1: the `telling_group_id` link, `also_asked_names`, and its carriage
through sync, export and import. No caller can create a group yet; rows are built directly."""

from datetime import UTC, datetime

from factories import (
    login_as,
    make_entry,
    make_grant,
    make_journal,
    make_person,
    make_prompt,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.export.canonical import entry_record, prompt_record
from evertold.importer.apply import _entry_row, _prompt_row
from evertold.journals.service import create_conflict_copy, create_entry
from evertold.models import PromptState, PromptVisibility
from evertold.models.base import new_id
from evertold.prompts.tellings import also_asked_names


def test_answer_inherits_group(app_db: Session) -> None:
    mary = make_person(app_db, name="Mary")
    journal = make_journal(app_db, mary)
    prompt = make_prompt(app_db, journal, telling_group_id="g1")
    entry = create_entry(app_db, mary.id, journal.id, answered_prompt_id=prompt.id)
    assert entry.telling_group_id == "g1"


def test_answer_without_group_has_none(app_db: Session) -> None:
    mary = make_person(app_db, name="Mary")
    journal = make_journal(app_db, mary)
    prompt = make_prompt(app_db, journal)
    answered = create_entry(app_db, mary.id, journal.id, answered_prompt_id=prompt.id)
    free = create_entry(app_db, mary.id, journal.id)
    assert answered.telling_group_id is None
    assert free.telling_group_id is None


def test_conflict_copy_keeps_group(app_db: Session) -> None:
    mary = make_person(app_db, name="Mary")
    journal = make_journal(app_db, mary)
    original = make_entry(app_db, journal)
    original.telling_group_id = "g1"
    app_db.commit()
    copy = create_conflict_copy(app_db, original, fields={"body": "other device"})
    assert copy.telling_group_id == "g1"


def test_also_asked_names_excludes_self_withdrawn_retired(app_db: Session) -> None:
    me = make_prompt(
        app_db, make_journal(app_db, make_person(app_db, name="Me")), telling_group_id="g"
    )
    make_prompt(app_db, make_journal(app_db, make_person(app_db, name="Bob")), telling_group_id="g")
    trashed = make_prompt(
        app_db, make_journal(app_db, make_person(app_db, name="Trashed")), telling_group_id="g"
    )
    trashed.deleted_at = datetime.now(UTC)
    retired_journal = make_journal(app_db, make_person(app_db, name="Retired"))
    make_prompt(app_db, retired_journal, telling_group_id="g")
    retired_journal.retired_at = datetime.now(UTC)
    app_db.commit()

    assert also_asked_names(app_db, [me]) == {me.id: ["Bob"]}


def test_also_asked_names_no_groups_no_query(app_db: Session) -> None:
    prompt = make_prompt(app_db, make_journal(app_db, make_person(app_db)))
    assert also_asked_names(app_db, [prompt]) == {}


def test_pull_also_asked_writer_only(client: TestClient, app_db: Session) -> None:
    grandma = make_person(app_db, name="Grandma")
    grandpa = make_person(app_db, name="Grandpa")
    ruth = make_person(app_db, name="Ruth")
    j_ma = make_journal(app_db, grandma)
    j_pa = make_journal(app_db, grandpa)
    make_grant(app_db, j_ma, ruth)
    make_prompt(
        app_db,
        j_ma,
        state=PromptState.offered,
        visibility=PromptVisibility.public,
        telling_group_id="g",
    )
    make_prompt(app_db, j_pa, state=PromptState.offered, telling_group_id="g")

    login_as(client, app_db, grandma)
    [mine] = client.post("/api/sync/pull", json={"cursor": 0}).json()["prompts"]
    login_as(client, app_db, ruth)
    [theirs] = client.post("/api/sync/pull", json={"cursor": 0}).json()["prompts"]

    assert mine["also_asked_names"] == ["Grandpa"]
    assert theirs["also_asked_names"] is None
    assert mine["telling_group_id"] == theirs["telling_group_id"] == "g"


def test_todays_prompt_carries_also_asked(client: TestClient, app_db: Session) -> None:
    grandma = make_person(app_db, name="Grandma")
    grandpa = make_person(app_db, name="Grandpa")
    j_ma = make_journal(app_db, grandma)
    j_pa = make_journal(app_db, grandpa)
    make_prompt(
        app_db,
        j_ma,
        state=PromptState.offered,
        offered_at=datetime.now(UTC),
        telling_group_id="g",
    )
    make_prompt(app_db, j_pa, state=PromptState.offered, telling_group_id="g")

    login_as(client, app_db, grandma)
    got = client.get(f"/api/journals/{j_ma.id}/prompts/today")
    assert got.status_code == 200
    assert got.json()["also_asked_names"] == ["Grandpa"]


def test_push_ack_carries_also_asked(client: TestClient, app_db: Session) -> None:
    grandma = make_person(app_db, name="Grandma")
    grandpa = make_person(app_db, name="Grandpa")
    j_ma = make_journal(app_db, grandma)
    mine = make_prompt(app_db, j_ma, state=PromptState.offered, telling_group_id="g")
    j_pa = make_journal(app_db, grandpa)
    make_prompt(app_db, j_pa, state=PromptState.offered, telling_group_id="g")

    login_as(client, app_db, grandma)
    op = {"op_id": new_id(), "entity": "prompt", "action": "skip", "entity_id": mine.id}
    response = client.post("/api/sync/push", json={"ops": [op]})
    assert response.status_code == 200, response.text
    [result] = response.json()["results"]
    assert result["prompt"]["also_asked_names"] == ["Grandpa"]


def test_viewer_ask_response_hides_also_asked(client: TestClient, app_db: Session) -> None:
    grandma = make_person(app_db, name="Grandma")
    ruth = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, grandma)
    make_grant(app_db, journal, ruth)

    login_as(client, app_db, ruth)
    response = client.post(f"/api/journals/{journal.id}/asks", json={"text": "Tell me more?"})
    assert response.status_code == 201, response.text
    assert response.json()["also_asked_names"] is None


def test_export_carries_telling_group_id(app_db: Session) -> None:
    mary = make_person(app_db, name="Mary")
    journal = make_journal(app_db, mary)
    prompt = make_prompt(app_db, journal, telling_group_id="g1")
    entry = create_entry(app_db, mary.id, journal.id, answered_prompt_id=prompt.id)
    assert prompt_record(prompt)["telling_group_id"] == "g1"
    assert entry_record(entry)["telling_group_id"] == "g1"


def test_import_archive_without_key(app_db: Session) -> None:
    mary = make_person(app_db, name="Mary")
    journal = make_journal(app_db, mary)
    prompt = make_prompt(app_db, journal, telling_group_id="g1")
    entry = create_entry(app_db, mary.id, journal.id, answered_prompt_id=prompt.id)
    p_rec = dict(prompt_record(prompt))
    e_rec = dict(entry_record(entry))
    p_rec.pop("telling_group_id")
    e_rec.pop("telling_group_id")
    assert _prompt_row(app_db, p_rec, {})["telling_group_id"] is None
    assert _entry_row(e_rec)["telling_group_id"] is None
