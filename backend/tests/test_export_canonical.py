"""Canonical JSON: byte-stability, unicode, aware-UTC enforcement, and per-record field sets."""

from datetime import date, datetime, timedelta, timezone, tzinfo

import pytest
from factories import (
    make_audience,
    make_entry,
    make_grant,
    make_journal,
    make_life_fact,
    make_person,
    make_steward,
    share_entry,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from evertold.export.canonical import (
    audience_member_record,
    audience_record,
    dump_json,
    entry_record,
    entry_share_record,
    grant_record,
    iso_utc,
    journal_record,
    life_fact_record,
    person_record,
    prompt_record,
)
from evertold.models import (
    AudienceMember,
    Cadence,
    Entry,
    EntryStatus,
    GrantRole,
    LifeFactKind,
    LifeFactStatus,
    OccurredPrecision,
    Prompt,
    PromptSource,
    PromptState,
    Relation,
    Visibility,
)
from evertold.models.base import utcnow


def test_dump_json_is_byte_stable() -> None:
    first = {"a": 1, "b": {"y": 2, "x": 1}}
    second = {"b": {"x": 1, "y": 2}, "a": 1}

    output = dump_json(first)

    assert output == dump_json(second)
    assert output.endswith(b"\n")


def test_dump_json_keeps_unicode_readable() -> None:
    output = dump_json({"name": "Zoë"})

    assert "Zoë".encode() in output
    assert b"\\u00e9" not in output


def test_iso_utc_rejects_naive() -> None:
    with pytest.raises(ValueError, match="naive datetime rejected"):
        iso_utc(datetime(2026, 1, 1))


def test_iso_utc_normalises_to_utc() -> None:
    aware = datetime(2026, 1, 1, 10, 0, tzinfo=timezone(timedelta(hours=5)))

    result = iso_utc(aware)

    assert result is not None
    assert result.endswith("+00:00")
    assert result.startswith("2026-01-01T05:00:00")


def test_person_record_never_carries_a_password(db_session: Session) -> None:
    steward = make_steward(db_session)

    record = person_record(steward)

    assert "password_hash" not in record
    assert set(record) == {
        "id",
        "display_name",
        "is_steward",
        "email",
        "email_verified_at",
        "phone",
        "created_at",
    }


def test_entry_record_field_set(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = Entry(
        journal_id=journal.id,
        status=EntryStatus.published,
        visibility=Visibility.standing,
        occurred_precision=OccurredPrecision.exact,
        occurred_start=date(2020, 5, 1),
        body="hello",
    )
    db_session.add(entry)
    db_session.commit()

    record = entry_record(entry)

    assert set(record) == {
        "id",
        "journal_id",
        "title",
        "body",
        "status",
        "visibility",
        "occurred_precision",
        "occurred_start",
        "occurred_end",
        "era_label",
        "answered_prompt_id",
        "telling_group_id",
        "conflict_of_entry_id",
        "rev",
        "created_at",
        "updated_at",
        "deleted_at",
    }
    assert record["status"] == "published"
    assert record["visibility"] == "standing"
    assert record["occurred_precision"] == "exact"
    assert record["occurred_start"] == "2020-05-01"


def test_entry_record_omits_derived_prompt_text(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    prompt = Prompt(
        journal_id=journal.id,
        source=PromptSource.custom,
        template_text="Your question?",
        rendered_text="Your question?",
    )
    db_session.add(prompt)
    db_session.flush()
    entry = Entry(journal_id=journal.id, body="hello", answered_prompt_id=prompt.id)
    db_session.add(entry)
    db_session.commit()

    record = entry_record(entry)

    assert "answered_prompt_text" not in record


def test_prompt_record_keeps_render_context(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    context = {"fact_ids": ["f1"], "missing": ["hometown"], "era": [1955, 1961], "engine": 1}
    prompt = Prompt(
        journal_id=journal.id,
        source=PromptSource.custom,
        template_text="Your question?",
        rendered_text="Your question?",
        render_context=context,
    )
    db_session.add(prompt)
    db_session.commit()

    record = prompt_record(prompt)

    assert dump_json(record["render_context"]) == dump_json(context)


def test_life_fact_record_nullable_enum(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    fact = make_life_fact(db_session, journal, relation=None)

    record = life_fact_record(fact)

    assert record["relation"] is None
    assert record["relation"] != "None"


def test_every_record_is_json_dumpable(db_session: Session) -> None:
    journaler = make_person(db_session)
    viewer = make_person(db_session, name="V")
    journal = make_journal(db_session, journaler)
    audience = make_audience(db_session, journal, [viewer])
    grant = make_grant(db_session, journal, viewer)
    entry = make_entry(db_session, journal)
    share = share_entry(db_session, entry, audience=audience)
    prompt = Prompt(
        journal_id=journal.id,
        source=PromptSource.custom,
        template_text="Your question?",
        rendered_text="Your question?",
    )
    db_session.add(prompt)
    db_session.commit()
    fact = make_life_fact(db_session, journal)
    member = db_session.execute(
        select(AudienceMember).where(AudienceMember.audience_id == audience.id)
    ).scalar_one()

    records = [
        journal_record(journal),
        person_record(journaler),
        grant_record(grant),
        audience_record(audience),
        audience_member_record(member),
        entry_record(entry),
        entry_share_record(share),
        prompt_record(prompt),
        life_fact_record(fact),
    ]

    for record in records:
        assert dump_json(record).endswith(b"\n")


def test_journal_record_field_set_and_non_default_cadence(db_session: Session) -> None:
    journaler = make_person(db_session)
    viewer = make_person(db_session, name="V")
    journal = make_journal(db_session, journaler)
    audience = make_audience(db_session, journal, [viewer], default=True)
    journal.cadence = Cadence.every_n_days
    journal.cadence_n = 3
    db_session.commit()

    record = journal_record(journal)

    assert set(record) == {
        "id",
        "journaler_person_id",
        "title",
        "default_audience_id",
        "cadence",
        "cadence_n",
        "timezone",
        "created_at",
    }
    assert record["cadence"] == "every_n_days"
    assert record["cadence_n"] == 3
    assert record["default_audience_id"] == audience.id


def test_grant_record_field_set_and_non_default_role(db_session: Session) -> None:
    journaler = make_person(db_session)
    viewer = make_person(db_session, name="V")
    journal = make_journal(db_session, journaler)
    grant = make_grant(db_session, journal, viewer, role=GrantRole.steward)

    record = grant_record(grant)

    assert set(record) == {"journal_id", "person_id", "role"}
    assert record["role"] == "steward"


def test_audience_and_audience_member_record_field_sets(db_session: Session) -> None:
    journaler = make_person(db_session)
    viewer = make_person(db_session, name="V")
    journal = make_journal(db_session, journaler)
    audience = make_audience(db_session, journal, [viewer])
    member = db_session.execute(
        select(AudienceMember).where(AudienceMember.audience_id == audience.id)
    ).scalar_one()

    audience_rec = audience_record(audience)
    member_rec = audience_member_record(member)

    assert set(audience_rec) == {"id", "journal_id", "name"}
    assert set(member_rec) == {"audience_id", "person_id"}
    assert member_rec["person_id"] == viewer.id
    assert member_rec["audience_id"] == audience.id


def test_entry_share_record_covers_both_xor_branches(db_session: Session) -> None:
    """`EntryShare` enforces `audience_id XOR person_id` at the DB — the record function
    must carry both possible shapes through untouched, including the null half."""
    journaler = make_person(db_session)
    viewer = make_person(db_session, name="V")
    journal = make_journal(db_session, journaler)
    audience = make_audience(db_session, journal, [viewer])
    entry = make_entry(db_session, journal)
    audience_share = share_entry(db_session, entry, audience=audience)
    person_share = share_entry(db_session, entry, person=viewer)

    audience_rec = entry_share_record(audience_share)
    person_rec = entry_share_record(person_share)

    assert set(audience_rec) == {"id", "entry_id", "audience_id", "person_id"}
    assert audience_rec["audience_id"] == audience.id
    assert audience_rec["person_id"] is None
    assert person_rec["audience_id"] is None
    assert person_rec["person_id"] == viewer.id


def test_entry_record_covers_draft_private_and_range_precision(db_session: Session) -> None:
    """The earlier `test_entry_record_field_set` only exercises the default
    published/standing/exact combination; the other enum members need their own coverage."""
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    entry = make_entry(db_session, journal, status=EntryStatus.draft, visibility=Visibility.private)
    entry.occurred_precision = OccurredPrecision.range
    entry.occurred_start = date(2020, 1, 1)
    entry.occurred_end = date(2020, 12, 31)
    entry.era_label = "childhood"
    db_session.commit()

    record = entry_record(entry)

    assert record["status"] == "draft"
    assert record["visibility"] == "private"
    assert record["occurred_precision"] == "range"
    assert record["occurred_start"] == "2020-01-01"
    assert record["occurred_end"] == "2020-12-31"
    assert record["era_label"] == "childhood"


def test_prompt_record_field_set_and_non_default_source_and_state(db_session: Session) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    prompt = Prompt(
        journal_id=journal.id,
        source=PromptSource.followup,
        state=PromptState.snoozed,
        template_text="Your question?",
        rendered_text="Your question?",
        snooze_until=utcnow() + timedelta(days=1),
        position=5,
    )
    db_session.add(prompt)
    db_session.commit()

    record = prompt_record(prompt)

    assert set(record) == {
        "id",
        "journal_id",
        "author_person_id",
        "source",
        "template_text",
        "rendered_text",
        "category",
        "parent_prompt_id",
        "about_entry_id",
        "telling_group_id",
        "reservoir_prompt_id",
        "source_fact_id",
        "render_context",
        "state",
        "visibility",
        "snooze_until",
        "offered_at",
        "position",
        "rev",
        "created_at",
        "updated_at",
        "deleted_at",
    }
    assert record["source"] == "followup"
    assert record["state"] == "snoozed"
    assert record["snooze_until"] is not None
    assert record["position"] == 5
    assert record["visibility"] == "private"


def test_life_fact_record_field_set_and_non_default_kind_status_relation(
    db_session: Session,
) -> None:
    journaler = make_person(db_session)
    journal = make_journal(db_session, journaler)
    fact = make_life_fact(
        db_session,
        journal,
        kind=LifeFactKind.event,
        relation=Relation.friend,
        status=LifeFactStatus.suggested,
    )
    fact.start_year = 1980
    fact.end_year = 1985
    fact.death_year = 1990
    db_session.commit()

    record = life_fact_record(fact)

    assert set(record) == {
        "id",
        "journal_id",
        "kind",
        "relation",
        "role",
        "name",
        "birth_year",
        "death_year",
        "start_year",
        "end_year",
        "details",
        "status",
        "suggested_by_person_id",
        "rev",
        "created_at",
        "updated_at",
        "deleted_at",
    }
    assert record["kind"] == "event"
    assert record["relation"] == "friend"
    assert record["status"] == "suggested"
    assert record["start_year"] == 1980
    assert record["end_year"] == 1985
    assert record["death_year"] == 1990


def test_dump_json_rejects_non_json_native_values() -> None:
    """Documents the module docstring's own caveat: a value `json` cannot natively encode
    (here, a plain object) raises rather than degrading gracefully."""

    class _NotJson:
        pass

    with pytest.raises(TypeError):
        dump_json({"x": _NotJson()})


def test_dump_json_allows_non_finite_floats_as_non_strict_json() -> None:
    """Characterizes current behavior: `json.dumps` defaults to `allow_nan=True`, so NaN and
    Infinity are encoded as bare `NaN`/`Infinity`/`-Infinity` tokens. Those are not valid per
    strict JSON (RFC 8259) and would fail a strict parser reading an archive back in — dump_json
    does not guard against this even though it exists specifically to make archive bytes
    well-defined."""
    output = dump_json({"nan": float("nan"), "inf": float("inf"), "neg_inf": float("-inf")})

    text = output.decode("utf-8")
    assert "NaN" in text
    assert "Infinity" in text
    assert "-Infinity" in text


def test_iso_utc_does_not_reject_a_tzinfo_with_no_real_offset() -> None:
    """`UTCDateTime.process_bind_param` (models/base.py) rejects a datetime whose tzinfo
    reports no offset via `value.tzinfo.utcoffset(value) is None`, treating it the same as a
    naive datetime. `iso_utc` only checks `value.tzinfo is None` and does not repeat that
    second check. The result: `.astimezone(UTC)` on such a value does not raise — Python's
    astimezone() silently falls back to interpreting it in the *host machine's local
    timezone*. This is a real gap relative to the sibling guard: the module docstring says
    iso_utc exists because "a caller constructing a record from a freshly built (not yet
    flushed) object can hand over anything," and this is exactly the shape of "anything" the
    stricter sibling check would have caught."""

    class _NoOffsetTz(tzinfo):
        def utcoffset(self, dt: datetime | None) -> timedelta | None:
            return None

        def dst(self, dt: datetime | None) -> timedelta | None:
            return None

        def tzname(self, dt: datetime | None) -> str | None:
            return None

    broken = datetime(2026, 1, 1, 12, 0, tzinfo=_NoOffsetTz())

    # Documents the gap rather than asserting desired behavior: this does NOT raise today.
    result = iso_utc(broken)

    assert result is not None
