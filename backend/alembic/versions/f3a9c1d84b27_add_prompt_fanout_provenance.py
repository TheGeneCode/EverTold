"""add prompt fan-out provenance and the `template` state

Phase 5 of life-facts-personalization. Adds the columns fan-out (phase 6) needs and the
provenance the frozen `rendered_text` carries:

- `source_fact_id` — nullable FK to `life_fact`; the fact a fan-out instance is *about*.
- `render_context` — JSON, the fact ids that fed a render plus what stayed unresolved. NOT
  NULL with a `{}` server default so existing rows upgrade to an empty provenance.
- a sixth `PromptState` value, `template` — the fan-out parent that holds the template and
  is hidden from every list. The CHECK on `state` is rewritten to admit it.

Reversible: the column adds are additive, and the CHECK swap restores the five-value form.
The one thing a downgrade cannot do safely is leave a `state='template'` row behind — the
restored CHECK would forbid it — so the downgrade refuses loudly rather than silently
mutating a Journaler's prompts. Retire the fan-out parents first.

Revision ID: f3a9c1d84b27
Revises: d7e2a9c4b1f0
Create Date: 2026-07-29 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f3a9c1d84b27"
down_revision: str | Sequence[str] | None = "d7e2a9c4b1f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Every legal state value, enumerated so the CHECK rewrite cannot accidentally drop one and
# make existing rows unwritable.
_STATES_WITH_TEMPLATE = "'pile', 'offered', 'answered', 'skipped', 'snoozed', 'template'"
_STATES_WITHOUT_TEMPLATE = "'pile', 'offered', 'answered', 'skipped', 'snoozed'"


def upgrade() -> None:
    op.add_column("prompt", sa.Column("source_fact_id", sa.String(length=36), nullable=True))
    op.create_index(
        op.f("ix_prompt_source_fact_id"), "prompt", ["source_fact_id"], unique=False
    )
    # NOT NULL needs a default for the rows already in the table; `{}` is an empty provenance.
    op.add_column(
        "prompt",
        sa.Column("render_context", sa.JSON(), nullable=False, server_default="{}"),
    )
    # SQLite cannot ALTER TABLE ADD CONSTRAINT, so the new FK and the rewritten state CHECK are
    # applied by recreating the table under batch mode. The CHECK is named `promptstate` (the
    # generated name from `enum_type()`), so recreating it with the same name keeps the
    # migration in step with the model metadata.
    with op.batch_alter_table("prompt") as batch:
        batch.create_foreign_key(
            "fk_prompt_source_fact_id", "life_fact", ["source_fact_id"], ["id"]
        )
        batch.drop_constraint("promptstate", type_="check")
        batch.create_check_constraint("promptstate", f"state IN ({_STATES_WITH_TEMPLATE})")


def downgrade() -> None:
    # A `template` row cannot survive the restored five-value CHECK. Refuse loudly rather than
    # silently trashing or rewriting a fan-out parent — the operator retires them first.
    bind = op.get_bind()
    template_rows = bind.execute(
        sa.text("SELECT count(*) FROM prompt WHERE state = 'template'")
    ).scalar_one()
    if template_rows:
        raise RuntimeError(
            f"Cannot downgrade: {template_rows} fan-out template prompt(s) still exist. "
            "Retire the fan-out parents first; downgrading would leave rows the restored "
            "state CHECK constraint forbids."
        )

    with op.batch_alter_table("prompt") as batch:
        batch.drop_constraint("fk_prompt_source_fact_id", type_="foreignkey")
        batch.drop_constraint("promptstate", type_="check")
        batch.create_check_constraint("promptstate", f"state IN ({_STATES_WITHOUT_TEMPLATE})")
    op.drop_index(op.f("ix_prompt_source_fact_id"), table_name="prompt")
    op.drop_column("prompt", "render_context")
    op.drop_column("prompt", "source_fact_id")
