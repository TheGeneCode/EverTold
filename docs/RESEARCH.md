# Research — Evertold buildout (July 2026)

Findings that drove the locked-in decisions in `README.md`. Each section ends with what we
chose and why. Sources at the bottom.

## 1. Competitor landscape (what already works)

| Product | Model | Price | Signature feature |
|---|---|---|---|
| StoryWorth | Weekly emailed question → typed reply on web/email → hardcover book after a year | ~$99/yr | The prompt-cadence loop; a decade of proof it works |
| Remento | Voice-first: speak the answer, auto-transcribed and polished; book keeps QR codes to the recordings | ~$99/yr | Speech-to-story pipeline; "voice on every page" |
| Storii | No app at all — the system *phone-calls* the elder up to 3×/week, asks a question, records | ~$119/yr | Works for elders who can't use any app, only a phone |

**Takeaways adopted:**
- The core loop is validated: *recurring question → low-friction answer → family reads it*.
  Evertold v1 is exactly this loop, self-hosted.
- Every competitor leads with prompts, not blank-page journaling. The Reservoir + custom
  prompt pile is the right center of gravity.
- Their premium hooks — voice capture, printed books, phone-call capture — are the top of
  `docs/FUTURE-IDEAS.md`, not v1.
- None of them do structured personalization (age-in-year math, per-sibling fan-out) or
  self-hosting — those are Evertold's differentiators.

## 2. Devices unknown → PWA; iOS storage realities

Journaler devices are mixed/unknown (iPhone, Android, desktop all possible), so one
installable web app beats native builds. The constraint to design around is iOS:

- Safari's 7-day script-writable-storage eviction applies to sites *browsed in Safari*;
  web apps **added to the Home Screen keep a separate storage counter** and persist far
  better. Steward-guided "install to home screen" during setup is therefore part of
  onboarding, not a nice-to-have.
- iOS caps PWA cache storage aggressively (~50MB class) and iOS IndexedDB has a history of
  flakiness. A text-only journal mirror is tiny (a whole life story ≪ 5MB), so the cap is
  irrelevant for v1 — but the mirror must be **disposable**: server-authoritative sync,
  `navigator.storage.persist()` requested, full re-mirror cheap at any time.

**Chosen:** installable PWA; server is source of truth; local data = mirror + outbox only.

## 3. Offline/sync approach

Surveyed the 2026 local-first landscape (ElectricSQL's post-rewrite "Electric" read-path
sync, PowerSync, RxDB, Zero, CRDT libraries like Automerge/Yjs):

- These engines earn their complexity when there are *many concurrent writers* or large
  partial-replication needs. A journal is **single-writer, append-mostly, few devices** —
  the textbook case where a hand-rolled outbox + incremental pull is sufficient and adds
  zero third-party moving parts (several of these products are commercial or have pivoted;
  dependency churn is a real risk for a decades-horizon family archive).
- Electric's current architecture (reads synced by engine, writes through your own API)
  validates the shape we hand-roll: pull changes by cursor, push idempotent ops.

**Chosen:** custom sync — UUIDv7 ids client-generated offline, per-row `rev` counters,
`updated_since` cursor pulls with tombstones, idempotent op push, conflicts materialize as
flagged conflict copies (never destructive merge). Detailed in `docs/ARCHITECTURE.md` §Sync.
Revisit engines only if the app goes public/multi-tenant.

## 4. Backend: FastAPI+SQLite vs PocketBase

PocketBase (Go single binary: SQLite, auth, admin UI) is attractive for this scale, but:
- Still pre-1.0 in 2026; the project itself says not to rely on backward compatibility and
  to expect manual migration steps — wrong risk profile for irreplaceable family memories.
- The interesting logic (claim-link auth model, template fan-out, cadence scheduling,
  grant-filtered search, export) would all live in hook scripts / custom Go anyway.

**Chosen:** FastAPI + SQLite(WAL) + SQLAlchemy/Alembic. Python is the house language;
SQLite keeps ops = "copy one file + verify"; WAL handles family-scale concurrency easily
(SQLite serves tens of thousands of reads/sec; we'll see tens/day). A documented Postgres
migration path exists if public scale ever demands it.

## 5. Hosting: NAS + Cloudflare Tunnel (VPS as later path)

- Hostinger **shared** hosting is PHP+MySQL-only, no long-running processes — eliminated.
- The family NAS runs Docker. **Cloudflare Tunnel** (`cloudflared` sidecar container)
  exposes the app at a real HTTPS domain with **no port forwarding, no static IP, free**;
  outbound-only connection, multi-edge redundancy. Remote family gets a normal URL.
- Caveats accepted for the family phase: Cloudflare terminates TLS at its edge (can see
  traffic); NAS uptime < VPS uptime. Mitigations: the compose file stays VPS-portable
  (Hostinger VPS ~$5–10/mo when/if public), and backups are never NAS-only.
- Cloudflare Access (edge login wall) deliberately **not** used for app paths — it would
  double-login the elders; the app's own auth is the gate. Optionally protect `/admin`
  steward paths with Access later.

**Chosen:** docker-compose (app + cloudflared) on the NAS; a ~$10/yr domain on Cloudflare
DNS; off-site backup copy (phase 12); VPS migration documented as a runbook, not a rebuild.

## 6. Elder-first UX (research-backed)

From systematic reviews of mobile-app design for older adults (JMIR 2023) and practitioner
guides (Toptal etc.):

- Type: 16px is the *floor*; respect system font scaling. → Evertold: 18–20px base + XL toggle.
- Touch targets: 48px minimum, and "recommended" sizes should be treated as minimums —
  enlarging 20–100% helps tremor/arthritis. → 48px floor, 56px+ primary actions.
- Navigation: persistent bottom tab bar; never hamburger menus for primary nav.
- Cognitive load: one primary action per screen, generous whitespace, consistent placement,
  plain language, high contrast.
- Trust/safety feel: loud success feedback, forgiving flows (undo > confirm dialogs), no
  data-loss anxiety (autosave always).

**Chosen:** binding rules codified in `docs/UX-PRINCIPLES.md`; dedicated audit phase (13).

## 7. Account model (the "extra attention" area)

The single biggest dropout risk is elder account friction. Design (full flows in
`docs/ARCHITECTURE.md` §Auth):

- **Steward does everything.** First-run wizard creates the Steward account (password —
  Steward is techy). Steward creates the Journaler + Viewers as *people records*, no email
  required for any of them.
- Each person gets a **claim link** (one-time token URL, also shown as QR): opening it on
  their device signs that device in durably. Grandma's tablet says "Hi Mary — this is your
  journal now" and never shows a login screen again.
- Delivery of links is out-of-band on purpose (text/WhatsApp/email/read-the-QR-in-person) —
  families already have channels; the app just shows a copyable link + QR.
- Lost/new device or accidental logout: Steward re-issues a claim link in two taps; old
  device sessions are listed and revocable.
- Viewers may optionally add an email later for notifications/digests — never required to join.
- Threat model, family phase: claim links are bearer tokens moving over family channels —
  acceptable (short expiry, single-use, hashed at rest, revocable). Public phase requires
  upgrading to verified email + passkeys before strangers arrive (`docs/FUTURE-IDEAS.md`).

## Sources

Competitors: [Storii vs Remento vs StoryWorth](https://www.storii.com/blog/storii-vs-remento-vs-storyworth) ·
[Remento vs StoryWorth](https://www.remento.co/remento-vs-storyworth) ·
[StoryWorth alternatives (Simirity)](https://simirity.com/storyworth-alternatives/) ·
[Remento pricing/reviews (StoryWorth blog)](https://welcome.storyworth.com/blog/remento---how-it-works-pricing-reviews-top-alternatives)

iOS/PWA storage: [MagicBell — PWA iOS limitations & Safari support](https://www.magicbell.com/blog/pwa-ios-limitations-safari-support-complete-guide) ·
[Apple Dev Forums — Safari iOS PWA data persistence](https://developer.apple.com/forums/thread/710157) ·
[iTnews — 7-day storage deletion](https://www.itnews.com.au/news/apple-cops-flak-for-deleting-local-browser-storage-after-7-days-539833) ·
[Vinova — Safari/iOS PWA limitations](https://vinova.sg/navigating-safari-ios-pwa-limitations/)

Sync engines: [PowerSync vs Electric (next)](https://powersync.com/blog/electricsql-electric-next-vs-powersync) ·
[Electric — alternatives reference](https://electric-sql.com/docs/reference/alternatives) ·
[The spectrum of local-first libraries](https://tolin.ski/posts/local-first-options) ·
[Local-first for SaaS builders 2026](https://www.buildmvpfast.com/blog/local-first-software-saas-rxdb-pouchdb-sync-2026)

PocketBase: [pocketbase.io/docs](https://pocketbase.io/docs/) ·
[GitHub — pocketbase releases](https://github.com/pocketbase/pocketbase/releases) ·
[Better Stack — PocketBase guide](https://betterstack.com/community/guides/database-platforms/pocketbase-backend/)

Cloudflare Tunnel: [Cloudflare Tunnels for a home server](https://benjamintseng.com/2025/07/cloudflare-tunnels-for-your-home-server/) ·
[HackerNoon — NAS access via Tunnel](https://hackernoon.com/how-i-access-my-home-nas-from-anywhere-without-doxxing-my-ip-using-cloudflare-tunnel) ·
[Tunnel + Docker without open ports](https://www.buildwithmatija.com/blog/cloudflared-tunnel-expose-docker-no-nginx-open-ports) ·
[selfhosting.sh — Cloudflare Tunnel](https://selfhosting.sh/apps/cloudflare-tunnel/)

Elder UX: [JMIR 2023 — Design guidelines for older adults (systematic review)](https://mhealth.jmir.org/2023/1/e43186) ·
[PMC version](https://pmc.ncbi.nlm.nih.gov/articles/PMC10557006/) ·
[Toptal — interface design for older adults](https://www.toptal.com/designers/ui/ui-design-for-older-adults) ·
[Designing for the elderly (Niamh OG)](https://niamhog.substack.com/p/designing-for-the-elderly-uxui-considerations)
