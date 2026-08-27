"""hash person unsubscribe token

`person.unsubscribe_token` held the raw opt-out token — the last plaintext credential in the
schema. It becomes `person.unsubscribe_token_hash`, holding `sha256(raw)` like every other
token in this app.

The backfill hashes each existing plaintext token, so an unsubscribe link already sitting in
somebody's inbox still resolves after the upgrade: the route hashes what it is given and
compares. That link keeps working until that person's next email, which carries the
HMAC-derived token (`mail/prefs.py`) and overwrites the stored hash.

Reversible in schema, not in data: `downgrade()` restores the plaintext column but cannot
turn a hash back into a token, so downgraded rows have NULL there and the old code would
mint a fresh random token on the next email. Covered by
`tests/test_migrations.py::test_unsubscribe_token_does_not_survive_a_migration_round_trip`,
in the same spirit as the existing `removed_at`/`retired_at` round-trip test.

`hashlib` is used directly rather than importing `evertold.auth.tokens.hash_token`: a
migration must keep meaning the same thing years from now even if application code changes
its hashing.

Revision ID: 9c1e5b7a3d20
Revises: a4f21c7b9e03
Create Date: 2026-08-27 00:00:00.000000

"""

import hashlib
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "9c1e5b7a3d20"
down_revision: str | Sequence[str] | None = "a4f21c7b9e03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("person", sa.Column("unsubscribe_token_hash", sa.String(), nullable=True))

    bind = op.get_bind()
    rows = bind.execute(
        sa.text("SELECT id, unsubscribe_token FROM person WHERE unsubscribe_token IS NOT NULL")
    ).fetchall()
    for person_id, raw in rows:
        bind.execute(
            sa.text("UPDATE person SET unsubscribe_token_hash = :h WHERE id = :id"),
            {"h": hashlib.sha256(raw.encode("utf-8")).hexdigest(), "id": person_id},
        )

    # The index has to go before the column: SQLite refuses to drop a column an index
    # still references.
    op.drop_index("ix_person_unsubscribe_token", table_name="person")
    op.drop_column("person", "unsubscribe_token")
    op.create_index(
        "ix_person_unsubscribe_token_hash", "person", ["unsubscribe_token_hash"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_person_unsubscribe_token_hash", table_name="person")
    op.drop_column("person", "unsubscribe_token_hash")
    op.add_column("person", sa.Column("unsubscribe_token", sa.String(), nullable=True))
    op.create_index("ix_person_unsubscribe_token", "person", ["unsubscribe_token"], unique=True)
