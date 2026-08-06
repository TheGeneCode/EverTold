"""add email_job queue state

Additive columns plus one unique index. `status` and `attempts` carry server defaults so the
existing (empty in every real instance, but not assumed so) table can take NOT NULL columns in a
plain ADD COLUMN — SQLite has no other way to do it, and a table rebuild would be a far bigger
risk against the "migrations must be reversible" invariant.

`dedupe_key` stays nullable: the unique index then constrains only rows that set one, so an
ad-hoc job with no natural idempotency key is still insertable. SQLite treats NULLs as distinct
in a UNIQUE index, which is exactly the behaviour wanted here.

Revision ID: a1c7e4b90d31
Revises: f3a9c1d84b27
Create Date: 2026-08-06 00:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a1c7e4b90d31"
down_revision: str | Sequence[str] | None = "f3a9c1d84b27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_job",
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
    )
    op.add_column(
        "email_job",
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("email_job", sa.Column("dedupe_key", sa.String(), nullable=True))
    op.add_column("email_job", sa.Column("updated_at", sa.DateTime(), nullable=True))
    op.create_index("ix_email_job_dedupe_key", "email_job", ["dedupe_key"], unique=True)
    # The worker's only hot query: "pending and due, oldest first".
    op.create_index("ix_email_job_status_due_at", "email_job", ["status", "due_at"])


def downgrade() -> None:
    op.drop_index("ix_email_job_status_due_at", table_name="email_job")
    op.drop_index("ix_email_job_dedupe_key", table_name="email_job")
    op.drop_column("email_job", "updated_at")
    op.drop_column("email_job", "dedupe_key")
    op.drop_column("email_job", "attempts")
    op.drop_column("email_job", "status")
