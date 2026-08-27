"""Composite index for the journal entry list's `written` ordering.

`journals/service.py::list_entries` pages a journal's entries ordered by
`created_at DESC, id DESC` under `order="written"`. Without this index SQLite sorts every
entry in the journal to hand back one hundred of them, which is exactly the cost paging was
added to remove.

The default `order="occurred"` deliberately gets no index: its sort leads with a
`CASE (occurred_start IS NULL)` expression, which no ordinary index can serve. The rows it
sorts are journal-scoped and bounded by `ix_entry_journal_id`, and
`backend/tests/test_large_journal_perf.py` is what holds that claim honest.

Revision ID: a4f21c7b9e03
Revises: c9a2f61d8e34
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a4f21c7b9e03"
down_revision: str | Sequence[str] | None = "c9a2f61d8e34"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_entry_journal_created",
        "entry",
        ["journal_id", "created_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_entry_journal_created", table_name="entry")
