"""Schema-shape smoke tests for the ORM model package.

These tests build a throwaway in-memory engine directly instead of going through
`evertold.db.build_engine()`. That is deliberate and scoped to schema-shape testing:
the plan-notes rule "never build an engine outside db.py" governs *application*
engines, which must carry the WAL/pragma setup. Nothing here exercises app behaviour.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from evertold.models import (
    Audience,
    Base,
    DeviceSession,
    Entry,
    EntryShare,
    Grant,
    GrantRole,
    Journal,
    Person,
    RevCounter,
    SyncOp,
    new_id,
)

EXPECTED_TABLES = {
    "app_setting",
    "person",
    "device_session",
    "link_token",
    "journal",
    "grant",
    "audience",
    "audience_member",
    "entry",
    "entry_share",
    "prompt",
    "reservoir_prompt",
    "life_fact",
    "notification",
    "email_job",
    "sync_op",
    "rev_counter",
}


@pytest.fixture
def engine() -> Iterator[sa.Engine]:
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def test_create_all_builds_every_table(engine: sa.Engine) -> None:
    assert set(sa.inspect(engine).get_table_names()) >= EXPECTED_TABLES


def test_new_id_is_uuid7_and_sortable() -> None:
    ids = [new_id() for _ in range(200)]
    assert all(len(value) == 36 for value in ids)
    assert all(uuid.UUID(value).version == 7 for value in ids)
    assert ids == sorted(ids)


def test_utc_datetime_rejects_naive(engine: sa.Engine) -> None:
    with Session(engine) as session:
        session.add(Person(display_name="x", created_at=datetime(2026, 1, 1)))  # noqa: DTZ001
        with pytest.raises(StatementError) as excinfo:
            session.flush()
    assert isinstance(excinfo.value.orig, ValueError)


def test_utc_datetime_round_trips_aware(engine: sa.Engine) -> None:
    created = datetime(2026, 1, 1, 12, tzinfo=UTC)
    with Session(engine) as session:
        person = Person(display_name="x", created_at=created)
        session.add(person)
        session.commit()
        session.expire_all()
        assert person.created_at == created
        assert person.created_at.tzinfo is UTC


def _seed_entry(session: Session) -> tuple[Person, Entry, Audience]:
    person = Person(display_name="journaler")
    session.add(person)
    session.flush()
    journal = Journal(journaler_person_id=person.id, title="J")
    session.add(journal)
    session.flush()
    entry = Entry(journal_id=journal.id, body="hello")
    audience = Audience(journal_id=journal.id, name="family")
    session.add_all([entry, audience])
    session.flush()
    return person, entry, audience


@pytest.mark.parametrize("both_targets", [True, False])
def test_entry_share_xor_constraint(engine: sa.Engine, both_targets: bool) -> None:
    with Session(engine) as session:
        person, entry, audience = _seed_entry(session)
        share = EntryShare(
            entry_id=entry.id,
            audience_id=audience.id if both_targets else None,
            person_id=person.id if both_targets else None,
        )
        session.add(share)
        with pytest.raises(IntegrityError):
            session.flush()


@pytest.mark.parametrize("target", ["audience_id", "person_id"])
def test_entry_share_xor_constraint_single_target_succeeds(engine: sa.Engine, target: str) -> None:
    with Session(engine) as session:
        person, entry, audience = _seed_entry(session)
        kwargs: dict[str, str | None] = {
            "entry_id": entry.id,
            "audience_id": None,
            "person_id": None,
        }
        kwargs[target] = audience.id if target == "audience_id" else person.id
        share = EntryShare(**kwargs)
        session.add(share)
        session.flush()  # exactly one target set: CHECK constraint must allow it
        assert getattr(share, target) is not None


@pytest.mark.parametrize(
    "offset_hours",
    [-5, -4, 0, 9, 14],
    # -5/-4 double as a DST-transition proxy: identical wall-clock fields, different
    # offsets (e.g. EST vs EDT), must still normalize to distinct UTC instants.
    # 0 uses a non-UTC-singleton tzinfo with a zero offset (still "aware", per the code's
    # own tzinfo.utcoffset() check rather than an `is UTC` identity check).
)
def test_utc_datetime_normalizes_non_utc_aware_offsets(
    engine: sa.Engine, offset_hours: int
) -> None:
    created = datetime(2026, 1, 1, 7, 0, tzinfo=timezone(timedelta(hours=offset_hours)))
    with Session(engine) as session:
        person = Person(display_name="x", created_at=created)
        session.add(person)
        session.commit()
        session.expire_all()
        assert person.created_at == created.astimezone(UTC)
        assert person.created_at.tzinfo is UTC


@pytest.mark.parametrize(
    "value", [datetime.min.replace(tzinfo=UTC), datetime.max.replace(tzinfo=UTC)]
)
def test_utc_datetime_round_trips_aware_min_max(engine: sa.Engine, value: datetime) -> None:
    with Session(engine) as session:
        person = Person(display_name="x", created_at=value)
        session.add(person)
        session.commit()
        session.expire_all()
        assert person.created_at == value
        assert person.created_at.tzinfo is UTC


@pytest.mark.parametrize("value", [datetime.min, datetime.max])
def test_utc_datetime_rejects_naive_boundaries(engine: sa.Engine, value: datetime) -> None:
    with Session(engine) as session:
        session.add(Person(display_name="x", created_at=value))
        with pytest.raises(StatementError) as excinfo:
            session.flush()
    assert isinstance(excinfo.value.orig, ValueError)


def test_utc_datetime_none_round_trips(engine: sa.Engine) -> None:
    with Session(engine) as session:
        person = Person(display_name="x")
        session.add(person)
        session.commit()
        session.expire_all()
        assert person.email_verified_at is None


def test_journal_default_audience_id_accepts_dangling_reference(engine: sa.Engine) -> None:
    """default_audience_id is deliberately FK-less (journal<->audience cycle); the
    service layer validates it in a later phase, so no constraint should fire here."""
    with Session(engine) as session:
        person = Person(display_name="journaler")
        session.add(person)
        session.flush()
        journal = Journal(
            journaler_person_id=person.id, title="J", default_audience_id="does-not-exist"
        )
        session.add(journal)
        session.flush()
        assert journal.default_audience_id == "does-not-exist"


def test_entry_answered_prompt_id_accepts_dangling_reference(engine: sa.Engine) -> None:
    """answered_prompt_id is deliberately FK-less (entry<->prompt cycle); same rationale
    as journal.default_audience_id above."""
    with Session(engine) as session:
        _, entry, _ = _seed_entry(session)
        entry.answered_prompt_id = "does-not-exist"
        session.flush()
        assert entry.answered_prompt_id == "does-not-exist"


def test_sync_mixin_rev_defaults_to_zero(engine: sa.Engine) -> None:
    with Session(engine) as session:
        _, entry, _ = _seed_entry(session)
        assert entry.rev == 0


# SQLAlchemy warns that a pk column has no default generator — which is exactly the
# design here (the client supplies the op uuid) and exactly what this test provokes.
@pytest.mark.filterwarnings("ignore:Column 'sync_op.id':sqlalchemy.exc.SAWarning")
def test_sync_op_without_id_raises(engine: sa.Engine) -> None:
    """SyncOp.id is the client-generated idempotency key and has no server default;
    omitting it must fail loudly rather than silently persisting a NULL row."""
    with Session(engine) as session:
        device = DeviceSession(person_id=new_id(), token_hash="t" * 64, label="phone")
        session.add(device)
        session.flush()
        op = SyncOp(device_session_id=device.id)
        session.add(op)
        with pytest.raises(IntegrityError):
            session.flush()


def test_rev_counter_id_one_succeeds(engine: sa.Engine) -> None:
    with Session(engine) as session:
        session.add(RevCounter(id=1, value=0))
        session.flush()


@pytest.mark.parametrize("bad_id", [0, 2, -1])
def test_rev_counter_rejects_non_singleton_id(engine: sa.Engine, bad_id: int) -> None:
    with Session(engine) as session:
        session.add(RevCounter(id=bad_id, value=0))
        with pytest.raises(IntegrityError):
            session.flush()


def test_enum_check_constraint_rejects_invalid_value_at_db_level(engine: sa.Engine) -> None:
    """Bypass the ORM's Python-side validate_strings check entirely (raw SQL) to prove
    the portable CHECK constraint DDL itself, not just client-side validation, guards
    the column."""
    with engine.connect() as conn, pytest.raises(IntegrityError):
        conn.execute(
            sa.text('INSERT INTO "grant" (journal_id, person_id, role) VALUES (:j, :p, :r)'),
            {"j": "j1", "p": "p1", "r": "bogus"},
        )


def test_enum_validate_strings_rejects_invalid_value_via_orm(engine: sa.Engine) -> None:
    with Session(engine) as session:
        person = Person(display_name="journaler")
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J")
        session.add(journal)
        session.flush()
        entry = Entry(journal_id=journal.id, body="x")
        entry.status = "bogus"
        session.add(entry)
        with pytest.raises(StatementError):
            session.flush()


def test_enum_value_stored_as_declared_value_not_member_name(engine: sa.Engine) -> None:
    with Session(engine) as session:
        person = Person(display_name="journaler")
        session.add(person)
        session.flush()
        journal = Journal(journaler_person_id=person.id, title="J")
        session.add(journal)
        session.flush()
        grant = Grant(journal_id=journal.id, person_id=person.id, role=GrantRole.steward)
        session.add(grant)
        session.commit()
        journal_id = journal.id
    with engine.connect() as conn:
        stored = conn.execute(
            sa.text('SELECT role FROM "grant" WHERE journal_id = :j'), {"j": journal_id}
        ).scalar_one()
    assert stored == "steward"
    assert stored == GrantRole.steward.value
