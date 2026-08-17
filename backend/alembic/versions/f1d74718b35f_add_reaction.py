"""add reaction

One emoji, from one person, on one entry — `docs/FUTURE-IDEAS.md` item 6, reactions half.

A whole new table rather than a column, and a *syncable* one: it carries the `SyncMixin`
columns so it can ride the same rev cursor entries, prompts and facts already ride.

The unique index spans tombstones on purpose. `deleted_at` is not part of it, so un-reacting
leaves the row occupying its (entry, person, emoji) triple and re-reacting restores that same
row instead of inserting a second one. Every index below is named explicitly so
`test_migrations.py::test_migration_matches_metadata` matches the model.

Revision ID: f1d74718b35f
Revises: b7e39f53c68e
Create Date: 2026-08-17 12:05:24.022234

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f1d74718b35f"
down_revision: str | Sequence[str] | None = "b7e39f53c68e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "reaction",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("entry_id", sa.String(length=36), nullable=False),
        sa.Column("person_id", sa.String(length=36), nullable=False),
        sa.Column("emoji", sa.String(length=64), nullable=False),
        sa.Column("rev", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"]),
        sa.ForeignKeyConstraint(["person_id"], ["person.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_reaction_entry_id"), "reaction", ["entry_id"], unique=False)
    op.create_index(op.f("ix_reaction_person_id"), "reaction", ["person_id"], unique=False)
    op.create_index(op.f("ix_reaction_rev"), "reaction", ["rev"], unique=False)
    op.create_index(
        "ix_reaction_entry_person_emoji",
        "reaction",
        ["entry_id", "person_id", "emoji"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_reaction_entry_person_emoji", table_name="reaction")
    op.drop_index(op.f("ix_reaction_rev"), table_name="reaction")
    op.drop_index(op.f("ix_reaction_person_id"), table_name="reaction")
    op.drop_index(op.f("ix_reaction_entry_id"), table_name="reaction")
    op.drop_table("reaction")
