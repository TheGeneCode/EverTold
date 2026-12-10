"""add caption to attachment_fts

Rebuilds `attachment_fts` over `(transcript, caption)` so a memory whose only mention of "the
wedding" is the line under its photo is still findable. A caption is the Journaler's own words
about a file, exactly as a transcript is, so it belongs in the same index.

Why drop and recreate: FTS5 virtual tables have no `ALTER TABLE ... ADD COLUMN`, so the only way
to index a second column is to drop the index and its three triggers and create them again. Same
tokenizer (`porter unicode61`) and the same three-trigger shape as `5d8a3f2e9c71`.

Reversible, no data change: `attachment_fts` is an external-content index whose content is
derived from `attachment`, and the closing `'rebuild'` in each direction re-indexes every row
from `attachment`. The downgrade restores the transcript-only index of `5d8a3f2e9c71`.
`attachment` itself is untouched in both directions, so
`test_migrations.py::test_migration_matches_metadata` is unaffected (FTS objects are excluded
there via its `fts_tables` tuple).

The batch-rebuild warning in `5d8a3f2e9c71` still applies: any future migration that copies
`attachment` into a new table drops these triggers and must recreate them and finish with
`'rebuild'`.

Revision ID: f8ba13a686c8
Revises: 5d8a3f2e9c71
Create Date: 2026-12-10 14:37:35.656858

"""

from collections.abc import Sequence

from alembic import op

revision: str = "f8ba13a686c8"
down_revision: str | Sequence[str] | None = "5d8a3f2e9c71"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TRIGGER_NAMES = ["attachment_fts_ai", "attachment_fts_ad", "attachment_fts_au"]


def _create(columns: tuple[str, ...]) -> None:
    """Create `attachment_fts` over `columns`, its three sync triggers, and re-index every row.

    The column names are module constants passed by `upgrade`/`downgrade`, never user input, so
    the f-strings below carry no injection risk.
    """
    cols = ", ".join(columns)
    new_vals = ", ".join(f"new.{c}" for c in columns)
    old_vals = ", ".join(f"old.{c}" for c in columns)
    op.execute(
        f"CREATE VIRTUAL TABLE attachment_fts USING fts5({cols}, "
        "content='attachment', content_rowid='rowid', tokenize='porter unicode61')"
    )
    op.execute(
        f"CREATE TRIGGER attachment_fts_ai AFTER INSERT ON attachment BEGIN "
        f"INSERT INTO attachment_fts(rowid, {cols}) VALUES (new.rowid, {new_vals}); END"
    )
    # External-content FTS5: the 'delete' command must pass exactly the values that were indexed,
    # which means EVERY indexed column from `old.*`. Leaving one out (e.g. `caption`) does not
    # raise; it silently corrupts the index. Same rule for the 'delete' half of `_au` below.
    op.execute(
        f"CREATE TRIGGER attachment_fts_ad AFTER DELETE ON attachment BEGIN "
        f"INSERT INTO attachment_fts(attachment_fts, rowid, {cols}) "
        f"VALUES ('delete', old.rowid, {old_vals}); END"
    )
    # `AFTER UPDATE OF <indexed columns>` re-indexes only when an indexed column changes, so a
    # `rev` bump from `sync/revision.py::touch` on a sibling write does not churn the index.
    op.execute(
        f"CREATE TRIGGER attachment_fts_au AFTER UPDATE OF {cols} ON attachment BEGIN "
        f"INSERT INTO attachment_fts(attachment_fts, rowid, {cols}) "
        f"VALUES ('delete', old.rowid, {old_vals}); "
        f"INSERT INTO attachment_fts(rowid, {cols}) VALUES (new.rowid, {new_vals}); END"
    )
    op.execute("INSERT INTO attachment_fts(attachment_fts) VALUES ('rebuild')")


def _drop() -> None:
    # Triggers reference attachment_fts: drop them first.
    for name in _TRIGGER_NAMES:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.execute("DROP TABLE IF EXISTS attachment_fts")


def upgrade() -> None:
    _drop()
    _create(("transcript", "caption"))


def downgrade() -> None:
    _drop()
    _create(("transcript",))
