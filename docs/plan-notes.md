# Notes for future plans

- **Batch-mode `op.batch_alter_table` on any self-referencing or FK-parent table needs no
  `PRAGMA foreign_keys` bracket of its own.** `backend/alembic/env.py::run_migrations_online`
  disables FK enforcement for the whole migration run and re-enables it after a post-run
  `PRAGMA foreign_key_check` (`_assert_no_fk_violations`, raises on any orphan). Do **not**
  add a per-migration `bind.execute(sa.text("PRAGMA foreign_keys=OFF/ON"))` bracket — an
  inner `finally: ... ON` would re-enable enforcement mid-run for every migration that
  follows it in the same invocation and silently defeat the global guard. (BACKLOG #8,
  closed 2026-08-25.)
- **`alembic upgrade head --sql` (offline script generation) does not work for the full
  migration chain.** `819bec268b5c_add_prompt_reservoir_prompt_id.py` is the first of several
  migrations to call `batch_alter_table` without `copy_from`, and Alembic's offline mode
  requires a live connection to reflect the table for batch mode — it raises
  `alembic.util.exc.CommandError`. Pre-existing, not introduced by the FK-guard fix, but
  discovered while adding its offline-mode test coverage. If a future plan needs offline SQL
  generation to work end-to-end (e.g. ops tooling that pre-renders migration scripts), this
  will need fixing first — it's currently only exercised for slices of the chain that predate
  the first batch migration.
