# Build-out strategy — Evertold MVP

A self-hosted family memory-journaling PWA: elderly **Journalers** answer **Prompts** and
write **Entries**; **Viewers** read what's shared and ask follow-up questions; a **Steward**
administers everything so elders never manage accounts. Typed text v1; offline-tolerant;
NAS-hosted behind a Cloudflare Tunnel.

Reference docs the plans build against: `docs/ARCHITECTURE.md` (schema, sync, auth),
`docs/UX-PRINCIPLES.md` (binding for all UI), `GLOSSARY.md` (exact terms), `docs/RESEARCH.md`
(why each decision), `docs/FUTURE-IDEAS.md` (explicitly out of scope), `docs/UX-AUDIT.md`
(phase 13's rule-by-rule certification record against `docs/UX-PRINCIPLES.md`).

## Locked-in decisions

- **Elder login:** Steward + one-time claim links → durable device sessions. No elder-facing
  passwords or logins, ever. Steward can list/revoke devices and re-issue links.
- **Privacy:** standing default audience per journal; per-entry one-tap override
  (private / custom). Steward never sees private entries.
- **Offline:** server-authoritative; client mirror (Dexie) + idempotent outbox; conflicts
  become flagged conflict copies, never destructive merges. Local drafts are never lost.
- **Data safety:** soft-delete + 30-day trash only; export always available; backups with an
  off-site copy and a proven restore drill.
- **v1 scope guard:** typed text only (no voice/photos), follow-up questions only (no
  comments/reactions), English only, single-family instance.

## How to use these prompts

Each `phase-NN-*.md` contains a single high-level prompt to paste into `/plan-feature`.
That skill explores the codebase, asks clarifying questions, and produces a detailed
implementation plan; then run `/implement-plan` to build it. Build **in order** — each phase
assumes the previous ones exist. `/implement-queue` runs the folder unattended.

**Convention carried over from remove-the-bloat:** when a phase completes, prepend a short
"Notes for future plans" section to the *next* phase file (key entry points, patterns to
reuse, gotchas discovered) so each planning session starts oriented.

## Phase order & dependencies

| Phase | File | Builds on | Outcome |
|------:|------|-----------|---------|
| 1 | `phase-01-scaffolding.md` | — | repo layout, FastAPI + SvelteKit skeletons, SQLite/Alembic, CI, docker-compose, health page |
| 2 | `phase-02-data-model-api-core.md` | 1 | full schema v1 with rev/tombstones, entries CRUD API, visibility predicate, session auth core |
| 3 | `phase-03-accounts-claim-links.md` | 2 | Steward bootstrap + admin screens, claim/invite links + QR, device sessions, audiences |
| 4 | `phase-04-journaler-writing-ux.md` | 3 | elder-first app shell, editor with autosave, My Journal list, memory dates, publish flow |
| 5 | `phase-05-offline-pwa-sync.md` | 4 | installable PWA, service worker, mirror + outbox sync, conflict copies, offline UX states |
| 6 | `phase-06-prompt-system.md` | 4 | reservoir (~200 seeded), pile, cadence, custom prompts, Today's Question home, prompt→entry links |
| 7 | `phase-07-life-facts-personalization.md` | 6 | life facts editor, template variables + age math, fan-out with preview, era-aware reservoir |
| 8 | `phase-08-viewer-experience.md` | 6 | viewer feed + reading view, follow-up questions → pile, answered notices. **MVP milestone** |
| 9 | `phase-09-search.md` | 8 | FTS5 + visibility filtering, snippets, name search, offline search of own mirror |
| 10 | `phase-10-export-import.md` | 2 | canonical zip export (journal/selection/entry), import/restore, print-friendly entry |
| 11 | `phase-11-email-notifications.md` | 8 | optional per-person email, invite mails, cadence nudges, weekly digest, answered notices |
| 12 | `phase-12-ops-backups-deploy.md` | 1 | production compose + cloudflared, Litestream/restic backups, restore drill, security pass, runbooks. **Backup acceptance milestone** |
| 13 | `phase-13-elder-ux-audit.md` | 8+ | device-matrix + accessibility + copy audit against UX-PRINCIPLES, onboarding drill, polish |

Phases 5 and 6 both build directly on 4 and could swap order if desired (6 before 5 gets the
full write-loop demo sooner; 5 first hardens the data layer before more features ride on it).
Phase 10 mostly depends on the schema and can be pulled earlier. Phase 12 can start anytime
after 1 and **must** land before real family data lives on the NAS.

## Definition of done (overall)

Steward completes first-run setup on the NAS instance, creates Grandma + 5 family members,
and everyone claims their devices from links — under 10 minutes of Steward effort. Grandma
opens her home-screen app (online or offline), answers "Today's question" in ≤3 taps, and
family reads it and asks a follow-up that shows up in her pile. A viewer searches a name and
finds every permitted mention. The whole journal exports to a zip that provably re-imports.
Nightly backups exist off-NAS and the restore drill has been run once for real.
