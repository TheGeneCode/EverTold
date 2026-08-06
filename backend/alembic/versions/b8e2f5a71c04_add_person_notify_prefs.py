"""add person notify prefs

Three per-kind email toggles, defaulting to true, plus a plaintext unsubscribe token.

Defaults are true even though that sounds aggressive: `person.email` is null for nearly
everybody, so a default-on toggle changes nothing until an address exists. Defaulting off
would make "the Steward added her address and nothing happened" the common case — exactly
the failure this phase exists to avoid.

Revision ID: b8e2f5a71c04
Revises: a1c7e4b90d31
Create Date: 2026-08-06 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b8e2f5a71c04"
down_revision: str | Sequence[str] | None = "a1c7e4b90d31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for column in ("notify_nudges", "notify_digest", "notify_answers"):
        op.add_column(
            "person", sa.Column(column, sa.Boolean(), nullable=False, server_default=sa.true())
        )
    op.add_column("person", sa.Column("unsubscribe_token", sa.String(), nullable=True))
    op.create_index("ix_person_unsubscribe_token", "person", ["unsubscribe_token"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_person_unsubscribe_token", table_name="person")
    op.drop_column("person", "unsubscribe_token")
    for column in ("notify_answers", "notify_digest", "notify_nudges"):
        op.drop_column("person", column)
