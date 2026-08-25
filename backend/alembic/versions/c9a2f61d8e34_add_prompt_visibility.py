"""add prompt visibility

Who, besides the Journaler, may see a question: `public` or `private`.

`server_default="private"` is not a neutral choice — it is the whole compatibility story.
Every prompt that already exists was asked when the only possible audience was the Journaler
and the asker, so backfilling anything else would retroactively publish a question somebody
asked in confidence. New *Viewer* asks default to `public`, but that default lives on
`prompts/service.py::compose_viewer_prompt`, not on the column, so that reservoir draws,
`compose_custom` and fan-out children stay private with no per-path rule.

SQLite cannot ADD COLUMN NOT NULL without a server default, which is the same constraint
`b7e39f53c68e_add_person_notify_asked.py` works within.

Revision ID: c9a2f61d8e34
Revises: e5b1c93a72d4
Create Date: 2026-08-24 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9a2f61d8e34"
down_revision: str | Sequence[str] | None = "e5b1c93a72d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# The CHECK is named for the enum class, the way `enum_type()` names the ones already on this
# table (`promptsource`, `promptstate`), so a later migration that has to rewrite it finds it
# under the name the model metadata generates — that is exactly how `f3a9c1d84b27` widened
# `promptstate`. Values are enumerated once, here, so the column type and the CHECK cannot drift
# apart, and in model order (`public`, `private`) so the DDL reads the same on both sides.
_CHECK_NAME = "promptvisibility"
_VALUES = ("public", "private")
_CHECK_SQL = "visibility IN ('public', 'private')"


def _visibility_column() -> sa.Column[str]:
    """The column as `models/prompt.py` declares it via `enum_type(PromptVisibility)`.

    `create_constraint=False` here, and the CHECK is created explicitly below. That is not a
    weakening: with `create_constraint=True` the constraint is emitted *twice* under batch mode
    — once by `op.add_column`'s ad-hoc table (whose constraints Alembic replays onto the
    recreated table) and once when batch rebuilds the table from the copied column and the
    Enum's own event fires again. Two identically named CHECKs on one table is a name collision
    that survives into the schema and leaves a later `drop_constraint(_CHECK_NAME)` dropping
    only one of them. The type stays `sa.Enum`, so the column is still VARCHAR(7) and matches
    what `compare_metadata` expects from the model.
    """
    return sa.Column(
        "visibility",
        sa.Enum(*_VALUES, name=_CHECK_NAME, native_enum=False, create_constraint=False),
        nullable=False,
        server_default="private",
    )


def upgrade() -> None:
    # Batch mode, not a plain `op.add_column`: SQLite cannot ALTER TABLE ADD CONSTRAINT, and
    # Alembic's SQLite impl answers an enum's implicit CHECK by *warning and skipping it*
    # ("Skipping unsupported ALTER for creation of implicit constraint") rather than failing —
    # the column would land with no CHECK at all and only a warning would say so. Recreating the
    # table under batch mode is the same strategy `d7e2a9c4b1f0` and `f3a9c1d84b27` use for
    # their CHECKs. The copy-and-move still applies the server default to every row already in
    # the table, so prompts that predate this migration read back `private`.
    #
    # `prompt` is a foreign-key *parent of itself* (`parent_prompt_id -> prompt.id`, for fan-out
    # children). `db.py::build_engine` runs every connection, migrations included, with
    # `PRAGMA foreign_keys=ON`. Batch mode's rebuild ends in a bare `DROP TABLE prompt`, and
    # SQLite answers a `DROP TABLE` of an FK-enabled parent table by implicitly running
    # `DELETE FROM prompt` first — row by row, still enforcing FKs — so once real fan-out data
    # exists, deleting a template row before its still-present child raises "FOREIGN KEY
    # constraint failed" and aborts the whole migration. Bracketing the rebuild with the pragma
    # off (SQLite: "foreign key constraint enforcement may only be enabled or disabled when
    # there is no pending BEGIN") is the documented way to recreate a self-referencing table;
    # this project already runs migrations non-transactionally (see the "non-transactional DDL"
    # log line), so there is no open BEGIN for the pragma to no-op against.
    bind = op.get_bind()
    bind.execute(sa.text("PRAGMA foreign_keys=OFF"))
    try:
        with op.batch_alter_table("prompt") as batch:
            batch.add_column(_visibility_column())
            batch.create_check_constraint(_CHECK_NAME, _CHECK_SQL)
    finally:
        bind.execute(sa.text("PRAGMA foreign_keys=ON"))


def downgrade() -> None:
    # Also batch, and the CHECK goes first: batch mode reflects the existing table, and a
    # reflected `promptvisibility` CHECK would be copied onto the rebuilt table verbatim —
    # `CREATE TABLE _alembic_tmp_prompt ... CHECK (visibility IN (...))` fails with "no such
    # column: visibility" once the column is gone. Dropping it by name in the same batch is
    # how `f3a9c1d84b27` and `d7e2a9c4b1f0` reverse their CHECKs.
    #
    # Same self-referencing-FK hazard as `upgrade()` (see its comment): this batch rebuild also
    # ends in `DROP TABLE prompt`, which fails under `PRAGMA foreign_keys=ON` once real fan-out
    # rows exist.
    bind = op.get_bind()
    bind.execute(sa.text("PRAGMA foreign_keys=OFF"))
    try:
        with op.batch_alter_table("prompt") as batch:
            batch.drop_constraint(_CHECK_NAME, type_="check")
            batch.drop_column("visibility")
    finally:
        bind.execute(sa.text("PRAGMA foreign_keys=ON"))
