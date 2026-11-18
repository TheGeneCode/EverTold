"""add prompt deleted_by

Adds `prompt.deleted_by_person_id`, the person who moved a prompt to the trash (the asker on
withdraw, the journal's writer on retire). Only that person may restore it through the asker's
withdraw toggle (BACKLOG #36). No backfill: rows trashed before this column are NULL, so their
asker cannot restore them (fail closed). Server-only metadata; never exported.

Reversible: the downgrade drops the FK and the column.

Revision ID: 4e1e82354994
Revises: b4e8d2a61c95
Create Date: 2026-11-17 16:50:58.467494

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "4e1e82354994"
down_revision: str | Sequence[str] | None = "b4e8d2a61c95"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # SQLite cannot ALTER TABLE ADD CONSTRAINT, so the FK is applied under batch mode.
    with op.batch_alter_table("prompt") as batch:
        batch.add_column(sa.Column("deleted_by_person_id", sa.String(length=36), nullable=True))
        batch.create_foreign_key(
            "fk_prompt_deleted_by_person_id", "person", ["deleted_by_person_id"], ["id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("prompt") as batch:
        batch.drop_constraint("fk_prompt_deleted_by_person_id", type_="foreignkey")
        batch.drop_column("deleted_by_person_id")
