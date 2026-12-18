# Security policy

Evertold holds families' private memories, so security reports are taken seriously.

## Supported versions

Only the latest release (`vX.Y.Z` tags) receives fixes. `main` is a working branch, and there
are no backports. Your running version is on the **About Evertold** screen and at `/api/about`.

## Reporting a vulnerability

Use GitHub private vulnerability reporting: **Security → Report a vulnerability**, or go
straight to <https://github.com/TheGeneCode/EverTold/security/advisories/new>.

Please do not open a public issue and do not look for an email address. Private reporting is the
only channel, on purpose. Do not include real journal content, claim or invite links, session
cookies or tokens in a report. Describe them instead.

## What to include

- Affected version
- Deployment shape: Docker on a NAS or VPS, behind Cloudflare Tunnel, another reverse proxy, or
  exposed directly
- The `EVERTOLD_TRUSTED_PROXY` mode in use
- The role involved: Steward, Journaler, Viewer or signed out
- Steps to reproduce
- Impact

## What to expect

Evertold is a hobby project with a single maintainer, so this is best effort with no SLA. The aim
is to acknowledge a report within two weeks. Fixes ship in a release with a GitHub security
advisory that credits the reporter, unless you prefer otherwise. Please give a fix a chance
before publishing details (coordinated disclosure).

## Scope

[docs/ops/HARDENING.md](docs/ops/HARDENING.md#threat-model) lists the actors, trust boundaries
and what is explicitly out of scope (host compromise, a malicious Steward, and so on). Also see
[Accepted advisories](docs/ops/HARDENING.md#accepted-advisories) and
[What is deliberately not done](docs/ops/HARDENING.md#what-is-deliberately-not-done).
