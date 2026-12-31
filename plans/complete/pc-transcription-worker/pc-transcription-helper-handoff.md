# Handoff: make transcription on a home PC a standard setup

**For:** the agent that will plan this with `/plan-feature`. This is a brief, not a plan. Written
2026-12-30 from a reading of the code; nothing here has been built or tried yet.

## Goal

A Steward with a Windows PC and an NVIDIA graphics card installs the transcription worker once.
From then on it writes down new recordings whenever the PC is on, with no window open and no
command to remember. Today the PC route is a list of commands typed into a new shell each time
(`docs/ops/TRANSCRIPTION.md` § Desktop GPU run).

Why it matters: a small home server may lack the memory for a good Whisper model, while a PC with
a graphics card runs `large-v3`, which got names right where `small` did not (measurements in the
same document).

## Fixed decisions

- **Evertold stays self-contained.** The worker, installer and docs live in this repository. No
  dependency on another project's service, and no shared AI gateway.
- **Transcription is a specialised job.** Keep the dedicated Whisper worker; do not route audio
  through a general language-model provider.
- **Audio stays on the family's machines.** No cloud engine.
- **The worker protocol does not change.** It is a documented contract. The PC worker calls the
  server; it listens on nothing, so it needs no open port and no firewall rule.
- **The server sidecar (`COMPOSE_PROFILES=transcribe`) stays supported.** The PC is a second
  standard choice, not a replacement.

## What already exists

| Piece | Where |
|---|---|
| Worker program and CLI (`--url`, `--model`, `--device`, `--compute-type`, `--once`) | `worker/transcriber/src/evertold_transcriber/` |
| Settings, read from environment variables; the token is never a flag | `config.py::load_config` |
| Claim, download, transcribe, answer; back-off; clean stop | `loop.py` |
| Whisper engine | `engine.py::WhisperEngine` |
| Server side: token check, leases, attempt limit | `backend/src/evertold/api/transcriber.py`, `backend/src/evertold/attachments/transcripts.py` |
| Protocol, PC commands, speed measurements | `docs/ops/TRANSCRIPTION.md` |
| Tests | `worker/transcriber/tests/`, `just test-worker`, `just smoke-worker` |

## What is missing

1. An install and update command for the PC.
2. A saved place for the server address and token.
3. Automatic start.
4. A log file. The worker logs only to the console, which a hidden background program lacks.
5. A way to check that it works: is it running, can it reach the server, is the token accepted?

## Problems found in the current code

Check each one before planning around it.

- **The model loads before the first claim** (`__main__.py::main`). A scheduled `--once` run would
  load about 3 GB of model each time, even with nothing waiting. A worker that never exits would
  instead hold graphics memory all day. Loading on the first claimed job, and perhaps unloading
  after an idle period, addresses both.
- **`--once` does not exit while the server is unreachable** (`loop.py::run`): it backs off and
  retries without limit. Scheduled runs need a limit, or a rule against overlapping runs.
- **A rejected token ends the program** with a message on stderr. In the background nobody sees it.
  Automatic restarts would also repeat a wrong token and use up the server's bad-token allowance
  (20 an hour for each client address).
- **The CUDA library is outside the lockfile.** `nvidia-cublas-cu12` is installed by hand, removed
  by the next plain `uv sync`, and must be put on `PATH` in every shell. An optional dependency
  group plus a `PATH` change inside the worker, made before the engine loads, would remove three
  manual steps.
- **`uv tool install` may not follow `uv.lock`.** The project relies on locked versions and a
  dependency cooldown, and `av<19` is needed for decoding to work. Check this before choosing it
  over a dedicated environment built with `uv sync --locked`.

## A pattern that fits

These pieces have worked for a background Python service on a Windows PC:

- `install.ps1`: stop the task, install a copy outside the checkout so half-finished work never
  runs, start the task again, confirm the installed version. Safe to run again as the update.
- `register-task.ps1`, with `-Unregister`: a Task Scheduler entry that starts at logon as the
  signed-in user without administrator rights, ignores a second copy (`IgnoreNew`), restarts a few
  times after a failure and has no run-time limit.
- A windowless entry point (`[project.gui-scripts]`) for the task, next to the console one.
- One folder under `%LOCALAPPDATA%` for settings, token and logs. Logs rotate by size, with a
  fixed number of backups.
- `schtasks.exe /Query` to look for the task; `Get-ScheduledTask` can fail if any task on the PC is
  damaged.

## Questions for the plan

Ask the user about 1 and 2. The rest can be settled in the plan.

1. **Always running, or a scheduled `--once`?** Suggested: always running, started at logon, with
   the model loaded only when there is work. Words then appear within about a minute and graphics
   memory is free the rest of the time.
2. **Which PCs count as standard?** Suggested: Windows with NVIDIA first; Mac and Linux keep the
   manual commands. The worker also runs on a CPU, so decide whether the installer offers that.
3. **How is the token stored on the PC?** At minimum, a file only that Windows user can read.
   Compare Windows Credential Manager. Never a command-line flag, a log line or the task definition.
4. **How does the Steward get the token to the PC?** It is set in the server's `.env` today.
   Consider a prompt with hidden input during install.
5. **What if the server sidecar and the PC both run?** Leases make it safe, but whichever asks first
   gets the job, so the small model may win. Documenting "choose one" may be enough.
6. **What if the PC sleeps during a job?** The lease expires (60 minutes by default), the job is
   offered again and one of three attempts is spent. Decide whether that is acceptable.

## Related work

The app cannot tell whether any worker exists. With a token set and no worker, recordings stay
`pending`, the Journaler keeps reading "This can take a little while", and nothing is logged. A
planned fix records when a worker last called and tells the Steward when none has. A home PC is off
at night, so "no worker" there must mean many hours or days without contact, not minutes. Plan the
two together, or do that fix first.

## Done when

- On a clean Windows PC with an NVIDIA card, following the document once gives a worker that
  survives a sign-out and a restart.
- A new recording gets its words with no window open.
- With the PC off, recordings wait. They are written down after it comes back.
- A wrong address or token gives a clear message during install, not only in a log.
- Update and uninstall are one command each, and uninstall removes the saved token.
- The installed worker makes no network call except to the family's server. The first model download
  is the exception and is documented.
- `docs/ops/TRANSCRIPTION.md` presents "on the server" and "on a home PC" as two equal choices and
  helps the reader pick. `docs/CONFIGURATION.md` and `docs/USER-GUIDE.md` match.
