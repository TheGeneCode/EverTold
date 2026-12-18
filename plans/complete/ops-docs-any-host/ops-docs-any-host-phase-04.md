## Phase Context
Phase 4 of 4. Phase 1 added the docs accuracy guard (`backend/tests/test_ops_docs_accuracy.py`,
helpers in `backend/tests/repo_docs.py`); phase 2 added `docs/QUICKSTART.md` and the quickstart
smoke + CI; phase 3 rewrote `docs/ops/DEPLOY.md` and `docs/ops/UPDATE.md` around
`$EVERTOLD_HOME` (default `/opt/evertold`, clone at `$EVERTOLD_HOME/repo`) with a
`## Example: Synology DSM` section, an `## Optional: push-to-NAS helper scripts` section, and the
`**Who this is for:** / **You need:** / **Time:**` runbook header. This phase does the same for
the remaining five runbooks and `.env.example`, then locks it with a Synology-section guard.
Strategy: `plans/ops-docs-any-host/strategy-ops-docs-any-host.md`.
Run after `ops-docs-any-host-phase-03.md` is complete and green. Sized for one `/implement-plan`
session; if interrupted, re-run `/implement-plan <this file>` — it resumes from its checkpoint.

# Plan: Remaining runbooks for any host, and the guard that keeps them that way

## Context
BACKUPS.md assumes a Windows desktop running `rest-server` and the NAS's `/volume2`; one
restic B2 example names a real-looking bucket (`b2:evertold-backups:/`, line ~187).
RESTORE-DRILL, CHECKPOINTS, TRANSCRIPTION and VPS-MIGRATION say "the NAS" throughout.
`.env.example` defaults `LITESTREAM_REPLICA_PATH` to a Synology path and labels the repository
"desktop PC". Without a guard, the next maintainer edit reintroduces `/volume1` in a general step.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Runbooks to generalise (headings: `grep -n '^#' docs/ops/<file>`) | `docs/ops/BACKUPS.md`, `RESTORE-DRILL.md`, `CHECKPOINTS.md`, `TRANSCRIPTION.md`, `VPS-MIGRATION.md` |
| The pattern to copy (header, `$EVERTOLD_HOME`, Synology section, helper-scripts section) | `docs/ops/DEPLOY.md`, `docs/ops/UPDATE.md` (phase 3) |
| Backup env defaults and comments (comments go on the line above — no inline comments in `.env*`) | `.env.example:255-300` (`LITESTREAM_REPLICA_PATH`, `RESTIC_REPOSITORY`, `RESTIC_REPOSITORY_LABEL`, `RESTIC_PASSWORD_FILE`, the `--- NAS deploy` block) |
| Config doc must still list every `.env.example` key once | `backend/tests/test_config_docs.py`, `docs/CONFIGURATION.md` § Backup status screen / Deploy scripts |
| Compose consumers of those values | `docker-compose.prod.yml:108,144,148`; `backend/tests/test_ops_compose.py` (grep `LITESTREAM_REPLICA_PATH`, `RESTIC_` for pinned values) |
| Heading/fence patterns | `scripts/check_links.py:35-38` |
| Runbook header test to extend | `backend/tests/test_ops_docs_accuracy.py::test_every_runbook_opens_with_who_needs_time` (`RUNBOOKS`) |
| Future-ideas numbering ("Next item number: 25") and item 21 (Tailscale Funnel) | `docs/FUTURE-IDEAS.md:12`, `:114-130` |
| Next-phase notes convention | `plans/public-release/README.md` § How to use these prompts |

## Approach
Edit, don't rewrite: each runbook gets the three-line header, "NAS" → "your server",
`/volume…` and DSM facts moved under a heading containing "Synology", author-only flows under a
heading containing "helper scripts", and placeholders (`<backup-host>`, `<your-bucket-name>`)
for every target. BACKUPS' "One-time desktop setup" becomes "One-time setup of the off-site
target" with two routes (a `rest-server` on another machine you own; a B2/S3 bucket), the
Windows steps kept as a labelled example. Historical records stay true: the RESTORE-DRILL log
is the maintainer's real history, so its heading says so ("… (the maintainer's Synology
instance)") instead of being rewritten. Then a guard: `/volume<n>`, `\bDSM\b` and
`Container Manager` may only appear under a heading (any ancestor level) matching
`synology|helper scripts`.

## Implementation Steps
**Model profile:** 0 opus · 6 sonnet · 0 haiku

### Step 1 — `docs/ops/BACKUPS.md`
**Model:** sonnet — the largest prose edit; judgment on what is general vs example.

- Header lines (who: whoever runs the server; you need: DEPLOY.md done, a second disk, and a
  second machine or a B2/S3 account; time: about an hour once). Opening paragraph: "Every memory
  your family writes lives in one SQLite file, `$EVERTOLD_HOME/repo/data/evertold.db`, plus the
  `attachments` folder beside it. Until this page has been followed once, that is the only copy."
- §1 layers and §2 accepted risk: "NAS" → "server"; "second NAS volume" → "a second physical
  disk"; keep the reasoning.
- §3 → `## 3. One-time setup of the off-site target`: route A, `rest-server` on another machine you own
  (generic steps: download the release for its OS, data dir, htpasswd via
  `docker run --rm httpd:2.4-alpine htpasswd -nbB evertold <password>`, run with
  `--private-repos`, keep it running as a service); `### Example: a Windows PC` = today's
  `C:\rest-server` steps verbatim; route B, B2/S3 → §6. `RESTIC_REPOSITORY=rest:http://evertold:<htpasswd password>@<backup-host>:8000/evertold/`.
- §6 "The B2 swap": `RESTIC_REPOSITORY=b2:<your-bucket-name>:/`; no real-looking bucket names anywhere.
- §7 status files, §8 not backed up: "NAS" → "server"; host paths via `$EVERTOLD_HOME`.
- New `## Example: Synology DSM` at the end: `/volume2/backup/evertold` for the replica, the
  `/volume1/docker/evertold/secrets/restic-password` file, DSM specifics moved out of §§1–8.

### Step 2 — `RESTORE-DRILL.md`, `CHECKPOINTS.md`, `TRANSCRIPTION.md`, `VPS-MIGRATION.md`
**Model:** sonnet — same pattern, four smaller pages.

- **RESTORE-DRILL.md**: header (who: whoever runs the server, quarterly; you need: Docker and
  `bash` on the server, backups configured; time: ~20 min). §5 "Restoring for real" and §6
  checklist: generic paths via `$EVERTOLD_HOME`, raw compose commands with `just` shorthand.
  Rename §7 to `## 7. Drill log (the maintainer's Synology instance)` and add one line: "Your own
  drills go in your own copy of this table." Keep the acceptance-artifact subsection under it.
- **CHECKPOINTS.md**: header (who: **testers and maintainers** — "not needed to run Evertold for
  a family"; you need: a dev checkout, or the helper scripts for a remote server; time: seconds
  per checkpoint). §3 → `## 3. Checkpoints on a remote server (optional helper scripts)`, its
  `/volume1` facts under a `### Synology DSM` subsection or kept inside this helper-scripts section.
- **TRANSCRIPTION.md**: header (who: families who want voice notes typed out; you need: a server
  with ≥ 2 CPU cores and ~1 GB RAM free per the existing text, optional NVIDIA GPU desktop; time:
  ~15 min). `## Turning it on (NAS)` → `## Turning it on (your server)`. The Windows GPU section
  stays (it is labelled Windows already).
- **VPS-MIGRATION.md**: retitle `# Moving from a home server to a VPS`; header (who / you need:
  a VPS with Docker, the restore drill green / time: ~1 h); "NAS" → "home server"; the DSM
  CFS-quota note moves under `### Synology DSM`; backup re-pointing names `<backup-host>`.

### Step 3 — `.env.example` and `docs/CONFIGURATION.md`
**Model:** sonnet — small config edit with a doc test behind it.

In `.env.example` (comments on the line **above** each key; no inline `#` after a value):
- `LITESTREAM_REPLICA_PATH=/mnt/backup/evertold`, comment above: "a folder on a different
  physical disk from data/ — create it first. Synology example: /volume2/backup/evertold".
- `RESTIC_REPOSITORY=rest:http://evertold:CHANGE-ME@backup-host.lan:8000/evertold/`; comment
  wording "the rest-server on your backup machine (docs/ops/BACKUPS.md § 3)"; B2 line stays
  `b2:your-bucket-name:/`.
- `RESTIC_REPOSITORY_LABEL=backup machine (rest-server)`.
- `RESTIC_PASSWORD_FILE` comment: drop "the NAS" → "this server"; keep the Synology example line.
- The `--- NAS deploy (dev box only …)` header → `--- Optional push-to-NAS helper scripts (Windows/PowerShell; docs/ops/UPDATE.md) ---`
  plus "Not needed to run Evertold."
Mirror any changed default/description in `docs/CONFIGURATION.md`'s rows for those keys
(`LITESTREAM_REPLICA_PATH`, `RESTIC_REPOSITORY`, `RESTIC_REPOSITORY_LABEL`, and the
"Deploy scripts (your own computer)" section intro). Before changing a value, grep
`backend/tests/` for it; if a test pins the old literal, update the test's expectation only when
it pins documentation, never when it pins behaviour — ask if unsure.

### Step 4 — Guards: Synology sections + all seven runbooks
**Model:** sonnet — from the Tests table.

- `backend/tests/repo_docs.py`: add `headings_at(markdown: str) -> list[tuple[int, list[str]]]` —
  for each 1-based line, the chain of enclosing heading texts (h1…h6, a deeper heading pops
  same-or-deeper levels), fences masked so `# comment` lines inside code are not headings.
- `backend/tests/test_ops_docs_accuracy.py`:
  - `_SYNOLOGY_TOKEN = re.compile(r"/volume\d+|\bDSM\b|Container Manager")`,
    `_SYNOLOGY_HEADING = re.compile(r"synology|helper scripts", re.I)`.
  - `test_synology_specifics_live_only_in_labelled_sections` over `docs/ops/*.md` and
    `docs/QUICKSTART.md`: offender when a line matches the token and no heading in its chain
    matches the heading pattern.
  - Extend `RUNBOOKS` to QUICKSTART + all of DEPLOY, UPDATE, BACKUPS, RESTORE-DRILL,
    CHECKPOINTS, TRANSCRIPTION, VPS-MIGRATION. (HARDENING.md is a security record, not a
    runbook — excluded from RUNBOOKS but included in the Synology scan.)
- Run `cd backend && uv run pytest -q tests/test_ops_docs_accuracy.py tests/test_config_docs.py`;
  fix docs until green (HARDENING.md included — move or relabel any DSM mention there).

### Step 5 — `docs/FUTURE-IDEAS.md` items and README/backups wording check
**Model:** sonnet — two short entries and a check.

- Add under "Tier 3 — someday / if it goes public", using the next numbers and bumping
  "Next item number" to 27:
  - **25. A production compose file for your own reverse proxy or Tailscale.** Today
    `docker-compose.prod.yml` forces `EVERTOLD_TRUSTED_PROXY=cloudflare`, requires
    `CLOUDFLARE_TUNNEL_TOKEN`, and is the only file running the Litestream and restic sidecars,
    so a non-tunnel install gets no backups without hand-written compose. Shape: split the
    backup sidecars into a shareable file, add a proxy variant (no `cloudflared`,
    `EVERTOLD_TRUSTED_PROXY=forwarded`, app port on `127.0.0.1` only), extend the tunnel-only
    guards in `backend/tests/test_ops_compose.py` to it. Related: item 21.
  - **26. One-click installers: Unraid and TrueNAS app templates** (deferred from the
    public-release ops-docs work; Kubernetes/Helm stays out).
  - In item 21, replace the stale "`auth/ratelimit.py` needs a matching branch" clause:
    `EVERTOLD_TRUSTED_PROXY=forwarded` now exists (HARDENING.md).
- Confirm `README.md` and `docs/QUICKSTART.md` both still say, before any invite step, that the
  memories live in one database file and link `docs/ops/BACKUPS.md` (phase 2 wrote it; fix if a
  later edit dropped it).

### Step 6 — Notes for phase 6 of the release
**Model:** sonnet — short prose.

Prepend a `## Notes for future plans (from phase 5)` section to
`plans/public-release/phase-06-history-rewrite-go-public.md` (above its existing notes):
- The clone URL appears in `README.md` and `docs/QUICKSTART.md`; `test_quickstart_docs.py`
  requires them identical — change both when the new public repo's URL is known; also
  `EVERTOLD_SOURCE_URL` in `.env.example`.
- `Compose smoke` (`.github/workflows/compose-smoke.yml`) should be a required check in branch
  protection alongside `CI`; it is listed in `dependabot-auto-merge.yml`.
- `docs/QUICKSTART.md` § Tested runs: add a CI row and a run from the fresh public clone.
- `/volume1` remains in the tree only under Synology-labelled headings (guarded) and in
  `scripts/nas-*` helper defaults derived at runtime — re-check the denylist scan after the rewrite.
Then mark phase 5 done (✓) in `plans/public-release/README.md`'s phase table.

## Tests
Shared helper file: `backend/tests/repo_docs.py`. All pure, in `backend/tests/test_ops_docs_accuracy.py`.

| Test | Setup | Expected |
|---|---|---|
| `test_synology_specifics_live_only_in_labelled_sections` | real ops docs + QUICKSTART | `[]` |
| `test_every_runbook_opens_with_who_needs_time` (extended) | 8 runbooks | all markers present |
| `test_headings_at_tracks_nesting` | md: `# A` / `## B` / text / `## C` / `### D` / text | text under B → `["A","B"]`; under D → `["A","C","D"]` |
| `test_headings_at_ignores_hash_lines_in_fences` | md with a ```` ```sh ```` fence holding `# not a heading` | that line does not change the chain |
| `test_synology_guard_flags_unlabelled_volume_path` | md string `## Backups\n/volume1/x` run through the same check function | one offender |
| `test_synology_guard_allows_helper_scripts_section` | md string `## Optional: push-to-NAS helper scripts\n### Setup\nDSM` | no offender |
| existing `test_config_docs.py`, `test_ops_compose.py` | changed `.env.example` | green |

Factor the per-file check into `synology_offenders(rel: str, markdown: str) -> list[str]` so the
two string-input cells call the same code as the real-docs test.

## Verification
- `just check-fast` (lint at 0 warnings + unit tests, both stacks).
- `just test-api-ops` (this phase changes `.env.example` defaults that `docker-compose.prod.yml` consumes).
- `just lint-docs`.
- `grep -rn 'evertold-backups\|desktop\.lan' docs .env.example` — no hits.
- Human read-through: the user reads BACKUPS.md § 3 as someone with a Linux VPS and a B2 account,
  and CHECKPOINTS.md's first screen to confirm it reads as maintainer-only.
