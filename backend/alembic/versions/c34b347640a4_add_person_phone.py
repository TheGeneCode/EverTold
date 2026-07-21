"""add person phone

The number the "Need help? Call ⟨Steward⟩" footer dials (UX-PRINCIPLES §14). Free text,
never parsed, and nullable — so this is a plain additive ADD COLUMN, reversible under the
"migrations must be reversible" invariant.

Revision ID: c34b347640a4
Revises: 482aefe8f690
Create Date: 2026-07-20 14:09:54.109313

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c34b347640a4"
down_revision: str | Sequence[str] | None = "482aefe8f690"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("person", sa.Column("phone", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("person", "phone")
