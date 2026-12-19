## Notes for future plans (from phase 5)
- The clone URL appears in `README.md` and `docs/QUICKSTART.md`; `test_quickstart_docs.py` requires them identical — change both when the new public repo's URL is known; also `EVERTOLD_SOURCE_URL` in `.env.example`.
- `Compose smoke` (`.github/workflows/compose-smoke.yml`) should be a required check in branch protection alongside `CI`; it is listed in `dependabot-auto-merge.yml`.
- `docs/QUICKSTART.md` § Tested runs: add a CI row and a run from the fresh public clone.
- `/volume1` remains in the tree only under Synology-labelled headings (guarded by `test_synology_specifics_live_only_in_labelled_sections`) and in `scripts/nas-*` helper defaults derived at runtime — re-check the denylist scan after the rewrite.

## Notes for future plans (from phase 3)
- If the public repo is not named `TheGeneCode/EverTold`, update the `source_url` default in `config.py`, `UPSTREAM_SOURCE_URL` in `frontend/src/lib/about.ts`, `.env.example`, and the URLs in `SECURITY.md`, `CODE_OF_CONDUCT.md`, `.github/ISSUE_TEMPLATE/config.yml` and `CHANGELOG.md`. Date the 1.0.0 CHANGELOG entry when tagging.

# Phase 6 — History rewrite, new public repo, go live

Builds on Phases 1–5, all green and committed. Strictly last: the rewrite replays every commit,
so any tree change after it means re-running it. Findings F1–F5, F13.
Paste into `/plan-feature`:

---

/plan-feature Publish Evertold: rewrite its git history so no personal or infrastructure
identifier survives in any commit, push the rewritten history to a brand-new public GitHub repo,
turn on GitHub's security features, re-point the family NAS at the new remote, and tag v1.0.0.

Hard constraints:
- **Never force-push the rewrite over `TheGeneCode/EverTold`.** GitHub keeps `refs/pull/*` for
  past PRs (Dependabot PRs exist) and cached views; old commits would stay fetchable by SHA once
  the repo is public. The rewrite goes to a **new** repo; the old one is renamed (e.g.
  `EverTold-private`) and stays private. Decide in-plan whether the new repo takes the
  `EverTold` name after the rename (recommended — badges and links already use it).
- **Every outward-facing or destructive action is a human gate.** The plan writes scripts and a
  numbered checklist; the implement session runs only local, reversible steps (rewrite in a
  scratch clone, verify). Creating the repo, pushing, changing visibility, renaming, and touching
  the NAS are run by the human, one at a time, each with a verify step. The `/implement-plan` run
  stops at the first gate and reports.
- **The family instance never goes down unplanned.** The NAS keeps pulling from the old repo
  until the new one is verified; then its remote is re-pointed. Because the rewrite changes every
  SHA, the NAS clone's `.deployed_commit` stamp (see `docs/ops/UPDATE.md`) will not match — plan
  for that (fresh clone or reset + stamp update) and run `docs/ops/UPDATE.md`'s verify steps.
  Take a backup snapshot first (`docs/ops/BACKUPS.md`).

Requirements:
- **Rewrite script** `scripts/publish_rewrite.sh` (bash, runs `git filter-repo`; check it is
  installed — `uv tool install git-filter-repo` or pip): operates on a **fresh mirror clone in a
  scratch directory**, never the working repo. Inputs are untracked local files only:
  `.publish-mailmap` (personal email → `1274287+TheGeneCode@users.noreply.github.com`, name
  normalised to one form) and `.publish-replace.txt` (`literal==>replacement` lines generated from
  `.publish-denylist`); both gitignored. Steps: `--mailmap`, `--replace-text` (blobs),
  `--replace-message` (commit messages), `--invert-paths` for the two deleted cookie-jar files and
  anything phase 1 removed from HEAD (read its next-phase notes). Then expire reflogs + `gc` in
  the scratch clone.
- **Verify the rewrite before anything leaves the machine**: `just privacy-scan --history` (phase
  1's scanner, against the scratch clone) → 0 hits across blobs, paths, messages, author and
  committer fields; `gitleaks git` → 0 findings (allowlist from phase 1 still applies);
  `git log --format='%ae %ce' | sort -u` shows only noreply/bot addresses; HEAD tree diff vs the
  pre-rewrite HEAD is empty except for scrubbed strings; `just check-fast` passes in the scratch
  clone. Any hit → fix the replace file and re-run from a fresh mirror.
- **Go-public checklist** (`plans/public-release/GO-PUBLIC-CHECKLIST.md`, human-run), in order:
  1. Backup snapshot of the NAS instance; confirm restic + Litestream fresh.
  2. Rename old repo → `EverTold-private` (stays private); confirm NAS can still pull (GitHub
     redirects renamed repos — verify, don't assume).
  3. Create new **private** repo `EverTold`; push rewritten `main` + tags from the scratch clone.
  4. Re-create repo config there: Actions secrets the workflows reference (grep `secrets.` —
     e.g. `DEPENDABOT_AUTOMERGE_TOKEN`), Dependabot config is in-tree, environments, GHCR package
     permissions for the worker image (`.github/workflows/worker-image.yml`).
  5. Let CI and E2E run green on the new repo.
  6. Apply phase 2's GitHub settings: private vulnerability reporting, secret scanning + push
     protection, Dependabot alerts/security updates, branch protection on `main`, fork-PR
     workflow approval, read-only default `GITHUB_TOKEN`. Repo description, topics
     (`self-hosted`, `pwa`, `family`, `journaling`, `fastapi`, `sveltekit`), website = none.
  7. Human runs `just check-full` locally against the new clone.
  8. Re-point the NAS clone to the new remote, handle the SHA discontinuity, run the update
     runbook's verify steps; confirm the family instance is healthy.
  9. Flip the new repo to **public**. Re-run gitleaks via GitHub secret scanning results.
  10. Tag `v1.0.0`, date the `CHANGELOG.md` entry, create a GitHub Release with notes from it.
  11. Decide image publishing: recommend publishing the app image to GHCR on tags
      (`ghcr.io/thegenecode/evertold`) so strangers need not build — or record it in
      `docs/FUTURE-IDEAS.md` if deferred. If adopted, it is its own small plan after release.
  12. Update local working clones (`git remote set-url`, re-clone recommended) and the
      `genekit` ledger/notes if they reference the old repo.
- **Local git identity going forward**: set `user.email` to the noreply address in this repo's
  config so new commits don't re-introduce the personal email; mention enabling GitHub's "Block
  command line pushes that expose my email".

Tests: the verification block above is the test; add a unit test only if `publish_rewrite.sh`
grows logic beyond calling filter-repo (prefer it doesn't). Verification: scratch-clone
`just privacy-scan --history` = 0, `gitleaks git` = 0, `just check-fast` green; then the
checklist, gate by gate.

Out of scope: announcing the project anywhere, a website, image publishing implementation.

## Notes from phase 1
- Add the strategy's `## Dropped from HEAD` paths (`ops/nas-canonical/`, `backend/tests/test_nas_canonical_drift.py`) to `--invert-paths`.
- `.publish-denylist` lines accept an optional `==>REPLACEMENT` suffix, so the same file can feed `--replace-text`.
- Verify command: `privacy_scan.py --repo <scratch clone> --denylist <working repo>/.publish-denylist --history`.
- `.gitleaks.toml` allowlists are SHA-independent, so `just secret-scan` stays green after the rewrite.

## Notes from phase 2
GitHub security settings checklist that item 6 applies (repo is private until then):
1. Settings → Code security: Private vulnerability reporting **on**; Dependency graph **on**; Dependabot alerts **on**; Dependabot security updates **on**; Secret scanning **on**; Push protection **on**.
2. Settings → Actions → General: Workflow permissions **Read repository contents and packages**; "Allow GitHub Actions to create and approve pull requests" **off**; Fork pull request workflows from outside collaborators **Require approval for all outside collaborators**; "Require actions to be pinned to a full-length commit SHA" **on** if offered (every `uses:` already is, `tests/test_env_example.py::test_every_workflow_action_is_sha_pinned`).
3. Rules → Rulesets → `main`: block force pushes; block deletion; require status checks `Backend (lint + tests)`, `Frontend (lint + typecheck + unit + build)`, `Secret scan (gitleaks, full history)` (names from `.github/workflows/ci.yml`; confirm them against the first green run on the new repo).
4. Re-create `DEPENDABOT_AUTOMERGE_TOKEN` as a fine-grained PAT scoped to the new repo only (Contents, Pull requests, Workflows: read/write), stored as both an Actions and a Dependabot secret; revoke the old one.
5. Optional follow-up, not a gate: public repos get native auto-merge and required checks, so `dependabot-auto-merge.yml` could become `gh pr merge --auto`.

Also: phase 2 forced safe values in `docker-compose.prod.yml`, so the NAS re-point needs no `.env` edits.
`EVERTOLD_TRUSTED_PROXY=1` in an old `.env` still means `cloudflare`.
