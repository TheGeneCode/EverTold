# Migrating from the NAS to a VPS

Same compose stack, a restored `data/` volume, and a re-pointed tunnel. Nothing is rebuilt
from scratch. Follow these steps in order.

1. **Provision the VPS.** Install Docker and the Compose plugin, then clone this repo onto
   it.

2. **Stop the NAS app first.** Run `just prod-down` on the NAS before copying anything.
   Copying a live WAL-mode SQLite file while it's being written is not a backup — the copy
   can land mid-transaction and come up corrupt. This is why the app stops before step 3.
   ([The restore drill](RESTORE-DRILL.md)'s `scripts/restore-drill.sh --from restic` against
   the VPS is the supported alternative that needs no downtime — use that instead if it's
   available.)

3. **Copy the data.** From the NAS:

   ```bash
   rsync -av data/ vps:/srv/evertold/data/
   ```

   Copy `.env` separately, by hand (e.g. `scp`), never as a one-liner that lands in shell
   history — it holds `CLOUDFLARE_TUNNEL_TOKEN` and, if configured, SMTP credentials.

4. **Bring the stack up on the VPS.**

   ```bash
   just prod-up
   ```

   The tunnel will not be reachable yet — that's expected until step 5.

   CPU containment in `docker-compose.prod.yml` is expressed as `cpu_shares` weights rather
   than hard `cpus:` quotas, because Synology DSM's kernel cannot create a container that
   carries a quota. A normal Linux VPS can, so if this box is shared with other workloads
   and you want hard ceilings, adding `cpus:` back is safe **on the VPS only** — it would
   break every deploy the moment the stack moved back to the NAS.

5. **Re-point the tunnel.** Two options:
   - **Reuse the same tunnel (default, simplest).** Install the `cloudflared` connector on
     the VPS using the same `CLOUDFLARE_TUNNEL_TOKEN`. The Public Hostname route is
     unchanged, so nothing else to configure. Make sure the NAS's `cloudflared` is stopped
     (it is, from step 2) — only one connector should run against a token at a time, or you
     get split ingress with requests randomly landing on whichever instance is up.
   - **Create a new tunnel** and repoint the Public Hostname to it, if you'd rather not
     reuse the token.

6. **Verify.**
   - `curl -fsS https://<hostname>/api/health` over the public hostname.
   - Sign in as Steward and open one entry, to confirm the data volume came across intact.
   - Check `/admin/backups` (phase 5) and re-point the backup targets: the desktop
     `rest-server` was reachable over the LAN from the NAS, but the VPS reaches it over the
     internet instead, so `RESTIC_REPOSITORY` must change or the off-site backup leg
     silently stops running.

7. **Decommission the NAS only after a green [restore drill](RESTORE-DRILL.md) on the VPS.**
   Don't tear down the NAS as part of this migration — keep it as a fallback until
   `just drill restic` proves the VPS's own backups actually restore.
