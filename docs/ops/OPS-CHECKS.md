# Checking changes to the deploy and backup files

**Who this is for:** contributors, and anyone changing `docker-compose*.yml`, `Dockerfile`, `ops/` or `scripts/`.

**You need:** a dev checkout with Docker; some checks need the production stack on a real server.

**Time:** 5 minutes for the smoke test; longer for the full set.

Running Evertold for a family never needs this page; [DEPLOY.md](DEPLOY.md) and [UPDATE.md](UPDATE.md) do.

## Quick local run of the container

For quick local testing (dev-shaped, publishes port `8081`, no tunnel):

```sh
cp .env.example .env      # then edit if the defaults don't suit
docker compose up -d --build
curl http://localhost:8081/api/health
```

`bash scripts/compose-smoke.sh` (or `just smoke`) does that end to end — build, start, poll
until healthy, assert `"journal_mode":"wal"`, tear down — and is the acceptance check for a
deploy.

## Before a change to the production compose file

- `just compose-check` validates both compose profiles (`docker compose config -q`). It proves
  the files are well-formed, not that a host will accept them.
- `just prod-profile-check` creates (never starts) the production containers on this host with
  stub images, then tears them down. A container setting this kernel does not support fails
  there instead of half-way through a real deploy.
- `just check-ops` runs `compose-check`, `prod-profile-check`, the compose smoke test, the
  quickstart smoke test and a full restic restore drill. Only a create on the real host proves
  that host accepts the container settings, so run it on the server too, not just a dev box.
