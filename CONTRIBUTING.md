# Contributing to Evertold

Thank you for helping. Please also read the [Code of Conduct](CODE_OF_CONDUCT.md).

## Who Evertold is for

Evertold is a self-hosted app for families recording an elder's memories. The elder-first rules in
[docs/UX-PRINCIPLES.md](docs/UX-PRINCIPLES.md) beat developer convenience.

Good fits: bug fixes, accessibility, docs, self-hosting improvements, and items in
[docs/BACKLOG.md](docs/BACKLOG.md). For a new feature, read
[docs/FUTURE-IDEAS.md](docs/FUTURE-IDEAS.md) first (your idea may be there, with reasoning), then
open a feature-request issue before writing code.

## Development setup

Prerequisites: [uv](https://docs.astral.sh/uv/) (manages Python 3.13 itself), Node (version in
[`frontend/.nvmrc`](frontend/.nvmrc)), and [`just`](https://just.systems). Docker is optional.

```sh
uv tool install rust-just
just setup          # backend deps + frontend deps + git hooks
just dev-api        # FastAPI on :8000
just dev-web        # Vite on :5173, proxying /api to the backend
```

Open http://localhost:5173. On Windows the recipes run through Git Bash. `just --list` shows every
recipe; the full recipe table and the demo environment are in
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Before you open a PR

- `just check-fast`: lint at 0 warnings plus unit tests for backend, frontend and worker.
- For UI changes also `just check-e2e-smoke <spec>` (Playwright against the named specs).
- Docs: `just lint-docs` checks every relative link and anchor (also part of `check-fast`).
- Changing a setting? Update `docs/CONFIGURATION.md` — `test_config_docs.py` fails otherwise.
- `just check-full` is the full pre-push gate (about 25 minutes). It is optional for contributors.

CI runs `Backend (lint + tests)`, `Frontend (lint + typecheck + unit + build)` and a gitleaks
secret scan on every push; e2e runs nightly. Rationale for each tier is in the `justfile` recipe
comments and [docs/TEST-PERFORMANCE.md](docs/TEST-PERFORMANCE.md).

## Vocabulary

Use [GLOSSARY.md](GLOSSARY.md) terms exactly (Journaler, Viewer, Steward, Prompt, Entry, ...) in
code, docs and commits.

## Invariants a PR must not break

- Memories are sacred: no hard deletes (soft delete plus a 30-day trash). Sync never
  destructively overwrites an entry body; conflicts become copies. An unsynced draft is never
  silently lost.
- The server database is the source of truth; client mirrors are disposable caches.
- Migrations are reversible, or back up the SQLite file first.
- Claim, invite and device tokens are hashed, single-use (claim/invite) and revocable.
- Export must always work.
- No external cloud dependencies, analytics, trackers or CDN assets.
- All user-facing copy lives in `frontend/src/lib/strings.ts`.

## Commits

Conventional Commits, as in `git log`: `feat(scope): ...`, `fix(...)`, `docs(...)`,
`chore(deps)`, `ci:`. Imperative mood, one logical change per commit.

## AI-assisted contributions

Welcome. The conventions coding agents follow are in [.claude/CLAUDE.md](.claude/CLAUDE.md), a
concise statement of the project rules that is useful to humans too. You are responsible for what
you submit.

## Security

Never report a vulnerability in a public issue. See [SECURITY.md](SECURITY.md).

## Licence of contributions

Inbound equals outbound: contributions are accepted under AGPL-3.0-or-later (see
[LICENSE](LICENSE)). There is no CLA. By submitting, you confirm you have the right to do so.

Third-party licence audit found no incompatible licences: bundled assets are created in-repo; backend, worker and frontend dependencies are all permissive (MIT, BSD, Apache-2.0, PSF) or MPL-2.0, compatible with AGPL-3.0-or-later.
