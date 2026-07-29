"""add life_fact.role / status / suggested_by_person_id

Gives `LifeFact` its phase-3 columns: `role` (the singleton slot key — self/hometown —
validated in `facts/service.py`, not by a CHECK, so a future slot needs no table rebuild),
`status` (confirmed | suggested, so a Viewer's guess syncs without personalizing prompts),
and `suggested_by_person_id` (who proposed an unconfirmed fact).

All three additions are additive: `role` and `suggested_by_person_id` are nullable, and
`status` carries a server default of `confirmed`, so any existing row upgrades to a confirmed
fact. The downgrade is a plain column drop with no data reshaping, which means this migration
is reversible without a SQLite backup under the "migrations must be reversible" invariant.

Revision ID: d7e2a9c4b1f0
Revises: 819bec268b5c
Create Date: 2026-07-28 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d7e2a9c4b1f0"
down_revision: str | Sequence[str] | None = "819bec268b5c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("life_fact", sa.Column("role", sa.String(), nullable=True))
    op.create_index(op.f("ix_life_fact_role"), "life_fact", ["role"], unique=False)
    op.add_column(
        "life_fact",
        sa.Column("status", sa.String(), nullable=False, server_default="confirmed"),
    )
    op.add_column(
        "life_fact",
        sa.Column("suggested_by_person_id", sa.String(length=36), nullable=True),
    )
    # SQLite cannot ALTER TABLE ADD CONSTRAINT, so the CHECK on status and the FK for
    # suggested_by_person_id are added by recreating the table under batch mode. Both are
    # named so the downgrade can drop them by name.
    with op.batch_alter_table("life_fact") as batch:
        batch.create_check_constraint("ck_life_fact_status", "status IN ('confirmed', 'suggested')")
        batch.create_foreign_key(
            "fk_life_fact_suggested_by_person_id", "person", ["suggested_by_person_id"], ["id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("life_fact") as batch:
        batch.drop_constraint("fk_life_fact_suggested_by_person_id", type_="foreignkey")
        batch.drop_constraint("ck_life_fact_status", type_="check")
    op.drop_index(op.f("ix_life_fact_role"), table_name="life_fact")
    op.drop_column("life_fact", "suggested_by_person_id")
    op.drop_column("life_fact", "status")
    op.drop_column("life_fact", "role")
