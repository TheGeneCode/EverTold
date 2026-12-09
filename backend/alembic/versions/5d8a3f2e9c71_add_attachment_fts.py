"""add attachment_fts

A second external-content FTS5 index, `attachment_fts(transcript)`, over `attachment`, so a
memory told aloud is as findable as one typed. Same tokenizer (`porter unicode61`) and the same
three-trigger shape as `entry_fts` in `1312f37a0f4b`. `search/service.py::_transcript_pass` reads
it for candidate entry ids only; the visibility filter there stays the single gate.

A separate table rather than a third column on `entry_fts`: an external-content FTS5 table can
only index columns its content table actually has, and the transcript lives on `attachment`.

`attachment` keeps its implicit rowid (it is not `WITHOUT ROWID`; see `f00f825dde4d`), which is
what `content_rowid='rowid'` keys on. Trashed attachments stay indexed on purpose, exactly as
trashed entries do in `entry_fts`: the index mirrors row content and the search query excludes
`deleted_at` at read time. Photos have a NULL transcript and index as empty documents.

**Any future migration that batch-rebuilds `attachment`** (`batch_alter_table`, which copies the
rows into a new table and renames it) drops these three triggers with the old table and may
renumber rowids. Such a migration must recreate the triggers afterwards and finish with
`INSERT INTO attachment_fts(attachment_fts) VALUES ('rebuild')`.

Reversible, no data change: the upgrade's closing `'rebuild'` indexes every transcript that
already exists; the downgrade drops the triggers, then the index. `attachment.transcript` itself
is untouched in both directions.

Revision ID: 5d8a3f2e9c71
Revises: 7b3e9d1c4a62
Create Date: 2026-12-09 00:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "5d8a3f2e9c71"
down_revision: str | Sequence[str] | None = "7b3e9d1c4a62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FTS_UP = """
CREATE VIRTUAL TABLE attachment_fts USING fts5(
    transcript,
    content='attachment', content_rowid='rowid',
    tokenize='porter unicode61'
);
"""

_TRIGGERS_UP = [
    """
    CREATE TRIGGER attachment_fts_ai AFTER INSERT ON attachment BEGIN
        INSERT INTO attachment_fts(rowid, transcript) VALUES (new.rowid, new.transcript);
    END;
    """,
    """
    CREATE TRIGGER attachment_fts_ad AFTER DELETE ON attachment BEGIN
        INSERT INTO attachment_fts(attachment_fts, rowid, transcript)
        VALUES ('delete', old.rowid, old.transcript);
    END;
    """,
    """
    CREATE TRIGGER attachment_fts_au AFTER UPDATE OF transcript ON attachment BEGIN
        INSERT INTO attachment_fts(attachment_fts, rowid, transcript)
        VALUES ('delete', old.rowid, old.transcript);
        INSERT INTO attachment_fts(rowid, transcript) VALUES (new.rowid, new.transcript);
    END;
    """,
]

_TRIGGER_NAMES = ["attachment_fts_ai", "attachment_fts_ad", "attachment_fts_au"]


def upgrade() -> None:
    op.execute(_FTS_UP)
    for trigger_sql in _TRIGGERS_UP:
        op.execute(trigger_sql)
    op.execute("INSERT INTO attachment_fts(attachment_fts) VALUES ('rebuild')")


def downgrade() -> None:
    # Triggers reference attachment_fts — drop them first.
    for trigger_name in _TRIGGER_NAMES:
        op.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")
    op.execute("DROP TABLE IF EXISTS attachment_fts")
