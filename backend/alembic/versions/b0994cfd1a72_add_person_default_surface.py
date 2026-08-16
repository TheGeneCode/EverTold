"""add person default surface

Which app a person opens first, when they hold more than one role. NULL — the value every
existing row gets — means "work it out from what they hold", which is exactly today's
behaviour, so this migration changes nothing for anybody until a Steward sets it.

Nullable with no server default on purpose. A non-null default would have to pick a surface
for every person in the table, and picking wrong for an elder is the failure this whole
feature exists to fix. Validation that the stored surface is one the person can still reach
lives in `frontend/src/lib/session.ts::landingRouteFor`, at read time: a grant revoked after
the Steward chose "feed" must degrade gracefully, not strand them.

Revision ID: b0994cfd1a72
Revises: b8e2f5a71c04
Create Date: 2026-08-15 21:47:09.961784

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b0994cfd1a72"
down_revision: str | Sequence[str] | None = "b8e2f5a71c04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("person", sa.Column("default_surface", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("person", "default_surface")
