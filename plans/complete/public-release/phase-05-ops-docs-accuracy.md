## Notes for future plans (from phase 4)
- `just lint-docs` / `test_check_links.py` check links, anchors and alt text in every `*.md` outside `plans/complete/`.
- `test_config_docs.py` makes `docs/CONFIGURATION.md` list every Settings field, `.env.example` key, worker `env.get` name and compose `${VAR}` exactly once.
- `test_docs_structure.py` requires every `docs/**/*.md` (except `archive/`) to be linked from `docs/README.md` (add a new QUICKSTART there), caps the README at 14 000 bytes, and caps images at 200 KB.
- The README's inline Quickstart (clone, `.env` edit incl. `EVERTOLD_COOKIE_SECURE=0` and `EVERTOLD_PUBLIC_BASE_URL`, compose up, grep setup code) must match whatever the proven quickstart says.
- DEPLOY.md §1 gained "How the container serves the app"; its numbering still skips §10.
- The User Guide's Docker-form password-reset command (`docker compose exec app python -c ...`) has not been run against a real container; prove it in the clean-clone run.
- `just screenshots` regenerates `docs/images/`.

# Phase 5 — Ops docs for any host, and a quickstart proven on a clean machine

Builds on Phase 4 (docs layout, `docs/CONFIGURATION.md`, link checker). Finding F11, F3.
Paste into `/plan-feature`:

---

/plan-feature Make Evertold's deploy and operations docs work for someone who is not the
author and does not own a Synology NAS, and prove the quickstart by running it from scratch.

Requirements:
- **Quickstart, two tracks**, in `docs/ops/DEPLOY.md` (or a new `docs/QUICKSTART.md` linked from
  the README — decide):
  1. *Try it locally* — clone, copy `.env.example`, `docker compose up`, open the URL, find the
     setup code in the logs, become Steward, create a Journaler, open the claim link on a phone on
     the same network. No domain, no tunnel, no SMTP. State clearly what does not work in this
     mode (PWA install over plain HTTP on non-localhost, etc.) and why.
  2. *Run it for your family* — any always-on Linux box / NAS / small VPS with Docker; Cloudflare
     Tunnel as the documented ingress, with one paragraph on alternatives (reverse proxy + TLS,
     Tailscale) and the `EVERTOLD_TRUSTED_PROXY` setting each needs (phase 2 established the
     fail-closed behaviour — link it).
- **Generalise the runbooks** `docs/ops/DEPLOY.md`, `UPDATE.md`, `BACKUPS.md`,
  `RESTORE-DRILL.md`, `CHECKPOINTS.md`, `TRANSCRIPTION.md`, `VPS-MIGRATION.md`: replace
  author-specific paths/hosts with a named variable (`$EVERTOLD_HOME`, defaulting in examples to
  `/opt/evertold`) and keep Synology specifics as a clearly labelled example subsection. Separate
  "how the author deploys" tooling (`scripts/nas-*.ps1`, `sync-env-to-nas.ps1`,
  `nas-install-schedule.sh`, `just` NAS recipes) into an "Optional: push-to-NAS helper scripts"
  section so strangers don't think Windows + PowerShell is required. Each runbook opens with who
  it's for, prerequisites, and expected time.
- **Backups are not optional in the docs.** The README and quickstart must say plainly that the
  family's memories live in one SQLite file and point to `docs/ops/BACKUPS.md` before the user
  invites anyone; the restic off-site target examples use placeholders, not the author's bucket.
- **Prove it.** In the implement session, run the *Try it locally* track on a clean clone in a
  fresh directory (no existing `.env`, no `data/`), following the doc literally; fix every step
  that needed knowledge not in the doc. `scripts/compose-smoke.sh` exists — extend or reuse it so
  the quickstart's compose path is exercised in CI if it is not already (check
  `.github/workflows/ci.yml`). Record the run (date, OS, Docker version, pass) at the bottom of
  the quickstart.
- **Accuracy pass**: every command in `docs/ops/*` exists (`just --list`, script `--help`),
  every env var named is in `docs/CONFIGURATION.md`, every file path exists. The link checker
  from phase 4 must stay green.

Tests: whatever guard covers ops scripts today (`backend/tests/test_ops_deploy_scripts.py`,
`test_ops_compose.py`) stays green; if compose-smoke gains a CI job, it is the test.
Verification: `just check-fast`, `just test-api-ops` (touches `scripts/`, `ops/`, compose),
the recorded clean-clone run.

Out of scope: Kubernetes/Helm, one-click installers (Unraid/TrueNAS app templates — list in
`docs/FUTURE-IDEAS.md`), publishing images (phase 6 decides).
