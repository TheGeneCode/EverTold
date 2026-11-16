"""scrub stored claim/invite/reset URLs from link email jobs

One-way data scrub for `BACKLOG.md` item 31: `email_job.payload` used to carry the raw-token
URL of every emailed link, indefinitely. Emailed links are now derived at send time
(`auth/links.py::deliverable_link_url`) and the payload keeps only `link_token_id`.

The reversibility invariant is met by `evertold.ops.migrate`'s verified pre-migration backup,
not by a downgrade: a scrubbed secret cannot be restored, and must not be. Pending legacy link
jobs lose their URL and are suppressed at send time (the Steward re-sends from the person
page).

Revision ID: b4e8d2a61c95
Revises: 89987affba45
Create Date: 2026-11-16 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b4e8d2a61c95"
down_revision: str | Sequence[str] | None = "89987affba45"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE email_job SET payload = json_remove(payload, '$.claim_url') "
        "WHERE kind = 'link' AND json_extract(payload, '$.claim_url') IS NOT NULL"
    )


def downgrade() -> None:
    # Intentionally nothing: a scrubbed secret cannot be restored, and must not be.
    pass
