# Plan: Document setting up each ingress (Cloudflare, Tailscale Funnel, own proxy)

## Phase Context
Phase 3 of 3. Strategy: `plans/tailscale-proxy-ingress-options/strategy-tailscale-proxy-ingress-options.md`.
Phases 1–2 built the following:
- `docker-compose.prod.yml` is the ingress-agnostic production overlay (hardening + litestream +
  backup) and forces `EVERTOLD_TRUSTED_PROXY=off`.
- Three ingress overlays, each picked by `EVERTOLD_INGRESS` in `.env`:
  - `docker-compose.cloudflare.yml` (default; `cloudflared`, forces `cloudflare`)
  - `docker-compose.tailscale.yml` (Funnel sidecar, forces `forwarded` + hops `1`,
    state in `./tailscale-state`, serve config `ops/tailscale/serve.json`)
  - `docker-compose.proxy.yml` (app on `127.0.0.1:${EVERTOLD_PROXY_PORT:-8081}`, forces `forwarded`)
- `scripts/prod-compose-args.sh` prints the `-f` list. `just prod-*`, `nas-update.sh` and
  `nas-deploy.ps1` use it.
- `.env.example` and `docs/CONFIGURATION.md` already document `EVERTOLD_INGRESS`,
  `TAILSCALE_AUTHKEY`, `TAILSCALE_HOSTNAME` and `EVERTOLD_PROXY_PORT`.

This phase is docs only, plus one code comment and one test docstring.
Run after `tailscale-proxy-ingress-options-phase-02.md` is complete, green, and its live Funnel
smoke test passed. Sized for one `/implement-plan` session; if interrupted, re-run
`/implement-plan <this file>` — it resumes from its checkpoint.

## Context
`docs/ops/DEPLOY.md` assumes a domain on Cloudflare. Its "If you'd rather not use Cloudflare"
section says no ready-made compose file exists, and that is now false. A Steward without a domain
must be able to follow one page top to bottom and end with a working, backed-up install.
Every runbook still prints the two-file prod command, which now starts the stack with no
ingress.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Main install runbook | `docs/ops/DEPLOY.md` (headings: §1 What you're building l.11, §3–5 Cloudflare l.58–96, §6 .env l.97, §7 First boot l.140, §8 exposure check l.170, §11 Troubleshooting l.202, "If you'd rather not use Cloudflare" l.213, Synology l.230) |
| Trust-mode contract + shapes table | `docs/ops/HARDENING.md` § The `EVERTOLD_TRUSTED_PROXY` contract (l.79), § Deployment shapes (l.104), § Boot-time warnings and the production profile (l.239) |
| Runbook header rule | `backend/tests/test_ops_docs_accuracy.py` `RUNBOOKS` + `_HEADER_MARKERS` (`**Who this is for:**`, `**You need:**`, `**Time:**` must stay) |
| Link/anchor guard | `backend/tests/test_check_links.py`, `scripts/check_links.py` |
| Public-docs guard | `backend/tests/test_docs_structure.py` (README ≤ 14 000 bytes, `PRIVATE_DOCS` never named in public docs) |
| Every doc that prints the prod command | `grep -rn "docker-compose.prod.yml" docs README.md` → BACKUPS (3), CHECKPOINTS (1), DEPLOY (10), HARDENING (4), OPS-CHECKS (3), TRANSCRIPTION (1), UPDATE (4), VPS-MIGRATION (2), ARCHITECTURE (1), CONFIGURATION (1) |

Style (binding, public docs): generic, not maintainer-specific. A plain main path. Edge cases go in
labelled breakouts. Kind plain language for a Steward who "will not remember any of it in six months".
Never name the gitignored tracking docs or cite their item numbers.

Canonical command form for every doc: `docker compose $(bash scripts/prod-compose-args.sh) <verb>`,
with `just prod-up` / `prod-rebuild` / `prod-logs` / `prod-down` as shorthand. Explain the helper
**once**, in DEPLOY §First boot, and link there from the other docs. Do not repeat the explanation.

## Approach
DEPLOY.md branches at one point: a new "Choose how your family reaches it" step with a
three-row comparison. Then one setup subsection per route, and a single shared path again from
`.env` onward. Tailscale and Cloudflare are both main-path routes, because the point is that a
family without a domain is not second-class. The own-proxy route is a shorter subsection: its
readers already run a proxy. Every other runbook just swaps to the canonical command.
Rejected: a separate TAILSCALE.md. It would fork the backup and first-boot steps, and that
copy would drift.

## Implementation Steps
**Model profile:** 1 opus · 3 sonnet · 0 haiku

### Step 1 — Restructure `docs/ops/DEPLOY.md`
**Model:** opus — the user-facing deliverable; judgment on structure, tone and elder-safety warnings.

Self-contained context: see Phase Context above for what exists. Settings:
- `EVERTOLD_INGRESS` = `cloudflare` (default) | `tailscale` | `proxy`
- `TAILSCALE_AUTHKEY` (required for tailscale, first login only; keep it in `.env`)
- `TAILSCALE_HOSTNAME` (default `evertold`)
- `EVERTOLD_PROXY_PORT` (default `8081`, always bound to `127.0.0.1`)
- `EVERTOLD_TRUSTED_PROXY_HOPS` (proxy route only; `1` per proxy you run)

The production stack refuses to start without the backup settings (unchanged) or the chosen
route's secret.

Rewrite, keeping the three header markers and every section not listed here:
1. **Header.** `You need:` an always-on Linux machine with Docker Engine + Compose v2, a second
   disk or machine for backups, and **one** of: a domain + free Cloudflare account; a free
   Tailscale account; or a reverse proxy with HTTPS you already run. `Time:` 1–2 hours (plus up to
   a day for DNS on the Cloudflare route).
2. **§1 What you're building.** Containers: `app`, one *way in* (`cloudflared` or `tailscale`, or
   none when your own proxy is the way in), `litestream` and `backup`. Give three one-line flows:
   - `browser → Cloudflare edge → tunnel → cloudflared → app:8000`
   - `browser → Tailscale Funnel → tailscale container → app:8000`
   - `browser → your proxy (HTTPS) → 127.0.0.1:8081 → app:8000`

   The two tunnel routes publish no port and need nothing opened on the router.
3. **New §3 "Choose how your family reaches it"** — table with columns: Route | Cost | Address the
   family bookmarks | You need | Pick it if. Rows:
   - Cloudflare Tunnel: ~$10/yr domain; `https://journal.yourname.com`; domain on Cloudflare DNS;
     you want an address that is easy to read aloud and type.
   - Tailscale Funnel: $0; `https://evertold.<tailnet>.ts.net`; free Tailscale account; you have no
     domain. Its free tier is bandwidth-limited and meant for personal use, which is fine for a
     family journal.
   - Your own reverse proxy: whatever you already pay; your domain; Caddy/nginx/Traefik with
     HTTPS on this machine; you already run one.

   One sentence: you can switch later by changing `EVERTOLD_INGRESS` and the public address. But
   every claim link and QR code already handed out carries the old address, so choose before
   inviting the family.
4. **§4 "Set up your way in"**, three subsections:
   - **Cloudflare Tunnel.** Fold today's §3 (DNS), §4 (tunnel) and §5 (route) in as numbered
     sub-steps, content unchanged.
   - **Tailscale Funnel.** Numbered sub-steps:
     1. Create a free Tailscale account.
     2. Admin console → DNS: enable **MagicDNS** and **HTTPS certificates**. Note your tailnet
        name (e.g. `tail1234.ts.net`).
     3. Admin console → Access controls: enable **Funnel**. This adds the `funnel` node attribute
        to the policy file.
     4. Settings → Keys: generate an auth key. It goes in `.env` as `TAILSCALE_AUTHKEY`.
     5. Your address will be `https://<TAILSCALE_HOSTNAME>.<tailnet>.ts.net`.

     After first boot: a **warning callout** — Machines → the `evertold` machine → ⋯ → **Disable
     key expiry**. Otherwise the address stops working after about six months, and an elder
     sees an error with no idea why. Also say: the first HTTPS request can take up to a minute
     while the certificate is issued.
   - **Your own reverse proxy.** Point the proxy at `http://127.0.0.1:8081` (or
     `EVERTOLD_PROXY_PORT`). The app is published on loopback only, so the proxy must run on this
     machine. A minimal Caddyfile:
     ```
     journal.example.com {
         reverse_proxy 127.0.0.1:8081
     }
     ```
     `EVERTOLD_TRUSTED_PROXY_HOPS`: `1`, or `2` if a CDN sits in front of your proxy. Link
     HARDENING.md § Deployment shapes. Breakout "Proxy in a container?": it can only reach
     `127.0.0.1` with host networking. Otherwise use the Tailscale or Cloudflare route, rather
     than publishing the app port wider.
5. **§ Fill in `.env`.** Set `EVERTOLD_INGRESS` first, then per route: Cloudflare →
   `CLOUDFLARE_TUNNEL_TOKEN`; Tailscale → `TAILSCALE_AUTHKEY` (+ optional `TAILSCALE_HOSTNAME`);
   proxy → optional `EVERTOLD_PROXY_PORT`, `EVERTOLD_TRUSTED_PROXY_HOPS`.
   `EVERTOLD_PUBLIC_BASE_URL` = the address from §3/§4, scheme included. Keep the
   backup-settings subsection unchanged except its first line: "`docker-compose.prod.yml`
   runs the backups for every route".
6. **§ First boot.** `docker compose $(bash scripts/prod-compose-args.sh) up -d --build` (shorthand
   `just prod-up`). Explain the helper here, once: it reads `EVERTOLD_INGRESS` and prints the
   three files: `docker-compose.yml`, `docker-compose.prod.yml` and the route's
   `docker-compose.<route>.yml`. Give the plain equivalent for Tailscale as the example. Healthy
   containers per route: app + cloudflared / app + tailscale / app alone, plus litestream and
   backup. Health check `curl -fsS https://<your address>/api/health`. Setup code read via
   `docker compose $(bash scripts/prod-compose-args.sh) logs app | grep -i "setup code"`.
7. **§ Check nothing is exposed.** Keep the LAN `curl …:8081` must-fail check. For the proxy
   route, add that the app port answers only on the server itself: `curl http://127.0.0.1:8081/api/health`
   on the server succeeds, and the same from another device fails. The fix commands use the
   canonical form.
8. **Troubleshooting table.** Keep the existing rows, with the "refuses to start" row also naming
   `TAILSCALE_AUTHKEY`. Add:
   - Tailscale address doesn't load: Funnel, MagicDNS or HTTPS certificates not enabled (§4); or
     the first certificate is still being issued.
   - Worked for months, then stopped: Tailscale key expiry (§4 warning).
   - Machine appears as `evertold-1`: an old `evertold` machine is still in the admin console;
     delete it and restart the `tailscale` container.
   - "EVERTOLD_INGRESS … is not one of": typo in `.env`.
9. **Delete "If you'd rather not use Cloudflare"** (now §3/§4).
10. Renumbering changes anchors. Run `grep -rn "DEPLOY.md#" docs README.md CONTRIBUTING.md backend/tests scripts`
    and fix every link to a renamed heading.

### Step 2 — Trust contract, architecture and code comment
**Model:** sonnet — targeted edits against named sections.

- `docs/ops/HARDENING.md`:
  - Contract bullets: `cloudflare` is "forced by `docker-compose.cloudflare.yml`
    (`EVERTOLD_INGRESS=cloudflare`)". `forwarded` is "forced by `docker-compose.proxy.yml` and
    `docker-compose.tailscale.yml` (the latter also forces hops `1`: Tailscale Serve *replaces*
    `X-Forwarded-For` with the caller's address, so a forged chain never reaches the app)". Add:
    `docker-compose.prod.yml` alone forces `off`.
  - Deployment shapes table: the Cloudflare row → `EVERTOLD_INGRESS=cloudflare`. The own-proxy row →
    `EVERTOLD_INGRESS=proxy`, trust forced `forwarded`, "Must also be true": the app port is
    published on `127.0.0.1` only (the overlay does this). The Funnel row → `EVERTOLD_INGRESS=tailscale`,
    forced `forwarded`, hops forced `1`. Drop "Check with one request…" because it is now verified
    behaviour. Keep the tailnet-only row as is (no overlay; manual).
  - § Boot-time warnings and the production profile: replace any "docker-compose.prod.yml forces
    cloudflare" wording with the overlay wording.
- `docs/ARCHITECTURE.md` § Deployment & ops (l.636): describe the layering: base → shared prod
  overlay → one ingress overlay chosen by `EVERTOLD_INGRESS` via `scripts/prod-compose-args.sh`.
  Explain why it is overlays, not profiles: the forced trust mode and per-ingress secret guards.
  Explain the sudo-boundary reason the resolver only prints arguments. Note the ingress-free
  base + prod shape used by the restore drill and checkpoints.
- `backend/src/evertold/config.py` l.142–145 comment: "the ONLY route in must be the Cloudflare
  Tunnel, which docker-compose.prod.yml forces" → "…which docker-compose.cloudflare.yml forces".
  Add "`forwarded` is forced by the Tailscale and proxy overlays".
- `backend/tests/test_env_example.py` l.31 docstring: "Production forces each ingress's mode in
  its docker-compose.<ingress>.yml; the template stays off."

### Step 3 — Runbook command sweep and migration notes
**Model:** sonnet — repetitive but each site needs a sentence of judgment.

For each of `docs/ops/BACKUPS.md`, `CHECKPOINTS.md`, `OPS-CHECKS.md`, `TRANSCRIPTION.md`,
`UPDATE.md`, `VPS-MIGRATION.md`, `docs/CONFIGURATION.md`: replace every
`docker compose -f docker-compose.yml -f docker-compose.prod.yml` with
`docker compose $(bash scripts/prod-compose-args.sh)`. Where a sentence says "the production
stack is tunnel-only" or "app + cloudflared", reword it to be route-neutral.
Exceptions: keep the two-file form where a doc describes the restore drill's or checkpoints'
own internals, because they are deliberately ingress-free. Then:
- `UPDATE.md` § Bumping the pinned images: add `tailscale/tailscale` (in
  `docker-compose.tailscale.yml`) beside cloudflared/litestream, same procedure. Add a short
  "Upgrading from a release before the ingress split" breakout. If you type the prod command
  by hand, switch to the helper or add `-f docker-compose.cloudflare.yml`. On a scheduled-update
  install, run one forced deploy (`just nas-deploy -Force` from the Windows helper, or
  `just prod-rebuild` on the server) after the update lands. Reason, one sentence: that first
  update is run by the previous updater, which starts the stack without the Cloudflare overlay.
- `VPS-MIGRATION.md`: keep the Cloudflare instructions as the "Cloudflare route" case. Add
  "Tailscale route": stop the old stack first; then either copy `tailscale-state/` along with
  `data/` (same machine identity, same address), or delete the old machine in the admin console
  before first boot on the VPS, so the new one gets the same `evertold` name and claim links keep
  working. Add "Own proxy route": set up the proxy on the VPS and move DNS. Also note that
  `.env` now also holds `TAILSCALE_AUTHKEY` for that route (l.29 lists secrets).
- `README.md` l.11 "You need": "an always-on computer with Docker. For family use, a way in: a
  free Tailscale account, or a domain with a Cloudflare Tunnel, or your own reverse proxy." Keep it under
  the 14 000-byte budget.
- `docs/QUICKSTART.md` § Next: if it says production needs a domain/Cloudflare, make it
  route-neutral.

### Step 4 — Changelog and parking lot
**Model:** sonnet — small edits.

- `CHANGELOG.md` `## [Unreleased]`: under `### Added`, create the heading if missing, above
  `### Changed`: "Two more ways for the family to reach a production install: Tailscale Funnel
  (free `*.ts.net` address, no domain needed) and your own HTTPS reverse proxy. Choose with
  `EVERTOLD_INGRESS` in `.env`; see docs/ops/DEPLOY.md." Under `### Changed`: "The Cloudflare
  Tunnel moved from `docker-compose.prod.yml` into `docker-compose.cloudflare.yml`, which is still
  the default. `just prod-*` recipes and the deploy scripts pick the right files automatically.
  If you type the compose command yourself, see docs/ops/UPDATE.md (Upgrading from a release
  before the ingress split)."
- The maintainer's gitignored future-ideas parking lot in `docs/` (see `.gitignore`): delete the
  two entries for "Tailscale Funnel as an ingress alternative" and "a production compose file for
  your own reverse proxy or Tailscale". Do **not** renumber, and leave the "Next item number" line
  alone. Then grep the repo for code comments citing those two item numbers (read them from the
  entries before deleting) and repoint each to `plans/complete/<n> - tailscale-proxy-ingress-options/`
  per that file's numbering rules. Never write the item numbers into a public file.

## Tests
No new behaviour, so no new tests. Existing guards that must stay green, and that catch mistakes here:

| Test | Setup | Expected |
|---|---|---|
| `test_check_links.py` (all) | every published markdown file | no broken relative link or anchor after DEPLOY renumbering |
| `test_ops_docs_accuracy.py` runbook header test | `RUNBOOKS` list | all three header markers still present in DEPLOY/UPDATE/VPS-MIGRATION etc. |
| `test_docs_structure.py` | README + public docs | README ≤ 14 000 bytes; no public doc names a private tracking doc |
| `test_config_docs.py` | CONFIGURATION.md vs settings/.env.example/compose | every variable documented exactly once |
| `test_update_md_sudoers_block_matches_the_script` | UPDATE.md sudoers fence | unchanged: the sweep must not touch that block |

## Verification
- `just check-fast`
- `just test-api-ops` (the doc-accuracy and sudoers-block guards for the ops runbooks)
- Read-through smoke: follow DEPLOY.md's Tailscale route top to bottom against the phase-2
  scratch install. Every command must run as written from `$EVERTOLD_HOME/repo`, and no step may
  refer to Cloudflare. Then skim the Cloudflare route: it must contain everything the old §3–§7
  did.
- `grep -rn "docker-compose.prod.yml" docs README.md`: every remaining hit is either the
  architecture/layering explanation or the drill/checkpoint internals, never a command a Steward is told
  to run.
