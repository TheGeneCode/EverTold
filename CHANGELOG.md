# Changelog

All notable changes to Evertold are recorded here. The format follows
[Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- Buttons and links now react to the mouse and to a press, and anything that takes a moment says
  so.
- New installs now clone and follow the `stable` branch (tested releases) instead of `main`.
- The manual GPU setup for transcription on Windows no longer needs a hand-installed NVIDIA
  package or a `PATH` change.

### Fixed

- `just demo` and the other local development servers no longer clash with a backup
  `rest-server` on the same PC: the API now uses port 8010 instead of 8000. If a port is taken,
  `just demo` names the program using it and stops before it resets the database.
- A photo, a recording or a notice arriving while a finger is on the screen no longer moves the
  buttons, so a tap on "Keep this private" or Save is not lost.
- The scheduled updater no longer deploys a branch that was deleted upstream, or one older
  than itself.
- The Windows helper scripts no longer fail when ssh prints a warning.
- Scheduled backup jobs (the off-site snapshot, the continuous-copy check and the uptime ping)
  could silently stop after an update. The backup schedule is now built into the backup image.
  The scheduled updater rebuilds it; a manual update needs `up -d --build`.
- The backups screen no longer reports the continuous copy as behind when nobody has written
  anything for a while.
- Litestream's 24-hour retention setting is now in the form Litestream 0.5 reads; it was being
  ignored with a startup warning (the default happened to match).
- Old off-site snapshots are now removed on schedule after the backup container is recreated.
  Each new container used to count as a separate machine, so its last snapshots were kept
  forever and the repository kept growing.
- An off-site backup that was cut off (backup machine switched off, or out of memory) no longer
  blocks every later backup. The leftover repository lock is now removed automatically.

### Added

- Each release now publishes the app image to `ghcr.io/thegenecode/evertold` (amd64 and
  arm64). Set `EVERTOLD_IMAGE` to run it instead of building on your server; see
  docs/ops/DEPLOY.md. Building from source still works, and the scheduled updater still uses it.
- Voice transcription can be installed on a Windows PC with an NVIDIA card with one command. It
  starts by itself when you sign in and waits while the PC is busy. See
  docs/ops/TRANSCRIPTION.md.

## [1.1.0] - 2026-12-21

### Added

- Two more ways for the family to reach a production install: Tailscale Funnel (free
  `*.ts.net` address, no domain needed) and your own HTTPS reverse proxy. Choose with
  `EVERTOLD_INGRESS` in `.env`; see docs/ops/DEPLOY.md.

### Changed

- The Cloudflare Tunnel moved from `docker-compose.prod.yml` into
  `docker-compose.cloudflare.yml`, which is still the default. `just prod-*` recipes and the
  deploy scripts pick the right files automatically. If you type the compose command yourself,
  see docs/ops/UPDATE.md (Upgrading from a release before the ingress split).
- The off-site restic backup is attempted every hour and runs once a day, so a backup machine
  that is only switched on during the day still gets a daily backup. Hours when it is off no
  longer count as failures.

## [1.0.0] - 2026-12-19

### Added

- Journalers answer a daily **Prompt** and write **Entries** in a large-type, bottom-tab-bar
  interface built for elders, with autosave everywhere and no unsaved-changes dialogs.
- A **Steward** sets up and administers everything: people, journals, invitations and settings,
  so elders never touch account management.
- Claim and invite links (single-use, revocable) bring a Journaler, Viewer or Steward onto a
  device without passwords for elders; each browser gets its own device session.
- A person can hold several roles and switch between them from one shell.
- A **Prompt** reservoir with life-facts personalisation, so questions use the family's own
  names, places and details.
- Viewers read the Entries shared with them, react to them, and ask follow-up questions.
- Questions can be public or private, can be edited or withdrawn before they are answered, and
  can be put on hold ("waiting") until the Journaler is ready.
- Journal grants control exactly who can read which journal; a Steward can remove people and
  revoke access.
- Photos on Entries, with captions, capture from the device camera and date suggestions.
- Voice capture with local transcription by a separate worker container.
- Offline-first PWA: write without a connection and sync later; conflicting versions of an
  Entry become flagged conflict copies and a local unsynced draft is never silently lost.
- Full-text search across Entries, questions and photo captions.
- Email notifications and a gentle cadence for reminders, with one-click unsubscribe.
- Steward password reset for people who lose access.
- Soft delete with a 30-day trash: nothing is hard-deleted in v1.
- Complete export of a family's archive, and import back into a fresh instance.
- Scheduled backups and a one-container-plus-tunnel deployment that runs on a home NAS or a VPS.
- Optional scheduled updates that follow the branch the server has checked out, so changes can
  wait on a separate branch until you promote them.
- A demo seed to try the app with sample content.
- An **About Evertold** screen showing the version, the AGPL-3.0 licence and a link to the
  source code, also served at `/api/about`.

### Security

- Public-release hardening pass: security headers and CSP, trusted-proxy modes, rate limits,
  redacted logs, hashed tokens and a cross-site request guard. See
  [docs/ops/HARDENING.md](docs/ops/HARDENING.md).

[Unreleased]: https://github.com/TheGeneCode/EverTold/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/TheGeneCode/EverTold/releases/tag/v1.0.0
