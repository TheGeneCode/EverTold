# Strategy: Code-health cleanups and clearer sign-in form feedback

**Verify:** `just check-fast`
**Queue:** fit

## Before queueing

Nothing. No phase needs network access, a new command, or a decision that depends on an
earlier phase. After the queue finishes, look over `/setup`, `/login` and `/reset-password` at a
phone viewport with an empty and a short password (phase 5 is visual and the unit tests only
check the DOM). Optionally run `just check-e2e-smoke e2e/auth.spec.ts e2e/onboarding-drill.spec.ts`.

## Overview

Five changes that don't depend on each other. Four are cleanups the family never sees: split the
1,013-line sync service into its pull and push halves, give the two public-question mirror
queries one shared filter, replace three pasted copies of the admin "add" disclosure summary with
one component, and pull the journaler screens' "find my journal, then load" effect into one helper.
The fifth fixes a real problem: on the sign-in, first-run setup and reset-password forms, the only
signal that something blocks submission is a native browser popup that is easy to miss.
Reset-password does not check length at all, so a short password comes back as a 422 and shows
"Something went wrong". Each phase is its own commit, so one bad phase doesn't hold back the
others.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Sync split shape | Delete `sync/service.py`; `api/sync.py` and two tests import `sync.pull` / `sync.push` directly | Push uses none of the pull half's predicates, so nothing moves to `reach.py`. A re-export shim would leave two import paths and 22 comment references pointing at a file with no code |
| Own-journal helper shape | `openOwnJournal({ onJournal, onFailed, onSettled? })` in `lib/journaler/ownJournal.ts`, pure TS taking setters | Plain-TS tests with the existing mocks. Rune-returning state would need a `.svelte.ts` module and a component harness, and Home/Write would not fit it (Home uses `settled`, Write has no loading flag) |
| Form errors | `<form novalidate>`, errors computed by a `$derived` that switches on after the first press, plain-language text under each field, focus moves to the first invalid field | User's choice: inline on press, no live counter. Once shown, errors update as the field is fixed, so a corrected field never keeps a stale error |
| Password length rule | `MIN_PASSWORD_LENGTH = 12` in `lib/forms/validation.ts`, counted in code points (`[...value].length`) | Pydantic's `min_length` counts code points, so a password the client accepts is never rejected by the server for length. Login never checks length: an existing password is whatever it is |

## Architecture Overview

```
backend/src/evertold/sync/
├── pull.py          (new: Tombstone, PullPage, pull, _prompt_visible_to, _reachable_journal_ids)
├── push.py          (new: OpPayloadError, OpOutcome, _coerce*, _visible_*_or_none, _apply_*, push)
├── reach.py / ops.py / revision.py   (unchanged code; comment refs updated)
└── service.py       (deleted)
frontend/src/lib/
├── sync/mirror.ts                 (publicQuestionsBy private helper)
├── components/AddSummary.svelte   (new)
├── components/FieldError.svelte   (new)
├── components/TextField.svelte    (new)
├── components/PasswordField.svelte (error prop)
├── forms/validation.ts            (new)
└── journaler/ownJournal.ts        (openOwnJournal)
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `frontend/src/lib/components/PasswordField.svelte` | Pattern TextField copies, and where `error` lands |
| `frontend/src/lib/components/PhotoAttachment.svelte:82` | Existing error styling: `text-red-800` + `role="alert"` |
| `frontend/src/lib/journaler/ownJournal.test.ts` | Mock setup for `readAuth` / `fetchMe` / `listJournals` |
| `frontend/src/lib/sync/mirror/publicQuestions.test.ts` | Behavioural backstop for the mirror refactor (both queries) |
| `backend/tests/test_sync_*.py`, `test_large_journal_perf.py` | Behavioural backstop for the sync split |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `cleanup-and-form-feedback-phase-01.md` | Split sync service | `sync/pull.py` + `sync/push.py`, `service.py` gone | — |
| 2 | `cleanup-and-form-feedback-phase-02.md` | One public-question filter | `publicQuestionsBy` in `mirror.ts` | — |
| 3 | `cleanup-and-form-feedback-phase-03.md` | AddSummary component | 3 admin summaries → `AddSummary.svelte` | — |
| 4 | `cleanup-and-form-feedback-phase-04.md` | Own-journal loader | `openOwnJournal` used by 5 journaler routes | — |
| 5 | `cleanup-and-form-feedback-phase-05.md` | Auth form feedback | Inline field errors on setup, login, reset-password | — |

## Deferred / Out of Scope for v1

- The Tailscale auth-key fix is its own plan (`plans/tailscale-authkey-first-run-only.md`): its
  tests are `ops`-marked, so this queue's Verify gate would not exercise them.
- A global FastAPI `RequestValidationError` handler that turns 422 lists into plain copy. Phase 5
  makes the client check match the server, so the auth forms never reach that 422. A server-wide
  handler is a separate decision about every endpoint.
- Live "n of 12 characters" counter (offered, declined).
- `SettingsSheet.svelte`'s current-password field: it confirms an email change, isn't a sign-in
  form, and already shows server errors.

## End-to-End Verification

- `just check-fast` green after every phase (the queue gate).
- After phase 1: `just test-api-ops` is not needed (no `scripts/`/`ops/`/compose change).
- After phase 5: `just check-e2e-smoke e2e/auth.spec.ts e2e/onboarding-drill.spec.ts`, then a manual
  look at `/setup`, `/login` and `/reset-password#x` at 390px width: press the button with fields
  empty and expect red messages under each field with focus on the first. Type an 11-character
  password and expect "needs at least 12 characters, it has 11 so far". Fix it and the message
  clears without pressing again.
