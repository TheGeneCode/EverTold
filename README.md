# Evertold

[![CI](https://github.com/TheGeneCode/EverTold/actions/workflows/ci.yml/badge.svg)](https://github.com/TheGeneCode/EverTold/actions/workflows/ci.yml) [![E2E](https://github.com/TheGeneCode/EverTold/actions/workflows/e2e.yml/badge.svg)](https://github.com/TheGeneCode/EverTold/actions/workflows/e2e.yml) [![Licence: AGPL-3.0](https://img.shields.io/badge/licence-AGPL--3.0-blue)](LICENSE)

A private, self-hosted app that helps an older family member record their life stories, a
question at a time, and share them with the family.

- **Who it's for:** families. One tech-comfortable person, the **Steward**, runs it, so the
  elder (the **Journaler**) never manages an account or types a password.
- **Cost:** free and open source (AGPL-3.0). You supply the machine it runs on.
- **You need:** an always-on computer with Docker. For family use, a way in: a
  free Tailscale account, or a domain with a Cloudflare Tunnel, or your own reverse proxy.
  An SMTP relay is optional, for email.
- **Start here:** [try it on your computer](#quickstart-try-it-on-your-computer), then read
  the [user guide](docs/USER-GUIDE.md).

💛 [Sponsor the dev](https://github.com/sponsors/TheGeneCode)

<p>
<img src="docs/images/journaler-today.png" alt="Today's question on a phone: &quot;What did the kitchen in Dayton smell like on a Sunday?&quot; with a large Answer it button and Skip and Save for later below" width="260">
<img src="docs/images/journaler-write.png" alt="The writing screen on a phone with a Your story box holding two sentences about walking to the lake, and a Safe check mark above" width="260">
</p>
<img src="docs/images/viewer-reading.png" alt="A Viewer reading Marjorie Hale's answer to a question, with Print this memory, reaction buttons and an Ask Marjorie Hale about this button" width="640">

## Why

Most of a family's stories are never written down. Evertold makes it easy to start: the
Journaler answers one gentle question at a time, typed or spoken. Family members invited as
**Viewers** read what is shared with them and ask follow-up questions, which become new
questions for the Journaler.

Subscription services can do something similar, but they charge every year, keep your
family's stories on their servers, and stop when you stop paying. Evertold runs on your own
machine. There is no subscription, it keeps working offline, and you can take a complete
archive with you at any time.

## What it does

- **Today's question** arrives on a schedule you choose, made personal from life facts
  ("What was 1972 like? You were 30 that year.").
- **Writing** saves itself as you type. No signal? It keeps working and syncs later.
- **Photos** on any entry, with captions that search can find.
- **Voice answers**, with optional transcription that runs privately on your own machine.
  The Steward can switch recording and transcription off.
- **Who reads what** is set per journal, with a one-tap override on any entry, including
  "keep this private".
- **Viewers** read a feed of new stories, react with an emoji, and ask follow-up questions.
- **Shared questions**: ask Grandma and Grandpa the same question; read their two tellings
  side by side.
- **Search** across everything you are allowed to read, including words in captions and
  recordings.
- **Export** a complete archive of a journal at any time, and **import** one back.
- **Print** any memory as a clean, large-type keepsake page.
- **Email**, all optional: a note when a question is ready, a weekly digest for Viewers, and
  a note when a question gets an answer.
- **Installs like an app** on phones, tablets and computers.
- **Backup status** on the Steward's screen, so you know your copies are current.
- **Nothing is deleted for good.** Removed things go to a trash and can be put back.

The [user guide](docs/USER-GUIDE.md) walks through every screen.

## Quickstart (try it on your computer)

You need Git and Docker with Compose.

```sh
git clone -b stable https://github.com/TheGeneCode/EverTold.git evertold && cd evertold
cp .env.example .env
```

Open `.env` and change these two lines:

```env
EVERTOLD_COOKIE_SECURE=0
EVERTOLD_PUBLIC_BASE_URL=http://localhost:8081
```

```sh
docker compose up -d --build
docker compose logs app | grep -i "setup code"
```

To download a published release instead of building, see "Skip the build" in
[docs/QUICKSTART.md](docs/QUICKSTART.md#3-start-it).

Open <http://localhost:8081> and enter the setup code to become the Steward. The log line
reads `Evertold is not set up yet. Setup code: ...` and repeats at each start until a
Steward exists.

Why the edit: this trial uses plain `http`, and browsers drop sign-in cookies marked secure
on a plain-http address, so you would not stay signed in. `EVERTOLD_PUBLIC_BASE_URL` makes
the sign-in links you hand out point at this computer. Never use `EVERTOLD_COOKIE_SECURE=0`
on a server reached over the internet.

Step-by-step, including a phone and what does not work: [docs/QUICKSTART.md](docs/QUICKSTART.md).

Running it for your family (domain, tunnel, backups): [docs/ops/DEPLOY.md](docs/ops/DEPLOY.md).

**Your family's memories live in one database file. Set up [backups](docs/ops/BACKUPS.md)
before you invite anyone.**

## Privacy

- Self-hosted: your family's stories, photos and recordings stay on your server.
- No analytics, no trackers, no fonts or scripts loaded from anywhere else.
- Nothing leaves your server except the email you choose to configure and the tunnel you
  choose to run.
- The Steward cannot read a Journaler's private entries anywhere in the app. The one
  exception is a full export, which keeps the family's archive complete.
- Export always works, so you are never locked in.

How to report a security problem: [SECURITY.md](SECURITY.md). The threat model and audit
record: [docs/ops/HARDENING.md](docs/ops/HARDENING.md).

## Documentation

- [User guide](docs/USER-GUIDE.md): setting up, daily use, sharing, export.
- [Deploy](docs/ops/DEPLOY.md): a first install on your server, a domain and a tunnel.
- [Configuration](docs/CONFIGURATION.md): every setting and what it does.
- [Backups](docs/ops/BACKUPS.md): how the memories are copied, and how to check.
- [API](docs/API.md): the REST API.
- [Development](docs/DEVELOPMENT.md): set up a dev machine, run checks and tests.

Everything else: [docs/README.md](docs/README.md).

## Contributing, security, licence

- Changes are welcome: read [CONTRIBUTING.md](CONTRIBUTING.md) and the
  [Code of Conduct](CODE_OF_CONDUCT.md).
- Report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md).
- Licensed [AGPL-3.0-or-later](LICENSE). If you run a modified copy for others, set
  `EVERTOLD_SOURCE_URL` to your fork so the About screen offers your source (AGPL §13).
