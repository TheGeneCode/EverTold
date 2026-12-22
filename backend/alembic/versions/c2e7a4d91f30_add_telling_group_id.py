"""add telling_group_id to prompt and entry

Links the prompts of one shared question and the entries that answer them. Nullable, so
reversible with no loss except the links themselves.

Revision ID: c2e7a4d91f30
Revises: a4c8e2f1b950
Create Date: 2026-12-21 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c2e7a4d91f30"
down_revision: str | Sequence[str] | None = "a4c8e2f1b950"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("prompt", sa.Column("telling_group_id", sa.String(36), nullable=True))
    op.create_index("ix_prompt_telling_group_id", "prompt", ["telling_group_id"])
    op.add_column("entry", sa.Column("telling_group_id", sa.String(36), nullable=True))
    op.create_index("ix_entry_telling_group_id", "entry", ["telling_group_id"])


def downgrade() -> None:
    with op.batch_alter_table("entry") as batch:
        batch.drop_index("ix_entry_telling_group_id")
        batch.drop_column("telling_group_id")
    with op.batch_alter_table("prompt") as batch:
        batch.drop_index("ix_prompt_telling_group_id")
        batch.drop_column("telling_group_id")
