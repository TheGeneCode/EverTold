# Plan: Ops, backups & NAS deployment — Phase 7: Restore drill, uptime ping & the real run

## Notes for future plans (from Phase 6)

- `entrypoint.sh` now runs `python -m evertold.ops.migrate` instead of bare `alembic upgrade
  head`. Every container boot — including the restored instance this drill spins up — goes
  through the gate: exit 0 (migrated or fresh install), exit 2 (no verified pre-migration
  backup could be made — e.g. an unwritable `data/pre-migration`), exit 3 (the live database
  itself failed `integrity_check`/`foreign_key_check`, refuses even though a copy was made).
  If the drill restores a backup and the rebuilt container refuses to boot, check the exit
  code before assuming the restore itself is broken — it may be a legitimately damaged
  backup, which is exactly what the gate exists to catch.
- Pre-migration copies live at `data/pre-migration/<utc-timestamp>-<revision>.db` (lexically
  sortable) and are already excluded from restic (`ops/backup/restic-backup.sh`). The
  manifest/restore-drill oracle should not expect them inside a restored restic snapshot.
- `docs/ops/UPDATE.md` (this phase) already references `docs/ops/RESTORE-DRILL.md` and
  `scripts/restore-drill.sh` in its troubleshooting and pinned-image sections. This phase is
  expected to create both — keep the doc's existing references working rather than renaming.

## Notes for future plans (from Phase 5)

- `evertold.ops.backup_status.status_dir()` resolves `data_dir / "backup-status"` relative to
  the process's `EVERTOLD_DATA_DIR` (default `Path("data")`, i.e. relative to CWD). `just demo`
  runs the API with CWD `backend/`, so bare-metal manual testing needs status files at
  `backend/data/backup-status/{litestream,restic}.json`, **not** repo-root `data/backup-status/`
  — the latter is silently ignored (reads as `missing`, no error). Confirmed by hand while
  smoke-testing phase 5's screen; worth remembering before any manual restore-drill run that
  seeds status files outside a container.
- The Steward's screen's severity ordering (`missing` > `stale` > `late` > `fresh`) is
  duplicated in two places with no shared source of truth: `backend/src/evertold/ops/
  backup_status.py`'s `_SEVERITY` and `frontend/src/lib/admin/backupHealth.ts`'s `SEVERITY`.
  If this phase's manifest/verify work ever introduces a third notion of "how bad is this",
  keep it consistent with those two rather than inventing a fourth ordering.

## Phase Context

Phase 7 of 7. Phase 4 produces backups, phase 5 reports on them, phase 6 gates migrations —
but nothing so far has *proven* a backup restores.
This phase builds the restore drill: a manifest of what the database should contain, a script
that rebuilds a fresh instance from the latest backups and verifies it against that manifest,
and a green run recorded as the phase-12 acceptance artifact. It also adds the external
uptime signal and extends the smoke script through a claim-link flow.
Run this after phases 4, 5 and 6 are complete and all their tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Stack decisions live in `plans/ops-backups-deploy/strategy-ops-backups-deploy.md`.

## Context

This is the phase that either does or does not clear the acceptance bar. Everything before it
produces artifacts; this one proves those artifacts turn back into a family's memories on a
machine that is not the NAS. **The drill must be run for real once in this phase**, and its
output recorded — an unrun drill is a hypothesis.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| **FTS integrity + rebuild — do not reimplement** | `backend/src/evertold/search/maintenance.py` — `check_integrity` (uses FTS5 `rank=1`; `rank=0` silently passes on real drift), `rebuild_index`, `main()` which exits non-zero on a failed post-rebuild check. `just rebuild-index` is the CLI. |
| All tables, for row counts | `backend/src/evertold/models/base.py` — `Base.metadata.sorted_tables` |
| Entry model (id, rev, title, body, journal_id) | `backend/src/evertold/models/entry.py` |
| Atomic write-then-replace | `backend/src/evertold/instance.py` |
| Wait-for-health loop to reuse verbatim | `scripts/compose-smoke.sh` |
| Backup status contract the drill reads | `docs/ops/BACKUPS.md` (phase 4); `backend/src/evertold/ops/backup_status.py` (phase 5) |
| Crontab to extend | `ops/backup/crontab` (phase 4) |
| Backup sidecar (already has restic, sqlite, curl) | `ops/Dockerfile.backup` |
| Gated migration the restored instance runs on boot | `backend/src/evertold/ops/migrate.py` (phase 6) |
| Seeding a realistic family for the drill | `backend/src/evertold/demo_seed/` — `python -m evertold.demo_seed` |
| Claim-link flow for the smoke script | `backend/src/evertold/api/auth.py` — `POST /api/claim`; `backend/src/evertold/api/admin.py` — `POST /api/admin/people/{id}/links` |

## Approach

The manifest is the drill's oracle. `evertold.ops.manifest` writes a JSON document
containing a row count for every table, a digest over every entry's `(id, rev, sha256(body))`
sorted by id, and a random sample of N entries with their individual content hashes. Verify
compares a restored database against it and reports each check separately, so a failure says
*which* invariant broke rather than "mismatch".

The digest-over-everything plus a spot-check sample is deliberate belt-and-braces: the digest
catches any content drift at all but tells you nothing about where; the sample gives concrete,
human-readable evidence ("entry `01J…` restored byte-identical") that is what actually
convinces someone the drill means something.

`scripts/restore-drill.sh` runs the whole loop in an isolated compose project so it can never
touch live data: seed → manifest → backup → **destroy** → restore → migrate → verify →
rebuild FTS → report. It takes `--from litestream|restic` because the two restore paths are
genuinely different and both must work — restic is the dead-NAS path and is the one that
clears the acceptance bar.

Considered and rejected: making the drill a `@pytest.mark.docker` test. It would be skipped
on the Windows dev box, which means it would silently never run where the code is written.
A script you must look at, plus pytest for the pure logic, is the honest split.

## Implementation Steps

### Step 1 — The manifest module
**Model:** opus — the digest's ordering and normalisation determine whether a real difference can hide inside a matching hash.

Create `backend/src/evertold/ops/manifest.py`:

```python
"""What a restored database must contain, and whether it does.

Written before a backup is taken and verified after a restore. Three layers, because each
catches something the others miss:

- Row counts per table: catches a whole table that did not come back.
- A digest over every entry's (id, rev, sha256(body)): catches any content drift anywhere,
  but says nothing about where.
- A random sample of entries with individual hashes: says exactly which memory survived,
  which is the part a human can actually believe.

The digest is over a SORTED, explicitly-encoded sequence. Row order from SQLite is not
guaranteed across a restore, and a digest that depends on it would fail on a perfectly good
backup — which is worse than useless, because it trains you to ignore the drill.
"""

import hashlib
import json
import logging
import random
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import sqlalchemy as sa
from sqlalchemy.orm import Session

from evertold.models import Entry
from evertold.models.base import Base

logger = logging.getLogger(__name__)

#: How many entries get an individual hash recorded. Enough to be convincing, small enough
#: that the manifest stays readable by eye.
DEFAULT_SAMPLE_SIZE = 25

MANIFEST_VERSION = 1


@dataclass(frozen=True)
class EntrySample:
    id: str
    rev: int
    digest: str


@dataclass(frozen=True)
class Manifest:
    version: int
    created_at: str
    instance_id: str
    row_counts: dict[str, int]
    entry_digest: str
    sample: list[EntrySample]


def _entry_row_digest(entry_id: str, rev: int, title: str | None, body: str | None) -> str:
    """One entry's content hash.

    Fields are joined with a separator that cannot occur in a UUID or an integer, so
    ("ab", "c") and ("a", "bc") cannot collide into the same digest — the classic
    concatenation bug, and the one that would let a shifted field pass verification.
    """
    payload = "\x1f".join([entry_id, str(rev), title or "", body or ""])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_manifest(session: Session, *, sample_size: int = DEFAULT_SAMPLE_SIZE, seed: int = 0) -> Manifest:
    """Snapshot what this database contains. `seed` makes the sample reproducible."""
    from evertold.instance import get_instance_id

    row_counts = {
        table.name: session.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
        for table in Base.metadata.sorted_tables
    }

    rows = session.execute(
        sa.select(Entry.id, Entry.rev, Entry.title, Entry.body).order_by(Entry.id)
    ).all()
    digests = [_entry_row_digest(r.id, r.rev, r.title, r.body) for r in rows]
    entry_digest = hashlib.sha256("\n".join(digests).encode("utf-8")).hexdigest()

    rng = random.Random(seed)
    chosen = rng.sample(range(len(rows)), min(sample_size, len(rows)))
    sample = [
        EntrySample(id=rows[i].id, rev=rows[i].rev, digest=digests[i]) for i in sorted(chosen)
    ]

    return Manifest(
        version=MANIFEST_VERSION,
        created_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        instance_id=get_instance_id(),
        row_counts=row_counts,
        entry_digest=entry_digest,
        sample=sample,
    )


@dataclass(frozen=True)
class Failure:
    check: str
    expected: str
    actual: str


def verify(session: Session, manifest: Manifest, *, sample_size: int = DEFAULT_SAMPLE_SIZE) -> list[Failure]:
    """Compare a restored database against a manifest. Empty list means PASS.

    Every check runs even after one fails: 'the whole prompt table is missing AND three
    entries differ' is a materially different diagnosis from either alone.
    """
    failures: list[Failure] = []

    current = build_manifest(session, sample_size=sample_size)

    for table, expected in manifest.row_counts.items():
        actual = current.row_counts.get(table)
        if actual is None:
            failures.append(Failure(f"table:{table}", str(expected), "table missing"))
        elif actual != expected:
            failures.append(Failure(f"rows:{table}", str(expected), str(actual)))

    for table in current.row_counts:
        if table not in manifest.row_counts:
            failures.append(Failure(f"table:{table}", "absent", "unexpected table"))

    if current.entry_digest != manifest.entry_digest:
        failures.append(Failure("entry_digest", manifest.entry_digest, current.entry_digest))

    by_id = {s.id: s for s in current.sample}
    for expected_sample in manifest.sample:
        # The sample is looked up by id rather than by position: a restore that dropped one
        # early entry would shift every position and report 25 failures for one fault.
        found = by_id.get(expected_sample.id)
        if found is None:
            row = session.execute(
                sa.select(Entry.id, Entry.rev, Entry.title, Entry.body).where(
                    Entry.id == expected_sample.id
                )
            ).first()
            if row is None:
                failures.append(Failure(f"entry:{expected_sample.id}", "present", "missing"))
                continue
            found = EntrySample(
                id=row.id, rev=row.rev, digest=_entry_row_digest(row.id, row.rev, row.title, row.body)
            )
        if found.digest != expected_sample.digest:
            failures.append(
                Failure(f"entry:{expected_sample.id}", expected_sample.digest, found.digest)
            )

    return failures
```

Add `write_manifest(path, manifest)` using the write-temp-then-`replace()` pattern from
`instance.py`, `read_manifest(path) -> Manifest`, and a `main()` CLI:
`python -m evertold.ops.manifest write <path>` and `verify <path>` (exit 0 on pass, 1 on
failure, printing each `Failure` one per line).

### Step 2 — The restore drill script
**Model:** opus — the isolated-project guard is what keeps a drill from destroying live data, and the restic path is the acceptance bar.

Create `scripts/restore-drill.sh`. Requirements, in order:

```bash
#!/usr/bin/env bash
# THE phase-12 acceptance test: prove a backup turns back into the family's memories.
#
# Runs entirely inside an isolated compose project (-p evertold-drill) against a scratch
# directory under /tmp, so it cannot touch ./data. That isolation is checked, not assumed —
# see the guard below. Run it quarterly; see docs/ops/RESTORE-DRILL.md.
#
#   scripts/restore-drill.sh --from restic       # the dead-NAS path; this is the acceptance bar
#   scripts/restore-drill.sh --from litestream   # the fast-recovery path
set -euo pipefail
```

The steps the script must implement:

1. **Parse `--from litestream|restic`** (required, no default — the two paths must each be
   chosen deliberately) and optional `--keep` to leave the scratch dir for inspection.
2. **Isolation guard.** Refuse to run if `DRILL_DIR` resolves anywhere under the repo's
   `data/`, and refuse if the compose project name is not `evertold-drill`. Print what it
   would have touched and exit non-zero. This guard is the reason the drill is safe to run
   on the live NAS.
3. **Seed** a fresh instance in the scratch dir: `docker compose -p evertold-drill … up -d`,
   wait for health (reuse the loop from `scripts/compose-smoke.sh` verbatim), then
   `exec app uv run --no-sync python -m evertold.demo_seed` to get a realistic family with
   entries in every share/trash/draft state.
4. **Write the manifest** — `exec app uv run --no-sync python -m evertold.ops.manifest write
   /data/drill-manifest.json` — and copy it *out* of the scratch dir, so the oracle survives
   the destruction in step 6.
5. **Back up** — for `restic`, run `/opt/backup/restic-backup.sh` in the backup sidecar; for
   `litestream`, wait for a replica file newer than the manifest.
6. **Destroy** — `docker compose -p evertold-drill down -v` and `rm -rf` the scratch data
   dir. Print `DESTROYED` loudly. Everything after this point is running on restored bytes.
7. **Restore** — `restic restore latest --target …` or `litestream restore -o …`, into a
   fresh scratch data dir. For the restic path, restore the **Litestream replica** it
   snapshotted and `litestream restore` from that, since the live-file copy in the snapshot
   may be mid-write (see `docs/ops/BACKUPS.md`).
8. **Boot the restored instance** — `up -d` again. Phase 6's gated migration runs on boot,
   so a restore that produced a damaged file fails here, loudly, which is correct.
9. **Verify**, collecting results rather than exiting at the first failure:
   - `PRAGMA integrity_check` and `PRAGMA foreign_key_check` on the restored file.
   - `python -m evertold.ops.manifest verify /manifest.json`.
   - `uv run python -m evertold.search.maintenance` — **use its exit code**; do not
     reimplement the FTS check (it needs `rank=1`, and `rank=0` silently passes on the exact
     drift a restore causes).
   - Two live HTTP checks against the restored instance: `/api/health` reports
     `journal_mode: wal`, and a search for a term from a sampled entry returns that entry —
     end-to-end proof the index really was rebuilt.
10. **Report** — a per-check PASS/FAIL table, then a final `DRILL PASS` or `DRILL FAIL`
    line, and exit 0/1 accordingly. Print the restored instance's row counts next to the
    manifest's either way; a human reads this.
11. **Clean up** in a `trap` unless `--keep`.

Add a `justfile` recipe:

```just
# Restore drill: prove the backups actually restore. Quarterly; see docs/ops/RESTORE-DRILL.md.
# Runs in an isolated compose project against a scratch directory — it cannot touch ./data.
drill target="restic":
    bash scripts/restore-drill.sh --from {{target}}
```

### Step 3 — Uptime dead-man's switch
**Model:** sonnet — a short script plus a crontab line, fully specified.

Create `ops/backup/uptime-ping.sh`:

```bash
#!/bin/sh
# Dead-man's switch. Polls the app's health endpoint and, only on success, pings the
# monitoring URL. Silence — whether because the app is broken, the container is gone, or the
# whole NAS is off — is what triggers the alert. That is why the ping is conditional and why
# nothing here reports a failure: an outage cannot be relied upon to report itself.
set -eu

[ -n "${UPTIME_PING_URL:-}" ] || exit 0   # unset means the feature is off, not broken

if curl -fsS --max-time 10 http://app:8000/api/health >/dev/null 2>&1; then
    curl -fsS --max-time 10 --retry 3 "$UPTIME_PING_URL" >/dev/null || true
else
    # Tell the monitor explicitly that we are alive but unhealthy, when it supports /fail.
    curl -fsS --max-time 10 "$UPTIME_PING_URL/fail" >/dev/null 2>&1 || true
    echo "uptime-ping: app is unhealthy" >&2
fi
```

Append to `ops/backup/crontab`:

```cron
# Uptime dead-man's switch. Every 5 minutes; set the monitor's grace period to ~15 so a
# single missed ping during a container restart does not page anyone.
*/5 * * * * /opt/backup/uptime-ping.sh >> /proc/1/fd/1 2>&1
```

Add `UPTIME_PING_URL=${UPTIME_PING_URL:-}` to the `backup` service's `environment:` in
`docker-compose.prod.yml` (no `:?` — an unset URL must mean "off", not a boot failure), and
document the key in `.env.example`:

```
# Dead-man's-switch ping URL from an external monitor (healthchecks.io free tier is ample:
# one check, 5-minute period, 15-minute grace, email to the Steward). Left blank, the uptime
# signal is simply off. Set the monitor's period to 5 minutes to match ops/backup/crontab.
UPTIME_PING_URL=
```

### Step 4 — Extend the smoke script through a claim-link flow
**Model:** sonnet — additive shell against endpoints already read; each step's assertion is named.

Modify `scripts/compose-smoke.sh`. After the existing WAL assertion, add a claim-link
round-trip so a post-update smoke proves the thing an elder actually does, not just that the
process is alive:

1. `EVERTOLD_DEV_SEED=1` for the smoke run so a Steward session exists without a password.
2. `POST /api/admin/people/journaler` with a display name → capture the person id.
3. `POST /api/admin/people/{id}/links` → capture the one-time link token.
4. `POST /api/claim` with that token, keeping the cookie jar → assert 200 and that a
   `Set-Cookie` for the session cookie came back **with `HttpOnly` and `SameSite=lax`**.
5. `GET /api/me` with the jar → assert the display name matches.
6. Assert re-claiming the same token returns 400 — single-use is a safety invariant, and a
   smoke test that never checks it would not notice it breaking.
7. Print `SMOKE OK` only if every step passed; keep the existing `trap cleanup EXIT`.

Use `curl -c/-b` with a jar under the scratch dir, not the repo's gitignored `jar`.

### Step 5 — Tests for the drill's logic
**Model:** haiku — bulk test generation from the fully-specified table below.

Write `backend/tests/test_ops_manifest.py` from the Tests table, using `db_session` and the
factories in `backend/tests/factories.py`. No Docker involved — these cover the oracle, and
the script covers the round trip.

### Step 6 — The restore-drill document
**Model:** sonnet — prose, plus the drill log that is this phase's acceptance artifact.

Create `docs/ops/RESTORE-DRILL.md`:

1. **Why this exists** — one paragraph: a backup that has never been restored is a hypothesis.
2. **Running it** — `just drill restic` (the acceptance path) and `just drill litestream`,
   what each proves, and roughly how long each takes.
3. **Reading the output** — the check table, what each check means, and what a failure in
   each one implies about which layer broke.
4. **Quarterly cadence** — first working day of January / April / July / October. Say what to
   do with the result: append a line to the drill log below, and if it failed, stop and fix
   before anything else. Add a note to set a real calendar reminder, because a cadence that
   lives only in a document is not a cadence.
5. **Restoring for real** (not a drill) — the ordered procedure for the day the NAS dies:
   stop everything, provision (`docs/ops/VPS-MIGRATION.md`), restore from restic, boot, run
   `just rebuild-index`, verify, then re-point the tunnel and the backup targets.
6. **Drill log** — a dated table: date, `--from`, result, notes. **The first row is this
   phase's real run**, filled in with actual output.

Also update `docs/ARCHITECTURE.md` §Deployment: replace the "(phase 12: …)" future-tense
notes with what now exists, and add `plans/mvp/README.md`'s milestone line for phase 12.

### Step 7 — Run the drill for real
**Model:** opus — interpreting a drill failure is judgment work, and a "fixed" drill that was really weakened is the worst outcome of this whole feature.

On a Docker host (the NAS, or WSL2 on the desktop — **not** the Windows dev box):

```bash
just drill restic
just drill litestream
```

Both must print `DRILL PASS`. If either fails:

- Fix the **restore path**, never the assertion. Loosening a check to get a green drill
  produces a document that lies, which is worse than having no drill at all.
- The one legitimate manifest adjustment is a table whose row count is expected to differ
  after a restore (e.g. a cache-like table). If one exists, exclude it *by name* with a
  comment saying why — do not relax the comparison.

Record both runs in the `docs/ops/RESTORE-DRILL.md` drill log with the date and the actual
final lines. Paste the full check table for the restic run into the log as the acceptance
artifact.

### Step 8 — Prune the ops surface into `just check`
**Model:** haiku — a one-line justfile edit plus a doc cross-reference pass.

Leave `just check` as it is (Docker is not available on the Windows dev box), but add a
`check-ops` recipe documenting the Docker-host gate, and reference it from
`docs/ops/UPDATE.md` step 3:

```just
# The Docker-host half of the gate: compose profiles, the compose smoke test, and a restore
# drill. Not part of `check`, which must stay runnable on a machine without Docker.
check-ops: compose-check smoke
    bash scripts/restore-drill.sh --from restic
```

Then cross-check every `docs/ops/*.md` for stale references now that all six exist, and make
sure each one links to the others where a reader would need it (DEPLOY → BACKUPS → RESTORE-DRILL,
UPDATE → RESTORE-DRILL, VPS-MIGRATION → RESTORE-DRILL).

## Tests

`backend/tests/test_ops_manifest.py`, using `db_session` and `backend/tests/factories.py`.

| Test name | Setup | Expected result |
|---|---|---|
| `test_manifest_round_trips_through_json` | Build a manifest, write, read | Equal to the original, including sample order |
| `test_identical_databases_verify_clean` | Build a manifest, verify against the same session | `[]` — no false positives, the property everything else rests on |
| `test_row_count_change_is_caught` | Manifest, then add one entry | A `rows:entry` failure with the right expected/actual |
| `test_deleted_table_row_is_caught` | Manifest, then hard-delete a prompt row | A `rows:prompt` failure |
| `test_edited_body_is_caught_by_the_digest` | Manifest, then change one entry's body (leaving `rev` alone) | An `entry_digest` failure **and** a per-entry failure if that entry was sampled |
| `test_edited_body_of_an_unsampled_entry_is_still_caught` | 200 entries, sample 5, edit an entry outside the sample | `entry_digest` failure — the digest is what makes the sample size not matter |
| `test_field_shift_cannot_collide` | Two entries whose `(id, title, body)` concatenate identically without a separator | Different digests — the `\x1f` separator guard |
| `test_missing_sampled_entry_is_reported_by_id` | Delete one sampled entry | A `entry:<id>` failure naming that id, and **only one** entry failure, not 25 |
| `test_reordered_rows_verify_clean` | Rebuild the table so physical order differs, same content | `[]` — a restore must not fail for a reason that is not a fault |
| `test_sample_is_deterministic_for_a_seed` | `build_manifest(seed=7)` twice | Identical sample id lists |
| `test_sample_smaller_than_requested` | 3 entries, `sample_size=25` | Sample has 3 entries, no exception |
| `test_manifest_on_an_empty_database` | Migrated but unseeded | Builds; `entry_digest` is the hash of the empty string's join; verify against itself is clean |
| `test_all_metadata_tables_are_counted` | — | `row_counts` keys equal `{t.name for t in Base.metadata.sorted_tables}` — so a future table is covered automatically |
| `test_unexpected_new_table_is_reported` | Manifest, then create a stray table | An `unexpected table` failure |
| `test_verify_reports_every_failure_not_just_the_first` | Change a row count **and** an entry body | Both failures present in one list |
| `test_cli_verify_exit_codes` | `main(["verify", path])` on a clean and a dirty database | 0 and 1 respectively |

Docker-host checks, recorded as a checklist in `docs/ops/RESTORE-DRILL.md`:

| Check | Setup | Expected result |
|---|---|---|
| Drill isolation guard | `DRILL_DIR` pointed at the repo's `./data` | Refuses, exits non-zero, `./data` untouched |
| Drill requires an explicit source | `scripts/restore-drill.sh` with no `--from` | Usage error, exit non-zero |
| Green restic drill | `just drill restic` on a Docker host | `DRILL PASS`; every check row PASS |
| Green litestream drill | `just drill litestream` | `DRILL PASS` |
| Drill detects a bad restore | Corrupt the restored file between restore and verify | `DRILL FAIL` naming the failing check — proves the drill can actually fail |
| Extended smoke | `just smoke` | `SMOKE OK`, including the claim + single-use-rejection steps |
| Uptime ping when healthy | `exec backup /opt/backup/uptime-ping.sh` with a `UPTIME_PING_URL` you can observe | Monitor records a ping |
| Uptime ping when the app is down | Stop `app`, run the script | No success ping; monitor alerts after its grace period |

## Verification

```bash
cd backend && uv run pytest tests/test_ops_manifest.py -x -q
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
cd frontend && npm run test:unit -- --run && npm run lint && npm run check
just check

# On a Docker host — this is the acceptance bar for the whole of phase 12:
just drill restic          # must print DRILL PASS
just drill litestream      # must print DRILL PASS
just smoke                 # must print SMOKE OK, including the claim round-trip

# Prove the drill can fail (otherwise a green drill means nothing):
# corrupt the restored database between steps 7 and 8 and confirm DRILL FAIL.

# Uptime signal, end to end:
docker compose -f docker-compose.yml -f docker-compose.prod.yml stop app
# wait past the monitor's grace period; the Steward must receive an alert
docker compose -f docker-compose.yml -f docker-compose.prod.yml start app
# the next ping clears it

# Finally: docs/ops/RESTORE-DRILL.md contains a dated drill-log row with real output.
# Without that row this phase is not done.
```
