# Plan: PC transcription, phase 2: the background program

## Notes for future plans (from phase 1)
- Call `ChildEngine` only from the loop thread: it is not thread-safe.
- `hold_reason()` may start the child and load the model (after a failed start, or at once after an
  `error` reply), so it can take seconds and uses the card. Check power and card state before it.
- `start_host` hides `EVERTOLD_TRANSCRIBER_TOKEN`/`_URL` and `sys.argv` while the child starts: a
  spawned process inherits both. Keep any other secret out of the environment the same way.
- `run(once=True)` returns on an empty queue without calling `on_empty`: release the engine after
  `run` returns too.
- `run(workdir=...)` deletes that folder first and on exit. Give it a folder nothing else uses.

- Any install of the `engine` extra must pin Python (`uv ... --python 3.13`): `requires-python`
  is only `>=3.13`, uv picked 3.15, and `onnxruntime` has no wheel for it (applies to the installer).

## Phase Context
Phase 2 of 5. Strategy: `plans/pc-transcription-worker/strategy-pc-transcription-worker.md`.
Phase 1 added `child.py::ChildEngine` (the model in a second process; `loaded`, `release()`,
`hold_reason()`) and `loop.py::Hooks` (`hold`, `on_empty`, `refused_retry_seconds`) plus
`run(..., hooks=, workdir=)`. This phase adds the windowless program that uses them.
Run after `pc-transcription-worker-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>`: it resumes from its
checkpoint.

## Context
The PC belongs to someone who uses it, and it may be weaker than the one the limits were measured
on. The worker may start only when the PC is on mains power and the card is quiet and has room, and
must stop when a game appears. It has no window, so everything it says goes to a log file with a
size limit.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| `ChildEngine`, `host` | `worker/transcriber/src/evertold_transcriber/child.py` |
| `Hooks`, `run` | `worker/transcriber/src/evertold_transcriber/loop.py` |
| `load_config(argv, env)` (raises `SystemExit` with a readable message) | `worker/transcriber/src/evertold_transcriber/config.py` |
| `configure_logging(level, *, log_file, console, rotate_bytes, backup_count)` | `genekit.logging` (py-v0.6.0) |
| `atomic_write_text(path, text, *, mkdir=False)` | `genekit.atomic_write` |

## Approach
Four small modules, each testable on Linux with fakes: readings (`windows.py`), memory needs
(`models.py`), the decision (`gate.py`) and saved settings (`saved.py`). `background.py` wires them.
Card load is weighted by clock speed because plain utilisation reads 27-47 % on an idle desktop.
Saved settings use the existing environment-variable names, so `load_config` stays the only parser.

## Implementation Steps
**Model profile:** 1 opus · 5 sonnet · 0 haiku

### Step 1 — `windows.py`: what the PC is doing
**Model:** sonnet — thin `ctypes` calls, specified below
Every function returns its "nothing known" value when `sys.platform != "win32"`.
```python
@dataclass(frozen=True)
class CardReading:
    free_mib: int
    total_mib: int
    load_percent: float  # utilisation x current clock / highest clock


def read_card() -> CardReading | None: ...
def full_screen_program() -> bool: ...
def on_battery() -> bool: ...
def lower_priority() -> None: ...
```
- `read_card`: `ctypes.WinDLL("nvml.dll")`, `nvmlInit_v2()` once per process (cache library and
  handle), `nvmlDeviceGetHandleByIndex_v2(0)`, `nvmlDeviceGetMemoryInfo` (struct of three
  `c_ulonglong`: `total`, `free`, `used`), `nvmlDeviceGetUtilizationRates` (two `c_uint`: `gpu`,
  `memory`), `nvmlDeviceGetClockInfo(handle, 1, ...)` and `nvmlDeviceGetMaxClockInfo(handle, 1, ...)`.
  Every call returns 0 on success. On any other value, `OSError` or a zero maximum clock: drop the
  cache (a driver update needs a new init) and return `None`.
- `full_screen_program`: `ctypes.windll.shell32.SHQueryUserNotificationState(byref(c_int))`; true
  for 2 (full-screen program), 3 (Direct3D full screen) and 4 (presentation). A normal desktop
  reads 5. A failed call is `False`.
- `on_battery`: `kernel32.GetSystemPowerStatus(byref(status))`; the struct is four `c_ubyte`
  (`ACLineStatus` is the first) and two `c_uint32`. True only for `ACLineStatus == 0`. 255 means
  unknown and counts as mains power; so does a failed call.
- `lower_priority`: `SetPriorityClass(GetCurrentProcess(), 0x4000)` (below normal). Set
  `GetCurrentProcess.restype` and the argument type to `c_void_p`, or the handle is cut on 64-bit.

Call `lower_priority()` first in `child.py::host`.

### Step 2 — `models.py`: memory per model
**Model:** sonnet — a table and two pure functions
**Measure first:** the two `int8_float32` numbers below are cautious guesses. Cards without fast
`float16` (GTX 10-series) run in this precision, and an RTX card can run it too. On a PC with an
NVIDIA card, measure both models the way the strategy file's table was made (peak memory, 59 s of
speech, beam 5), round up to the next 100 and replace the guesses and their comment. Without such a
PC, keep the guesses and say so in the report.
```python
#: Peak graphics memory in MiB while transcribing, beam 5 (RTX 3070, 2026-12-30). The int8_float32
#: pair is a cautious guess, not measured.
_PEAK_MIB = {
    ("large-v3", "float16"): 5400,
    ("large-v3", "int8_float16"): 3400,
    ("large-v3", "int8_float32"): 4200,
    ("medium", "int8_float16"): 2000,
    ("medium", "int8_float32"): 2600,
}
HEADROOM_MIB = 1024  # stays free for everything else while a job runs
_DESKTOP_MIB = 1024  # what Windows and a browser typically hold


class Unfit(enum.Enum):
    TOO_OLD = "too_old"      # none of our precisions, whatever its memory (GTX 9-series and older)
    TOO_SMALL = "too_small"  # a usable precision, but no model fits beside a desktop


def needed_mib(model: str, compute_type: str) -> int:
    """Free memory a job needs before it may start. An unknown pair counts as the largest."""


def choose_model(total_mib: int, supported: Collection[str]) -> tuple[str, str] | Unfit:
    """The best (model, precision) this card can run beside a desktop, or why there is none."""
```
`needed_mib` = peak + `HEADROOM_MIB`. Plain `int8` is read as `int8_float32`: on an older card that is
what it becomes. `choose_model` goes through `large-v3` then `medium`, each with `int8_float16` then
`int8_float32`, and takes the first whose precision is in `supported` and whose
`needed_mib + _DESKTOP_MIB <= total_mib`. Neither precision in `supported`: `TOO_OLD`. `float16` is
never chosen: same speed, 2 GB more.

What this means for real cards, and what phase 5 promises in the docs: 4 GB is enough with
`int8_float16` (GTX 16-series, RTX), with only 48 MiB to spare. A 4 GB GTX 10-series card is too
small. If the measurement changes either statement, change the strategy's hardware guide and phase 5.

### Step 3 — `gate.py`: may the worker use the card?
**Model:** sonnet — pure logic, every branch in the Tests table
```python
ON_BATTERY = "the PC is running on battery"
FULL_SCREEN = "a full-screen program is running"
BUSY = "the graphics card is busy"
NO_ROOM = "too little graphics memory is free"
UNREADABLE = "the graphics card cannot be read"
SETTLING = "waiting for the PC to stay quiet for a moment"

_FLOOR_MIB = 512      # below this during a job, someone else has started to need memory
_QUIET_CHECKS = 4     # about two minutes at the default 30 s between checks
```
`class Gate(need_mib, *, busy_percent, read_card=windows.read_card, full_screen=windows.full_screen_program, on_battery=windows.on_battery)`:
- `busy_reason() -> str | None`: battery, then full screen, then unreadable (`None` reading), then no
  room (`free_mib < need_mib`), then busy (`load_percent >= busy_percent`). On battery it returns
  **without reading the card**: the reading may keep a laptop's second graphics chip awake.
- `may_start() -> str | None`: a busy reason resets the quiet count and is returned. Otherwise add
  one; below `_QUIET_CHECKS` return `SETTLING`, then `None`. The count runs all the time, so on a
  quiet PC a new Recording is claimed at the next check with no extra wait. A pause between two game
  levels does not count as quiet.
- `must_yield() -> str | None`: for use while the worker's own model is loaded, so load and
  `need_mib` say nothing. Full screen, or a reading with `free_mib < _FLOOR_MIB`. An unreadable card
  is `None`: do not kill a job over one failed reading. A reason resets the quiet count. Battery is
  **not** a reason here: stopping would spend an attempt to save a few minutes.
- `may_continue() -> str | None`: between two jobs, with the model still loaded. Battery, then
  `must_yield()`. So a PC that is unplugged finishes the job it has and does not claim the next.

The limit is a setting, because it was measured on one PC. In `config.py`:
- `WorkerConfig.busy_percent: float = 15.0  # TRANSCRIBER_BUSY_PERCENT`, with the measured values in a
  comment (RTX 3070, 2026-12-30: idle desktop 3-4, transcribing 21-74).
- `load_config` reads it with `_float(env, "TRANSCRIBER_BUSY_PERCENT", 15.0)`. Outside 1 to 100
  (`nan` included): `SystemExit("TRANSCRIBER_BUSY_PERCENT must be between 1 and 100.")`.

Add its row to `docs/CONFIGURATION.md` § Voice transcription **in this phase**, or
`test_every_worker_variable_is_documented` fails: "Worker on a home PC only. How busy the graphics
card may be, in percent, before the worker waits. Raise it if the worker always says the card is
busy." The server sidecar ignores it.

### Step 4 — `saved.py`: settings and token
**Model:** sonnet — small file I/O
- `TOKEN_KEY = "EVERTOLD_TRANSCRIBER_TOKEN"`.
- `home_dir(env: Mapping[str, str]) -> Path | None`: `%LOCALAPPDATA%\evertold-transcriber`, or `None`
  when `LOCALAPPDATA` is unset or blank (Linux, the container).
- `load_saved(home: Path | None) -> dict[str, str]`: names and values from `settings.json` (a flat
  JSON object, strings only) plus the token from `token.txt`. Missing files: `{}` or no token. Not a
  JSON object of strings: `SystemExit("The saved settings are damaged. Run setup again.")`. The
  message must not contain file contents.
- `save(home: Path, values: Mapping[str, str], token: str) -> None`: `token.txt` first, then
  `settings.json`, both with `atomic_write_text(..., mkdir=True)`. `ValueError` when `TOKEN_KEY` is
  in `values`.

Keep the `LOCALAPPDATA` lookup out of `config.py`: `backend/tests/test_config_docs.py` reads that
file and expects each variable in it in `docs/CONFIGURATION.md`.

### Step 5 — `background.py`: the windowless program
**Model:** opus — wiring whose failures nobody sees
New file `worker/transcriber/src/evertold_transcriber/background.py`. There is no console and
`sys.stderr` may be `None`: nothing may print, and every ending must reach the log.
```python
_LOG_BYTES = 1_000_000
_LOG_BACKUPS = 3
_REFUSED_RETRY_SECONDS = 3600.0  # the server allows 20 wrong tokens an hour
_CRASH_RETRY_SECONDS = 300.0


def serve(cfg: WorkerConfig, home: Path, stop: threading.Event) -> None:
    """Work the queue until `stop`; an unexpected error is logged and the loop starts again."""
    gate = Gate(needed_mib(cfg.model, cfg.compute_type), busy_percent=cfg.busy_percent)
    engine = ChildEngine(cfg, must_yield=gate.must_yield)

    def hold() -> str | None:
        # Between two jobs our own model fills the card, so load and room say nothing then.
        busy = gate.may_continue() if engine.loaded else gate.may_start()
        return busy or engine.hold_reason()

    hooks = Hooks(
        hold=hold, on_empty=engine.release, refused_retry_seconds=_REFUSED_RETRY_SECONDS
    )
    try:
        while not stop.is_set():
            client = AppClient(cfg.base_url, cfg.token)
            try:
                run(cfg, client, engine, stop=stop, hooks=hooks, workdir=home / "work")
            except Exception:
                log.exception("Unexpected error; starting again in %.0f s", _CRASH_RETRY_SECONDS)
                engine.release()
                stop.wait(_CRASH_RETRY_SECONDS)
            finally:
                client.close()
    finally:
        engine.release()
```
`run` returns on `KeyboardInterrupt` without setting `stop`, but a windowless program gets none.

`main() -> None`:
1. `home = home_dir(os.environ)`; `None`: `SystemExit(1)`.
2. `configure_logging("INFO", console="none", log_file=home / "logs" / "worker.log", rotate_bytes=_LOG_BYTES, backup_count=_LOG_BACKUPS)`. Pass both numbers: the pinned genekit version
   keeps an unlimited file by default.
3. `logging.getLogger("httpx").setLevel(logging.WARNING)`: it logs one line per request, 2,880 a day.
4. `cfg = load_config([], {**load_saved(home), **os.environ})`. On `SystemExit`: log its message at
   ERROR and exit 1.
5. Log version (`importlib.metadata.version("evertold-transcriber")`), address, model, precision and
   the busy limit.
   Never the token.
6. `serve(cfg, home, threading.Event())`.

### Step 6 — Entry point, version, tests
**Model:** sonnet — manifest lines and the Tests table
`worker/transcriber/pyproject.toml`: `version = "0.2.0"`, and
```toml
# No console window: what Task Scheduler starts on a home PC.
[project.gui-scripts]
evertold-transcriberw = "evertold_transcriber.background:main"
```
Run `uv lock`; only the project's own version may change.

## Tests
Fixtures: `worker/transcriber/tests/conftest.py`. New: `test_gate.py`, `test_models.py`,
`test_saved.py`, `test_background.py`, `test_windows.py`; extend `test_config.py`. All must pass on
Linux (CI).

| Test | Setup | Expected |
|---|---|---|
| `test_may_start_needs_four_quiet_checks` | idle card | `SETTLING` three times, then `None`, and `None` again |
| `test_busy_moment_restarts_the_count` | quiet x3, busy, quiet | `SETTLING` after the busy one |
| `test_busy_reason_order_and_edges` (parametrized) | battery; full screen; `None`; free = need - 1 / need; load 14.9 / 15.0 | the matching constant or `None` |
| `test_must_yield_ignores_own_load` | load 90, free 600 | `None` |
| `test_must_yield_floor` | free 511 / 512 | `NO_ROOM` / `None` |
| `test_must_yield_survives_one_failed_reading` | `None` | `None` |
| `test_busy_percent_is_respected` | limit 40; load 39.9 / 40.0 | `None` / `BUSY` |
| `test_on_battery_does_not_read_the_card` | on battery; `read_card` raises if called | `ON_BATTERY` |
| `test_unplugging_finishes_the_job_only` | on battery, card fine | `must_yield` is `None`; `may_continue` is `ON_BATTERY` |
| `test_busy_percent_setting` (parametrized) | unset; `40`; `0`; `101`; `nan` | 15.0; 40.0; `SystemExit` for the rest |
| `test_int8_counts_as_int8_float32` | both models | equal `needed_mib` |
| `test_choose_model` (parametrized) | 8192; 6144; 4096; 2048 MiB with `int8_float16` | large-v3; large-v3; medium; `TOO_SMALL` |
| `test_choose_model_older_card` (parametrized) | no `int8_float16`: 8192; 6144; 4096 MiB | large-v3 with `int8_float32`; a model, not `Unfit` (which one follows from the measurement); `TOO_SMALL` |
| `test_choose_model_too_old_whatever_its_memory` | only `float32`, 12288 MiB | `TOO_OLD` |
| `test_saved_round_trip_keeps_token_out_of_settings` | save, load | same values; token text not in `settings.json` |
| `test_save_refuses_token_in_values`, `test_damaged_settings_message` | see step 4 | `ValueError`; `SystemExit` without the contents |
| `test_home_dir_without_localappdata` | `{}` and blank | `None` |
| `test_serve_restarts_after_an_unexpected_error` | patched `run` raises, then sets `stop` | two calls, engine released |
| `test_serve_uses_may_start_only_when_not_loaded` | fake engine and gate | `may_start` when not loaded, else `may_continue` |
| `test_main_logs_a_bad_setup_and_exits` | no saved address | exit 1; the reason is in `worker.log` |
| `test_main_log_is_limited` | patched `configure_logging` | both limits are above 0 |
| `test_windows_readings_off_windows` | `sys.platform` patched to `linux` | `None`, `False`, `False`, no error |

## Verification
- `just check-fast`
- `just smoke-worker` (needs Docker): the console program still starts and stops in the container.
- On a PC with an NVIDIA card, with the worker installed into a throwaway environment outside the
  checkout and a local dev server (`just dev-api`) holding one Recording:
  - Start `evertold-transcriberw.exe` itself, not `python -m`: the launcher and the child process
    must work together. No window appears, and the words arrive.
  - Kill the launcher during a job: no `python*.exe` of this environment remains 2 seconds later.
  - Idle: under 80 MB of RAM and no graphics memory. Put a video or game in full screen: the log says
    it is waiting, once.
  - Set `TRANSCRIBER_BUSY_PERCENT` to 1 and start again: the log says that the card is busy.
