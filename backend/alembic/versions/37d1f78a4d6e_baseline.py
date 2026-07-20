"""baseline

Revision ID: 37d1f78a4d6e
Revises:
Create Date: 2026-07-18 23:02:59.864017

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "37d1f78a4d6e"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
