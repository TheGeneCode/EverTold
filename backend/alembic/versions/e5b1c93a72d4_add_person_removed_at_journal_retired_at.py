"""add person removed_at and journal retired_at

Two nullable timestamps, no server default. NULL — the value every existing row gets — means
"live" and "not retired", which is exactly today's behaviour, so this migration changes nothing
for anybody until a Steward removes someone.

Deliberately not called `deleted_at`. Every other `deleted_at` in this schema is trash that
`jobs/purge.py` may hard-delete; neither of these ever is. See `models/people.py::Person` for
the full reasoning.

Reversible: both are plain nullable columns, so `downgrade` drops them and loses only the
removal state itself.

Revision ID: e5b1c93a72d4
Revises: f1d74718b35f
Create Date: 2026-08-19 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e5b1c93a72d4"
down_revision: str | Sequence[str] | None = "f1d74718b35f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("person", sa.Column("removed_at", sa.DateTime(), nullable=True))
    op.add_column("journal", sa.Column("retired_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("journal", "retired_at")
    op.drop_column("person", "removed_at")
