"""add person notify asked

A fourth per-kind email toggle: "somebody asked you a question".

Default true, for the same reason the other three are: `person.email` is null for nearly
everybody, so a default-on toggle changes nothing until an address exists, while default-off
would make "the Steward added her address and nothing happened" the common case.

Deliberately its own toggle rather than a widening of `notify_nudges`. That one means "your
scheduled question is ready" — the app's own cadence robot. Folding a family member's question
into it would mean unsubscribing from the robot silently mutes a granddaughter, which is the
opposite of what an elder means when they turn the schedule off.

Revision ID: b7e39f53c68e
Revises: b0994cfd1a72
Create Date: 2026-08-16 12:49:58.362453

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b7e39f53c68e"
down_revision: str | Sequence[str] | None = "b0994cfd1a72"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "person", sa.Column("notify_asked", sa.Boolean(), nullable=False, server_default=sa.true())
    )


def downgrade() -> None:
    op.drop_column("person", "notify_asked")
