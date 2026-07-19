# Evertold

> Working title — rename freely; nothing depends on the name yet.

A self-hosted web app that helps elderly family members (**Journalers**) capture their life
memories as journal **Entries** — before it's too late — and share them with invited family
(**Viewers**). Question **Prompts** are the engine: family members write questions, the app
personalizes them with the Journaler's life facts ("What was 1972 like — you were 30 that
year?"), and serves them on a gentle cadence.

**Status:** pre-implementation. Research and architecture are locked; the build runs through
the phased prompts in [plans/mvp/](plans/mvp/README.md).

## The one-paragraph pitch

Commercial equivalents (StoryWorth, Remento, Storii) charge ~$99–119/year, own your family's
memories, and stop working when the subscription stops. Evertold is the same core loop —
weekly question, easy answer, family reads it — but self-hosted on the family NAS, free,
private, offline-tolerant, and extensible (voice, photos, printed books later).

## Locked-in decisions (v1)

| Area | Decision |
|---|---|
| Form factor | Installable PWA (one web app for iPhone/iPad, Android, desktop — devices are mixed/unknown) |
| Entry input | Typed text only (voice + photos are the top future features) |
| Elder login | **Steward + claim link** — a tech-comfortable family member sets everything up; the elder taps one link/QR and their device is signed in permanently. No elder-facing passwords, ever. |
| Privacy | Standing default audience per journal + one-tap per-entry override (private / specific people) |
| Viewer interaction | Follow-up questions only (attach to an entry, feed the prompt pile). Comments/reactions deferred. |
| Language | English only |
| Hosting | Family NAS via Docker Compose + Cloudflare Tunnel; identical compose moves to a VPS if it ever goes public. Hostinger *shared* hosting ruled out (PHP-only). |
| Offline | Server-authoritative sync with a client outbox + local mirror. Journaler can read + write everything offline; syncs when back online. |
| Backend | FastAPI + SQLite (WAL) + SQLAlchemy/Alembic — Python, boring, backup-friendly |
| Frontend | SvelteKit static SPA + TypeScript + Dexie (IndexedDB) + Workbox service worker |
| Data safety | Memories are sacred: soft-delete + trash only, backups + off-site copy, export always available |

Full rationale with sources: [docs/RESEARCH.md](docs/RESEARCH.md) ·
system design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
design rules: [docs/UX-PRINCIPLES.md](docs/UX-PRINCIPLES.md) ·
parking lot: [docs/FUTURE-IDEAS.md](docs/FUTURE-IDEAS.md) ·
vocabulary: [GLOSSARY.md](GLOSSARY.md)

## How the build works

Each file in `plans/mvp/` is one phase prompt. In order:

1. Open the next `phase-NN-*.md`, paste its prompt into `/plan-feature`.
2. Run `/implement-plan` on the produced plan.
3. Commit, archive the phase file to `plans/complete/mvp/`, continue.

`/implement-queue` automates the whole sequence. Thirteen phases take the project from empty
repo to a deployed, backed-up family instance; the MVP milestone (grandma writes, family
reads) lands at phase 8.
