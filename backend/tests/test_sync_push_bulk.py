"""The bulk outbox flush: what an elder's week offline costs when it finally syncs.

`sync/service.py::push` commits once per op by design, so this path is the single largest
consumer of commit latency in the app. Both tests here drive it at outbox scale.

Cost note: the FULL arm of the timing test performs _OPS real fsyncs and is the only place
the suite pays for the pragma change -- once per run, not per test. Every other test in the
suite gets *faster*, because they all commit against a real on-disk WAL database.
"""

import logging
import time

import sqlalchemy as sa
from factories import make_journal, make_person
from sqlalchemy.orm import Session

from evertold.api.schemas import SyncOpIn
from evertold.models import DeviceSession, Entry, SyncOp
from evertold.models.base import new_id
from evertold.sync.service import OpOutcome, push

logger = logging.getLogger(__name__)

# Sized to be a realistic week-offline flush (a Journaler writing a handful of entries a day
# with no connectivity) while keeping the FULL arm's burst of real fsyncs under a second on
# any SSD, so the timing test stays cheap enough to live in the normal suite.
_OPS = 60


def _flush_ops(
    session: Session,
    journal_id: str,
    person_id: str,
    device_session_id: str,
    count: int,
) -> tuple[float, list[OpOutcome]]:
    """Push `count` fresh entry-create ops and return `(elapsed_seconds, outcomes)`.

    Every op gets a new `op_id` and `entity_id`: a replayed `op_id` short-circuits in the
    ledger as a `duplicate` and would time nothing at all.
    """
    ops = [
        SyncOpIn(
            op_id=new_id(),
            entity="entry",
            action="create",
            entity_id=new_id(),
            payload={"journal_id": journal_id, "body": f"memory {index}"},
        )
        for index in range(count)
    ]
    started = time.perf_counter()
    outcomes = push(session, person_id, device_session_id, list(ops))
    return time.perf_counter() - started, outcomes


def _setup(session: Session) -> tuple[str, str, str]:
    """A Journaler, their journal, and a real device session row. Returns their ids.

    `SyncOp.device_session_id` is a foreign key, so without a live `device_session` row every
    per-op commit in `push` would fail on integrity rather than measure anything.
    """
    person = make_person(session, name="journaler")
    journal = make_journal(session, person)
    device_session = DeviceSession(
        person_id=person.id,
        token_hash=f"bulk-{new_id()}".ljust(64, "0")[:64],
        label="bulk flush device",
    )
    session.add(device_session)
    session.commit()
    return journal.id, person.id, device_session.id


def test_bulk_outbox_flush_applies_every_op(db_session: Session) -> None:
    journal_id, person_id, device_session_id = _setup(db_session)

    _, outcomes = _flush_ops(db_session, journal_id, person_id, device_session_id, _OPS)

    assert len(outcomes) == _OPS
    assert all(outcome.status == "applied" for outcome in outcomes)
    assert (
        db_session.execute(
            sa.select(sa.func.count()).select_from(Entry).where(Entry.journal_id == journal_id)
        ).scalar_one()
        == _OPS
    )
    assert db_session.execute(sa.select(sa.func.count()).select_from(SyncOp)).scalar_one() == _OPS


def test_push_with_empty_ops_list_writes_nothing(db_session: Session) -> None:
    """The min boundary: `_flush_ops` (and `push` underneath it) must handle zero ops as a
    true no-op rather than e.g. dividing by op count somewhere or committing an empty batch
    marker row."""
    journal_id, person_id, device_session_id = _setup(db_session)

    _, outcomes = _flush_ops(db_session, journal_id, person_id, device_session_id, 0)

    assert outcomes == []
    assert (
        db_session.execute(
            sa.select(sa.func.count()).select_from(Entry).where(Entry.journal_id == journal_id)
        ).scalar_one()
        == 0
    )
    assert db_session.execute(sa.select(sa.func.count()).select_from(SyncOp)).scalar_one() == 0


def test_push_single_op_applies_and_commits_once(db_session: Session) -> None:
    """Just above the min boundary: one op should behave identically to the bulk case scaled
    down, not hit some batch-only code path that only activates at N > 1."""
    journal_id, person_id, device_session_id = _setup(db_session)

    _, outcomes = _flush_ops(db_session, journal_id, person_id, device_session_id, 1)

    assert len(outcomes) == 1
    assert outcomes[0].status == "applied"
    assert db_session.execute(sa.select(sa.func.count()).select_from(SyncOp)).scalar_one() == 1


def test_bulk_flush_partial_rejection_still_commits_the_applied_ops_around_it(
    db_session: Session,
) -> None:
    """`push` commits once per op *by design* (module docstring): an op that can never
    succeed must not roll back the ops on either side of it. The timing test only ever
    exercises the all-applied path -- this is the one interaction it doesn't cover: does
    that per-op-commit contract still hold now that `synchronous` has dropped from SQLite's
    default (FULL) to NORMAL? One op in the middle of the batch names a nonexistent
    journal_id and must reject on its own without disturbing its neighbors."""
    journal_id, person_id, device_session_id = _setup(db_session)
    bad_index = _OPS // 2
    ops = [
        SyncOpIn(
            op_id=new_id(),
            entity="entry",
            action="create",
            entity_id=new_id(),
            payload={
                "journal_id": journal_id if index != bad_index else new_id(),
                "body": f"memory {index}",
            },
        )
        for index in range(_OPS)
    ]

    outcomes = push(db_session, person_id, device_session_id, ops)

    assert len(outcomes) == _OPS
    assert outcomes[bad_index].status == "rejected"
    assert [outcome.status for index, outcome in enumerate(outcomes) if index != bad_index] == [
        "applied"
    ] * (_OPS - 1)
    assert (
        db_session.execute(
            sa.select(sa.func.count()).select_from(Entry).where(Entry.journal_id == journal_id)
        ).scalar_one()
        == _OPS - 1
    )
    # Every op is ledgered, rejected ones included -- a client retry of the same op_id must
    # short-circuit as a duplicate rather than re-attempting it.
    assert db_session.execute(sa.select(sa.func.count()).select_from(SyncOp)).scalar_one() == _OPS


def test_push_accepts_a_tuple_not_just_a_list(db_session: Session) -> None:
    """`push`'s `ops` parameter is typed `Sequence[OpEnvelope]`, not `list`, specifically so
    a covariant, non-`list` sequence works (module docstring on `push`). A version of `push`
    that secretly relied on list-only behaviour (in-place mutation, `.append`, slice
    assignment) would still type-check against `Sequence` but break the first time something
    other than a list was passed — this proves a genuine immutable `tuple` works end to end,
    not just that the annotation compiles.
    """
    journal_id, person_id, device_session_id = _setup(db_session)
    ops: tuple[SyncOpIn, ...] = (
        SyncOpIn(
            op_id=new_id(),
            entity="entry",
            action="create",
            entity_id=new_id(),
            payload={"journal_id": journal_id, "body": "a memory pushed via a tuple"},
        ),
    )

    outcomes = push(db_session, person_id, device_session_id, ops)

    assert len(outcomes) == 1
    assert outcomes[0].status == "applied"
    assert (
        db_session.execute(
            sa.select(sa.func.count()).select_from(Entry).where(Entry.journal_id == journal_id)
        ).scalar_one()
        == 1
    )


def _reset_wal(session: Session) -> None:
    """Checkpoint and truncate the WAL so the next arm starts from zero frames.

    Without this the arms are not comparable: one FULL arm leaves ~700 frames in the WAL, so
    the NORMAL arm deterministically crosses `wal_autocheckpoint` (1000 pages) mid-flush and
    alone pays a ~4 MiB checkpoint copy plus its fsyncs. A 60-op arm writes well under 1000
    frames, so from an empty WAL neither arm checkpoints.
    """
    busy, _log_frames, _checkpointed = session.execute(
        sa.text("PRAGMA wal_checkpoint(TRUNCATE)")
    ).one()
    assert busy == 0, "a reader blocked the WAL reset; the timing arms would not be comparable"


def test_bulk_outbox_flush_applies_under_full_and_normal_from_an_empty_wal(
    db_session: Session,
) -> None:
    """Measures, does not gate, the FULL -> NORMAL win on a per-op-commit flush.

    There is deliberately no wall-clock assertion. Both arms set the pragma on this one
    connection, so app code cannot move the ratio: a per-commit sync added to `push` would
    slow both arms equally. The app's own `synchronous=NORMAL` is pinned exactly in
    test_db.py. What is left is the hardware: on a CI disk with cheap fsync the two arms
    differ by less than `-n auto` CPU noise, and a ratio bound there only flakes. Read the
    logged ratio (`pytest -o log_cli=true -k empty_wal`) on the NAS to see the real win.
    """
    journal_id, person_id, device_session_id = _setup(db_session)

    try:
        # FULL runs first on purpose: the second arm must not be the one that benefits from a
        # page cache the first arm warmed up.
        _reset_wal(db_session)
        db_session.execute(sa.text("PRAGMA synchronous=FULL"))
        full_seconds, full_outcomes = _flush_ops(
            db_session, journal_id, person_id, device_session_id, _OPS
        )

        _reset_wal(db_session)
        db_session.execute(sa.text("PRAGMA synchronous=NORMAL"))
        normal_seconds, normal_outcomes = _flush_ops(
            db_session, journal_id, person_id, device_session_id, _OPS
        )

        assert all(outcome.status == "applied" for outcome in full_outcomes)
        assert all(outcome.status == "applied" for outcome in normal_outcomes)

        logger.info(
            "bulk flush of %d ops: FULL=%.3fs NORMAL=%.3fs (ratio %.2f)",
            _OPS,
            full_seconds,
            normal_seconds,
            normal_seconds / full_seconds if full_seconds else float("inf"),
        )
    finally:
        # Back to the engine default, so a later test reusing this fixture's connection is not
        # silently running under whichever pragma this test happened to leave behind.
        db_session.execute(sa.text("PRAGMA synchronous=NORMAL"))
