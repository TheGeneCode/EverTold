# Strategy: Transcription on a home PC as a standard setup
**Verify:** `just check-fast`
**Queue:** not fit (the graphics card, Task Scheduler and the windowless program are only proven on a real PC; lint and unit tests stay green when they are broken); run each phase with /implement-plan

## Overview
A Steward with a Windows PC and an NVIDIA card runs one command. From then on the Transcriber starts
at sign-in with no window, and writes down new Recordings while the PC is on. It is a polite guest:
while it waits it uses about 50 MB of RAM and no graphics memory, it does not ask for work while the
card is busy or a full-screen program runs, and it lets go of the card within about a second when a
game starts in the middle of a job. The same command updates it; one flag uninstalls it. The server
sidecar and the worker protocol do not change. This is a public project: limits measured on one PC
are defaults a Steward can see and change, and the docs say which way suits which hardware,
including "leave it off". Phased for session-sizing: worker internals first, then the PC program,
setup, installer, and docs.

Source brief: `plans/pc-transcription-helper-handoff.md`.

## Decisions taken at planning time (2026-12-30, with the user)
| Concern | Choice | Why |
|---|---|---|
| Run mode | Always running, started at sign-in; the model is loaded only while there is work | Words appear within about a minute. Condition set by the user: very low resource use except while working |
| Busy card | Wait. Check the card **before** claiming, and stop a running job when something else needs the card | User: a game must never suffer for work that can wait. A claim spends one of three attempts, so the check must come first |
| Which PCs | Windows + NVIDIA only. The installer refuses anything else with a clear message | Mac, Linux and CPU-only PCs keep the manual commands |
| Other families' hardware | The hardware guide below goes into the docs; a refusal gives the same advice in short | Many family PCs have no NVIDIA card. They must learn that before a long download, and learn what to do instead |
| Laptops | Start nothing on battery. A job already running may finish | Stopping it would spend one of the Recording's three attempts to save a few minutes of battery |
| "No worker is running" notice | Not part of this plan: already built (`docs/ops/TRANSCRIPTION.md` § Is a worker running?, 36 hours) | An evening of gaming stays far below 36 hours |

## Hardware guide (the advice the docs and the refusals give)
| The Steward has | Recommend |
|---|---|
| Windows desktop, NVIDIA card with 6 GB or more | Home PC: best accuracy |
| Windows desktop, NVIDIA GTX 16 / RTX card with 4 GB | Home PC with `medium` (chosen by itself); the server is fine too |
| No suitable card, server with 2 or more cores and 1.5 GB of RAM to spare | Server with `small` |
| Weak server, and a decent Mac, Linux or non-NVIDIA PC | A manual run now and then |
| Weak server, no suitable PC | Leave it off. Recordings still work |

A Windows laptop follows the desktop rows, but works only while plugged in. GTX 10-series cards need
6 GB. GTX 9-series and older cannot do it at all.

## Stack Decisions
| Concern | Choice | Why |
|---|---|---|
| Where the model lives | A **child process** started for a job and ended when the queue is empty | Measured: unloading inside one process leaves about 200 MB of graphics memory held by CUDA. Ending a child returns all of it, 0.11 s after the kill, even mid-job. A native crash also cannot take the worker down |
| Child outliving its parent | A watchdog thread in the child: `multiprocessing.parent_process().join()`, then `os._exit(1)` | Measured: `schtasks /End` kills the launcher and the worker, but the spawned child survives. It would hold the card and lock files during an update |
| "Is the card busy?" | Clock-weighted load: `utilisation % x current clock / max clock`, busy at 15 or more | Plain utilisation is useless: an idle desktop read 27-47 % because its clock was at 210 of 2100 MHz. Weighted: 3-4 % idle, 21-74 % working. **Measured on one PC only**, so the limit is a setting (`TRANSCRIBER_BUSY_PERCENT`) and `check` shows the load now beside it: a small card with several monitors may idle above 15 and would otherwise wait forever |
| "Is a game running?" | `SHQueryUserNotificationState` values 2, 3, 4 (full-screen program, Direct3D full screen, presentation) | Catches games in menus and loading screens, where load is low |
| Reading the card | `nvml.dll` through `ctypes` (ships with the driver) | No new dependency; 0.4 ms a reading. Starting `nvidia-smi` every 30 s costs far more |
| "On battery?" | `GetSystemPowerStatus`, asked **before** the card is read | Reading the card every 30 s may keep a laptop's second graphics chip awake (not tested) |
| Unsuitable PC | The script looks for `System32\nvml.dll` before it downloads anything; `setup` then judges the card's age and memory | The packages are over 1 GB. The age check needs CTranslate2, so it cannot come first |
| Default model | `large-v3` with `int8_float16`; `medium` when the card is too small; `int8_float32` on cards without `float16` (GTX 10-series) | Same speed as `float16` with 2 GB less memory (table below). `float16` stays available as a flag |
| Card too old or too small | Two different answers | GTX 9-series and older support only `float32` (CTranslate2's table), however much memory they have. "Too little memory" would be false |
| CUDA library | Extra `cuda = ["nvidia-cublas-cu12>=12.9,<12.9.3; sys_platform == 'win32'"]`, and the worker puts it on its own `PATH` | **12.9.3.13 has no Windows wheel, and `uv lock` picks it without a warning.** The cap gives 12.9.2.10. A test guards the lockfile |
| Proof that the engine works | Transcribe one second of silence after loading | Without cuBLAS the model *loads* and fails only at the first inference |
| Install method | `uv sync --locked --no-dev --no-editable` into a folder outside the checkout (`UV_PROJECT_ENVIRONMENT`), not `uv tool install` | Follows `uv.lock`, so the `av<19` pin and the dependency cooldown hold |
| Update | Add `--reinstall-package evertold-transcriber` | **Without it uv keeps the old code** when the version number has not changed (measured) |
| Python | `--managed-python --python 3.13` | uv picks 3.15 by default, for which `onnxruntime` 1.32 has no wheel |
| Checking the token | `GET /jobs/connection-check/blob` with a made-up lease: 409 means accepted | No protocol change, and nothing is claimed, so no Recording spends an attempt |
| Token storage | Its own file, `token.txt`, in the state folder | `%LOCALAPPDATA%` is already closed to other normal users (SYSTEM, Administrators, owner). Credential Manager protects against the same people and adds native code. Never in the task, a flag or a log |
| Script language | Windows PowerShell 5.1 | A clean Windows PC has no PowerShell 7; the repo's other scripts follow the same rule |
| Interrupted job | Answer `fail` at once | The attempt was spent by the claim either way. `fail` frees the lease now; dropping it blocks the Recording for 60 minutes |
| Refused token in the background | Stay alive, ask again once an hour | Exiting would hide the problem and let restarts use up the server's 20 bad tokens an hour |
| Sidecar and PC together | Allowed; docs say to choose one | Leases make it safe, but the smaller model may win the job |
| PC sleeps during a job | Accepted | Jobs take minutes; the lease expires and the Recording is offered again |

Measured 2026-12-30 (RTX 3070 8 GB, 59 s of speech):

| Model, precision | Peak graphics memory | Load + first inference | Time |
|---|---|---|---|
| `large-v3`, `float16` | 5368 MiB | 7.2 s | 27 s |
| `large-v3`, `int8_float16` | 3352 MiB | 8.8 s | 26 s |
| `large-v3`, `int8` | 3447 MiB | 8.0 s | 28 s |
| `medium`, `int8_float16` | 2000 MiB | 4.3 s | 21 s |

## Architecture Overview
```
worker/transcriber/
  pyproject.toml            + extra `cuda`, + gui-script evertold-transcriberw, version 0.2.0
  src/evertold_transcriber/
    engine.py               + CUDA PATH fix, warm_up(), EngineInterrupted, EngineUnavailable
    child.py          NEW   ChildEngine: the model in a second process          (phase 1)
    loop.py                 + Hooks (hold, on_empty, refused_retry_seconds), workdir
    windows.py        NEW   card reading, full-screen check, low priority        (phase 2)
    models.py         NEW   memory per model, model choice                       (phase 2)
    gate.py           NEW   may_start() / must_yield()                           (phase 2)
    saved.py          NEW   settings.json + token.txt                            (phase 2)
    background.py     NEW   the windowless program                               (phase 2)
    client.py               + probe()                                            (phase 3)
    pc_setup.py       NEW   `setup` and `check` commands                         (phase 3)
    config.py               + busy_percent (phase 2), + command word (phase 3)
    __main__.py             + saved settings                                     (phase 3)
scripts/transcriber-pc.ps1  NEW   install, update, -Setup, -Status, -Uninstall   (phase 4)
backend/tests/test_transcriber_pc_script.py  NEW  (ops-marked)                   (phase 4)
docs/                       two equal choices                                    (phase 5)

%LOCALAPPDATA%\evertold-transcriber\
  env\  models\  work\  logs\worker.log  settings.json  token.txt
```

## Infrastructure to Reuse
| Source | What to reuse |
|---|---|
| `worker/transcriber/src/evertold_transcriber/loop.py::run` | Claim loop, back-off, `--once`; gets hooks, not a copy |
| `worker/transcriber/src/evertold_transcriber/engine.py::WhisperEngine` | Runs unchanged inside the child |
| `worker/transcriber/tests/conftest.py` | `FakeApp`, `FakeEngine`, `client`, `TOKEN` |
| `genekit.logging.configure_logging` (pinned py-v0.6.0) | Rotating log. **This version does not limit the file by default**: pass `rotate_bytes` and `backup_count` |
| `genekit.atomic_write.atomic_write_text` | Saving settings and token |
| `backend/tests/test_nas_checkpoint_script.py` | Harness for running a `.ps1` with fakes, and `_squash` for wrapped output |

## Phase Breakdown
| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `pc-transcription-worker-phase-01.md` | Engine in a child process | `cuda` extra locked, `ChildEngine`, loop hooks. Sidecar behaves as before | none |
| 2 | `pc-transcription-worker-phase-02.md` | The background program | `evertold-transcriberw`: waits for mains power and a quiet card, works, logs to a file | 1 |
| 3 | `pc-transcription-worker-phase-03.md` | `setup` and `check` | A wrong address or token gets a clear answer on screen | 2 |
| 4 | `pc-transcription-worker-phase-04.md` | Installer script | One command to install, update, inspect or remove | 3 |
| 5 | `pc-transcription-worker-phase-05.md` | Docs and acceptance | Two equal choices and the hardware guide in the docs; the real-PC checklist passes | 4 |

## Deferred / Out of Scope for v1
- Mac, Linux and CPU-only installers. The docs say this plainly: it leaves out many family PCs.
- More than one graphics card: the first one is used.
- A windowed game that starts during a job and leaves enough memory free shares the card until that
  job ends (about half the Recording's length). No new job starts after it.
- Keeping the PC awake during a job.
- Working on battery, and a setting for it.
- Measuring bigger models on a server. The docs say that only `small` was measured.
- A published package: the PC installs from a checkout.

## End-to-End Verification
On a Windows PC with an NVIDIA card, against a real Evertold server (details in phase 5):
1. Install with one command. A wrong address and a wrong token are each refused on screen.
2. Record an answer in the app. The words appear with no window open.
3. Start a full-screen game, record an answer: nothing is claimed. Close the game: the words come.
4. Start a game during a job: graphics memory is free again within about 2 seconds.
5. Sign out and in, then restart: the worker is running.
6. Update, then uninstall: no process, task, folder or token is left.
