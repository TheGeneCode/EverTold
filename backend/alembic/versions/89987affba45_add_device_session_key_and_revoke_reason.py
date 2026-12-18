"""add device session key and revoke reason

Two additive, nullable columns on `device_session`, both for the phantom-device fix — one
browser must produce one row, not one row per sign-in.

`device_key_hash` is the SHA-256 of the persistent device-key cookie
(`auth/sessions.py`), indexed because every password login looks a browser up by it. Not
unique: a shared tablet holds one row per person under one key, and a Steward-revoked row
keeps its key while its successor takes the same one.

`revoked_reason` records why a session ended, which is not recoverable afterwards and which
`adopt_or_create_session` needs: a person's own sign-out may be reused, a Steward's
deliberate revoke may not.

Rebuilds the table (`recreate="always"`) rather than using bare ADD COLUMN, because SQLite
cannot attach the enum's table-level CHECK through ALTER TABLE and a CHECK-less column would
drift from model metadata — the drift `c59162d149e7` argues against. `device_session` is the
parent of `sync_op.device_session_id`, so the rebuild's `DROP TABLE` would trip foreign-key
enforcement; `alembic/env.py::run_migrations_online` already brackets the entire run in
`PRAGMA foreign_keys=OFF/ON` and proves the outcome with `PRAGMA foreign_key_check`, so this
file deliberately adds no pragma handling of its own.

Reversible with no data loss beyond the two new columns themselves: both are nullable and
nothing outside them reads them, so the downgrade is a plain drop and needs none of the loud
refusals `c59162d149e7` and `f3a9c1d84b27` carry.

Revision ID: 89987affba45
Revises: c59162d149e7
Create Date: 2026-09-04 10:44:22.010402

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "89987affba45"
down_revision: str | Sequence[str] | None = "c59162d149e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mirrors `models/people.py::RevokeReason`. Spelled out rather than imported: a migration
# must keep describing the schema at ITS point in history, not follow the model forward.
_REVOKE_REASONS = ("signed_out", "steward", "password_reset", "claim_replaced", "person_removed")

# The CHECK is named for the enum class, the way `models/base.py::enum_type` names it, so a
# later migration that has to widen it finds it under the name model metadata generates.
_CHECK_NAME = "revokereason"
_CHECK_SQL = (
    "revoked_reason IN ('signed_out', 'steward', 'password_reset', "
    "'claim_replaced', 'person_removed')"
)

_INDEX = "ix_device_session_device_key_hash"


def upgrade() -> None:
    # `create_constraint=False` with the CHECK created explicitly, exactly as
    # `c9a2f61d8e34_add_prompt_visibility.py` does and for the same reason: under batch mode
    # `create_constraint=True` emits the constraint *twice* -- once from `add_column`'s ad-hoc
    # table, whose constraints Alembic replays onto the recreated table, and once when the
    # Enum's own event fires again on the rebuild. Two identically named CHECKs survive into
    # the schema, and the `drop_constraint` below would then remove only one of them, leaving
    # the downgrade's rebuilt table carrying a CHECK over a column it no longer has. The type
    # stays `sa.Enum`, so the column is still VARCHAR(14) and matches what `compare_metadata`
    # expects from the model.
    with op.batch_alter_table("device_session", recreate="always") as batch:
        batch.add_column(sa.Column("device_key_hash", sa.String(length=64), nullable=True))
        batch.add_column(
            sa.Column(
                "revoked_reason",
                sa.Enum(
                    *_REVOKE_REASONS,
                    name=_CHECK_NAME,
                    native_enum=False,
                    create_constraint=False,
                    length=14,
                ),
                nullable=True,
            )
        )
        batch.create_check_constraint(_CHECK_NAME, _CHECK_SQL)
    op.create_index(_INDEX, "device_session", ["device_key_hash"])


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="device_session")
    # The CHECK goes first, in the same batch: batch mode reflects the existing table, and a
    # reflected `revokereason` CHECK is copied onto the rebuilt table verbatim -- `CREATE TABLE
    # _alembic_tmp_device_session ... CHECK (revoked_reason IN (...))` fails with "no such
    # column: revoked_reason" once the column is gone.
    with op.batch_alter_table("device_session", recreate="always") as batch:
        batch.drop_constraint(_CHECK_NAME, type_="check")
        batch.drop_column("revoked_reason")
        batch.drop_column("device_key_hash")
