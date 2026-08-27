"""add attachment

One file — a photo or a voice recording — hanging off one entry.

The row is metadata only: the bytes live in the content-addressed blob store on the data volume
(`evertold/attachments/blobs.py`), named by the sha256 recorded here. That is why `sha256` is
indexed but **not** unique — content-addressing means several rows legitimately share one blob
(the same photo on two entries, or an archive re-imported over rows that already have it), and
why nothing in this table's lifecycle implies deleting a file.

A *syncable* table: it carries the `SyncMixin` columns, though phase 4 rides the parent entry's
rev rather than paging attachments directly. `rev` is stamped and indexed anyway, as headroom
for a pull arm of its own.

Every index below is named explicitly so `test_migrations.py::test_migration_matches_metadata`
matches the model. The two CHECK constraints (`size_bytes > 0`, `length(sha256) = 64`) are the
database-layer guards behind the blob store's own validation, and the `kind` enum is emitted
`native_enum=False, create_constraint=True` to match `models/base.py::enum_type`.

`downgrade` drops the table outright, exactly as `f1d74718b35f` (add reaction) does. That is
consistent with "memories are sacred": the downgrade target predates attachments entirely, so
there is no earlier shape for these rows to survive into, and no refuse-with-rows guard is
warranted.

Revision ID: f00f825dde4d
Revises: 9c1e5b7a3d20
Create Date: 2026-08-27 10:14:38.517204

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f00f825dde4d"
down_revision: str | Sequence[str] | None = "9c1e5b7a3d20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "attachment",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("entry_id", sa.String(length=36), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "photo", "audio", name="attachmentkind", native_enum=False, create_constraint=True
            ),
            nullable=False,
        ),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("mime", sa.String(length=128), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=True),
        sa.Column("caption", sa.String(length=2000), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("transcript", sa.Text(), nullable=True),
        sa.Column("rev", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("size_bytes > 0", name="attachment_size_positive"),
        sa.CheckConstraint("length(sha256) = 64", name="attachment_sha256_len"),
        sa.ForeignKeyConstraint(["entry_id"], ["entry.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_attachment_entry_id"), "attachment", ["entry_id"], unique=False)
    op.create_index(op.f("ix_attachment_sha256"), "attachment", ["sha256"], unique=False)
    op.create_index(op.f("ix_attachment_rev"), "attachment", ["rev"], unique=False)
    op.create_index(
        "ix_attachment_entry_position",
        "attachment",
        ["entry_id", "position", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_attachment_entry_position", table_name="attachment")
    op.drop_index(op.f("ix_attachment_rev"), table_name="attachment")
    op.drop_index(op.f("ix_attachment_sha256"), table_name="attachment")
    op.drop_index(op.f("ix_attachment_entry_id"), table_name="attachment")
    op.drop_table("attachment")
