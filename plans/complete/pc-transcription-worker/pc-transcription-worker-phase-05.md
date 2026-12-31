# Plan: PC transcription, phase 5: docs and acceptance

## Notes for future plans (from phase 4)
- `backend/tests/test_transcriber_pc_script.py` has never run: auto mode denied running the script
  against fakes. It must pass (`just test-api-ops`, started by the user) before phase 4 is done.
- `-Uninstall` leaves the Python that uv manages; the docs should say so.
- The acceptance run must check in Task Manager that no `python` process of the worker survives
  `-Uninstall` or an update: it runs from uv's folder, so the script does not look for it.

## Phase Context
Phase 5 of 5. Strategy: `plans/pc-transcription-worker/strategy-pc-transcription-worker.md`.
Phases 1-4 built the worker and `scripts/transcriber-pc.ps1` (no switch: install or update; `-Setup`,
`-Status`, `-Uninstall`). This phase presents it as a standard choice and proves it on a real PC.
Run after `pc-transcription-worker-phase-04.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>`: it resumes from its
checkpoint.

## Context
`docs/ops/TRANSCRIPTION.md` describes the server as the normal way and the PC as a batch run for
experts. Both are now standard, and a Steward needs help to pick one, or to see that neither suits
their hardware.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Page to restructure | `docs/ops/TRANSCRIPTION.md` |
| Worker variables | `docs/CONFIGURATION.md` § Voice transcription |
| Steward's guide | `docs/USER-GUIDE.md` § Voice and transcription |
| Guards: commands, paths, flags and variables in docs exist | `backend/tests/test_ops_docs_accuracy.py`, `backend/tests/test_config_docs.py` |
| Link and anchor check | `just lint-docs` |

## Approach
Choose first, then one plain path per choice, with special cases in their own sections. Text is for
any family, not for the maintainer's setup. Keep existing headings that other pages link to
(`#checking-the-image`, `#privacy-stance`, `#is-a-worker-running`); run `just lint-docs` after moving
anything.

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — `docs/ops/TRANSCRIPTION.md`
**Model:** sonnet — restructure with the content below
Order of sections:
1. Introduction: "You need" names both ways.
2. **Choose where it runs** (new):

   | | On your server | On a home PC |
   |---|---|---|
   | Needs | 2 CPU cores, 1.5 GB of free RAM | Windows, a suitable NVIDIA card (below), about 7 GB of free disk space |
   | Words appear | Any time | While the PC is on, plugged in, not busy, and you are signed in |
   | Accuracy | Good; may misspell names | Best with 6 GB or more; names usually right |

   Then "What suits your hardware": the strategy file's **Hardware guide** table, reworded for a
   Steward, with "leave it off" as a full answer and not a failure. Under it:
   - Which cards: GTX 16-series and RTX with 4 GB or more; GTX 10-series with 6 GB or more (use what
     phase 2 measured). GTX 9-series and older, AMD, Intel and Apple graphics do not work.
     Task Manager, Performance, GPU shows the name and the memory.
   - Say plainly that the one-command install is only for Windows with an NVIDIA card, and that many
     family PCs have none.
   - Say what was measured: one PC with an RTX 3070. Other cards should work but were not tried.
   - Choose one. Both together are safe, but whichever asks first gets the recording.
3. *It is optional at three levels*, *Privacy stance*: keep. Level 3 becomes "a worker: the compose
   profile, or the PC program". Add to the privacy text: on a PC the model is downloaded once during
   setup, and after that the worker contacts only the family's server.
4. **Make a token** (shared first step): moved out of *Turning it on*, and recreate `app`.
5. **On your server**: the existing steps, and:
   - `small` is the recommended model and the only one measured. In production the worker may use at
     most 1.5 GB of memory (`docker-compose.prod.yml`), so `medium` or `large-v3` may not fit; whoever
     tries one must raise that limit too.
   - Remove "Measure and record it here." It is a note to the maintainer. Keep the expectation:
     about as long as the recording itself, or longer.
6. **On a home PC** (new):
   - Before you start: Windows, a current NVIDIA driver, Git and uv (`winget install Git.Git`,
     `winget install astral-sh.uv`, then a new window), a clone of the repository.
   - `powershell -ExecutionPolicy Bypass -File scripts/transcriber-pc.ps1`. What it asks for, that
     the token stays hidden and is pasted with a right click, and that the model download (about
     3 GB) shows no progress.
   - **When it works and when it waits**: with nothing to do it holds no graphics memory. It starts
     after about two quiet minutes. It waits while a full-screen program runs, the card is busy, its
     memory is short or a laptop is on battery. Unplugging during a job lets that job finish. If a
     full-screen game starts during a job, it stops within about a second and does that recording
     later. A recording interrupted three times is marked "couldn't make out the words"; the
     Journaler can ask for it again.
   - Commands: update (the same command after `git pull`), `-Status`, `-Setup`, `-Uninstall`.
   - Where things are: `%LOCALAPPDATA%\evertold-transcriber`, `logs\worker.log` (at most 4 MB),
     `settings.json` for other variables such as `WHISPER_LANGUAGE`. Every value in it is in quotes,
     numbers too; run the install command again after a change.
   - **If it always says the card is busy**: `-Status` shows the load now and the limit. With nobody
     using the PC and no recording being written down, set `TRANSCRIBER_BUSY_PERCENT` some way above
     that load. Several monitors or a small card can cause this.
   - It runs only while that Windows user is signed in. State the result of phase 4's last check.
7. **Other computers (manual)**: today's *Desktop GPU run*, for Mac, Linux, CPU only, or one run with
   `--once`. Replace the hand install of the NVIDIA package and the `PATH` step with
   `uv sync --extra engine --extra cuda`; on Linux the CUDA libraries are still installed by hand.
   Keep the measurements and add the precision table from the strategy file.
8. *Is a worker running?*, *Checking the image*, *The worker protocol*: keep. Add to the protocol
   section: a call for an unknown job answers 409 when the token is good, which makes a harmless
   connection test.
9. *Troubleshooting*: add "says it is waiting" (what each reason means), "the admin screen says no
   helper program is running, but it is" (a worker that waits does not call the server; after 36
   hours of waiting with recordings in the queue it counts as missing; `-Status` shows why it waits,
   and nothing is lost), "this PC does not fit" (the three refusals, and `-Uninstall` afterwards),
   "the token was refused" (`-Setup`), "the speech model does not start" (driver, then update).
   Replace the cuBLAS entry's `$env:PATH` advice.

### Step 2 — The other pages
**Model:** sonnet — short edits
- `docs/CONFIGURATION.md` § Voice transcription: the intro says that on a home PC the installer saves
  the worker's variables. `WHISPER_COMPUTE_TYPE`: name `int8_float16`. `WHISPER_MODEL_DIR`: the
  installer sets it. `TRANSCRIBER_BUSY_PERCENT` has its row since phase 2: check that it still fits.
- `docs/USER-GUIDE.md` § Voice and transcription: the helper program can run on the server or on a
  Windows PC with an NVIDIA card, and a PC writes the words down when it is on, plugged in and not
  busy. Not every home has either; recording works without it.
- `docs/ARCHITECTURE.md` § Transcription: one paragraph on the PC worker: a small parent process, a
  child that holds the model only during work, and the check before the claim (a claim spends an
  attempt).
- `docs/ops/HARDENING.md` § Transcriber token: on a PC the token is a file in the user's local
  profile, readable by that user and administrators; rotation there is `-Setup`.
- `README.md`: only if its transcription line no longer fits. `docs/README.md`: its line says "on your
  server"; name both ways.
- `GLOSSARY.md`, **Transcriber**: it runs on the server or on a home PC.

### Step 3 — `CHANGELOG.md`
**Model:** sonnet — two entries
Under `[Unreleased]`, `### Added`: transcription can be installed on a Windows PC with an NVIDIA card
with one command; it starts by itself and waits while the PC is busy. `### Changed`: the manual GPU
setup no longer needs a hand-installed NVIDIA package.

### Step 4 — Guards
**Model:** sonnet — run and fix
Run `just lint-docs` and the two docs guard modules; fix the docs, not the guards.
`transcriber-pc.ps1` flags named in the docs must appear in the script's text.

## Tests
No new test code. These existing guards cover the change:

| Test | Setup | Expected |
|---|---|---|
| `test_every_script_flag_named_in_docs_exists` | docs name `-Status`, `-Setup`, `-Uninstall` | pass |
| `test_every_repo_path_named_in_docs_exists` | docs name `scripts/transcriber-pc.ps1` (must be tracked or untracked-not-ignored) | pass |
| `test_no_documented_variable_is_unknown` | `docs/CONFIGURATION.md` | pass |
| `test_check_links.py` | moved headings | no broken anchors |

## Verification
- `just check-fast`
- `just test-api-ops`
- **By hand, on a Windows PC with an NVIDIA card, following only the new page** (ideally one that
  never had the CUDA toolkit, which hides library problems). The plan is done when all pass:
  1. A wrong address, then a wrong token: each gets a clear message on screen. The right pair installs.
  2. Record an answer that contains family names. The words appear with no window open, and the names
     are right with `int8_float16`. If they are clearly worse than with `--compute-type float16`,
     report it before release: the default rests on this.
  3. With nothing to do: no graphics memory in Task Manager, about 50 MB of RAM, 0 % CPU.
  4. Full-screen game first, then record: nothing is claimed. Close the game: the words come after
     about two minutes.
  5. Long recording, then start a game during the job: the card's memory is free within about 2
     seconds, the game runs normally, and the words come later.
  6. Sign out and in; restart the PC: running again each time.
  7. PC off, record, PC on: the words come.
  8. Watch the worker's connections for one job (Resource Monitor, Network tab): only the family's
     server.
  9. Update, `-Status`, `-Uninstall`: no task, process or folder remains.
  10. `-Status` while the PC is quiet: a load well below the limit. Set `TRANSCRIBER_BUSY_PERCENT` to
      `"1"`, run the install command again: it says the card is busy and names the setting.
- **On other hardware, when some is at hand.** Not required to finish; report what was not tried, and
  do not claim it in the docs:
  - A PC without an NVIDIA card: refused at once, before any download, with the other ways named.
  - A laptop with an NVIDIA card: on battery nothing starts, and the NVIDIA chip can go to sleep
    (Task Manager shows it idle, the battery drains no faster than without the worker). If it stays
    awake, close NVML (`nvmlShutdown`) when the battery is in use. Plugged in: the words come.
  - A GTX 10-series card with 6 GB or more: `setup` chooses `int8_float32` and the words come.
