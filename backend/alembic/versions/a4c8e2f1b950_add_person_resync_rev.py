"""add person resync_rev

Per-person marker for a change to what they may read that moves no synced row (see
`evertold/sync/reach.py`). Reversible with no data loss: the column is a hint, and 0 means
"never changed".

Revision ID: a4c8e2f1b950
Revises: f8ba13a686c8
Create Date: 2026-12-17 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a4c8e2f1b950"
down_revision: str | Sequence[str] | None = "f8ba13a686c8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "person",
        sa.Column("resync_rev", sa.BigInteger(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    with op.batch_alter_table("person") as batch:
        batch.drop_column("resync_rev")
