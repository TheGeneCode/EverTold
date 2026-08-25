"""Answering a private question narrows the answer to the one person who asked it.

`journals/answer_audience.py::audience_for_answer` derives a starting `custom` visibility,
shared with the asker alone, whenever `create_entry` is not told an explicit `visibility` and
the answered prompt is `private` and authored by somebody other than this journal's own
Journaler. Every other case -- public, reservoir, the Journaler's own question, or an explicit
choice -- falls back to today's `standing` behaviour. Both the REST create path and the sync
push `create` op must derive identically, and an explicit `null` in the sync payload must behave
exactly like an omitted key.
"""

from dataclasses import dataclass

import sqlalchemy as sa
from factories import (
    login_as,
    make_audience,
    make_grant,
    make_journal,
    make_person,
    make_prompt,
    make_reservoir_prompt,
    steward_client,
)
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from evertold.models import (
    EntryShare,
    Grant,
    GrantRole,
    Journal,
    Person,
    PromptSource,
    PromptVisibility,
)
from evertold.models.base import new_id


@dataclass
class Family:
    """Mary writes; Ruth is a granted viewer in the standing audience."""

    mary: Person
    ruth: Person
    journal_id: str


def _family(session: Session) -> Family:
    mary = make_person(session, name="Mary")
    ruth = make_person(session, name="Ruth")
    journal = make_journal(session, mary, title="Mary's journal")
    make_audience(session, journal, [ruth], name="family", default=True)
    make_grant(session, journal, ruth, role=GrantRole.viewer)
    return Family(mary=mary, ruth=ruth, journal_id=journal.id)


def _journal(session: Session, journal_id: str) -> Journal:
    journal = session.get(Journal, journal_id)
    assert journal is not None
    return journal


def _ask(client: TestClient, journal_id: str, text: str, **extra: object) -> dict:
    response = client.post(f"/api/journals/{journal_id}/asks", json={"text": text, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def _create_entry(client: TestClient, journal_id: str, **body: object) -> dict:
    response = client.post(f"/api/journals/{journal_id}/entries", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _shares(session: Session, entry_id: str) -> list[EntryShare]:
    return list(
        session.execute(sa.select(EntryShare).where(EntryShare.entry_id == entry_id)).scalars()
    )


# --- Derivation, REST create ----------------------------------------------------------------


def test_answer_to_private_question_is_shared_with_asker(
    client: TestClient, app_db: Session
) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask(client, fam.journal_id, "Something just between us", visibility="private")

    login_as(client, app_db, fam.mary)
    entry = _create_entry(
        client, fam.journal_id, body="Our secret answer", answered_prompt_id=prompt["id"]
    )

    assert entry["visibility"] == "custom"
    shares = _shares(app_db, entry["id"])
    assert len(shares) == 1
    assert shares[0].person_id == fam.ruth.id
    assert shares[0].audience_id is None


def test_answer_to_public_question_is_standing(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask(client, fam.journal_id, "Something for everyone")
    assert prompt["visibility"] == "public"

    login_as(client, app_db, fam.mary)
    entry = _create_entry(
        client, fam.journal_id, body="A shared answer", answered_prompt_id=prompt["id"]
    )

    assert entry["visibility"] == "standing"
    assert _shares(app_db, entry["id"]) == []


def test_answer_to_reservoir_draw_is_standing(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    make_reservoir_prompt(app_db)
    login_as(client, app_db, fam.mary)
    drawn = client.post(
        f"/api/journals/{fam.journal_id}/prompts/draw", json={"shuffle": False}
    ).json()
    assert drawn["visibility"] == "private"
    assert drawn["author_person_id"] is None

    entry = _create_entry(
        client, fam.journal_id, body="A drawn answer", answered_prompt_id=drawn["id"]
    )

    assert entry["visibility"] == "standing"
    assert _shares(app_db, entry["id"]) == []


def test_answer_to_own_question_is_standing(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    journal = _journal(app_db, fam.journal_id)
    # A Journaler's own composed question, marked private via a direct row write: the /asks
    # route always defaults a new ask to public regardless of who calls it, so a private,
    # self-authored prompt has to be seeded directly rather than reached through the API.
    own_prompt = make_prompt(
        app_db,
        journal,
        source=PromptSource.custom,
        author_person_id=fam.mary.id,
        visibility=PromptVisibility.private,
    )
    login_as(client, app_db, fam.mary)

    entry = _create_entry(
        client, fam.journal_id, body="Answering myself", answered_prompt_id=own_prompt.id
    )

    assert entry["visibility"] == "standing"
    assert _shares(app_db, entry["id"]) == []


def test_answer_to_steward_composed_question_is_standing(
    client: TestClient, app_db: Session
) -> None:
    """REPRO: the module's own docstring says a Steward's `compose_custom` question, answered
    with no explicit choice, starts `standing` "exactly today's behaviour" -- but
    `compose_custom` never sets `visibility`, so it inherits the *column* default, which is
    `PromptVisibility.private` (models/prompt.py), not the `compose_viewer_prompt` default of
    `public`. `audience_for_answer` only exempts a private prompt when its author is null or
    is the journal's own Journaler; a Steward is neither, so this narrows to `custom`, shared
    with the Steward alone -- who typically holds no `Grant` on the journal (`GrantRole.steward`
    is unused everywhere in this codebase), so nobody but the Journaler can read the answer.
    """
    fam = _family(app_db)
    steward_client(client)
    composed = client.post(
        f"/api/admin/journals/{fam.journal_id}/prompts", json={"text": "What was Dad like?"}
    )
    assert composed.status_code == 201, composed.text
    prompt = composed.json()
    assert prompt["visibility"] == "private"

    login_as(client, app_db, fam.mary)
    entry = _create_entry(
        client, fam.journal_id, body="He was kind", answered_prompt_id=prompt["id"]
    )

    assert entry["visibility"] == "standing"
    assert _shares(app_db, entry["id"]) == []


def test_explicit_visibility_wins_over_derivation(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask(client, fam.journal_id, "Something just between us", visibility="private")

    login_as(client, app_db, fam.mary)
    entry = _create_entry(
        client,
        fam.journal_id,
        body="I choose to keep this private",
        answered_prompt_id=prompt["id"],
        visibility="private",
    )

    assert entry["visibility"] == "private"
    assert _shares(app_db, entry["id"]) == []


def test_explicit_custom_matching_derivation_still_gets_the_share(
    client: TestClient, app_db: Session
) -> None:
    """REPRO: `EntryEditor.svelte` seeds `visibility: 'custom'` explicitly whenever its own
    client-side `answerAudienceFor` narrows the answer, so the local mirror is right offline
    (plan Step 5) -- this is the only production path that ever sends an explicit `custom` to
    `create_entry`, since `EntryCreate` has no audience_ids/person_ids field for a truly
    independent custom choice at create time. That explicit value must not suppress the derived
    share, or the entry becomes unreadable by the very asker it was narrowed for.
    """
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask(client, fam.journal_id, "Something just between us", visibility="private")

    login_as(client, app_db, fam.mary)
    entry = _create_entry(
        client,
        fam.journal_id,
        body="Our secret answer",
        answered_prompt_id=prompt["id"],
        visibility="custom",
    )

    assert entry["visibility"] == "custom"
    shares = _shares(app_db, entry["id"])
    assert len(shares) == 1
    assert shares[0].person_id == fam.ruth.id
    assert shares[0].audience_id is None


def test_explicit_standing_wins_over_derivation(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask(client, fam.journal_id, "Something just between us", visibility="private")

    login_as(client, app_db, fam.mary)
    entry = _create_entry(
        client,
        fam.journal_id,
        body="I choose to share this with everyone",
        answered_prompt_id=prompt["id"],
        visibility="standing",
    )

    assert entry["visibility"] == "standing"
    assert _shares(app_db, entry["id"]) == []


# --- Derivation, sync push -------------------------------------------------------------------


def test_sync_create_without_visibility_derives(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask(client, fam.journal_id, "Something just between us", visibility="private")

    login_as(client, app_db, fam.mary)
    entity_id = new_id()
    op = {
        "op_id": new_id(),
        "entity": "entry",
        "action": "create",
        "entity_id": entity_id,
        "payload": {
            "journal_id": fam.journal_id,
            "body": "A synced private answer",
            "answered_prompt_id": prompt["id"],
        },
    }

    response = client.post("/api/sync/push", json={"ops": [op]})

    assert response.status_code == 200
    results = response.json()["results"]
    assert results[0]["status"] == "applied"
    assert results[0]["entry"]["visibility"] == "custom"
    shares = _shares(app_db, entity_id)
    assert len(shares) == 1
    assert shares[0].person_id == fam.ruth.id


def test_sync_create_with_explicit_null_derives(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask(client, fam.journal_id, "Something just between us", visibility="private")

    login_as(client, app_db, fam.mary)
    entity_id = new_id()
    op = {
        "op_id": new_id(),
        "entity": "entry",
        "action": "create",
        "entity_id": entity_id,
        "payload": {
            "journal_id": fam.journal_id,
            "body": "A synced private answer, explicit null",
            "answered_prompt_id": prompt["id"],
            "visibility": None,
        },
    }

    response = client.post("/api/sync/push", json={"ops": [op]})

    assert response.status_code == 200
    results = response.json()["results"]
    assert results[0]["status"] == "applied"
    assert results[0]["entry"]["visibility"] == "custom"
    shares = _shares(app_db, entity_id)
    assert len(shares) == 1
    assert shares[0].person_id == fam.ruth.id


def test_sync_create_with_explicit_custom_matching_derivation_still_gets_the_share(
    client: TestClient, app_db: Session
) -> None:
    """The real production path for Bug 2's exact repro: `EntryEditor.svelte` never posts to
    the REST create route directly -- `frontend/src/lib/sync/entries.ts::createEntry` always
    writes the mirror and enqueues an outbox op, which lands here via sync push. Everything
    `test_explicit_custom_matching_derivation_still_gets_the_share` proves through the REST
    route must hold identically through this route, since `_coerce` builds the enum with
    `Visibility(value)` -- the same canonical-singleton construction Pydantic uses for the REST
    body -- so the `visibility is derived.visibility` identity check in `create_entry` behaves
    the same regardless of which path produced the value.
    """
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask(client, fam.journal_id, "Something just between us", visibility="private")

    login_as(client, app_db, fam.mary)
    entity_id = new_id()
    op = {
        "op_id": new_id(),
        "entity": "entry",
        "action": "create",
        "entity_id": entity_id,
        "payload": {
            "journal_id": fam.journal_id,
            "body": "Our secret answer, via the outbox",
            "answered_prompt_id": prompt["id"],
            "visibility": "custom",
        },
    }

    response = client.post("/api/sync/push", json={"ops": [op]})

    assert response.status_code == 200
    results = response.json()["results"]
    assert results[0]["status"] == "applied"
    assert results[0]["entry"]["visibility"] == "custom"
    shares = _shares(app_db, entity_id)
    assert len(shares) == 1
    assert shares[0].person_id == fam.ruth.id


def test_explicit_custom_disagreeing_with_a_since_fixed_derivation_still_zeroes_shares(
    client: TestClient, app_db: Session
) -> None:
    """Boundary: an offline-minted client op carries whatever `answerAudienceFor` computed
    against the mirror it had *at write time*. If the server's derivation logic changes between
    then and when the op reaches sync push -- exactly what this session's `author_is_steward`
    fix did, moving a Steward-composed question from `custom` to `standing` -- an explicit
    `custom` the client already queued now *disagrees* with the fresh server derivation. The
    "explicit disagreement always wins" rule (needed to protect a genuine pre-save override)
    cannot distinguish that from a real override, so it still zeroes the shares: the entry
    lands `custom` with nobody on it, same "unreadable by anyone but the Journaler" failure
    shape the Steward fix was meant to close, reopened by version skew between a stale mirror's
    derivation and the server's. Pinned as documented behaviour, not asserted correct -- an
    offline-first PWA with a service-worker-cached client makes this reachable whenever
    derivation logic changes underneath an already-queued op, not just in this specific case.
    """
    fam = _family(app_db)
    steward_client(client)
    composed = client.post(
        f"/api/admin/journals/{fam.journal_id}/prompts", json={"text": "What was Dad like?"}
    )
    assert composed.status_code == 201, composed.text
    prompt = composed.json()
    assert prompt["visibility"] == "private"

    login_as(client, app_db, fam.mary)
    entry = _create_entry(
        client,
        fam.journal_id,
        body="He was kind, sent as if from a stale mirror",
        answered_prompt_id=prompt["id"],
        visibility="custom",
    )

    assert entry["visibility"] == "custom"
    assert _shares(app_db, entry["id"]) == []


def test_answer_when_askers_grant_was_revoked_is_still_narrowed(
    client: TestClient, app_db: Session
) -> None:
    """Boundary: the asker's grant can be revoked between their private ask and being answered.

    `audience_for_answer` looks only at the prompt (visibility + author), never the asker's
    current standing, so the answer still narrows to them -- but the read predicate
    (`journals/visibility.py`) requires a live `Grant`, so the narrowed answer becomes
    unreadable by anyone but the Journaler until the grant is restored. Pinned as documented
    behaviour (not asserted correct or a regression) so a change to either side is deliberate.
    """
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask(client, fam.journal_id, "Something just between us", visibility="private")

    app_db.execute(sa.delete(Grant).where(Grant.person_id == fam.ruth.id))
    app_db.commit()

    login_as(client, app_db, fam.mary)
    entry = _create_entry(
        client, fam.journal_id, body="Our secret answer", answered_prompt_id=prompt["id"]
    )
    client.post(f"/api/entries/{entry['id']}/publish")

    assert entry["visibility"] == "custom"
    shares = _shares(app_db, entry["id"])
    assert len(shares) == 1
    assert shares[0].person_id == fam.ruth.id

    login_as(client, app_db, fam.ruth)
    response = client.get(f"/api/entries/{entry['id']}")
    assert response.status_code == 404


# --- Who can read the narrowed answer ---------------------------------------------------------


def test_asker_can_read_the_narrowed_answer(client: TestClient, app_db: Session) -> None:
    fam = _family(app_db)
    login_as(client, app_db, fam.ruth)
    prompt = _ask(client, fam.journal_id, "Something just between us", visibility="private")

    login_as(client, app_db, fam.mary)
    entry = _create_entry(
        client, fam.journal_id, body="Our secret answer", answered_prompt_id=prompt["id"]
    )
    published = client.post(f"/api/entries/{entry['id']}/publish")
    assert published.status_code == 200

    login_as(client, app_db, fam.ruth)
    response = client.get(f"/api/entries/{entry['id']}")

    assert response.status_code == 200


def test_other_viewer_cannot_read_the_narrowed_answer(
    client: TestClient, app_db: Session
) -> None:
    mary = make_person(app_db, name="Mary")
    ruth = make_person(app_db, name="Ruth")
    eve = make_person(app_db, name="Eve")
    journal = make_journal(app_db, mary, title="Mary's journal")
    # Both Ruth and Eve sit in the journal's default (standing) audience -- Eve's grant proves
    # the narrowing, not a missing grant, is what keeps her out.
    make_audience(app_db, journal, [ruth, eve], name="family", default=True)
    make_grant(app_db, journal, ruth, role=GrantRole.viewer)
    make_grant(app_db, journal, eve, role=GrantRole.viewer)

    login_as(client, app_db, ruth)
    prompt = _ask(client, journal.id, "Something just between us", visibility="private")

    login_as(client, app_db, mary)
    entry = _create_entry(
        client, journal.id, body="Our secret answer", answered_prompt_id=prompt["id"]
    )
    client.post(f"/api/entries/{entry['id']}/publish")

    login_as(client, app_db, eve)
    response = client.get(f"/api/entries/{entry['id']}")

    assert response.status_code == 404
