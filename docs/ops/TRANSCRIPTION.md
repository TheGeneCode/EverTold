# Voice transcription (optional)

**Who this is for:** families who want voice notes typed out for them.

**You need:** one of these two. A server with at least 2 CPU cores and 1.5 GB of RAM free, or a
Windows PC with a suitable NVIDIA graphics card. [Choose where it runs](#choose-where-it-runs)
helps you pick.

**Time:** about 15 minutes, plus downloads.

Journalers can record an answer by voice. A separate **worker** turns each recording into words
that the Journaler reviews and keeps — the server never writes `Entry.body` itself.

## Choose where it runs

|  | On your server | On a home PC |
|---|---|---|
| Needs | 2 CPU cores, 1.5 GB of free RAM | Windows, a suitable NVIDIA card (below), about 7 GB of free disk space |
| Words appear | Any time | While the PC is on, plugged in, not busy, and you are signed in |
| Accuracy | Good; may misspell names | Best with 6 GB or more of graphics memory; names usually right |

### What suits your hardware

| You have | Recommended |
|---|---|
| A Windows desktop with an NVIDIA card with 6 GB of memory or more | The home PC: the best accuracy |
| A Windows desktop with an NVIDIA GTX 16-series or RTX card with 4 GB | The home PC (it picks a smaller model by itself); the server is fine too |
| No suitable card, and a server with 2 or more cores and 1.5 GB of RAM to spare | The server |
| A weak server, and a Mac, a Linux PC or a PC without an NVIDIA card that is reasonably fast | [A manual run](#other-computers-manual) now and then |
| A weak server and no suitable PC | Leave it off. People can still record their answers |

"Leave it off" is a full answer, not a failure: nothing else in Evertold depends on the words.

A Windows laptop with a suitable card counts like a desktop, but it only writes down words while it
is plugged in.

**Which cards work:**

- NVIDIA GTX 16-series and RTX cards with 4 GB or more.
- NVIDIA GTX 10-series cards with 6 GB or more. A 6 GB one gets the smaller model, not the most
  accurate one.
- GTX 9-series and older, and AMD, Intel and Apple graphics, do not work.

To see your card's name and memory, open Task Manager, then **Performance**, then **GPU**.

The one-command install is **only for Windows with an NVIDIA card**, and many family PCs have no
such card. If yours does not, use the server or a manual run.

The home-PC limits above were measured on one PC with an RTX 3070. Other cards should work, but
they have not been tried.

Choose one. Running both is safe, but whichever asks first gets the recording, and that may be the
less accurate one.

## It is optional at three levels

1. **The Steward's two switches** in the admin screen: *voice recording* and *writing down
   recordings*. Both default on.
2. **`EVERTOLD_TRANSCRIBER_TOKEN`**. No token = this host never transcribes; recording still
   works. The admin screen says so plainly.
3. **A worker**: the compose `transcribe` profile, or the PC program. Neither started = no words.

A host that cannot run Whisper keeps the profile off (and the token unset, if no PC does the work
either). Switching off never removes existing recordings or words; pending recordings simply wait.

## Privacy stance

Audio never leaves the family's machines by default: the worker runs Whisper locally, and on the
server the model is baked into the worker's image at build time, so the running container makes no
outbound call except to the app. On a home PC the model is downloaded once, during setup, and
after that the worker contacts only your family's server.

One library breaks that by default: onnxruntime (faster-whisper's voice-activity filter) sends
Microsoft telemetry. The worker forces `ORT_DISABLE_TELEMETRY=1` before the engine loads
(`engine.disable_vendor_telemetry`), and a packet capture of the server container then shows no
outbound traffic. Re-check with a capture when bumping onnxruntime. Using any other engine (a
cloud API, another family's machine) is a deliberate family decision — name it here when it is
made.

## Make a token

Both ways need this first. The token is the password the worker uses to talk to your server.

1. Generate one (at least 32 characters):
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`
2. In the server's `.env` set `EVERTOLD_TRANSCRIBER_TOKEN=<token>`.
3. Recreate `app` so it sees the token: `docker compose up -d` (on a production server use
   `docker compose $(bash scripts/prod-compose-args.sh) up -d`).

Keep the token private. A home PC asks for it during setup.

## On your server

1. In `.env` also set `COMPOSE_PROFILES=transcribe` (optionally `WHISPER_MODEL`,
   `WHISPER_CPU_THREADS`).
2. `docker compose up -d --build transcriber` (on a production server use
   `docker compose $(bash scripts/prod-compose-args.sh) up -d --build transcriber` instead).
   Recreate `app` too if you have not since setting the token.
   The transcriber is not published, so it always builds on your machine. On an install that
   runs a published app image, build only it and then start it, because `up --build` would also
   rebuild the app from the checkout:
   `docker compose $(bash scripts/prod-compose-args.sh) build transcriber`, then
   `docker compose $(bash scripts/prod-compose-args.sh) up -d`.

The service has no ports and no volume onto `./data`. In prod it gets `cpu_shares: 256` (the
family's reading wins) and a 1536 MB memory limit (`small`/int8 measured 883 MB peak on a
4 min 20 s clip, 2026-12-09). The image is ~1.75 GB (about 0.46 GB of it the baked `small`
model); a source-only rebuild reuses the dependency and model layers, so it downloads nothing.

`small` is the recommended model and the only one measured on a server. In production the worker
may use at most 1.5 GB of memory (`docker-compose.prod.yml`), so `medium` or `large-v3` may not
fit; if you try one, raise that limit too.

On a small server CPU, expect writing down a recording to take about as long as the recording
itself, or longer.

## On a home PC

### Before you start

- Windows, and a current NVIDIA graphics driver.
- Git and uv. In PowerShell run `winget install Git.Git` and `winget install astral-sh.uv`, then
  open a new PowerShell window.
- A copy of Evertold on the PC: `git clone -b stable https://github.com/TheGeneCode/EverTold.git evertold`
- [A token](#make-a-token), and the address your family opens Evertold at.

### Install

In the `evertold` folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/transcriber-pc.ps1
```

It needs no administrator rights. It asks for two things:

- **The address** of your Evertold, like `https://family.example`.
- **The token.** Nothing shows while you paste it. Paste with a right click.

It checks both with your server and says what is wrong if one is refused. Then it downloads the
speech model, about 3 GB. **Nothing moves on the screen during that download**: leave the window
open until it says everything works.

From then on it starts by itself, with no window, each time you sign in.

### When it works and when it waits

- With nothing to do it holds no graphics memory.
- It starts after the PC has been quiet for about two minutes.
- It waits while a full-screen program runs, while the graphics card is busy or short of memory,
  and while a laptop is on battery.
- Unplugging during a recording lets that one finish.
- If a full-screen game starts while it is working, it stops within about a second and does that
  recording later.
- A recording that is interrupted three times is marked failed, and the Journaler reads "We
  couldn't write down the words for this one." They can ask for it again.
- It runs only while that Windows user is signed in.
- If the program itself stops unexpectedly, Windows is asked to start it again, but do not count on
  it. If `-Status` says it is not running, sign out and in, or run the install command again.

### Commands

| To | Run, in the `evertold` folder |
|---|---|
| Update | `git pull`, then `powershell -ExecutionPolicy Bypass -File scripts/transcriber-pc.ps1` |
| See whether it is running, and why it waits | `powershell -ExecutionPolicy Bypass -File scripts/transcriber-pc.ps1 -Status` |
| Enter a new address or token | `powershell -ExecutionPolicy Bypass -File scripts/transcriber-pc.ps1 -Setup` |
| Remove it | `powershell -ExecutionPolicy Bypass -File scripts/transcriber-pc.ps1 -Uninstall` |

An update keeps your address, token and settings.

`-Uninstall` removes the program, its background task, the saved token, the model and the log.
Recordings on the server are not touched. Git, uv, your copy of Evertold, and the Python and
downloaded packages that uv keeps for itself stay on the PC.

### Where things are

Everything is in `%LOCALAPPDATA%\evertold-transcriber`:

- `logs\worker.log` — what it has been doing (at most 4 MB in all).
- `settings.json` — the saved address and model, and any other variable you add, such as
  `WHISPER_LANGUAGE` (see [Voice transcription settings](../CONFIGURATION.md#voice-transcription)).
  **Every value is in quotes, numbers too.** Run the install command again after a change.

### If it always says the card is busy

`-Status` shows how busy the card is now and the limit it waits at. Several monitors or a small
card can keep an idle PC above the limit.

With nobody using the PC and no recording being written down, look at that number. Then add a line
to `settings.json` with a limit some way above it (from 1 to 100):

```json
"TRANSCRIBER_BUSY_PERCENT": "30",
```

Put it on its own line just after the opening `{`, and run the install command again.

## Other computers (manual)

For a Mac, a Linux PC, a CPU without a suitable card, or a single run to clear a backlog. It needs
Git, uv, a copy of Evertold and [a token](#make-a-token).

Windows with an NVIDIA card:

```powershell
cd worker/transcriber
uv sync --extra engine --extra cuda
$env:EVERTOLD_TRANSCRIBER_TOKEN = "<token>"
uv run --no-sync evertold-transcriber --url https://<family-host> --device cuda --compute-type int8_float16 --model large-v3 --once
```

Mac, Linux, or CPU only:

```bash
cd worker/transcriber
uv sync --extra engine
export EVERTOLD_TRANSCRIBER_TOKEN="<token>"
uv run --no-sync evertold-transcriber --url https://<family-host> --model small --once
```

- `--once` writes down everything that is waiting, then exits. Leave it out to keep running.
- The token is read from the environment only, never from a flag.
- NVIDIA only for graphics cards: CTranslate2 has no AMD, Intel or Apple GPU support, so those run
  on the CPU.
- On Linux with an NVIDIA card, add `--device cuda` and install the CUDA 12 libraries (cuBLAS and
  cuDNN) yourself; the `cuda` extra covers Windows only.
- GTX 10-series cards need `--compute-type int8_float32`, and `--model medium` with 6 GB.
- The first run downloads the model (about 3 GB for `large-v3`) into the Hugging Face cache
  (`~/.cache/huggingface/hub`, on Windows `%USERPROFILE%\.cache\huggingface\hub`). Deleting
  `models--Systran--faster-whisper-<model>` there frees the space.

Measured 2026-12-09 (Ryzen 7 3700X, RTX 3070 8 GB; synthetic speech samples):

| Setup | 19 s clip | 4 min 20 s clip | Names |
|---|---|---|---|
| CPU, `small`, int8 | 4 s | 65 s | one name misspelt throughout |
| GPU, `large-v3`, float16 | 2 s | 58 s | all correct |

The GPU's win is the larger model at the same speed, not raw speed.

Graphics memory, measured 2026-12-30 (RTX 3070 8 GB, 59 s of speech):

| Model, precision | Peak graphics memory | Load + first use | Time |
|---|---|---|---|
| `large-v3`, `float16` | 5368 MiB | 7.2 s | 27 s |
| `large-v3`, `int8_float16` | 3352 MiB | 8.8 s | 26 s |
| `large-v3`, `int8` | 3447 MiB | 8.0 s | 28 s |
| `medium`, `int8_float16` | 2000 MiB | 4.3 s | 21 s |

## Is a worker running?

The **Voice answers** admin screen shows when a worker last checked in and how many recordings are
waiting. When recordings wait and no worker has called for 36 hours (or none ever has), the screen
says so, the app logs one warning, and the Journaler reads that the words will be added later. The
36 hours leave room for a home PC that is off at night. Nothing is given up: the recordings stay
queued, and the next worker run, `--once` included, picks them up.

## Checking the image

Run `just smoke-worker` (needs Docker) after changing the worker, its Dockerfile or its
lockfile. It builds the image with the `tiny` model and proves that:

- the image builds, and its default command starts and stops only for missing config;
- the real engine transcribes webm/opus (Chrome, Android) and mp4/aac (iPhone) audio with no
  network;
- the worker makes no outbound network attempt, which backs the [Privacy stance](#privacy-stance).
  A second run with the telemetry switch bypassed must show attempts, so the check cannot pass
  just because it stopped being able to see them.

CI runs the same recipe when `worker/transcriber/**` changes
(`.github/workflows/worker-image.yml`).

## The worker protocol

The worker is a client of this contract and imports nothing from `evertold`, so another engine
can replace it. All calls send `Authorization: Bearer <token>`.

| Call | Success | Notes |
|---|---|---|
| `POST /api/transcriber/claim` | 200 `{attachment_id, lease_id, mime, size_bytes, lease_expires_at}` or 204 (nothing waiting) | Takes a lease on one recording |
| `GET /api/transcriber/jobs/{id}/blob?lease_id=` | 200, audio stream | `no-store` |
| `POST /api/transcriber/jobs/{id}/result` `{lease_id, transcript, duration_ms, engine}` | 204 | Transcript max 200 000 characters |
| `POST /api/transcriber/jobs/{id}/fail` `{lease_id, reason}` | 204 | Counts an attempt; after the attempt limit the recording is marked failed |

Status codes: **404** = transcription is off (token unset on the app, or the Steward switched it
off) — idle and check again later, never crash. **401** = bad token. **409** = the lease is gone
(expired or taken over) — drop the job. **429** = back off. A leased job not answered before its
lease expires is offered again. The server never writes `Entry.body`: a transcript is a
suggestion the Journaler accepts.

A call for a job that does not exist answers 409 when the token is good, which makes it a harmless
connection test: nothing is claimed.

## Troubleshooting

- **401, or "the server did not accept the token"** — the token on the worker differs from the one
  in the server's `.env`. On a home PC run the install command with `-Setup`. After too many wrong
  tries the server stops answering them for an hour.
- **404** — token unset on the app, or the Steward turned transcription off in the admin screen.
- **Recordings stuck `pending`** — no worker is running (`COMPOSE_PROFILES` unset, the PC is off or
  waiting, or the worker is on the 404 idle loop). See
  [Is a worker running?](#is-a-worker-running).
- **A home PC says it is waiting** (`-Status`, or `logs\worker.log`):
  - *running on battery*: plug it in.
  - *a full-screen program is running*: close the game, video or presentation.
  - *the graphics card is busy*: see [If it always says the card is busy](#if-it-always-says-the-card-is-busy).
  - *too little graphics memory is free*: close programs that use the card.
  - *the graphics card cannot be read*: update the NVIDIA driver, then restart the PC.
  - *waiting for the PC to stay quiet*: nothing to do; it starts in about two minutes.
- **The admin screen says no helper program is running, but it is** — a PC that is waiting does not
  call the server. After 36 hours of waiting with recordings queued it counts as missing. `-Status`
  shows why it waits, and nothing is lost.
- **The install says this PC does not fit** (no NVIDIA card or driver, a card that is too old, or
  one with too little memory) — use your server, a manual run, or leave it off. If it had already
  downloaded something, run the script with `-Uninstall`.
- **"The speech model does not start"** — update the NVIDIA driver, then run the install command
  again. The log says what failed.
- **`Library cublas64_12.dll is not found or cannot be loaded`** (Windows, manual run) — run
  `uv sync --extra engine --extra cuda` in `worker/transcriber`.
- **`TypeError: open() got an unexpected keyword argument 'metadata_errors'`** — PyAV 19+ is
  installed; the worker pins `av<19` (see `worker/transcriber/pyproject.toml`), so re-sync.
