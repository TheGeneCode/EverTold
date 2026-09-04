# Phase 12 — Ops, backups & NAS deployment

## Notes for future plans (from search-phase-05 as built)

- **The FTS rebuild this phase's restore drill needs already exists**: `just rebuild-index`
  (runs `uv run python -m evertold.search.maintenance`, which wraps
  `evertold.search.maintenance.check_integrity` / `rebuild_index`). It checks, rebuilds via
  FTS5's own `'rebuild'` command, checks again, and exits non-zero if the post-rebuild check
  still fails — wire the drill script to that exit code rather than re-deriving the check.
- **`check_integrity` requires FTS5's `rank=1` argument, not `rank=0`** — `rank=0` only
  validates the b-tree's internal structure and silently passes on real content drift; `rank=1`
  is what actually compares the index against `entry`. If the drill reimplements this check
  rather than calling the module, keep `rank=1`.

Builds on Phase 1 (can start any time after it; must land before real family data).
Paste into `/plan-feature`:

---

/plan-feature Production-harden the deployment per `docs/ARCHITECTURE.md` §Deployment: the
compose stack running on the family NAS behind a Cloudflare Tunnel, with backups that
provably restore. Treat "grandma's memories survive a dead NAS" as the acceptance bar —
backups are never NAS-only.

Requirements:
- Production compose profile: `app` + `cloudflared` (tunnel token via env; setup runbook
  covering domain-on-Cloudflare-DNS → tunnel → hostname, written for future-you), healthcheck
  + restart policies, resource limits sane for a NAS; documented VPS migration runbook (same
  compose + restored data volume + tunnel re-point).
- Backups, layered: Litestream continuous SQLite replication to a second NAS
  volume/share, plus nightly restic (or equivalent) encrypted snapshot of `data/` to an
  off-site target (Backblaze B2-class or the desktop PC — decide in-plan and document cost);
  retention policy; backup status surfaced in the Steward admin (last success, lag, loud
  staleness warning).
- **Restore drill as a script**: spin up a fresh instance from latest backups, run integrity
  checks (row counts vs manifest, FTS rebuild from phase 9, random entries spot-checked),
  report pass/fail. Run it for real once in this phase; document a quarterly cadence.
- Security pass per CLAUDE.md invariants: secure cookie flags re-verified behind the tunnel
  (proxy headers, HTTPS-only), security headers (CSP for the self-contained SPA, HSTS,
  frame-ancestors), rate limits on auth + sync + search, request size caps, no
  tokens/bodies in logs, log rotation, pip/npm audit step in the `check` task.
- Migration safety: automatic pre-migration SQLite backup file + `PRAGMA integrity_check`
  gate wired into the deploy/update path (per CLAUDE.md); an update runbook (pull, migrate,
  restart, verify health) — one page, boring.
- Uptime signal: lightweight external ping (healthchecks.io-class or cron-from-desktop)
  alerting the Steward when the NAS instance is unreachable.

Tests: restore-drill script is itself the headline test — assert a green drill in CI-like
conditions (fresh container, seeded data, backup, destroy, restore, verify); unit tests for
backup-status/staleness logic; integration test that migrations refuse to run when the
pre-backup fails; smoke script (compose up → health → claim-link flow) documented for
post-update checks. Out of scope: multi-instance orchestration, Cloudflare Access on
family paths (deliberately rejected — double login), autoscaling anything.
