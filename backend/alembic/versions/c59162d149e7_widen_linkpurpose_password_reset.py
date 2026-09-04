"""widen linkpurpose password_reset

Adds a third `LinkPurpose` value, `password_reset`, so the existing single-use hashed-token
machinery in `auth/links.py` can issue and redeem Steward password-reset links without a new
token table. The `linkpurpose` CHECK on `link_token.purpose` is rewritten to admit it, and the
column itself is widened from `VARCHAR(6)` (sized to `'invite'`, the longest of the original
two values) to `VARCHAR(14)` (sized to `'password_reset'`) — `models/base.py::enum_type` derives
the column length from the enum's own values, so this column would otherwise drift from model
metadata the moment the enum gained a longer member.

Reversible: a `password_reset` row cannot survive the restored two-value CHECK, so the
downgrade refuses loudly rather than silently deleting a live reset link.

Revision ID: c59162d149e7
Revises: f00f825dde4d
Create Date: 2026-09-03 21:12:30.225586

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c59162d149e7"
down_revision: str | Sequence[str] | None = "f00f825dde4d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("link_token") as batch:
        batch.alter_column("purpose", type_=sa.String(length=14), existing_nullable=False)
        batch.drop_constraint("linkpurpose", type_="check")
        batch.create_check_constraint(
            "linkpurpose", "purpose IN ('claim', 'invite', 'password_reset')"
        )


def downgrade() -> None:
    # A `password_reset` row cannot survive the restored two-value CHECK - same refusal
    # shape as f3a9c1d84b27's downgrade.
    bind = op.get_bind()
    count = bind.execute(
        sa.text("SELECT count(*) FROM link_token WHERE purpose = 'password_reset'")
    ).scalar_one()
    if count:
        raise RuntimeError(
            f"Cannot downgrade: {count} password_reset link(s) still exist. Delete or "
            "let them expire first; downgrading would leave rows the restored purpose "
            "CHECK constraint forbids."
        )
    with op.batch_alter_table("link_token") as batch:
        batch.drop_constraint("linkpurpose", type_="check")
        batch.create_check_constraint("linkpurpose", "purpose IN ('claim', 'invite')")
        batch.alter_column("purpose", type_=sa.String(length=6), existing_nullable=False)
