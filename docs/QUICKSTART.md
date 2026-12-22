# Try Evertold on your own computer

**Who this is for:** anyone deciding whether Evertold suits their family. Nothing leaves your computer.

**You need:** Git, and Docker with Compose v2 (Docker Desktop on Windows or macOS, Docker Engine on Linux). About 2 GB of disk.

**Time:** about 15 minutes. The first build takes several of them (less if you skip the build, step 3).

> Everything you type in this trial lives in one file, `data/evertold.db`, in this folder. That is
> fine for trying it. Before your family writes real memories, set up the real install
> ([ops/DEPLOY.md](ops/DEPLOY.md)) **and its [backups](ops/BACKUPS.md)**. Do that before you invite anyone.

## 1. Get the code

```sh
git clone -b stable https://github.com/TheGeneCode/EverTold.git evertold && cd evertold
```

`stable` is the tested release line. `main` has the newest changes (see
[docs/ops/UPDATE.md](ops/UPDATE.md#which-branch-the-server-follows)).

## 2. Make your settings file

```sh
cp .env.example .env
```

On Windows PowerShell, use `Copy-Item .env.example .env` instead.

Open `.env` in a text editor and change these two lines:

<!-- quickstart-env:start -->
```env
EVERTOLD_COOKIE_SECURE=0
EVERTOLD_PUBLIC_BASE_URL=http://localhost:8081
```
<!-- quickstart-env:end -->

Why: this trial uses plain `http`. Browsers drop sign-in cookies marked secure on a plain-http
address, so without the first line you would not stay signed in. The second line makes the sign-in
links you hand out point at this computer. Never use `EVERTOLD_COOKIE_SECURE=0` on a server that
is reached over the internet.

## 3. Start it

```sh
docker compose up -d --build
```

The first build takes several minutes.

> **Skip the build.** Run `git checkout v<version>` (the newest on the project's
> [Releases page](https://github.com/TheGeneCode/EverTold/releases)), add
> `EVERTOLD_IMAGE=ghcr.io/thegenecode/evertold:<version>` to `.env`, and run
> `docker compose up -d` instead. That downloads the published image rather than building it.

## 4. Find your setup code

```sh
docker compose logs app | grep -i "setup code"
```

On Windows PowerShell: `docker compose logs app | Select-String "setup code"`.

You will see a line like this:

```text
Evertold is not set up yet. Setup code: ... — enter it on the /setup page.
```

That line repeats at each start until a Steward exists.

## 5. Become the Steward

Open <http://localhost:8081>. Enter the setup code, your name, and a password of 12 or more
characters. Tap **Create my account**. You land on **Your family**.

## 6. Add a Journaler and open their link

On **Your family**, tap **Add someone who writes**. Type a name and tap **Create and make a
link**. The next screen shows their **claim link** and a QR code, once. Copy the link and open
it in a private window to see what the Journaler sees. The [user guide](USER-GUIDE.md) walks
through every screen.

## 7. Optional: try it from a phone on the same Wi-Fi

1. In `.env`, set `EVERTOLD_DEV_BIND=0.0.0.0`, and change `EVERTOLD_PUBLIC_BASE_URL` to
   `http://` plus this computer's address on your network plus `:8081`.
   To find the address: Windows, run `ipconfig` and read "IPv4 Address"; macOS, run
   `ipconfig getifaddr en0`; Linux, run `hostname -I`.
2. Run `docker compose up -d`.
3. Make a **new** claim link. Old links carry the old address.
4. If the phone cannot connect, allow port 8081 through this computer's firewall.

Leave `EVERTOLD_TRUSTED_PROXY=off`.

## What does not work in this trial, and why

- No "install as an app" and no offline mode on the phone. Browsers only run the offline helper
  (service worker) on https, or on the same computer at `localhost`.
- No email. No mail server is set, so hand out links yourself (QR code or copy). Email is set up
  in [ops/DEPLOY.md](ops/DEPLOY.md).
- Sign-in cookies cross your Wi-Fi unencrypted. Use this on trusted home networks only.
- It is reachable only at home, and nothing is backed up automatically. Backups come with the
  real install.

## Stop, restart, or start over

```sh
docker compose down
docker compose up -d
```

The first command stops it, the second starts it again. Your trial memories stay.

To start over, stop it, then delete the `data` folder. **This deletes every trial memory.** On
Linux the files belong to the container's user, so use `sudo rm -rf data`.

## Next: run it for your family

[ops/DEPLOY.md](ops/DEPLOY.md) adds what a real install needs: a way for family to
reach it from anywhere (a Tailscale account, a domain with a Cloudflare Tunnel, or your own
reverse proxy), email, and backups.

## Troubleshooting

| What you see | Why, and what to do |
|---|---|
| Port 8081 is busy | Something else uses it. Stop that program, or run `docker compose down` in any other Evertold folder. |
| No "setup code" line in the log | A Steward already exists, or the app is still starting. Wait a few seconds and run the command again. |
| You are signed out right after signing in | The `EVERTOLD_COOKIE_SECURE=0` edit in step 2 was missed. Fix `.env`, then run `docker compose up -d`. |
| The phone cannot connect | Check `EVERTOLD_DEV_BIND=0.0.0.0`, the address in `EVERTOLD_PUBLIC_BASE_URL`, and the computer's firewall (step 7). |

## Tested runs

| Date | OS | Docker | How | Result |
|---|---|---|---|---|
| 2026-12-17 | Windows 11 (Docker Desktop) | Docker version 29.9.3 | just quickstart-smoke | pass |
| 2026-12-18 | Ubuntu 26.04 (GitHub Actions runner) | Docker version 29.4.2 | CI `Compose smoke` workflow | pass |
| 2026-12-19 | Windows 11 (Docker Desktop) | Docker version 29.9.3 | just quickstart-smoke from a fresh anonymous clone of the public repo | pass |
