# Updating Evertold

**Who this is for:** whoever runs the server.

**You need:** shell access to it, and [DEPLOY.md](DEPLOY.md) done. Commands below assume `EVERTOLD_HOME` is set as in DEPLOY.md step 2.

**Time:** about 10 minutes by hand; zero once scheduled.

One page. Numbered. Boring on purpose — an update is not the moment for cleverness.

Not what you're after if you're looking to snapshot and revert local test state for a testing
session, rather than deploy a build — see [test-state checkpoints](CHECKPOINTS.md) instead.

## The ways an update happens

| Route | How | When |
|---|---|---|
| By hand (the default) | [the numbered steps below](#by-hand): change the version, then `up -d` | Any time, and always for troubleshooting or a rollback. |
| Scheduled (optional) | [`scripts/nas-update.sh` on a timer](#automatic-updates-optional) | You want each promoted release (the `stable` branch, or every change on `main` if you [opt in](#which-branch-the-server-follows)) to land on its own within the interval. Only for installs that build from git (`EVERTOLD_IMAGE` blank); it refuses to run while `EVERTOLD_IMAGE` is set. |
| From a Windows PC, one command (optional) | [helper scripts](#optional-helper-scripts-for-a-windows-pc) | Helper scripts for managing your server from a Windows PC. Not needed to run Evertold. |

## By hand

1. **Before you start** — open `/admin/backups` and confirm both targets are green. If the
   off-site target is stale, fix that first; an update is the worst time to be relying on a
   backup you have not got.
2. **Get the new version** —
   `cd "$EVERTOLD_HOME/repo" && git fetch --tags && git checkout v<new-version>`.
3. **Point at it** — in `.env`, change `EVERTOLD_IMAGE` to
   `ghcr.io/thegenecode/evertold:<new-version>`.
4. **Update** — `docker compose $(bash scripts/prod-compose-args.sh) up -d`
   (shorthand: `just prod-up`). Compose downloads the new version because it does not have it
   yet. Migrations run automatically inside the container and are gated.
5. **Watch it come up** —
   `docker compose $(bash scripts/prod-compose-args.sh) logs -f --tail 100`
   (shorthand: `just prod-logs`). Expect `Pre-migration backup written to …`, then
   `Migration complete`, then uvicorn's startup line.
6. **Verify health** — `curl -fsS https://<hostname>/api/health` shows `"journal_mode":"wal"`.

   > **Checking the schema revision (needs a dev checkout):** the `schema_revision` in that
   > response should match `cd backend && uv run alembic heads`.
7. **Verify the app** — sign in as Steward, open one journal, open one entry, run one search.
   Sixty seconds, and it catches what a health check cannot.

For a stricter pin, `EVERTOLD_IMAGE` also accepts a digest,
`ghcr.io/thegenecode/evertold:<version>@sha256:<digest>`, shown by
`docker buildx imagetools inspect ghcr.io/thegenecode/evertold:<version>`.

### If you build the image yourself

Applies when `EVERTOLD_IMAGE` is blank. Step 2 is `git pull --ff-only` on your deploy branch,
step 3 is skipped, and step 4 is
`docker compose $(bash scripts/prod-compose-args.sh) up -d --build` (shorthand:
`just prod-rebuild`). The other steps are the same.

That's it. The sections below are for when something goes wrong, or for occasional
maintenance.

## If something goes wrong

### The container will not start

| Symptom | Exit code in the log | What it means | What to do |
|---|---|---|---|
| `REFUSING TO MIGRATE: no verified pre-migration backup` | 2 | Disk full, or `data/pre-migration` is not writable | Free space or fix permissions, then restart. **Do not** bypass the gate. |
| `REFUSING TO MIGRATE: the live database is damaged` | 3 | `integrity_check`/`foreign_key_check` failed on the live file | Stop. Restore per `docs/ops/RESTORE-DRILL.md`. A copy is preserved in `data/pre-migration/`. |
| Alembic error after the backup line | 1 | The migration itself failed | The pre-migration copy is intact; restore it over `data/evertold.db` with the app stopped, then report the migration bug. |
| `deploy-status.json` says `"failed"` with `"health check never passed"` | — | The image built but the app never answered `/api/health` | Read the app logs (step 5) — this is almost always a migration gate (rows 1–3 above) or a bad `.env`. The updater also logs `last probe output:` right after this line; if that shows the probe itself failing (e.g. a binary the image does not ship) rather than an HTTP error, the app may well be fine and the gate is what is broken. The stamp was not advanced, so fixing the cause and re-running the updater completes the deploy. |

### Rolling back

On a published image: `git checkout v<previous-version>`, set `EVERTOLD_IMAGE` in `.env` back to
that version, and run `up -d` as in step 4. The old image is usually still on disk, so nothing
downloads. If you build the image yourself, `git checkout <previous-tag>` and rebuild as in
step 4 of *If you build the image yourself*.

If the schema
moved, stop the app and copy the matching file out of `data/pre-migration/` back to
`data/evertold.db` (with its `-wal`/`-shm` siblings removed). Downgrade migrations are not
exercised in production — the pre-migration backup file is the supported rollback path, not
`alembic downgrade`.

The checkout leaves the clone on no branch, so a scheduled updater stops (and alerts) rather
than redeploying the bad commit. Once a fix is out, `git switch <your deploy branch>` turns
it back on.

### Did the last automatic update work?

`cat "$EVERTOLD_HOME/deploy-status.json"` gives `result`, `detail`,
`deployed_commit` and `finished_at` in one line. `result: "failed"` means the stack is
still serving `deployed_commit`, and the next scheduled run will retry the build — the
stamp is deliberately not advanced on failure. `tail -50 "$EVERTOLD_HOME/update.log"`
has the detail.

### Forcing a rebuild

This applies only when you build the image yourself.

`rm "$EVERTOLD_HOME/.deployed_commit"` and run
`scripts/nas-update.sh`. With no stamp it always rebuilds. Never edit the stamp to a
commit that was not actually built.

### An update seems stuck

If a run appears stuck, or every run logs "another auto-update run is already in
progress": `nas-update.sh` takes a lock directory
(`$EVERTOLD_HOME/.nas-update.lock`) so two overlapping runs never build
concurrently. If the server was rebooted or the process was killed mid-run, that directory
can be left behind and block every future run. Confirm no `nas-update.sh` process is
actually running (`ps | grep nas-update`), then `rmdir "$EVERTOLD_HOME/.nas-update.lock"`
and re-run.

### Updates stopped: the deploy branch is gone or too old

The server follows whatever branch its clone has checked out. If `deploy-status.json` says
`origin has no '<branch>' branch` (the branch was deleted upstream) or
`predates scripts/prod-compose-args.sh` (the branch is older than this updater), nothing was
reset or rebuilt and the stack still serves `deployed_commit`. Fix it with
`git -C "$EVERTOLD_HOME/repo" switch stable` (or `main`), then run `scripts/nas-update.sh` or
wait for the next run. See [which branch the server follows](#which-branch-the-server-follows).

## Occasional maintenance

### Bumping the pinned images

`cloudflared` (in `docker-compose.cloudflare.yml`), `tailscale/tailscale` (in
`docker-compose.tailscale.yml`) and `litestream` (in `docker-compose.prod.yml`) are pinned on
purpose. Bump one at a time, and re-run
`scripts/restore-drill.sh` after a litestream bump specifically, since its on-disk format
is what the drill depends on.

#### Upgrading from a release before the ingress split

Older releases ran the Cloudflare Tunnel from `docker-compose.prod.yml`. It now lives in
`docker-compose.cloudflare.yml`, still the default. If you type the production command by
hand, switch to `docker compose $(bash scripts/prod-compose-args.sh)` or add
`-f docker-compose.cloudflare.yml`. On a scheduled-update install, run one forced deploy after
the update lands (`just nas-deploy -Force` from the Windows helper, or `just prod-rebuild` on
the server). That first update is run by the previous updater, which starts the stack without
the Cloudflare overlay.

### Disk cleanup

After each successful deploy, `nas-update.sh` removes dangling images
and build cache unused for 7 days, and logs the space reclaimed (`pruned …` lines in
`update.log`). Both cover the whole Docker host, not only Evertold. No-op and failed runs
prune nothing, and neither does a manual rebuild. A machine that never runs the updater
(a development PC) needs cleaning by hand:
`docker image prune -f` then `docker builder prune -f --filter until=168h`.

On a published image, each update leaves the previous version's image behind.
`docker image prune -a -f --filter "until=720h"` removes unused images older than 30 days (whole
Docker host). Keep the last version until the new one has run for a while, since it is the
rollback.

### A full ops check on your server

`just check-ops` validates both compose profiles, creates the production containers to prove
this host accepts their settings, runs the compose smoke test, and runs a full restic restore
drill. It needs `just` and Docker on the server, and it is slow (it is destructive only to its
own scratch data, never to `./data`). Run it once after a release changes
`docker-compose.prod.yml`, since hosts differ in which container settings their kernel
supports. What each check covers: [OPS-CHECKS.md](OPS-CHECKS.md).

## Automatic updates (optional)

`scripts/nas-update.sh` is named for the NAS it first ran on, but it works on any Linux Docker
host. The scheduled updater follows a git branch and builds it, so it is for installs with
`EVERTOLD_IMAGE` blank. With it set, every run stops with `EVERTOLD_IMAGE is set …` in
`update.log` and a failed `deploy-status.json`. Remove the schedule, or blank the variable.
Each run fetches origin and moves to the tip of the branch the clone has checked out
(`stable` if you cloned as the install guide says). If that commit differs from the one the running images were
built from, it rebuilds, waits for `/api/health`, and records the outcome in
`deploy-status.json`. It finds its own paths: with the clone at `$EVERTOLD_HOME/repo` it writes
`update.log`, `.deployed_commit`, `deploy-status.json` and the lock directory under
`$EVERTOLD_HOME`.

1. Put the clone on the branch to follow:
   `git -C "$EVERTOLD_HOME/repo" switch stable`. A clone on a pinned tag
   (`git checkout v<version>`) makes every run stop, on purpose.
2. Confirm the clone can fetch unattended: `cd "$EVERTOLD_HOME/repo" && git fetch origin` must
   succeed with no prompt. A private repo needs a deploy key at `~/.ssh/id_ed25519` for the
   user the schedule runs as (root), with the public half added to the repo's Deploy Keys.
3. Schedule it. The simplest is a root crontab line (`sudo crontab -e`):

   ```
   */15 * * * * $EVERTOLD_HOME/repo/scripts/nas-update.sh >> $EVERTOLD_HOME/update.log 2>&1
   ```

   Spell out `$EVERTOLD_HOME` as the real path (cron does not know your shell variable). On a
   host with a system `/etc/crontab` (it has a user column), `sudo sh scripts/nas-install-schedule.sh --dry-run`
   prints the exact block it would install; run it without `--dry-run` to install it.
4. Verify: wait one interval, then `tail "$EVERTOLD_HOME/update.log"` — expect a
   `=== auto-update finished (no-op) ===` line. `cannot reach the Docker daemon as <user>`
   there means the entry runs as an account that cannot reach the Docker socket: run it as root
   or add that account to the `docker` group.
5. Optional alerting: set `DEPLOY_ALERT_URL` in the schedule's environment to have failures POST
   to a webhook. Unset means the feature is off, not broken.

Every default can be overridden from the environment: `REPO_DIR`, `EVERTOLD_HOME`, `LOG_FILE`,
`STAMP_FILE`, `STATUS_FILE`, `LOCK_DIR`, `DEPLOY_BRANCH`, `HEALTH_URL`, `DEPLOY_ALERT_URL` and
`DOCKER_BIN` (see the header of the script).

### Which branch the server follows

| Branch | What it holds |
|---|---|
| `stable` (the default for new installs) | Released versions, promoted after they have been tested. Moves only when the project promotes a release; nothing promotes automatically. |
| `main` | Every merged change. For people who want to test; it may break. |

To switch, on the server:
`git -C "$EVERTOLD_HOME/repo" fetch origin && git -C "$EVERTOLD_HOME/repo" switch <branch>`.
Every route follows that checkout: the schedule, a Task Scheduler entry, `just nas-deploy` and
the by-hand `git pull`. If you use the Windows helper scripts, also set `EVERTOLD_NAS_BRANCH` in
your dev-box `.env` so their "HEAD differs" warning compares against the right branch.

> **Running your own fork:** create `stable` in your fork from what the server runs now
> (`git push origin <deployed commit>:refs/heads/stable`; the commit is in
> `deploy-status.json`), work and test on `main` somewhere other than the family's server, and
> promote with `git push origin main:stable`. Git refuses this if `stable` has a commit `main`
> lacks, which is what you want. The next run deploys it.

> **Rollback with a promoted branch:** the [rolling back](#rolling-back) steps apply as they
> are. Promotion only ever moves forward, so do not force-push `stable` back to an older commit as a rollback: the updater would
> redeploy it, but the database migrations would not go backwards.

### Synology DSM

- DSM's root-only docker socket is why the schedule should run as root, or the account needs the
  sudoers rule in [the helper-scripts section](#optional-helper-scripts-for-a-windows-pc).
- `sudo sh scripts/nas-install-schedule.sh` installs the block and restarts DSM's crond.
- A DSM major-version upgrade can rewrite `/etc/crontab` and silently drop the block. If updates
  stop, re-run the installer, or use **Control Panel → Task Scheduler → Create → Scheduled Task →
  User-defined script**, run as root, with the path to `nas-update.sh` as the command — it
  survives DSM upgrades.

## Optional: helper scripts for a Windows PC

Not needed to run Evertold. If you manage your server from a Windows PC, these
scripts copy `.env`, deploy and tail logs with one command each. They need
PowerShell, ssh and the `EVERTOLD_NAS_*` settings
([docs/CONFIGURATION.md](../CONFIGURATION.md)). The names say NAS, but they work
with any Linux server you can reach with ssh. Checkpoint recipes (`ckpt-nas-*`) are in
[CHECKPOINTS.md](CHECKPOINTS.md).

One-time setup:

1. Generate a dedicated key on the dev box (do this once):
   `ssh-keygen -t ed25519 -f ~/.ssh/nas_ed25519 -C "evertold-nas-deploy"` (empty passphrase —
   this key only ever runs non-interactively from `nas-deploy.ps1`).
2. Append the **public** half (`nas_ed25519.pub`) to `~/.ssh/authorized_keys` on the server
   for the account `EVERTOLD_NAS_USER` names.
3. `chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys` on the server — DSM silently falls
   back to a password prompt on loose permissions instead of refusing outright, so this is
   easy to miss.
4. **Grant passwordless sudo for the docker binary.** On a Synology NAS, DSM's `/var/run/docker.sock` is
   `srw-rw---- root root` and DSM ships no `docker` group to join, so only root can talk to
   the daemon. Without this rule every deploy dies with
   `permission denied … /var/run/docker.sock`. On the server:

   ```bash
   sudo sh -c '
   f=/etc/sudoers.d/evertold; u="$1"; shift
   cmds=""; for c in "$@"; do cmds="${cmds:+$cmds, }$c"; done
   rule="$u ALL=(root) NOPASSWD: $cmds"
   listed() {
     out=$(sudo -l -U "$u" 2>&1) &&
       ! printf "%s\n" "$out" | grep -qiE "parse error|syntax error" &&
       printf "%s\n" "$out" | grep -qF "NOPASSWD: $cmds"
   }
   if listed; then echo "[ok] already granted: $rule"; exit 0; fi
   bak=$(mktemp) || exit 1
   if [ -f "$f" ]; then cp -p "$f" "$bak" || exit 1; fi
   printf "%s\n" "$rule" >> "$f"; chmod 440 "$f"
   if listed; then echo "[ok] granted: $rule"; rm -f "$bak"; exit 0; fi
   printf "%s\n" "$out"; rm -f "$f"
   if [ -s "$bak" ] && ! cp -p "$bak" "$f"; then
     echo "[ERR] restore failed; previous file kept at $bak"; exit 1
   fi
   rm -f "$bak"; echo "[ERR] sudo did not accept the rule; file restored"
   exit 1
   ' _ \
   '<your-user>' \
   '/usr/local/bin/docker' \
   '/var/packages/ContainerManager/target/usr/bin/docker'
   ```

   It must print `[ok] granted: ...` (or `[ok] already granted: ...` on a re-paste). DSM's
   sudo ships no `visudo`, so the block checks its own work with `sudo -l -U`, which
   re-parses every sudoers file and proves the grant is live. Backup, append, check and
   rollback all run in one root shell, so a file sudo rejects is restored immediately and
   can't lock the account out. Replace `<your-user>` with your `EVERTOLD_NAS_USER`. Both
   paths are listed because `/usr/local/bin/docker` is a symlink DSM recreates on Container
   Manager updates. Only the docker binary is elevated — `nas-update.sh` itself runs as your
   normal account and sudo's its own docker calls, so nothing grants root to a script inside
   a git clone that hard-resets from origin. `nas-deploy.ps1` checks this rule before
   deploying and prints the block above if it is missing; `-NoSudo` (or `EVERTOLD_NAS_SUDO=0`)
   skips sudo entirely for a host where the ssh account can reach the socket directly.
5. Fill in the `EVERTOLD_NAS_*` block in your dev-box `.env` (see `.env.example`) if the
   defaults there don't match your NAS.

Then, from the repo root on the dev box:

| Command | What it does |
|---|---|
| `just nas-env` | Copy `.env` to the NAS checkout and chmod it 600. Run after changing any secret. |
| `just nas-env -DryRun` | Show what `nas-env` would copy, without touching the NAS. |
| `just nas-deploy` | Sync `.env`, run `nas-update.sh` over ssh, wait for `/api/health`, and report the outcome from `deploy-status.json`. Exits non-zero on a failed deploy. |
| `just nas-deploy -Force` | Same, but rebuilds even when the server's branch tip is already the deployed commit. |
| `just nas-deploy -Logs` | Same, then tails the stack's logs afterward (Ctrl-C to stop). |
| `just nas-logs` | Tail the stack's logs directly, skipping sync and deploy. |

`nas-deploy` warns (but does not block) if your local `HEAD` differs from the server's branch
on origin (`EVERTOLD_NAS_BRANCH`, default `main`) or the working tree is dirty. The server
always deploys the branch its own clone has checked out, from origin, never your working
tree.

If a run stops with `Passwordless sudo for docker is not working`, step 4 above has not been
done (or the sudoers rule does not match this `EVERTOLD_NAS_USER` / `EVERTOLD_NAS_REPO` /
`EVERTOLD_NAS_DOCKER`). If `update.log` instead says `cannot reach the Docker daemon as
<user>`, the same rule is missing for whichever account the *scheduled* route runs as (or
that route runs as root and Container Manager itself is down).
