"""add prompt.reservoir_prompt_id

Records which reservoir prompt a drawn prompt came from. A real FK (unlike the FK-less
entry<->prompt cycle columns) because `reservoir_prompt` closes no reference cycle. Additive
and nullable, so this is reversible under the "migrations must be reversible" invariant.

Revision ID: 819bec268b5c
Revises: c34b347640a4
Create Date: 2026-07-23 00:05:45.004249

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "819bec268b5c"
down_revision: str | Sequence[str] | None = "c34b347640a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "prompt",
        sa.Column("reservoir_prompt_id", sa.String(length=36), nullable=True),
    )
    op.create_index(
        op.f("ix_prompt_reservoir_prompt_id"), "prompt", ["reservoir_prompt_id"], unique=False
    )
    # Named FK so the downgrade can drop it; SQLite creates it via batch alter.
    with op.batch_alter_table("prompt") as batch:
        batch.create_foreign_key(
            "fk_prompt_reservoir_prompt_id", "reservoir_prompt", ["reservoir_prompt_id"], ["id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("prompt") as batch:
        batch.drop_constraint("fk_prompt_reservoir_prompt_id", type_="foreignkey")
    op.drop_index(op.f("ix_prompt_reservoir_prompt_id"), table_name="prompt")
    op.drop_column("prompt", "reservoir_prompt_id")
