# Running Evertold for your family

**Who this is for:** whoever looks after the family's tech, installing Evertold on a machine that stays on.

**You need:** an always-on Linux machine with Docker Engine and Compose v2 (a NAS that runs Docker, a mini-PC, or a small VPS), a second disk or machine for backups, and **one** way in for the family: a domain (about $10/year) with a free Cloudflare account, a free Tailscale account, or a reverse proxy with HTTPS that you already run on that machine. `just` is optional: every step shows the plain `docker compose` command.

**Time:** 1–2 hours, plus up to a day waiting for DNS on the Cloudflare route.

Tried it on your own computer first? That is [QUICKSTART.md](../QUICKSTART.md). This page is the real install, written for someone who will not remember any of it in six months. Follow it top to bottom. It splits once, at step 3, where you choose how the family reaches it, and joins up again at step 5.

## 1. What you're building

Evertold runs as a small set of containers on your server, with `app` at the centre, started
together by Docker Compose (the tool that reads the `docker-compose*.yml` files):

- `app`: Evertold itself.
- one **way in**: `cloudflared` (Cloudflare Tunnel) or `tailscale` (Tailscale Funnel). There
  is none when your own reverse proxy is the way in.
- `litestream`: keeps a live copy of the database on a second disk.
- `backup`: a daily encrypted copy somewhere else.

How a family member's browser reaches the app, for each way in:

```
browser → Cloudflare edge → tunnel → cloudflared container → app:8000
browser → Tailscale Funnel → tailscale container → app:8000
browser → your proxy (HTTPS) → 127.0.0.1:8081 → app:8000
```

The two tunnel routes dial **out** from your server. They publish no port, so there is nothing
to open or forward on your router. With your own proxy, the app answers only on the server
itself (`127.0.0.1`), never on the LAN.

Voice transcription is optional: [TRANSCRIPTION.md](TRANSCRIPTION.md). Every setting is in
[CONFIGURATION.md](../CONFIGURATION.md#deploy-and-compose).

> **Curious how it fits together?** [ARCHITECTURE.md § Deployment & ops](../ARCHITECTURE.md#deployment--ops).

## 2. Pick a home for it: `$EVERTOLD_HOME`

Choose one folder for everything Evertold keeps on this machine, and use it in every command
below. `/opt/evertold` is a fine choice on most Linux servers. Avoid spaces in the path: the scheduled updater writes it into a crontab line unquoted.

```bash
export EVERTOLD_HOME=/opt/evertold
sudo mkdir -p "$EVERTOLD_HOME" && sudo chown "$USER" "$EVERTOLD_HOME"
git clone https://github.com/TheGeneCode/EverTold.git "$EVERTOLD_HOME/repo"
cd "$EVERTOLD_HOME/repo"
git checkout v<version>
```

`<version>` is the newest release on the project's
[GitHub Releases page](https://github.com/TheGeneCode/EverTold/releases) (for example `1.2.0`).
The same number goes in `.env` in step 5.

If you will use the [scheduled updater](UPDATE.md#automatic-updates-optional), run
`git switch stable` instead of `git checkout v<version>`. The updater follows a branch, and
stops on a pinned tag (detached HEAD) on purpose.

```
$EVERTOLD_HOME/
├── repo/                  the code (your clone)
│   ├── .env               your settings and secrets (step 5)
│   ├── data/              the database and every attachment: your family's memories
│   └── tailscale-state/   Tailscale route only: this machine's Tailscale login
├── update.log             written by the optional scheduled updater
├── deploy-status.json     outcome of the last automatic update
└── .deployed_commit       (scheduled updater only) which commit the running images were built from
```

Docker must be installed first: <https://docs.docker.com/engine/install/>. On a Synology NAS,
see [On a Synology NAS](#on-a-synology-nas).

## 3. Choose how your family reaches it

| Route | Cost | Address the family bookmarks | You need | Pick it if |
|---|---|---|---|---|
| **Cloudflare Tunnel** | about $10/year for the domain | `https://journal.example.com` | a domain whose DNS is on Cloudflare | you want an address that is easy to read aloud and type |
| **Tailscale Funnel** | $0 | `https://evertold.<tailnet>.ts.net` | a free Tailscale account | you have no domain. The free tier is bandwidth-limited and meant for personal use, which is fine for a family journal |
| **Your own reverse proxy** | whatever you already pay | your own domain | Caddy, nginx or Traefik serving HTTPS on this machine | you already run one |

You can switch later by changing `EVERTOLD_INGRESS` and the public address. But every claim
link and QR code you have already handed out carries the old address, so **choose before you
invite the family**.

## 4. Set up your way in

Do only the subsection for the route you chose, then go on to step 5.

### Cloudflare Tunnel

#### 1. Put the domain on Cloudflare DNS

1. In the Cloudflare dashboard, **Add a site**, enter your domain, and pick the **Free**
   plan.
2. Cloudflare gives you two nameservers. Copy them.
3. At your domain's registrar, replace the existing nameservers with those two.
4. Wait for Cloudflare to show the site as **Active** — this can take minutes, or up to
   24 hours depending on the registrar's DNS propagation.

Cost note: Cloudflare's Free plan and the tunnel itself are $0. The only recurring cost is
the domain registration, typically ~$10/year.

#### 2. Create the tunnel

1. In the Cloudflare **Zero Trust** dashboard, go to **Networks → Tunnels → Create a
   tunnel**.
2. Choose connector type **Cloudflared**.
3. Name it `evertold`.
4. Cloudflare shows you a connector token. **Copy it.**
5. On your server, paste it into `CLOUDFLARE_TUNNEL_TOKEN` in `.env` (step 5).

**This token is the entire ingress.** Anyone with it can stand up a connector that answers
for your hostname. Never commit it — `.env` is already gitignored — and never paste it
anywhere but your server's `.env` file.

#### 3. Route the hostname

Still in the tunnel you just created, open the **Public Hostname** tab and add a route:

- **Subdomain + domain**: whatever hostname you want the family to use (e.g.
  `journal.example.com`).
- **Service type**: `HTTP`.
- **URL**: `app:8000`.

> **Why `app:8000`, not `localhost:8000`:** `cloudflared` and `app` share the Docker
> Compose network, so `app` is the service's DNS name on that network. `localhost` inside the
> `cloudflared` container refers to `cloudflared` itself, which has nothing listening on
> port 8000 — this is the single most common way a fresh tunnel setup breaks.

### Tailscale Funnel

1. Create a free account at <https://tailscale.com>.
2. In the admin console, open **DNS**. Enable **MagicDNS**, then under **HTTPS Certificates**
   select **Enable HTTPS**. Note your tailnet name, shown on the same page (for example
   `tail1234.ts.net`). Enabling HTTPS publishes your machine names in a public certificate
   log, so the name `evertold` becomes visible there. Nothing else about your journal does.
3. Open **Access controls**, expand the **Funnel** section and select **Add Funnel to
   policy**. This adds the `funnel` node attribute to your policy file, which is what allows
   the server to accept visitors from the internet.
4. Open **Settings → Keys** and generate an auth key. It is used once, for the server's first
   login, and goes in `.env` as `TAILSCALE_AUTHKEY` (step 5).
5. Your family's address will be `https://<TAILSCALE_HOSTNAME>.<tailnet>.ts.net`, for example
   `https://evertold.tail1234.ts.net`. `TAILSCALE_HOSTNAME` is `evertold` unless you change it.

Nothing in Tailscale's setup points at a port: the serve config that ships with Evertold
(`ops/tailscale/serve.json`) already sends visitors to `app:8000`.

> **Warning — do this after first boot (step 6), or the address stops working in about six
> months.** In the admin console, open **Machines**, find the `evertold` machine, open its
> **⋯** menu and select **Disable key expiry**. Tailscale otherwise signs the machine out
> after roughly six months, and an elder opening the journal sees an error with no idea why.

The first visit to the address can take up to a minute while Tailscale issues the HTTPS
certificate. Later visits are instant.

### Your own reverse proxy

Point your proxy at `http://127.0.0.1:8081` (or the port you set in `EVERTOLD_PROXY_PORT`).
The app is published on the server's loopback address only, so **the proxy must run on this
same machine**. It must also serve HTTPS: production marks the sign-in cookie secure, so
over plain http nobody stays signed in.

A minimal Caddyfile (Caddy gets the HTTPS certificate for you):

```
journal.example.com {
    reverse_proxy 127.0.0.1:8081
}
```

Set `EVERTOLD_TRUSTED_PROXY_HOPS` to the number of proxies between the internet and the app:
`1` for just your proxy, `2` if a CDN sits in front of it. Getting this wrong weakens the
sign-in rate limits; the details are in
[HARDENING.md § Deployment shapes](HARDENING.md#deployment-shapes).

> **Proxy in a container?** A proxy running in its own container can only reach the server's
> `127.0.0.1` if it uses host networking. If yours does not, use the Tailscale or Cloudflare
> route instead, rather than publishing the app port more widely: an app port reachable from
> anywhere but your proxy lets anyone forge their address past the rate limits (see
> [the contract](HARDENING.md#the-evertold_trusted_proxy-contract)).

## 5. Fill in `.env`

```bash
cd "$EVERTOLD_HOME/repo"
cp .env.example .env
chmod 600 .env
```

Then edit `.env`. First set the route you chose in step 3: `cloudflare`, `tailscale` or
`proxy`. Then the public address and the security setting:

```
EVERTOLD_INGRESS=<cloudflare, tailscale or proxy>
EVERTOLD_PUBLIC_BASE_URL=https://<your-address>
EVERTOLD_COOKIE_SECURE=1
EVERTOLD_IMAGE=ghcr.io/thegenecode/evertold:<version>
```

`EVERTOLD_PUBLIC_BASE_URL` must be exactly the address from step 4, scheme included —
claim links, QR codes, and every emailed link are built from this value.

`EVERTOLD_IMAGE` is the same version as the tag you checked out in step 2. It runs the published
image (amd64 and arm64) instead of building on this machine.

Then the settings for your route:

- **Cloudflare Tunnel:**

  ```
  CLOUDFLARE_TUNNEL_TOKEN=<the token from step 4>
  ```

- **Tailscale Funnel:** the auth key, and the machine name only if you want something other
  than `evertold`:

  ```
  TAILSCALE_AUTHKEY=<the auth key from step 4>
  TAILSCALE_HOSTNAME=evertold
  ```

  The key is needed only for the first boot. After that the login lives in `tailscale-state/`,
  and the key can expire or be removed from `.env`. If `tailscale-state/` is ever deleted (or
  moved to a new machine without it), put a fresh key back before starting.

- **Your own reverse proxy:** the hop count, and the port only if 8081 is taken:

  ```
  EVERTOLD_TRUSTED_PROXY_HOPS=1
  EVERTOLD_PROXY_PORT=8081
  ```

Leave `EVERTOLD_TRUSTED_PROXY` as it is in `.env`: each route sets the right value for you.
Also fill in the SMTP block in `.env.example` if you want outbound email (weekly digests,
invites); see the comments there for each key.

### The two backup settings the production stack will not start without

`docker-compose.prod.yml` runs the backups for every route, and refuses to start until both are set.

- **`LITESTREAM_REPLICA_PATH`** — a folder on a **different physical disk** from the one
  holding `data/`. Create it first (for example `sudo mkdir -p /mnt/backup-disk/evertold`).
  If it does not exist, Docker creates it as an empty root-owned folder on whatever disk the
  path lands on, and the "second copy" quietly lives next to the first.
- **`RESTIC_PASSWORD_FILE`** — a file holding the password that encrypts your snapshots:

  ```bash
  mkdir -p secrets
  openssl rand -base64 32 > secrets/restic-password
  chmod 600 secrets/restic-password
  ```

  Keep a copy of that password **off this machine** (a password manager). Without it no
  snapshot can ever be read. If the file is missing when the stack starts, Docker mounts an
  empty directory in its place and the backups fail.

`RESTIC_REPOSITORY` (where the snapshots go) is covered in [BACKUPS.md](BACKUPS.md).

## 6. First boot

From `$EVERTOLD_HOME/repo`:

```bash
docker compose $(bash scripts/prod-compose-args.sh) up -d
```

(Shorthand with `just`: `just prod-up`.) The first run downloads the image.

**What `$(bash scripts/prod-compose-args.sh)` does.** The production stack is three compose
files: `docker-compose.yml` (the app), `docker-compose.prod.yml` (production settings and the
backups) and one file for your way in, `docker-compose.<route>.yml`. The helper reads
`EVERTOLD_INGRESS` from `.env` and prints the three `-f` arguments, so every command on this
page works unchanged whichever route you chose. On the Tailscale route, for example, the
command above is exactly:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.tailscale.yml up -d
```

The helper only prints, so it never needs `sudo`. If your account needs `sudo` for Docker, put
it in front of `docker`, not in front of `bash`:
`sudo docker compose $(bash scripts/prod-compose-args.sh) ps`. Every other runbook uses this
same command form.

> **Building the image yourself instead.** Leave `EVERTOLD_IMAGE` blank in `.env` and run
> `docker compose $(bash scripts/prod-compose-args.sh) up -d --build` (shorthand:
> `just prod-rebuild`). That takes several minutes and needs no registry access. It is the route
> the optional scheduled updater uses ([UPDATE.md](UPDATE.md#automatic-updates-optional)).

Then check the containers are healthy:

```bash
docker compose $(bash scripts/prod-compose-args.sh) ps
```

You should see `litestream` and `backup`, plus:

- **Cloudflare Tunnel:** `app` and `cloudflared`.
- **Tailscale Funnel:** `app` and `tailscale`. Now do the **Disable key expiry** step in
  [step 4](#tailscale-funnel).
- **Your own reverse proxy:** `app` alone.

`app` should show as healthy. Then confirm the public path works:

```bash
curl -fsS https://<your-address>/api/health
```

Finally open `https://<your-address>/setup`. It asks for a **setup code**; read it from:

```bash
docker compose $(bash scripts/prod-compose-args.sh) logs app | grep -i "setup code"
```

or set `EVERTOLD_SETUP_CODE` yourself. See
[HARDENING.md § First-run setup](HARDENING.md#first-run-setup).

## 7. Check nothing is exposed on your network

From another device on the same LAN (not the server itself):

```bash
curl http://<server-lan-ip>:8081/api/health
```

This **must fail** (connection refused) on every route. If it succeeds, something ran a bare
`docker compose up` on the server, which auto-merges `docker-compose.override.yml` and
publishes port 8081. Fix it with:

```bash
docker compose $(bash scripts/prod-compose-args.sh) down
docker compose $(bash scripts/prod-compose-args.sh) up -d
```

(Shorthand: `just prod-down && just prod-up`.)

> **Your own reverse proxy:** the app port answers on the server itself and nowhere else.
> On the server, `curl http://127.0.0.1:8081/api/health` succeeds. The same command run from
> another device (with the server's address in place of `127.0.0.1`) must fail. Use your
> `EVERTOLD_PROXY_PORT` if you changed it.

## 8. Set up backups before you invite anyone

**Your memories live in one SQLite file: `repo/data/evertold.db`, plus `repo/data/attachments/`.**
If this machine's disk dies and nothing else holds a copy, they are gone. Follow
[BACKUPS.md](BACKUPS.md) for the one-time `rest-server` setup, then run
[the restore drill](RESTORE-DRILL.md) at least once. Until that drill has passed, the backups
this stack is already taking are unverified artifacts, not a safety net.

## 9. Keep it updated

Updating is [UPDATE.md](UPDATE.md). By hand, it means changing the version in two places: the
tag you check out, and `EVERTOLD_IMAGE` in `.env`. An optional schedule exists for installs
that build from git.

## 10. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Hostname returns 502 | `app` container unhealthy, or the Public Hostname service URL is wrong (should be `app:8000`) |
| Tunnel shows "Down" in the Zero Trust dashboard | `CLOUDFLARE_TUNNEL_TOKEN` is missing, wrong, or was rotated |
| DNS resolves but the connection times out | Hostname exists in DNS but isn't routed to this tunnel — recheck "Route the hostname" in step 4 |
| Tailscale address doesn't load | Funnel, MagicDNS or HTTPS certificates is not enabled (step 4), or the first certificate is still being issued — wait a minute and retry |
| Tailscale address worked for months, then stopped | The machine's key expired. Disable key expiry (the warning in step 4) |
| The machine appears as `evertold-1` in the Tailscale admin console | An old `evertold` machine is still listed there (from an earlier install). Delete the old one, then restart the `tailscale` container: `docker compose $(bash scripts/prod-compose-args.sh) restart tailscale` |
| Claim links / QR codes point at `localhost` | `EVERTOLD_PUBLIC_BASE_URL` is unset or still the `.env.example` default |
| Every command fails with `EVERTOLD_INGRESS=… is not one of: cloudflare tailscale proxy` | A typo in `EVERTOLD_INGRESS` in `.env`. It must be exactly one of those three words |
| First boot fails immediately with a `CLOUDFLARE_TUNNEL_TOKEN`, `TAILSCALE_AUTHKEY`, `LITESTREAM_REPLICA_PATH` or `RESTIC_PASSWORD_FILE` error | Expected — the production stack refuses to start without your route's secret or the backup settings, rather than run without a way in or without backups. Set them in `.env` (step 5). `TAILSCALE_AUTHKEY` is demanded only on the first Tailscale boot, by `prod-compose-args.sh`, while `tailscale-state/` holds no login |
| `permission denied … /var/run/docker.sock` | The account running the command cannot reach the Docker socket. Add it to the `docker` group (then log out and back in), or run with `sudo` |

## On a Synology NAS

Everything above applies on a Synology NAS. These are the differences.

- Use `EVERTOLD_HOME=/volume1/docker/evertold`. Container Manager (from Package Center)
  provides Docker.
- DSM's `/var/run/docker.sock` is root-only and DSM ships no `docker` group, so run the compose
  commands with `sudo`, or add the sudoers rule in
  [UPDATE.md](UPDATE.md#optional-helper-scripts-for-a-windows-pc).
- `/volume1/docker` is readable by other accounts on the NAS, so the `chmod 600 .env` in step 5
  matters.
- Point `LITESTREAM_REPLICA_PATH` at a second volume, for example `/volume2/backup/evertold`.
- Use the published image (`EVERTOLD_IMAGE`, step 5). It avoids building on the NAS, which takes
  many minutes on the small CPUs most models have.

### Synology troubleshooting

| Symptom | Likely cause |
|---|---|
| `permission denied … /var/run/docker.sock`, or `cannot reach the Docker daemon as <user>` in `update.log` | The account running `nas-update.sh` cannot reach DSM's root-only docker socket — run it as root or add the docker sudoers rule in [UPDATE.md](UPDATE.md#optional-helper-scripts-for-a-windows-pc) |
| `Error response from daemon: NanoCPUs can not be set…` | A CPU *quota* (`cpus:`) has come back into `docker-compose.prod.yml`. DSM's kernel has no CFS bandwidth control, so any container carrying one fails to create. Use `cpu_shares` weights; `just prod-profile-check` catches this before a deploy |
| Hostname fails while every container shows "Up … (healthy)"; `cloudflared` logs `lookup app on 127.0.0.11:53: no such host` | Docker's embedded DNS lost the stack's service names. If `"live-restore": true` is set in `/var/packages/ContainerManager/etc/dockerd.json`, a dockerd restart can leave containers running without their DNS records. The app's healthcheck probes `127.0.0.1`, so it stays healthy and `restart: always` never fires. Restore with `docker compose $(bash scripts/prod-compose-args.sh) restart`; keep `live-restore` **off** so a daemon restart stops the containers and `restart: always` brings them back with fresh DNS |
