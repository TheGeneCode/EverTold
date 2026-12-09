"""add attachment transcript lifecycle + app_setting

Adds the five transcript-lifecycle columns to `attachment` — `transcript_status`,
`transcript_source`, `transcript_attempts`, `transcript_lease_id`,
`transcript_lease_expires_at` — plus `ix_attachment_transcript_status` (status, created_at), the
index behind the worker's only hot query ("oldest pending"). The lifecycle lives on the row
rather than in a job table: it is 1:1 with the recording, rides the entry's `rev`, and travels
with the row through export/import (`attachments/transcripts.py`).

Backfill: any row whose `transcript IS NOT NULL` (only an imported archive can have one) becomes
`done`/`machine`, so it is never re-queued and a Journaler can still correct it. Every other
existing row takes the server default `none` — existing recordings are **not** auto-queued.

Also creates `app_setting` (key/value Steward switches, `evertold/features.py`). No seed rows: an
absent key means the code default, so a fresh install and an upgraded one behave the same.

The two enum columns follow `89987affba45`: the table is rebuilt (`recreate="always"`), the enums
are emitted with `create_constraint=False`, and each CHECK is created explicitly under the name
`models/base.py::enum_type` generates (the lowercased enum class name). Under batch mode
`create_constraint=True` would emit each CHECK twice. `attachment` is not the parent of any FK,
and `alembic/env.py` brackets the whole run in `PRAGMA foreign_keys=OFF/ON` regardless.

Reversible: the downgrade drops `app_setting`, then the index, then the CHECKs and columns
under batch mode. It loses only the lifecycle state itself; `attachment.transcript` (the words)
is untouched in both directions.

Revision ID: 7b3e9d1c4a62
Revises: 4e1e82354994
Create Date: 2026-12-09 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "7b3e9d1c4a62"
down_revision: str | Sequence[str] | None = "4e1e82354994"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Mirror `models/attachment.py::TranscriptStatus` / `TranscriptSource`. Spelled out rather than
# imported: a migration must keep describing the schema at ITS point in history.
_STATUSES = ("none", "pending", "done", "failed")
_SOURCES = ("machine", "journaler")

_STATUS_CHECK = "transcriptstatus"
_SOURCE_CHECK = "transcriptsource"
_STATUS_CHECK_SQL = "transcript_status IN ('none', 'pending', 'done', 'failed')"
_SOURCE_CHECK_SQL = "transcript_source IN ('machine', 'journaler')"

_INDEX = "ix_attachment_transcript_status"


def upgrade() -> None:
    with op.batch_alter_table("attachment", recreate="always") as batch:
        # NOT NULL on an existing table needs the server default; every pre-existing row gets
        # `none` (or `done` from the backfill below).
        batch.add_column(
            sa.Column(
                "transcript_status",
                sa.Enum(
                    *_STATUSES,
                    name=_STATUS_CHECK,
                    native_enum=False,
                    create_constraint=False,
                    length=7,
                ),
                nullable=False,
                server_default="none",
            )
        )
        batch.add_column(
            sa.Column(
                "transcript_source",
                sa.Enum(
                    *_SOURCES,
                    name=_SOURCE_CHECK,
                    native_enum=False,
                    create_constraint=False,
                    length=9,
                ),
                nullable=True,
            )
        )
        batch.add_column(
            sa.Column("transcript_attempts", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("transcript_lease_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("transcript_lease_expires_at", sa.DateTime(), nullable=True))
        batch.create_check_constraint(_STATUS_CHECK, _STATUS_CHECK_SQL)
        batch.create_check_constraint(_SOURCE_CHECK, _SOURCE_CHECK_SQL)
    op.create_index(_INDEX, "attachment", ["transcript_status", "created_at"], unique=False)
    op.execute(
        "UPDATE attachment SET transcript_status = 'done', transcript_source = 'machine' "
        "WHERE transcript IS NOT NULL"
    )

    op.create_table(
        "app_setting",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.String(length=200), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("app_setting")
    op.drop_index(_INDEX, table_name="attachment")
    # CHECKs first, in the same batch: a reflected CHECK is copied onto the rebuilt table
    # verbatim and would fail with "no such column" once its column is gone (see 89987affba45).
    with op.batch_alter_table("attachment", recreate="always") as batch:
        batch.drop_constraint(_SOURCE_CHECK, type_="check")
        batch.drop_constraint(_STATUS_CHECK, type_="check")
        batch.drop_column("transcript_lease_expires_at")
        batch.drop_column("transcript_lease_id")
        batch.drop_column("transcript_attempts")
        batch.drop_column("transcript_source")
        batch.drop_column("transcript_status")
