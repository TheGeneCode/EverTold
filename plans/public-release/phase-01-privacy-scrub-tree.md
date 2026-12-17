# Phase 1 — Privacy scrub of the working tree

Builds on nothing. Must land before every other phase (they would otherwise re-introduce or
cite identifiers). See `plans/public-release/README.md` findings F2–F7.
Paste into `/plan-feature`:

---

/plan-feature Make the current tree (HEAD) of Evertold safe to publish: no personal data, no
infrastructure identifiers, no names of private repos, and a guard that keeps it that way.
History is phase 6's job — this phase fixes only what HEAD ships, so that phase 6's rewrite has
less to scrub and the scrub stays verifiable.

**Rule for this whole release: never write a private value into a tracked file**, including
plans, tests, commit messages and the denylist itself. Refer to values by description ("the
LAN IP default"), and keep the literal strings only in the untracked `.publish-denylist`.

Requirements:
- **Local denylist scanner.** `.publish-denylist` (add to `.gitignore`; one literal or regex
  per line, `#` comments on their own line) holding the human's private strings: personal
  email(s), LAN IPs/hostnames, the sibling repo name and its env prefix, real family names,
  tunnel hostname/domain, B2 bucket, NAS user name. Plan a small scanner
  (`scripts/privacy_scan.py`, stdlib only, typed) that checks: tracked file contents, tracked
  paths, and — with `--history` — every blob, path, commit message and author/committer field
  reachable from all refs. Exit 1 on any hit, printing location but **masking the matched
  value**. Missing denylist → exit 0 with a loud "skipped" line (CI has no denylist). Add a
  `just privacy-scan` recipe; do not put it in `check-fast` (the file is local-only). Seed the
  denylist with the human in the implement session — ask them to fill it; do not guess values.
- **Gitleaks in CI and pre-commit.** `.gitleaks.toml` extending the default ruleset with an
  allowlist for the four known test-fixture hits (F6: `backend/tests/test_checkpoint_store.py`,
  `backend/tests/test_ops_deploy_scripts.py`), each with a reason comment — prefer allowlisting by
  path + regex over by commit, so a rewritten history (phase 6) stays allowlisted. A CI job in
  `.github/workflows/audit.yml` (or `ci.yml`, whichever already hosts scanning — check) running
  gitleaks over full history (`fetch-depth: 0`), pinned by SHA like the other actions. Hook it
  into `.githooks/pre-commit`/`scripts/pre-commit` as a staged-only scan that degrades to a
  warning when gitleaks is not installed.
- **Infra identifiers out of HEAD.**
  - LAN IP defaults in `scripts/nas-deploy.ps1`, `scripts/nas-checkpoint.ps1`,
    `scripts/sync-env-to-nas.ps1`, `.env.example` (`EVERTOLD_NAS_HOST`): no default host —
    required env var with a clear error, `.env.example` gets a placeholder like
    `nas.local`. Keep `backend/tests/test_ops_deploy_scripts.py` / `test_env_example.py` green.
  - `/volume1/docker/evertold/...` in `.env.example` and the `justfile`: keep as a commented
    *Synology example*, not as the only path; docs rewording is phase 5.
  - `justfile:43` example IP `192.168.x` style is generic — leave, but confirm.
- **The vendored sibling-repo toolkit (F4).** `ops/nas-canonical/` is a snapshot of a private
  repo's scripts plus `.baseline.diff`s, guarded by `backend/tests/test_nas_canonical_drift.py`
  which reads `../<sibling>/scripts`. Decide in-plan between (a) deleting the snapshot and the
  drift test and recording the provenance lesson in a code comment, or (b) renaming it to a
  neutral "upstream NAS toolkit" with the upstream path taken from an env var and the test
  skipped when unset. Recommend (a) unless the drift guard has caught real regressions (check
  `git log -- ops/nas-canonical`). Either way, the sibling name and its env prefix leave HEAD.
- **What internal material ships (F7).** Inventory `plans/` (239 files of build prompts,
  containing identifiers), `docs/plan-notes.md`, `.claude/CLAUDE.md` (tracked despite `.claude`
  being ignored), `docs/RESEARCH.md`, `docs/UX-AUDIT.md`. Recommend: keep `.claude/CLAUDE.md`
  (it is the contributor's AI-agent guide; scrub it), keep `docs/` design records, keep
  `plans/` (it is an honest build log) but scrub identifiers. Ask the human if the plan cannot
  resolve this from content. Whatever is dropped from HEAD must also be dropped in phase 6's
  rewrite — record it in the next-phase notes.
- **Personal references sweep.** Grep tracked text for real names, relatives ("my mom"…),
  addresses, phone numbers outside the `555-01xx` range, non-`.test`/`example.*` email addresses,
  tunnel hostnames, `ts.net` names. The demo seed (`backend/src/evertold/demo_seed/personas.py`)
  is fictional — confirm and leave.

Tests: `privacy_scan` unit tests (pure, `tmp_path` git repo fixture): hit in content / path /
commit message / author email each exit 1 with the value masked; regex lines; comment lines
ignored; missing denylist exits 0 with skip notice. Existing ops-script tests stay green with the
host now required. Verification: `just check-fast`, `just test-api-ops` (touches `scripts/`,
`ops/`), `just privacy-scan` → 0 hits on HEAD, `gitleaks dir .` → 0 findings.

Out of scope: rewriting history (phase 6), doc prose rewrites (phases 4–5), app security
(phase 2).
