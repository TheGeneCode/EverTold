# Updating the NAS deployment

One page. Numbered. Boring on purpose — an update is not the moment for cleverness.

Not what you're after if you're looking to snapshot and revert local test state for a testing
session, rather than deploy a build — see [test-state checkpoints](CHECKPOINTS.md) instead.

> **First deploy after the non-root change:** the app's entrypoint `chown`s `./data` to uid
> 10001 on start. That can take a few seconds on a large attachment store and needs no manual
> step.

## The three ways an update happens

| Route | Command | When |
|---|---|---|
| Scheduled | nothing — `scripts/nas-update.sh` on the NAS schedule | The default. Push to `main`, it lands within the interval. |
| Push-button from the dev box | [`just nas-deploy`](#push-button-from-the-dev-box) | An active testing session where you need *this* commit up *now*. |
| By hand on the NAS | the numbered steps below | Troubleshooting, or a rollback. |

1. **Before you start** — open `/admin/backups` and confirm both targets are green. If the
   off-site target is stale, fix that first; an update is the worst time to be relying on a
   backup you have not got.
2. **Pull** — `cd /volume1/docker/evertold/repo && git pull --ff-only`.
3. **Update** — `just prod-rebuild` (or let `scripts/nas-update.sh` do it on its schedule).
   Note that migrations run automatically inside the container and are gated. Periodically
   (not every update — it's slow and destructive to its own scratch data, never to `./data`)
   run `just check-ops` on the Docker host: it validates both compose profiles, creates the
   production containers to prove this host accepts their settings, runs the compose smoke
   test, and runs a full restic restore drill, so drift in `ops/` gets caught before it
   matters. Run it on the NAS itself at least once after any change to
   `docker-compose.prod.yml` — DSM's kernel supports fewer container settings than a normal
   Linux host, and only a create on that host can prove the difference.
4. **Watch it come up** — `just prod-logs`. Expect `Pre-migration backup written to …`, then
   `Migration complete`, then uvicorn's startup line.
5. **Verify health** — `curl -fsS https://<hostname>/api/health` shows `"journal_mode":"wal"`
   and a `schema_revision` matching `cd backend && uv run alembic heads`.
6. **Verify the app** — sign in as Steward, open one journal, open one entry, run one search.
   Sixty seconds, and it catches what a health check cannot.
7. **If the container will not start** — the troubleshooting table:

   | Symptom | Exit code in the log | What it means | What to do |
   |---|---|---|---|
   | `REFUSING TO MIGRATE: no verified pre-migration backup` | 2 | Disk full, or `data/pre-migration` is not writable | Free space or fix permissions, then restart. **Do not** bypass the gate. |
   | `REFUSING TO MIGRATE: the live database is damaged` | 3 | `integrity_check`/`foreign_key_check` failed on the live file | Stop. Restore per `docs/ops/RESTORE-DRILL.md`. A copy is preserved in `data/pre-migration/`. |
   | Alembic error after the backup line | 1 | The migration itself failed | The pre-migration copy is intact; restore it over `data/evertold.db` with the app stopped, then report the migration bug. |
   | `deploy-status.json` says `"failed"` with `"health check never passed"` | — | The image built but the app never answered `/api/health` | `just prod-logs` — this is almost always a migration gate (rows 1–3 above) or a bad `.env`. The updater also logs `last probe output:` right after this line; if that shows the probe itself failing (e.g. a binary the image does not ship) rather than an HTTP error, the app may well be fine and the gate is what is broken. The stamp was not advanced, so fixing the cause and re-running the updater completes the deploy. |

8. **Rolling back** — `git checkout <previous-tag> && just prod-rebuild`, and if the schema
   moved, stop the app and copy the matching file out of `data/pre-migration/` back to
   `data/evertold.db` (with its `-wal`/`-shm` siblings removed). Downgrade migrations are not
   exercised in production — the pre-migration backup file is the supported rollback path, not
   `alembic downgrade`.
9. **Bumping the pinned images** — `cloudflared` and `litestream` are pinned in
   `docker-compose.prod.yml` on purpose. Bump one at a time, and re-run
   `scripts/restore-drill.sh` after a litestream bump specifically, since its on-disk format
   is what the drill depends on.
10. **Checking whether the last automatic update worked** —
    `cat /volume1/docker/evertold/deploy-status.json` gives `result`, `detail`,
    `deployed_commit` and `finished_at` in one line. `result: "failed"` means the stack is
    still serving `deployed_commit`, and the next scheduled run will retry the build — the
    stamp is deliberately not advanced on failure. `tail -50 /volume1/docker/evertold/update.log`
    has the detail.
11. **Forcing a rebuild** — `rm /volume1/docker/evertold/.deployed_commit` and run
    `scripts/nas-update.sh`. With no stamp it always rebuilds. Never edit the stamp to a
    commit that was not actually built.
12. **A run appears stuck, or every run logs "another auto-update run is already in
    progress"** — `nas-update.sh` takes a lock directory
    (`/volume1/docker/evertold/.nas-update.lock`) so two overlapping runs never build
    concurrently. If the NAS was rebooted or the process was killed mid-run, that directory
    can be left behind and block every future run. Confirm no `nas-update.sh` process is
    actually running (`ps | grep nas-update`), then `rmdir /volume1/docker/evertold/.nas-update.lock`
    and re-run.
13. **Disk cleanup** — after each successful deploy, `nas-update.sh` removes dangling images
    and build cache unused for 7 days, and logs the space reclaimed (`pruned …` lines in
    `update.log`). Both cover the whole Docker host, not only Evertold. No-op and failed runs
    prune nothing, and neither does a manual `just prod-rebuild`. The dev PC never runs the
    updater, so clean it by hand:
    `docker image prune -f` then `docker builder prune -f --filter until=168h`.

## Push-button from the dev box

One-time setup, on the NAS:

1. Generate a dedicated key on the dev box (do this once):
   `ssh-keygen -t ed25519 -f ~/.ssh/nas_ed25519 -C "evertold-nas-deploy"` (empty passphrase —
   this key only ever runs non-interactively from `nas-deploy.ps1`).
2. Append the **public** half (`nas_ed25519.pub`) to `~/.ssh/authorized_keys` on the NAS
   for the account `EVERTOLD_NAS_USER` names.
3. `chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys` on the NAS — DSM silently falls
   back to a password prompt on loose permissions instead of refusing outright, so this is
   easy to miss.
4. **Grant passwordless sudo for the docker binary.** DSM's `/var/run/docker.sock` is
   `srw-rw---- root root` and DSM ships no `docker` group to join, so only root can talk to
   the daemon. Without this rule every deploy dies with
   `permission denied … /var/run/docker.sock`. On the NAS:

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
   a git clone that hard-resets from `origin/main`. `nas-deploy.ps1` checks this rule before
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
| `just nas-deploy -Force` | Same, but rebuilds even when `origin/main` is already the deployed commit. |
| `just nas-deploy -Logs` | Same, then tails the stack's logs afterward (Ctrl-C to stop). |
| `just nas-logs` | Tail the stack's logs directly, skipping sync and deploy. |

`nas-deploy` warns (but does not block) if your local `HEAD` differs from `origin/main` or
the working tree is dirty — the NAS always deploys `origin/main`, never your working tree.

If a run stops with `Passwordless sudo for docker is not working`, step 4 above has not been
done (or the sudoers rule does not match this `EVERTOLD_NAS_USER` / `EVERTOLD_NAS_REPO` /
`EVERTOLD_NAS_DOCKER`). If `update.log` instead says `cannot reach the Docker daemon as
<user>`, the same rule is missing for whichever account the *scheduled* route runs as (or
that route runs as root and Container Manager itself is down).
