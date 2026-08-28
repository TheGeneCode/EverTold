"""Sync conventions: rev stamping, tombstones, and their transactional behaviour."""

from datetime import UTC, date, datetime
from typing import get_args, get_protocol_members

import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from evertold import db
from evertold.api.schemas import EntryOut, SyncOpIn, SyncPullOut
from evertold.models import Entry, Journal, LifeFact, LifeFactKind, Person, Prompt, PromptSource
from evertold.sync.ops import OpEnvelope, SyncEntity
from evertold.sync.revision import next_rev, restore, soft_delete, touch


def _make_journal(session: Session) -> Journal:
    person = Person(display_name="Nan")
    session.add(person)
    session.flush()
    journal = Journal(journaler_person_id=person.id, title="Nan's journal")
    session.add(journal)
    session.flush()
    return journal


def _make_entry(session: Session) -> Entry:
    journal = _make_journal(session)
    entry = Entry(journal_id=journal.id, body="the day we moved house")
    session.add(entry)
    return entry


def _counter_value(session: Session) -> int:
    return session.execute(text("SELECT value FROM rev_counter WHERE id = 1")).scalar_one()


def test_insert_stamps_rev_and_updated_at(db_session: Session) -> None:
    entry = _make_entry(db_session)
    db_session.commit()

    assert entry.rev == 1
    assert entry.updated_at.tzinfo is UTC
    assert entry.created_at.tzinfo is UTC


def test_each_write_increments_rev(db_session: Session) -> None:
    entry = _make_entry(db_session)
    db_session.commit()
    first_updated_at = entry.updated_at

    entry.body = "the day we moved house, in the rain"
    db_session.commit()

    assert entry.rev == 2
    assert entry.updated_at >= first_updated_at


def test_multi_object_flush_gets_distinct_revs(db_session: Session) -> None:
    journal = _make_journal(db_session)
    entry = Entry(journal_id=journal.id, body="body")
    prompt = Prompt(
        journal_id=journal.id,
        source=PromptSource.custom,
        template_text="What was {place} like?",
        rendered_text="What was Leeds like?",
    )
    fact = LifeFact(journal_id=journal.id, kind=LifeFactKind.place, name="Leeds")
    db_session.add_all([entry, prompt, fact])
    db_session.commit()

    assert {entry.rev, prompt.rev, fact.rev} == {1, 2, 3}


def test_noop_flush_burns_no_rev(db_session: Session) -> None:
    entry = _make_entry(db_session)
    db_session.commit()

    entry.body = entry.body  # noqa: PLW0127 — deliberate no-op re-assignment
    db_session.commit()

    assert entry.rev == 1


def test_rev_sequence_is_global_across_tables(db_session: Session) -> None:
    entry = _make_entry(db_session)
    db_session.commit()
    assert entry.rev == 1

    fact = LifeFact(journal_id=entry.journal_id, kind=LifeFactKind.person, name="Grandad")
    db_session.add(fact)
    db_session.commit()

    # One sequence for every syncable row, not one per table.
    assert fact.rev == 2


def test_non_sync_tables_untouched(db_session: Session) -> None:
    db_session.add(Person(display_name="Steward"))
    db_session.commit()

    assert not hasattr(Person, "rev")
    assert _counter_value(db_session) == 0


def test_soft_delete_sets_tombstone_and_bumps_rev(db_session: Session) -> None:
    entry = _make_entry(db_session)
    db_session.commit()

    soft_delete(entry)
    db_session.commit()

    assert entry.deleted_at is not None
    assert entry.deleted_at.tzinfo is UTC
    assert entry.rev == 2


def test_restore_clears_tombstone_and_bumps_rev(db_session: Session) -> None:
    entry = _make_entry(db_session)
    db_session.commit()
    soft_delete(entry)
    db_session.commit()

    restore(entry)
    db_session.commit()

    assert entry.deleted_at is None
    assert entry.rev == 3


def test_rev_rolls_back_with_transaction(db_session: Session) -> None:
    """Committed revs must strictly increase across a rollback.

    Whether the rolled-back flush consumes a counter value is an implementation detail —
    the counter update lives in the same transaction, so it rolls back with it. The
    invariant that matters for sync is monotonicity, so that is what is asserted; a gap
    would be harmless, revs going backwards would not be.
    """
    entry = _make_entry(db_session)
    db_session.commit()
    assert entry.rev == 1

    entry.body = "an edit that never lands"
    db_session.flush()
    db_session.rollback()

    entry.body = "an edit that does land"
    db_session.commit()

    assert entry.rev > 1


def test_multiple_commits_after_rollback_stay_monotonic(db_session: Session) -> None:
    """Monotonicity must hold across a rollback followed by several further commits.

    Not just "one edit lands after a rollback" (already covered) — this checks that the
    counter keeps climbing correctly across a *sequence* of commits after the rollback,
    and that the row's rev always matches the counter's committed value exactly (no drift,
    no reuse of the rolled-back draw).
    """
    entry = _make_entry(db_session)
    db_session.commit()
    first = entry.rev
    assert first == 1

    entry.body = "never lands"
    db_session.flush()
    db_session.rollback()

    entry.body = "lands A"
    db_session.commit()
    second = entry.rev
    assert second > first
    assert _counter_value(db_session) == second

    entry.body = "lands B"
    db_session.commit()
    third = entry.rev
    assert third > second
    assert _counter_value(db_session) == third


def test_explicit_second_flush_with_no_changes_does_not_restamp(db_session: Session) -> None:
    """An explicit `flush()` with nothing dirty must not re-draw a rev for the same object.

    `stamp_sync_columns` fires on every `before_flush`, so a caller who flushes twice in one
    transaction (e.g. to get a generated id mid-transaction) must not burn a second rev on an
    object that had no further changes between the two flushes.
    """
    entry = _make_entry(db_session)
    db_session.flush()
    assert entry.rev == 1

    db_session.flush()  # nothing changed since the last flush
    assert entry.rev == 1

    db_session.commit()
    assert entry.rev == 1


def test_explicit_flush_then_genuine_change_then_flush_stamps_again(db_session: Session) -> None:
    """A genuine change made *between* two explicit flushes in one transaction stamps again."""
    entry = _make_entry(db_session)
    db_session.flush()
    assert entry.rev == 1

    entry.body = "changed mid-transaction"
    db_session.flush()
    assert entry.rev == 2

    db_session.commit()
    assert entry.rev == 2


def test_bulk_update_statement_bypasses_stamping(db_session: Session) -> None:
    """A Core `update()` statement skips the ORM unit of work — and the flush listener with it.

    This is intentional (documented in `stamp_sync_columns`'s docstring-adjacent comments):
    the listener only sees `session.new`/`session.dirty`, which bulk statements never
    populate. Any write path that needs sync stamping must go through the ORM, not raw
    `update()`/`text()` DML — this test pins that as a known, accepted gap, not a bug.
    """
    entry = _make_entry(db_session)
    db_session.commit()
    stamped_rev = entry.rev
    stamped_updated_at = entry.updated_at

    db_session.execute(update(Entry).where(Entry.id == entry.id).values(body="bulk-written"))
    db_session.commit()
    db_session.refresh(entry)

    assert entry.body == "bulk-written"
    assert entry.rev == stamped_rev
    assert entry.updated_at == stamped_updated_at


def test_added_then_expunged_before_flush_is_never_stamped(db_session: Session) -> None:
    """An object added then removed from the session before flush never reaches `session.new`.

    Confirms the expunge path can't leak a stray rev draw: since the object never
    participates in a flush, the counter must be untouched by it.
    """
    journal = _make_journal(db_session)
    counter_before = _counter_value(db_session)

    orphan = Entry(journal_id=journal.id, body="never persisted")
    db_session.add(orphan)
    db_session.expunge(orphan)

    assert orphan not in db_session.new
    db_session.commit()

    # The mixin's rev=0 default is applied by the ORM at INSERT time, not on
    # instantiation; since this object was expunged before ever flushing, the
    # attribute was never populated and reads back as None (not 0).
    assert orphan.rev is None
    assert _counter_value(db_session) == counter_before


def test_merge_of_changed_detached_instance_stamps_rev(db_session: Session) -> None:
    """`session.merge()` of a detached instance with a real change goes through `session.dirty`.

    Merge reconstructs ORM change-tracking state for the merged copy, so it must be treated
    identically to any other dirty, genuinely-modified object by the listener.
    """
    entry = _make_entry(db_session)
    db_session.commit()
    assert entry.rev == 1

    detached = Entry(
        id=entry.id,
        journal_id=entry.journal_id,
        body="merged body",
        rev=entry.rev,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
        deleted_at=entry.deleted_at,
    )
    merged = db_session.merge(detached)
    db_session.commit()

    assert merged.rev == 2
    assert merged.body == "merged body"


def test_different_column_change_on_flushed_row_stamps_rev(db_session: Session) -> None:
    """The no-op guard is a real modification check, not a same-value special case.

    `test_noop_flush_burns_no_rev` covers reassigning the *same* column to its existing
    value. This covers a genuine change to a *different* column on an already-flushed row,
    which must still stamp.
    """
    entry = _make_entry(db_session)
    db_session.commit()
    assert entry.rev == 1

    entry.title = "a title that was never set before"
    db_session.commit()

    assert entry.rev == 2


def test_equal_value_new_instance_date_field_is_noop_but_real_change_stamps(
    db_session: Session,
) -> None:
    """Reassigning a `date` column to an equal-but-different-instance value is a true no-op.

    SQLAlchemy's dirty tracking compares scalar attribute values by equality, not identity,
    so a freshly-constructed `date(2020, 1, 1)` replacing an existing `date(2020, 1, 1)`
    produces no history and the no-op guard correctly skips it. A genuinely different date
    on the same object still stamps.
    """
    entry = _make_entry(db_session)
    entry.occurred_start = date(2020, 1, 1)
    db_session.commit()
    assert entry.rev == 1

    entry.occurred_start = date(2020, 1, 1)  # new instance, equal value
    db_session.commit()
    assert entry.rev == 1

    entry.occurred_start = date(2020, 1, 2)  # genuinely different
    db_session.commit()
    assert entry.rev == 2


def test_equal_value_new_dict_instance_on_json_field_is_noop_but_real_change_stamps(
    db_session: Session,
) -> None:
    """Same equality-not-identity behaviour for a JSON dict column (`LifeFact.details`).

    A freshly-built dict with identical contents replacing the existing one is a no-op;
    changing the contents stamps. This matters because JSON columns are easy to
    round-trip through a new dict object (e.g. after a service-layer transform) without
    the caller intending a real change.
    """
    journal = _make_journal(db_session)
    fact = LifeFact(
        journal_id=journal.id,
        kind=LifeFactKind.place,
        name="Leeds",
        details={"note": "nice city"},
    )
    db_session.add(fact)
    db_session.commit()
    assert fact.rev == 1

    fact.details = {"note": "nice city"}  # new dict instance, equal contents
    db_session.commit()
    assert fact.rev == 1

    fact.details = {"note": "rainy city"}  # genuinely different contents
    db_session.commit()
    assert fact.rev == 2


def test_next_rev_raises_when_counter_row_missing(db_session: Session) -> None:
    """`next_rev` in isolation: a missing singleton row must raise, never stamp `None`.

    Not just through the ORM path — a missing `rev_counter` row must raise
    `NoResultFound` (from `scalar_one`), never silently return/stamp `rev=None`.
    """
    db_session.execute(text("DELETE FROM rev_counter WHERE id = 1"))
    db_session.commit()

    with pytest.raises(NoResultFound):
        next_rev(db_session)


def test_reset_engine_cycle_does_not_stack_listener(db_session: Session) -> None:
    """A `reset_engine()` + `get_engine()` cycle must re-register, not double-register.

    A stacked duplicate listener would draw two revs per write (e.g. jumping 1 -> 3 instead
    of 1 -> 2). This writes once before the cycle and once after, on a fresh session bound
    to the rebuilt engine/factory, and checks the increment is exactly 1.
    """
    entry = _make_entry(db_session)
    db_session.commit()
    assert entry.rev == 1

    db.reset_engine()
    db.get_engine()

    with db.session_scope() as session2:
        journal_id = session2.execute(text("SELECT id FROM journal LIMIT 1")).scalar_one()
        entry2 = Entry(journal_id=journal_id, body="after reset cycle")
        session2.add(entry2)
        session2.commit()

        assert entry2.rev == 2


def test_soft_delete_repeated_same_instant_is_noop_but_new_instant_stamps(
    monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    """`soft_delete` is unguarded, so repeated calls fall back to the flush listener's guard.

    Reassigning `deleted_at` to an equal-but-new-instance datetime (same instant) is a
    no-op; a later instant is a real change and stamps again. `utcnow` is monkeypatched so
    the "same instant" case is deterministic instead of depending on clock resolution
    between two back-to-back calls.
    """
    instant = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr("evertold.sync.revision.utcnow", lambda: datetime(2026, 1, 1, tzinfo=UTC))

    entry = _make_entry(db_session)
    db_session.commit()

    soft_delete(entry)
    db_session.commit()
    assert entry.rev == 2
    assert entry.deleted_at == instant

    soft_delete(entry)  # same instant again (new datetime instance, equal value)
    db_session.commit()
    assert entry.rev == 2  # no-op: value unchanged
    assert entry.deleted_at == instant

    later = datetime(2026, 1, 1, 0, 0, 1, tzinfo=UTC)
    monkeypatch.setattr("evertold.sync.revision.utcnow", lambda: later)
    soft_delete(entry)  # genuinely later instant
    db_session.commit()
    assert entry.rev == 3
    assert entry.deleted_at == later


def test_restore_without_prior_delete_burns_no_rev(db_session: Session) -> None:
    """`restore()` on a never-tombstoned row must be a true no-op.

    Regression test for a bug QA found: assigning `deleted_at = None` over the mixin's
    Python-side default still marks the object dirty, because that default was never a
    committed baseline `session.is_modified()` could compare against. The listener's
    no-op guard therefore could not catch it, and a defensive `restore()` burned a rev
    and pushed a no-op change to every client. `restore()` now guards on
    `deleted_at is not None` itself.
    """
    entry = _make_entry(db_session)
    db_session.commit()
    assert entry.deleted_at is None
    assert entry.rev == 1

    restore(entry)
    db_session.commit()

    assert entry.deleted_at is None
    assert entry.rev == 1


def test_restore_called_twice_second_call_is_noop(db_session: Session) -> None:
    """The second `restore()` on an already-restored row reassigns None -> None: a no-op."""
    entry = _make_entry(db_session)
    db_session.commit()
    soft_delete(entry)
    db_session.commit()

    restore(entry)
    db_session.commit()
    restored_rev = entry.rev
    assert entry.deleted_at is None

    restore(entry)  # already restored
    db_session.commit()

    assert entry.deleted_at is None
    assert entry.rev == restored_rev


def test_touch_stamps_a_row_nothing_on_the_row_changed(db_session: Session) -> None:
    """`touch` is for a change that lives *outside* the row — a share row replaced, say —
    which the listener cannot see and would otherwise skip as a no-op flush."""
    entry = _make_entry(db_session)
    db_session.commit()
    first_updated_at = entry.updated_at

    touch(entry)
    db_session.commit()

    assert entry.rev == 2
    assert entry.updated_at >= first_updated_at


def test_touch_draws_one_rev_even_alongside_a_real_change(db_session: Session) -> None:
    """One row, one rev per flush: touching a row that is already modified must not stamp twice."""
    entry = _make_entry(db_session)
    db_session.commit()

    entry.body = "the day we moved house, in the rain"
    touch(entry)
    db_session.commit()

    assert entry.rev == 2
    assert _counter_value(db_session) == 2


def test_sync_op_in_satisfies_op_envelope() -> None:
    """The Pydantic envelope the router validates must satisfy the domain Protocol.

    Nothing else enforces this: the backend toolchain is ruff + pytest with no type
    checker, so without this test the two shapes could drift apart silently and
    `sync/service.py` would be typed against a Protocol nobody implements.
    """
    op = SyncOpIn(op_id="op-1", entity="entry", action="create", entity_id="e-1")

    assert isinstance(op, OpEnvelope)


def test_op_envelope_members_match_the_schema_fields() -> None:
    """Drift in either direction is a failure.

    A field added to `SyncOpIn` that the dispatcher may read must appear on the Protocol,
    and a Protocol member with no backing field would type-check code that crashes at
    runtime.
    """
    assert get_protocol_members(OpEnvelope) == set(SyncOpIn.model_fields)


def test_op_envelope_declares_exactly_the_six_expected_members() -> None:
    """Pins the drift test above against a hardcoded set, not just a second dynamic one.

    `test_op_envelope_members_match_the_schema_fields` compares two computed sets — if a
    future refactor broke `get_protocol_members` (or `SyncOpIn.model_fields`) so that both
    sides degraded to the same wrong answer (e.g. both empty), that test would keep passing
    vacuously. Anchoring one side to a literal set closes that gap.
    """
    assert get_protocol_members(OpEnvelope) == {
        "op_id",
        "entity",
        "entity_id",
        "action",
        "payload",
        "base_rev",
    }


def test_object_missing_one_member_does_not_satisfy_op_envelope() -> None:
    """`isinstance(x, OpEnvelope)` must actually discriminate, not accept anything.

    A structural check that always returned True would make the two conformance tests
    above meaningless — this is the negative control: an object with five of the six
    members (missing `base_rev`) must fail.
    """

    class _AlmostAnOp:
        op_id = "op-1"
        entity = "entry"
        entity_id = "e-1"
        action = "create"
        payload: dict[str, object] = {}
        # base_rev deliberately omitted

    assert not isinstance(_AlmostAnOp(), OpEnvelope)


def test_runtime_checkable_isinstance_ignores_member_types() -> None:
    """Pins the documented limitation `OpEnvelope`'s docstring/handoff calls out: a
    `runtime_checkable` `Protocol` only checks that the named attributes exist, not their
    types.

    An object whose six attributes are all present but hold values of the *wrong* type
    (ints where strings/dicts are expected, a plain string where a Literal is expected)
    still satisfies `isinstance`. This is not a bug in `OpEnvelope` — Python's structural
    `Protocol` isinstance check cannot do better — but nothing pinned that the dispatcher's
    `op: OpEnvelope` annotation is a static-typing aid only, never a runtime type gate, and
    that no future change should start relying on `isinstance(op, OpEnvelope)` as one.
    """

    class _WrongTypesButRightNames:
        op_id = 12345
        entity = 999
        entity_id = None
        action = object()
        payload = "not a dict"
        base_rev = "not an int"

    assert isinstance(_WrongTypesButRightNames(), OpEnvelope)


def test_sync_pull_out_entries_carry_attachments() -> None:
    """`SyncPullOut.entries[*]` is `EntryOut`, and `EntryOut` carries `attachments`.

    Phase 4's whole design rests on attachment metadata riding the entry it belongs to
    rather than getting a pull arm of its own — this pins the wire shape that makes that
    true.
    """
    assert SyncPullOut.model_fields["entries"].annotation == list[EntryOut]
    assert "attachments" in EntryOut.model_fields


def test_sync_entity_has_no_attachment_member() -> None:
    """`"attachment"` is deliberately absent from the sync vocabulary.

    Attachments ride their entry's `rev` instead (see `EntryOut.attachments`). Adding
    `"attachment"` to `SyncEntity` would mean also adding a tombstone list, a Dexie store,
    and an op verb — a design change, not an extension — so this pins the absence rather
    than letting a future edit add it by accident.
    """
    assert "attachment" not in get_args(SyncEntity)
