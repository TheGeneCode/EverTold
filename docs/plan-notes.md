# Notes for future plans

## From `journal-grants-phase-01.md` (backend grant/revoke API, done)

- `POST /admin/people/{id}/grants` returns the **full** updated `PersonGrantOut[]` (201),
  and `DELETE /admin/people/{id}/grants/{journal_id}` returns the remaining list (200, not
  204) — phase 2's frontend can re-render straight from either response, no follow-up GET.
- Omitting `audience_ids` in the POST body (`None`) defaults to the journal's standing
  audience; passing an explicit `[]` adds no membership at all. These are different wire
  states — phase 2's client helper must send `undefined`/omit the key, not `[]`, when it
  wants the standing-audience default.
- A self-grant attempt returns 409 ("They already write this journal.") — but if the
  caller also passes a foreign `audience_ids`, that 400 wins first (audience ownership is
  checked before the self-grant guard inside `grant_viewer`). Phase 2's UI shouldn't need
  to special-case this since it will only ever offer the journal's own audiences, but worth
  knowing if a generic error-toast test probes ordering.
- Repeated grants are additive/top-up, not replace: granting again with a *different*
  `audience_ids` adds to existing membership rather than swapping it. Changing which
  audiences an existing grant belongs to is explicitly out of scope for this feature —
  `/admin/audiences` is the intended path, per the strategy doc.
