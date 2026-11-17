"""`GET /api/journals/{id}/export` and `/api/entries/{id}/export` over HTTP.

The route owns three things phase 3 could not: who is refused, what the download is called,
and whether the temp file survives the request. Everything else it delegates, so the
assertions here stay on the wire — status, `Content-Type`, `Content-Disposition` — plus the
manifest fields that describe the request that produced the archive.

`Content-Disposition` is the security-relevant one. The journaler's display name is
family-typed text that ends up inside a response header, and the only thing standing between
a quote in a name and a split header is `archive_filename`'s scrub. That is pinned twice
below: once on a friendly name and once on a hostile one.
"""

import io
import json
import re
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

import pytest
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

from evertold.api.export import MAX_SELECTED_ENTRIES
from evertold.models import DeviceSession, EntryStatus, Visibility, utcnow
from evertold.sync.revision import soft_delete

#: `archive_filename`'s whole promise, as a pattern: a lowercase slug and a date, nothing a
#: person could have typed. Shared so both header tests judge against one definition.
SAFE_FILENAME = re.compile(r"^evertold-[a-z0-9-]+-\d{4}-\d{2}-\d{2}\.zip$")


def entry_ids_in(payload: bytes) -> set[str]:
    """The entry ids an archive actually contains.

    Imported by `test_export_visibility.py` too — the oracle proof and the route tests must
    agree on what "in the archive" means, or one of them could pass on a technicality.
    """
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        return {row["id"] for row in json.loads(zf.read("data/entries.json"))}


def isolated_temp_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Redirect `tempfile.gettempdir()` into this test's own `tmp_path`.

    `export/service.py` writes its archive via a bare `NamedTemporaryFile(delete=False,
    suffix=".zip")` — no `dir=`, so in production it lands in the real OS temp dir, which is
    correct: the file has to survive past the request to be streamed by a `BackgroundTask`.
    But under parallel test workers that directory is never quiet — sibling workers running
    other export tests leave their own `tmp*.zip` files there for the same brief window — so
    a glob-based leak check against the real temp dir is racy. Patching `tempfile.tempdir`
    gives this test an exclusive view of "the temp dir" without touching the app code.
    """
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def manifest_in(payload: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        result: dict[str, Any] = json.loads(zf.read("manifest.json"))
        return result


def filename_in(disposition: str) -> str:
    """The filename token out of a `Content-Disposition` header, unquoted."""
    match = re.search(r'filename="([^"]*)"', disposition)
    assert match is not None, f"no quoted filename in {disposition!r}"
    return match.group(1)


def test_export_requires_a_session(client: TestClient) -> None:
    response = client.get("/api/journals/whatever/export")

    assert response.status_code == 401


def test_journaler_exports_own_journal(client: TestClient, app_db: Session) -> None:
    """The Journaler's archive is their whole journal — drafts and trash included.

    That is the point of the no-hard-delete rule: an archive that quietly dropped the trash
    would be the one place a family could lose a memory they had 30 days to change their mind
    about.
    """
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    published = [make_entry(app_db, journal) for _ in range(2)]
    draft = make_entry(app_db, journal, status=EntryStatus.draft)
    trashed = make_entry(app_db, journal)
    soft_delete(trashed)
    app_db.commit()
    login_as(client, app_db, journaler)

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert entry_ids_in(response.content) == {e.id for e in [*published, draft, trashed]}
    assert manifest_in(response.content)["scope"]["kind"] == "journal"


def test_steward_exports_someone_elses_journal(client: TestClient, app_db: Session) -> None:
    """A Steward's export is the walk-away archive, not a read: it carries the whole journal.

    `visible_entry_filter` still has no steward branch and still keeps drafts and private
    entries journaler-only for every other path (list, search, sync) — that has not changed.
    `export/scope.py::resolve` composes its own unfiltered query for `is_owner` callers
    instead, per ARCHITECTURE.md §Export/Import: the Steward administers the account and
    cannot read an elder's private writing anywhere in the UI, but must still be able to
    carry it out for them.
    """
    journaler = make_person(app_db, name="Ruth")
    steward = make_person(app_db, name="Sam", steward=True)
    journal = make_journal(app_db, journaler)
    published = make_entry(app_db, journal)
    audience = make_audience(app_db, journal, [steward], name="family", default=True)
    assert audience.id == journal.default_audience_id
    make_grant(app_db, journal, steward)
    draft = make_entry(app_db, journal, status=EntryStatus.draft)
    private = make_entry(app_db, journal, visibility=Visibility.private)
    trashed = make_entry(app_db, journal)
    soft_delete(trashed)
    make_life_fact(app_db, journal, name="Nan")
    app_db.commit()
    login_as(client, app_db, steward)

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 200, response.text
    manifest = manifest_in(response.content)
    assert manifest["generated_by"]["role"] == "steward"
    assert manifest["counts"]["life_facts"] == 1
    assert entry_ids_in(response.content) == {published.id, draft.id, private.id, trashed.id}
    assert manifest["includes_drafts"] is True
    assert manifest["includes_trash"] is True


def test_steward_without_grant_still_gets_the_whole_journal(
    client: TestClient, app_db: Session
) -> None:
    """The bug this regresses: a Steward with no `Grant` on the journal passed the
    reachability check (`is_owner` from `person.is_steward` alone) but the old entry query
    fell back to `visible_entry_filter`, which needs a grant — so the archive came back with
    zero entries while `manifest.json` still claimed `includes_drafts`/`includes_trash: true`
    and the people/grants/audiences rows still populated, making an empty archive look
    complete. Now the entry query itself doesn't require a grant for an owner, so this Steward
    gets the real archive instead of a plausible-looking empty one.
    """
    journaler = make_person(app_db, name="Ruth")
    steward = make_person(app_db, name="Sam", steward=True)
    journal = make_journal(app_db, journaler)
    published = make_entry(app_db, journal)
    draft = make_entry(app_db, journal, status=EntryStatus.draft)
    app_db.commit()
    login_as(client, app_db, steward)

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 200, response.text
    manifest = manifest_in(response.content)
    assert entry_ids_in(response.content) == {published.id, draft.id}
    assert manifest["includes_drafts"] is True


def test_owner_selection_narrows_away_drafts_and_trash_manifest_reflects_that(
    client: TestClient, app_db: Session
) -> None:
    """`includes_drafts`/`includes_trash` must derive from what landed in *this* archive, not
    from `is_owner`. A Journaler's *narrowed* selection can legitimately contain neither, even
    though the journal has both elsewhere — the old `rows.is_owner`-based flag would have
    claimed both `True` here regardless, which is exactly the lie this regression closes.
    """
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    published = make_entry(app_db, journal)
    make_entry(app_db, journal, status=EntryStatus.draft)
    trashed = make_entry(app_db, journal)
    soft_delete(trashed)
    app_db.commit()
    login_as(client, app_db, journaler)

    response = client.get(f"/api/journals/{journal.id}/export", params={"entry_id": [published.id]})

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {published.id}
    manifest = manifest_in(response.content)
    assert manifest["includes_drafts"] is False
    assert manifest["includes_trash"] is False


def test_owner_single_entry_scope_excluding_drafts_and_trash_manifest_reflects_that(
    client: TestClient, app_db: Session
) -> None:
    """Same claim as above, for the `entry` scope kind: exporting one published entry must not
    say `includes_drafts`/`includes_trash: true` just because the Journaler *could* reach a
    draft or trashed entry elsewhere in the journal via a different request."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    published = make_entry(app_db, journal)
    make_entry(app_db, journal, status=EntryStatus.draft)
    trashed = make_entry(app_db, journal)
    soft_delete(trashed)
    app_db.commit()
    login_as(client, app_db, journaler)

    response = client.get(f"/api/entries/{published.id}/export")

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {published.id}
    manifest = manifest_in(response.content)
    assert manifest["includes_drafts"] is False
    assert manifest["includes_trash"] is False


def test_viewer_export_is_scoped(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Ruth")
    viewer = make_person(app_db, name="Ann")
    journal = make_journal(app_db, journaler)
    make_audience(app_db, journal, [viewer], name="family", default=True)
    make_grant(app_db, journal, viewer)
    published = make_entry(app_db, journal)
    make_entry(app_db, journal, visibility=Visibility.private)
    make_entry(app_db, journal, status=EntryStatus.draft)
    login_as(client, app_db, viewer)

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {published.id}
    manifest = manifest_in(response.content)
    assert manifest["includes_drafts"] is False
    assert manifest["includes_trash"] is False
    assert manifest["generated_by"]["role"] == "viewer"


def test_viewer_export_people_have_no_contact_details(client: TestClient, app_db: Session) -> None:
    """BACKLOG #32 wiring: the route's serializer choice and the live-only attachment scope,
    seen from the zip a Viewer actually downloads."""
    from evertold.attachments.service import add_attachment, trash_attachment

    journaler = make_person(app_db, name="Ruth")
    viewer = make_person(app_db, name="Ann")
    journaler.email = "ruth@example.test"
    journaler.phone = "+15550100"
    viewer.email = "ann@example.test"
    journal = make_journal(app_db, journaler)
    make_audience(app_db, journal, [viewer], name="family", default=True)
    make_grant(app_db, journal, viewer)
    entry = make_entry(app_db, journal)
    app_db.commit()
    live = add_attachment(app_db, journaler.id, entry.id, [b"\xff\xd8\xff\xe0" + b"\x00" * 28])
    trashed = add_attachment(app_db, journaler.id, entry.id, [b"\xff\xd8\xff\xe0" + b"\x01" * 28])
    trash_attachment(app_db, journaler.id, trashed.id)
    login_as(client, app_db, viewer)

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        people = json.loads(zf.read("data/people.json"))
        names = set(zf.namelist())
    assert {p["display_name"] for p in people} == {"Ruth", "Ann"}
    assert all(p["email"] is None and p["phone"] is None for p in people)
    assert all(p["email_verified_at"] is None for p in people)
    assert f"media/{live.sha256}" in names
    assert f"media/{trashed.sha256}" not in names


def test_stranger_gets_404(client: TestClient, app_db: Session) -> None:
    """No relationship reads as no journal — the same answer an unknown id gets.

    A 403 here would confirm the journal exists to somebody who was never told about it.
    """
    journaler = make_person(app_db, name="Ruth")
    stranger = make_person(app_db, name="Nobody")
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)
    login_as(client, app_db, stranger)

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 404
    assert response.json()["detail"] == "We couldn't find that journal."


def test_content_disposition_names_the_file(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)
    login_as(client, app_db, journaler)

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 200, response.text
    filename = filename_in(response.headers["content-disposition"])
    # The date comes from the archive it names, not from the test clock, so a run that
    # straddles UTC midnight cannot fail this for the wrong reason.
    built_on = manifest_in(response.content)["generated_at"][:10]
    assert filename == f"evertold-ruth-{built_on}.zip"
    assert response.headers["content-disposition"] == f'attachment; filename="{filename}"'


def test_content_disposition_is_scrubbed(client: TestClient, app_db: Session) -> None:
    """A display name carrying header syntax must not reach the header carrying it.

    `Ruth"; drop table` has the two characters that would end the quoted filename and start
    a new header parameter. Both must be gone by the time the response is built.
    """
    journaler = make_person(app_db, name='Ruth"; drop table')
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)
    login_as(client, app_db, journaler)

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 200, response.text
    disposition = response.headers["content-disposition"]
    filename = filename_in(disposition)
    assert SAFE_FILENAME.match(filename), filename
    assert '"' not in filename
    assert ";" not in filename
    assert disposition == f'attachment; filename="{filename}"'


def test_selection_by_dates(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    entries = {}
    for year in (1955, 1972, 1990):
        entry = make_entry(app_db, journal, title=str(year))
        entry.occurred_start = date(year, 6, 1)
        entries[year] = entry
    app_db.commit()
    login_as(client, app_db, journaler)

    response = client.get(
        f"/api/journals/{journal.id}/export",
        params={"occurred_from": "1970-01-01", "occurred_to": "1980-01-01"},
    )

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {entries[1972].id}
    manifest = manifest_in(response.content)
    assert manifest["scope"]["kind"] == "selection"
    assert manifest["scope"]["occurred_from"] == "1970-01-01"
    assert manifest["scope"]["occurred_to"] == "1980-01-01"


def test_selection_by_entry_ids(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    first, second, third = (make_entry(app_db, journal) for _ in range(3))
    login_as(client, app_db, journaler)

    response = client.get(
        f"/api/journals/{journal.id}/export", params={"entry_id": [first.id, second.id]}
    )

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {first.id, second.id}
    assert third.id not in entry_ids_in(response.content)
    assert manifest_in(response.content)["scope"]["entry_ids"] == [first.id, second.id]


def test_selection_rejects_backwards_dates(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)
    login_as(client, app_db, journaler)

    response = client.get(
        f"/api/journals/{journal.id}/export",
        params={"occurred_from": "1990-01-01", "occurred_to": "1955-01-01"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Those dates are the wrong way round."


def test_selection_rejects_too_many_ids(client: TestClient, app_db: Session) -> None:
    """The cap is checked before anything is built, so an oversized request costs one query
    string parse rather than a scope resolution over a 501-term `IN`."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    response = client.get(
        f"/api/journals/{journal.id}/export",
        params={"entry_id": [f"e{i}" for i in range(MAX_SELECTED_ENTRIES + 1)]},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "That's more memories than we can put in one file at once."


def test_selection_at_the_cap_is_accepted(client: TestClient, app_db: Session) -> None:
    """The boundary itself, so the cap cannot silently become off-by-one in either direction."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    entry = make_entry(app_db, journal)
    login_as(client, app_db, journaler)
    ids = [entry.id, *[f"e{i}" for i in range(MAX_SELECTED_ENTRIES - 1)]]

    response = client.get(f"/api/journals/{journal.id}/export", params={"entry_id": ids})

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {entry.id}


def test_single_entry_export(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    wanted = make_entry(app_db, journal)
    make_entry(app_db, journal)
    login_as(client, app_db, journaler)

    response = client.get(f"/api/entries/{wanted.id}/export")

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {wanted.id}
    assert manifest_in(response.content)["scope"]["kind"] == "entry"


def test_single_entry_export_respects_visibility(client: TestClient, app_db: Session) -> None:
    """Knowing an entry id is not permission to export it.

    The route reads the row to learn its journal, then hands the id back through the same
    predicate — so a viewer naming a private entry gets the same answer as one naming an id
    that does not exist.
    """
    journaler = make_person(app_db, name="Ruth")
    viewer = make_person(app_db, name="Ann")
    journal = make_journal(app_db, journaler)
    make_audience(app_db, journal, [viewer], name="family", default=True)
    make_grant(app_db, journal, viewer)
    private = make_entry(app_db, journal, visibility=Visibility.private)
    login_as(client, app_db, viewer)

    response = client.get(f"/api/entries/{private.id}/export")

    assert response.status_code == 404
    assert response.json()["detail"] == "We couldn't find that memory."


def test_single_entry_export_of_an_unknown_id(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Ruth")
    make_journal(app_db, journaler)
    login_as(client, app_db, journaler)

    response = client.get("/api/entries/does-not-exist/export")

    assert response.status_code == 404
    assert response.json()["detail"] == "We couldn't find that memory."


def test_temp_file_is_cleaned_up(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The `BackgroundTask` must actually run — otherwise every download leaks an archive."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)
    login_as(client, app_db, journaler)
    temp_dir = isolated_temp_dir(monkeypatch, tmp_path)
    before = set(temp_dir.glob("tmp*.zip"))

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 200, response.text
    assert set(temp_dir.glob("tmp*.zip")) - before == set()


def test_single_entry_export_requires_a_session(client: TestClient) -> None:
    """The journal route's 401 test has a sibling: `/entries/{id}/export` carries the same
    dependency, but that is an assumption worth pinning rather than trusting by proximity."""
    response = client.get("/api/entries/whatever/export")

    assert response.status_code == 401


def test_export_revoked_session_is_rejected(client: TestClient, app_db: Session) -> None:
    """A session valid at the start of the request lifecycle but revoked since must not
    still open the door — mirrors `test_auth.py::test_dependency_revoked_session_401`."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)
    login_as(client, app_db, journaler)
    app_db.query(DeviceSession).filter_by(person_id=journaler.id).one().revoked_at = utcnow()
    app_db.commit()

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 401


def test_selection_entry_id_from_another_journal_is_silently_excluded(
    client: TestClient, app_db: Session
) -> None:
    """An id that names a real entry, just not one in *this* journal, must behave exactly
    like an id that names nothing — not surface a cross-journal read as a partial match."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    own_entry = make_entry(app_db, journal)
    other_journaler = make_person(app_db, name="Nan")
    other_journal = make_journal(app_db, other_journaler)
    foreign_entry = make_entry(app_db, other_journal)
    login_as(client, app_db, journaler)

    response = client.get(
        f"/api/journals/{journal.id}/export",
        params={"entry_id": [own_entry.id, foreign_entry.id]},
    )

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {own_entry.id}


def test_selection_duplicate_entry_ids_export_once(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    entry = make_entry(app_db, journal)
    login_as(client, app_db, journaler)

    response = client.get(
        f"/api/journals/{journal.id}/export", params={"entry_id": [entry.id, entry.id]}
    )

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {entry.id}


def test_selection_by_occurred_from_only(client: TestClient, app_db: Session) -> None:
    """Only the lower bound set: everything on or after it, with no upper bound to narrow it
    back down — the two query params must not require each other to take effect."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    early = make_entry(app_db, journal, title="early")
    early.occurred_start = date(1955, 1, 1)
    late = make_entry(app_db, journal, title="late")
    late.occurred_start = date(1990, 1, 1)
    app_db.commit()
    login_as(client, app_db, journaler)

    response = client.get(
        f"/api/journals/{journal.id}/export", params={"occurred_from": "1970-01-01"}
    )

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {late.id}
    assert manifest_in(response.content)["scope"]["kind"] == "selection"


def test_selection_by_occurred_to_only(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    early = make_entry(app_db, journal, title="early")
    early.occurred_start = date(1955, 1, 1)
    late = make_entry(app_db, journal, title="late")
    late.occurred_start = date(1990, 1, 1)
    app_db.commit()
    login_as(client, app_db, journaler)

    response = client.get(
        f"/api/journals/{journal.id}/export", params={"occurred_to": "1970-01-01"}
    )

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {early.id}


def test_selection_dates_equal_is_a_single_day_not_rejected(
    client: TestClient, app_db: Session
) -> None:
    """`from > to` is rejected; `from == to` is a legitimate one-day window and must pass
    straight through, matching entries on exactly that day inclusive on both ends."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    on_day = make_entry(app_db, journal, title="on-day")
    on_day.occurred_start = date(1972, 6, 1)
    off_day = make_entry(app_db, journal, title="off-day")
    off_day.occurred_start = date(1972, 6, 2)
    app_db.commit()
    login_as(client, app_db, journaler)

    response = client.get(
        f"/api/journals/{journal.id}/export",
        params={"occurred_from": "1972-06-01", "occurred_to": "1972-06-01"},
    )

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {on_day.id}


def test_era_label_empty_string_forces_selection_scope(client: TestClient, app_db: Session) -> None:
    """`era_label=""` is present, not absent — `export_journal`'s own narrowing check reads
    `era_label is None`, so an explicit empty value must flip the scope to `selection` and
    filter for a literal empty label rather than being folded into "no filter"."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)  # era_label defaults to None, not ""
    login_as(client, app_db, journaler)

    response = client.get(f"/api/journals/{journal.id}/export", params={"era_label": ""})

    assert response.status_code == 200, response.text
    manifest = manifest_in(response.content)
    assert manifest["scope"]["kind"] == "selection"
    assert manifest["scope"]["era_label"] == ""
    assert entry_ids_in(response.content) == set()


def test_single_entry_export_of_trashed_entry_by_its_journaler(
    client: TestClient, app_db: Session
) -> None:
    """The Journaler's own trash is visible to the Journaler (that is what makes the 30-day
    restore window usable), so `/entries/{id}/export` must not treat "trashed" as "gone"
    for the one person who is still allowed to see it."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    trashed = make_entry(app_db, journal)
    soft_delete(trashed)
    app_db.commit()
    login_as(client, app_db, journaler)

    response = client.get(f"/api/entries/{trashed.id}/export")

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {trashed.id}
    manifest = manifest_in(response.content)
    assert manifest["includes_trash"] is True
    assert manifest["includes_drafts"] is False


def test_single_entry_export_of_a_draft_by_its_journaler(
    client: TestClient, app_db: Session
) -> None:
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    draft = make_entry(app_db, journal, status=EntryStatus.draft)
    login_as(client, app_db, journaler)

    response = client.get(f"/api/entries/{draft.id}/export")

    assert response.status_code == 200, response.text
    assert entry_ids_in(response.content) == {draft.id}
    manifest = manifest_in(response.content)
    assert manifest["includes_drafts"] is True
    assert manifest["includes_trash"] is False


def test_content_disposition_all_non_ascii_name_falls_back_to_journal(
    client: TestClient, app_db: Session
) -> None:
    """`_SLUG_COLLAPSE` strips anything outside `[a-z0-9]`; a display name with nothing in
    that range collapses to the empty string, and the `or "journal"` fallback must catch it
    rather than emitting a bare `evertold--2026-08-04.zip`."""
    journaler = make_person(app_db, name="田中太郎")
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)
    login_as(client, app_db, journaler)

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 200, response.text
    filename = filename_in(response.headers["content-disposition"])
    assert SAFE_FILENAME.match(filename), filename
    assert filename.startswith("evertold-journal-")


def test_content_disposition_long_name_is_truncated(client: TestClient, app_db: Session) -> None:
    journaler = make_person(app_db, name="a" * 60)
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)
    login_as(client, app_db, journaler)

    response = client.get(f"/api/journals/{journal.id}/export")

    assert response.status_code == 200, response.text
    filename = filename_in(response.headers["content-disposition"])
    assert SAFE_FILENAME.match(filename), filename
    slug = filename.removeprefix("evertold-").rsplit("-", 3)[0]
    assert slug == "a" * 40


def test_no_temp_file_leaked_on_a_400(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The guards in `export_journal` run before `build_export` is ever called, so a rejected
    request must never create (let alone leak) a temp archive."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    make_entry(app_db, journal)
    login_as(client, app_db, journaler)
    temp_dir = isolated_temp_dir(monkeypatch, tmp_path)
    before = set(temp_dir.glob("tmp*.zip"))

    response = client.get(
        f"/api/journals/{journal.id}/export",
        params={"occurred_from": "1990-01-01", "occurred_to": "1955-01-01"},
    )

    assert response.status_code == 400
    assert set(temp_dir.glob("tmp*.zip")) - before == set()


def test_concurrent_exports_of_the_same_journal_each_succeed_and_clean_up(
    client: TestClient, app_db: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Two overlapping downloads of the same journal must not share, race on, or clobber
    each other's temp file — each `NamedTemporaryFile` call mints its own unique name, and
    each response's `BackgroundTask` must delete only the one it streamed."""
    journaler = make_person(app_db, name="Ruth")
    journal = make_journal(app_db, journaler)
    entry = make_entry(app_db, journal)
    login_as(client, app_db, journaler)
    temp_dir = isolated_temp_dir(monkeypatch, tmp_path)
    before = set(temp_dir.glob("tmp*.zip"))

    def fetch() -> bytes:
        response = client.get(f"/api/journals/{journal.id}/export")
        assert response.status_code == 200, response.text
        return response.content

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: fetch(), range(4)))

    for payload in results:
        assert entry_ids_in(payload) == {entry.id}
    assert set(temp_dir.glob("tmp*.zip")) - before == set()
