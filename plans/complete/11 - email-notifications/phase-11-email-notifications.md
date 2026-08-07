# Phase 11 — Email & notifications

Builds on Phase 8 (and 6's cadence). Paste into `/plan-feature`:

---

/plan-feature Implement optional email so the app reaches people who don't open it daily:
prompt-cadence nudges to Journalers, digests and answered-follow-up notices to Viewers, and
link delivery for the Steward. Email is always optional per person — the app must remain
fully usable with zero addresses on file.

Requirements:
- SMTP relay integration (provider-agnostic `SMTP_*` env per phase 1's `.env.example`),
  worked through the `email_job` queue table with retries/backoff and a dead-letter state
  visible in admin; a dev mailbox mode (log/file) for local work.
- Email capture: gentle, skippable prompts for Viewers (post-claim and in settings);
  Journaler email managed by the Steward if used at all; per-person notification toggles
  (nudges, digests, follow-up notices) defaulting sensibly; one-click unsubscribe links
  that flip the toggles without login.
- Journaler nudge per cadence (phase 6 scheduler): "Mary, your Tuesday question is ready —
  'What was your first job?'" with a deep link that lands straight in the answer editor
  (device session permitting; otherwise the claim-refresh explanation page). Plain, warm,
  large-type email template.
- Viewer emails: weekly digest of new entries they can see (skip if none — never send empty
  mail); immediate "your question was answered" notice respecting visibility (reuse the
  no-leak rule from phase 8).
- Steward conveniences: send/re-send claim & invite links by email from admin; email
  failure states surfaced there.
- Templates: minimal HTML + plaintext alternative, self-contained (no remote images), warm
  copy consistent with UX-PRINCIPLES language rules; all links deep-link into the SPA.

Tests: queue-worker unit tests (retry/backoff, dead-letter, idempotent send per job);
digest assembly honors visibility and the never-empty rule; unsubscribe flips toggles
tokenized-safely; cadence-nudge timing across timezones (reuse phase 6's clock fixtures);
snapshot-test rendered templates. Playwright with the dev mailbox: Ruth gets a digest link
→ lands on the entry. Out of scope: web push (FUTURE-IDEAS), SMS.
