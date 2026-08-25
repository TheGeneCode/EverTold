"""add prompt.reservoir_prompt_id

Records which reservoir prompt a drawn prompt came from. A real FK (unlike the FK-less
entry<->prompt cycle columns) because `reservoir_prompt` closes no reference cycle.
Additive and nullable, so this is reversible under the "migrations must be reversible"
invariant -- given the run-wide `PRAGMA foreign_keys=OFF` guard in `alembic/env.py`, without
which the downgrade's batch rebuild of the self-referencing `prompt` table fails against real
fan-out data.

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
    # This batch rebuild recreates `prompt`, a foreign-key parent of itself
    # (`parent_prompt_id -> prompt.id`, for fan-out children), and ends in a bare
    # `DROP TABLE prompt`. Under `PRAGMA foreign_keys=ON` SQLite answers that DROP with an
    # implicit row-by-row `DELETE FROM prompt`, which raises "FOREIGN KEY constraint failed"
    # once a real fan-out child exists. `alembic/env.py` disables the pragma for the whole
    # migration run, which is what makes this downgrade reversible (BACKLOG #8).
    with op.batch_alter_table("prompt") as batch:
        batch.drop_constraint("fk_prompt_reservoir_prompt_id", type_="foreignkey")
    op.drop_index(op.f("ix_prompt_reservoir_prompt_id"), table_name="prompt")
    op.drop_column("prompt", "reservoir_prompt_id")
