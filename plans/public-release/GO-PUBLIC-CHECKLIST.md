# Go-public checklist

- Human-run, one gate at a time.
- Each gate ends with a **Verify** that must pass before the next.
- `/implement-plan` stops before Gate 1. Gates 0 and 7 are local. Everything else is
  outward-facing or touches the family instance.
- Never write a denylist value into this file, a commit, an issue or a log.

Placeholders used throughout: `$EVERTOLD_HOME` (NAS), and `NOREPLY` =
`1274287+TheGeneCode@users.noreply.github.com`.

## Gate 0 — Prepare inputs and rewrite (local, no network except tool install)

1. Make sure everything is committed and pushed to the *old* repo: `git status` clean, on
   `main`, `git fetch && git status -sb` shows no ahead/behind. `EverTold-private` then holds
   the complete pre-rewrite history as the archive. `plans/publish-ready-docs/` must be
   complete. Then
   `git grep -nE '\b(BACKLOG|ENGINEERING-IMPROVEMENTS|FUTURE-IDEAS)\b' -- ':!plans' ':!.claude' ':!.gitignore' ':!backend/tests/test_docs_structure.py' ':!scripts/publish_rewrite.sh'`
   prints nothing.
2. Install the tools: `uv tool install git-filter-repo`. Then `git filter-repo --version` and
   `gitleaks version` both print.
3. Write `.publish-mailmap` at the repo root. It is untracked: `.gitignore` covers
   `.publish-*`. The file tells the rewrite which name and email to put on old commits.
   - See what history holds: `git log --all --format='%an <%ae>%n%cn <%ce>' | sort | uniq -c`.
   - Each line reads `Wanted Name <wanted@email> <email-in-old-commits>`. The last
     `<…>` is optional. Without it, the line only fixes the name on commits that already
     use the wanted email.
   - Write the noreply address out in full. `NOREPLY` is a placeholder in this checklist,
     never literal file content. The file needs one name line, plus one line per other
     email of yours:
     ```
     TheGeneCode <1274287+TheGeneCode@users.noreply.github.com>
     TheGeneCode <1274287+TheGeneCode@users.noreply.github.com> <your-old-email>
     ```
     The first line renames every noreply commit (e.g. old `Gene` ones) to `TheGeneCode`.
     The second swaps that old email for noreply. Add a second-style line for each
     non-noreply email the listing shows.
   - Leave out `dependabot[bot]` and `GitHub <noreply@github.com>` (web-flow commits). They
     are already public-safe.
   - Nothing else goes in this file. Replacement values belong in `.publish-denylist`
     (step 4).
   - Check: `git -c mailmap.file=.publish-mailmap log --all --use-mailmap --format='%aN <%aE>%n%cN <%cE>' | sort | uniq -c`
     shows only `TheGeneCode <NOREPLY>`, `GitHub <noreply@github.com>` and `dependabot[bot]`.
4. Choose replacements:
   `just privacy-scan --history 2>/dev/null | grep -oE 'entry #[0-9]+ \([^()]*\)$' | grep -oE 'entry #[0-9]+' | sort | uniq -c`
   lists the entries with history hits (counts only). Hits exit 1, so `just` reports
   `recipe privacy-scan failed`. That is expected here. The counts should add up to the
   `N hit(s)` total that `just privacy-scan --history | tail -1` prints. The match is
   anchored at the line end because route-group paths like `(app)` contain parentheses.
   `#N` is the entry's 1-based line number in `.publish-denylist`. For each one, append
   `==>REPLACEMENT` on that line. Use the neutral value phase 1 put in HEAD (for example the NAS host
   became `nas.local`) so old commits read naturally. Entries left without `==>` become
   `***REMOVED***`. Lines apply in file order: put a longer entry before a shorter one it
   contains.
5. `just publish-rewrite`. Expect seven `PASS` lines and exit 0. If anything FAILs:

   | FAIL | Fix |
   |---|---|
   | `idents` | add the missing identity to `.publish-mailmap` |
   | `privacy-scan` content/message hit | add or adjust the denylist line, re-run |
   | `privacy-scan` path or binary-blob hit | stop. It needs a `DROP_PATHS` change in `scripts/publish_rewrite.sh` (commit it, then re-run) or a new plan |
   | `tree` | stop. HEAD changed under a replacement; HEAD must scan clean first (`just privacy-scan`) |
   | `gitleaks` | compare with `just secret-scan` on the source; allowlists are SHA-independent |

6. `just check-fast` in the working repo at that same commit (the `tree` PASS makes this proof
   for the rewritten HEAD).

**Verify:** all seven PASS; `cat ../evertold-publish/source-head` equals `git rev-parse HEAD`;
`check-fast` green.

## Gate 1 — Back up and freeze the family instance

1. On the NAS: `/admin/backups` shows both targets green. Check the status files per
   `docs/ops/BACKUPS.md` § Reading the status files (Litestream and restic both fresh), then
   take one extra on-demand restic snapshot as that doc describes.
2. Note the running commit: `cat "$EVERTOLD_HOME/deploy-status.json"`.
3. Pause the scheduled updater (DSM Task Scheduler entry or crontab line from
   `scripts/nas-install-schedule.sh`) until Gate 8. Nothing rebuilds while remotes move.

**Verify:** the new snapshot is listed; the schedule is disabled; the app answers
`/api/health`.

## Gate 2 — Rename the old repo and re-point every clone at it

1. `gh repo rename EverTold-private -R TheGeneCode/EverTold` (it stays private).
2. Immediately, in every local clone and worktree (`git worktree list`):
   `git remote set-url origin https://github.com/TheGeneCode/EverTold-private.git`.
3. On the NAS: `cd "$EVERTOLD_HOME/repo" && git remote get-url origin`. Set the
   `EverTold-private` URL in the same form (ssh `git@github.com:TheGeneCode/EverTold-private.git`
   or https). The deploy key moves with the renamed repo.
4. Why not rely on GitHub's redirect: it stops the moment Gate 3 reuses the name. Anything
   still pointing at `TheGeneCode/EverTold` would then talk to the *new* repo, and a
   `git push` from an unrewritten clone would publish the old history.

**Verify:** `git ls-remote origin refs/heads/main` from the working clone and from the NAS
clone both print the old `main` SHA.

## Gate 3 — Create the new private repo and push the rewrite

1. `gh repo create TheGeneCode/EverTold --private`. No README, licence or gitignore: it must
   be empty.
2. Re-check the scratch: `cat ../evertold-publish/source-head` still equals the working
   clone's `git rev-parse HEAD`. If not, re-run Gate 0 step 5.
3. Push:
   ```
   cd ../evertold-publish/evertold
   git remote add origin https://github.com/TheGeneCode/EverTold.git
   git push -u origin main
   ```

**Verify:** `git ls-remote origin` lists only `refs/heads/main` at the rewritten SHA; the
GitHub commit list shows the noreply identity (avatar linked to the account) on old commits.

## Gate 4 — Re-create repo configuration

1. Secrets: the only `secrets.` reference is `DEPENDABOT_AUTOMERGE_TOKEN`
   (`.github/workflows/dependabot-auto-merge.yml`). Create a fine-grained PAT scoped to
   `TheGeneCode/EverTold` only, with Contents, Pull requests and Workflows read/write. Then:
   - `gh secret set DEPENDABOT_AUTOMERGE_TOKEN -R TheGeneCode/EverTold`
   - `gh secret set DEPENDABOT_AUTOMERGE_TOKEN -R TheGeneCode/EverTold --app dependabot`
   - Revoke the old PAT.
2. Nothing else to carry over:
   - No workflow uses `environment:`.
   - No package is published: `worker-image.yml` builds and tests locally only.
   - Dependabot config is in-tree.

**Verify:** `gh secret list -R TheGeneCode/EverTold` and `… --app dependabot` both show the
token.

## Gate 5 — CI green on the new repo

1. The push already ran `CI` and `Compose smoke`. Start the others:
   `gh workflow run e2e.yml -R TheGeneCode/EverTold` (E2E is schedule/dispatch only) and
   `gh workflow run worker-image.yml -R TheGeneCode/EverTold`.
2. `gh run list -R TheGeneCode/EverTold --limit 10`.

**Verify:** CI (3 jobs), Compose smoke, E2E (both suites) and Worker image are all green.
Write down the exact check names shown, for Gate 9's ruleset.

## Gate 6 — Security and repo settings (the ones available while private)

Apply phase 2's list (`plans/public-release/phase-06-history-rewrite-go-public.md` § Notes
from phase 2):
- Code security: dependency graph, Dependabot alerts, Dependabot security updates on.
- Actions → General:
  - Workflow permissions: read repository contents and packages.
  - "Allow GitHub Actions to create and approve pull requests": off.
  - Fork PR workflows from outside collaborators: require approval for all.
  - "Require actions to be pinned to a full-length commit SHA": on if offered.
- Private vulnerability reporting, secret scanning, push protection and rulesets may not be
  offered on a private personal repo. Whatever is not offered moves to **Gate 9b**.
- `gh repo edit TheGeneCode/EverTold --description "Self-hosted family memory journal: elders answer prompts, family reads and asks follow-ups." --homepage "" --add-topic self-hosted --add-topic pwa --add-topic family --add-topic journaling --add-topic fastapi --add-topic sveltekit`.
- Account (github.com/settings/emails): "Keep my email addresses private" and "Block command
  line pushes that expose my email" both on.

**Verify:** `gh api repos/TheGeneCode/EverTold/actions/permissions/workflow` shows
`"default_workflow_permissions":"read"` and `"can_approve_pull_request_reviews":false`.
`gh repo view TheGeneCode/EverTold --json description,repositoryTopics` matches.

## Gate 7 — New working clone + full local gate

1. Close the editor.
2. Rename the old working folder `evertold` → `evertold-private`. Its origin already points to
   `EverTold-private`.
3. Clone the new repo into the same path: `git clone https://github.com/TheGeneCode/EverTold.git evertold`.
4. Copy the untracked local files across: `.env` (dev), `.publish-denylist` (keep it for
   future scans), and the gitignored private tracking docs: `docs/BACKLOG.md`,
   `docs/ENGINEERING-IMPROVEMENTS.md`, `docs/FUTURE-IDEAS.md` and `docs/archive/`. They exist
   only on this disk. Do not copy `.publish-mailmap`.
5. In the new clone:
   - `git config user.name TheGeneCode`
   - `git config user.email NOREPLY`
   - `git config core.hooksPath .githooks`
   - then `cd backend && uv sync`, and `cd frontend && npm ci`.
6. `just privacy-scan --history` → `0 hits` (scans what GitHub actually returned).
7. `just check-full` (~25 min).

**Verify:** both green.

## Gate 8 — Re-point the family NAS at `stable`

From here on the family instance tracks a `stable` branch, not `main`. Work lands on `main`
and reaches the family only when promoted with `git push origin main:stable`. Background and
the day-to-day promote flow: `docs/ops/UPDATE.md` § Holding updates until you promote them.
The NAS clone follows whatever branch it has checked out (`scripts/nas-update.sh`), so the
switch in step 4 re-points the schedule, `just nas-deploy` and by-hand pulls all at once.

1. If the NAS uses ssh: remove its deploy key from `EverTold-private` and add the same public
   half, read-only, to `EverTold` (GitHub allows one repo per deploy key).
2. From the new working clone (Gate 7): `git push origin main:refs/heads/stable`. Then
   `git ls-remote origin refs/heads/stable` prints the same SHA as `main`.
3. `cd "$EVERTOLD_HOME/repo" && git remote set-url origin <EverTold URL, same form> && git fetch origin`.
4. `git switch stable`. This creates a local `stable` that tracks `origin/stable`. The tree is
   byte-identical to what is running, so no file changes. The NAS's old local `main` stays as
   the rollback point until step 8.
5. Run the updater once by hand (`sudo sh "$EVERTOLD_HOME/repo/scripts/nas-update.sh"`, or as
   set up per `docs/ops/UPDATE.md`). What to expect:
   - `update.log` shows `deploy branch: stable`.
   - No "history diverged" alert: the switch already put HEAD on the new history.
   - `reset --hard` leaves the untracked `.env` and `data/` alone. **Never run `git clean`
     here.**
   - The stamp holds an old-history SHA, so it rebuilds once. The tree is byte-identical, so
     this is the only rebuild.
   - Do not hand-edit `.deployed_commit` (UPDATE.md § If something goes wrong → Forcing a
     rebuild).
6. Verify per `docs/ops/UPDATE.md` § By hand steps 4–6: logs, `/api/health` (`wal`,
   `schema_revision` matches), Steward sign-in, open a journal and an entry, run one search.
7. Re-enable the scheduled updater. On the dev box, set `EVERTOLD_NAS_BRANCH=stable` in `.env`
   so `just nas-deploy`'s "HEAD differs" warning compares against `stable`.
8. Optional, once the instance has run cleanly on `stable` for a while: in the NAS clone,
   `git branch -D main && git reflog expire --expire=now --all && git gc --prune=now` to drop
   the old history.

**Rollback (before step 8):** move the deploy key back, set-url back to `EverTold-private`,
`git switch main`, re-run the updater.

**Verify:** `deploy-status.json` shows `result` ok and the new SHA;
`git -C "$EVERTOLD_HOME/repo" symbolic-ref --short HEAD` prints `stable`;
`git -C "$EVERTOLD_HOME/repo" rev-parse 'HEAD^{tree}'` equals the scratch clone's.

## Gate 9 — Go public

1. `gh repo edit TheGeneCode/EverTold --visibility public --accept-visibility-change-consequences`.
2. **9b** — apply the rest of phase 2's list right away:
   - Private vulnerability reporting on.
   - Secret scanning on, push protection on.
   - Ruleset on `main`: block force pushes, block deletion, and require the Gate 5 check
     names. That means `Backend (lint + tests)`,
     `Frontend (lint + typecheck + unit + build)`,
     `Secret scan (gitleaks, full history)` and
     `Compose smoke (quickstart + claim round-trip)`.
   - Ruleset on `stable`: block force pushes and block deletion. No required checks, since
     every commit reaches it from `main` already green. This makes `git push origin main:stable`
     the only way in, and it refuses anything that is not a fast-forward.
3. Anonymous check from a temp dir:
   `git clone https://github.com/TheGeneCode/EverTold.git pubcheck`, then
   `just privacy-scan --repo <abs path>/pubcheck --history` from the working clone → 0.
4. Optional: switch the NAS remote to https and delete the deploy key, since a public repo
   needs no credential.

**Verify:**
- `gh api repos/TheGeneCode/EverTold --jq .security_and_analysis` shows secret scanning and
  push protection enabled.
- `gh api repos/TheGeneCode/EverTold/private-vulnerability-reporting` → `{"enabled":true}`.
- `gh api repos/TheGeneCode/EverTold/secret-scanning/alerts --jq length` → `0`.
- `gh repo view TheGeneCode/EverTold-private --json visibility` → `PRIVATE`.

## Gate 10 — v1.0.0

1. Branch `release/1.0.0` in the new clone. In the same PR:
   - `CHANGELOG.md`: change `## [1.0.0] - unreleased` to `## [1.0.0] - YYYY-MM-DD` and delete
     the `<!-- dated and tagged in public-release phase 6 -->` line.
   - `docs/QUICKSTART.md` § Tested runs: add a CI row and a row for a run from the fresh
     public clone.
   - Mark phase 6 ✓ in `plans/public-release/README.md`.
   - `git mv plans/public-release plans/complete/public-release` and
     `git mv plans/publish-evertold-rewrite-history.md plans/complete/public-release/`, and
     `git mv plans/publish-ready-docs plans/complete/public-release/` if it is still in
     `plans/`.
   - Then `just check-fast`, open the PR, wait for green, merge.
2. On the merged `main`: `git tag -a v1.0.0 -m "Evertold 1.0.0" && git push origin v1.0.0`.
   Then `git push origin main:stable` so the family instance runs exactly v1.0.0. It is the
   first real promotion.
3. Release notes:
   `awk '/^## \[1\.0\.0\]/{f=1;next} /^## \[/{f=0} /^\[[^]]*\]: /{next} f' CHANGELOG.md > ../release-notes.md`,
   then
   `gh release create v1.0.0 -R TheGeneCode/EverTold --title "Evertold 1.0.0" --notes-file ../release-notes.md`.

**Verify:** `gh release view v1.0.0 -R TheGeneCode/EverTold`; the README CI badge is green;
the About screen links to the public repo.

## Gate 11 — Image publishing decision

Recommended: publish the app image to `ghcr.io/thegenecode/evertold` on `v*` tags, so
strangers need not build. That is its own small plan (`/plan-feature publish the app image to
GHCR on release tags`). If deferred, open an `enhancement` issue on the public repo instead,
so strangers can see it is planned.

## Gate 12 — Tidy up

1. Archive `EverTold-private` (Settings → Archive): it is read-only, stays private, and stops
   Dependabot PRs. Keep it; it is the pre-rewrite record.
2. Re-clone (or `set-url`) any other machine's clone, and update any script or scheduled task
   that names the old folder.
3. genekit: grep its ledger and notes for the old repo name and fix per its `CHARTER.md`
   § Ledger hygiene.
4. Delete `../evertold-publish/` and `.publish-mailmap`. Both hold private strings.

**Verify:** `gh repo view TheGeneCode/EverTold-private --json isArchived` → `true`; the
scratch folder is gone.
