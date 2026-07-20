"""add person.password_hash

Only a Steward ever has a password; everyone else authenticates by claim link, so the
column is nullable. The value is an argon2 hash (`evertold.auth.passwords`), never the
sha256 used for high-entropy tokens.

Revision ID: 482aefe8f690
Revises: 1312f37a0f4b
Create Date: 2026-07-19 22:46:07.978873

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "482aefe8f690"
down_revision: str | Sequence[str] | None = "1312f37a0f4b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("person", sa.Column("password_hash", sa.String(), nullable=True))


def downgrade() -> None:
    # A plain DROP COLUMN, not `batch_alter_table`: the batch strategy recreates `person`,
    # and dropping it fails against the foreign keys that device_session, link_token,
    # grant, and audience_member hold on it. SQLite has supported ALTER TABLE DROP COLUMN
    # since 3.35 and Python 3.13 bundles far newer. Reversibility is the standing invariant.
    op.drop_column("person", "password_hash")
