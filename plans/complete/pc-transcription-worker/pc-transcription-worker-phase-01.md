# Plan: PC transcription, phase 1: engine in a child process

## Phase Context
Phase 1 of 5. Strategy: `plans/pc-transcription-worker/strategy-pc-transcription-worker.md`.
This phase builds the worker internals the PC program needs. Nothing uses `ChildEngine` yet, and the
server sidecar must behave exactly as before. Sized for one `/implement-plan` session; if
interrupted, re-run `/implement-plan <this file>`: it resumes from its checkpoint.

## Context
On a home PC the speech model must take no graphics memory while idle, and must let go at once when
a game starts. Measured: unloading inside one process leaves about 200 MB behind; ending a child
process returns everything in 0.11 s, even mid-inference. This phase adds that child process, the
locked CUDA library, and hooks in the claim loop.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| `Engine` protocol, `Transcription`, `WhisperEngine`, `disable_vendor_telemetry` | `worker/transcriber/src/evertold_transcriber/engine.py` |
| Claim loop: `run`, `process_one`, `_work`, `is_transient` | `worker/transcriber/src/evertold_transcriber/loop.py` |
| `WorkerConfig` (frozen dataclass) | `worker/transcriber/src/evertold_transcriber/config.py` |
| `FakeApp`, `FakeEngine`, `client`, `TOKEN` | `worker/transcriber/tests/conftest.py` |

## Approach
`ChildEngine` satisfies the existing `Engine` protocol, so the loop does not know where the model
runs. The parent polls the pipe once a second and asks `must_yield()` each time; a reason ends the
child. The loop gets one `Hooks` value whose defaults keep today's behaviour. Rejected: unloading
in-process (leaves memory behind), and moving the sidecar to a child too (no benefit on a server).

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Lock the CUDA library
**Model:** sonnet — small manifest change with a guard test
`worker/transcriber/pyproject.toml`, under `[project.optional-dependencies]` after `engine`:
```toml
# The home-PC install (Windows + NVIDIA). cuBLAS only: the Windows CTranslate2 wheel bundles cuDNN.
# <12.9.3: 12.9.3.13 was published without a Windows wheel, and `uv lock` picks it silently.
# tests/test_lockfile.py fails if the locked version has none.
cuda = ["nvidia-cublas-cu12>=12.9,<12.9.3; sys_platform == 'win32'"]
```
Run `uv lock` in `worker/transcriber`. Expected: `nvidia-cublas-cu12` 12.9.2.10 and
`nvidia-cuda-nvrtc-cu12` 12.9.86 are added and nothing else changes. If other packages move, restore
`uv.lock` and stop. Do not install the extra: the tests do not need it.

New `worker/transcriber/tests/test_lockfile.py`: read `uv.lock` with `tomllib`; for both NVIDIA
packages assert that some wheel URL ends in `win_amd64.whl`.

### Step 2 — `engine.py`: library path, warm-up, two exceptions
**Model:** sonnet — additions beside existing code
Imports to add: `importlib.util`, `sys`.
```python
class EngineInterrupted(Exception):
    """Something else needs the graphics card: the job was stopped, not failed by the recording."""


class EngineUnavailable(Exception):
    """The model could not be started at all. No recording is to blame."""


def cuda_library_dirs() -> list[Path]:
    """Folders of the pip-installed cuBLAS (the `cuda` extra); empty when it is not installed."""
    spec = importlib.util.find_spec("nvidia")
    if spec is None or spec.submodule_search_locations is None:
        return []
    candidates = [Path(root) / "cublas" / "bin" for root in spec.submodule_search_locations]
    return [path for path in candidates if path.is_dir()]


def add_cuda_libraries_to_path(
    dirs: Sequence[Path], env: MutableMapping[str, str] = os.environ
) -> None:
    """Put cuBLAS first on PATH. CTranslate2 finds it there only; `os.add_dll_directory` is not
    enough. Must run before the first inference."""
    current = env.get("PATH", "").split(os.pathsep)
    new = [str(path) for path in dirs if str(path) not in current]
    env["PATH"] = os.pathsep.join([*new, *current])
```
In `WhisperEngine.__init__`, right after `disable_vendor_telemetry()`:
`if sys.platform == "win32" and cfg.device != "cpu": add_cuda_libraries_to_path(cuda_library_dirs())`.

New method on `WhisperEngine`:
```python
    def warm_up(self) -> None:
        """Transcribe one second of silence. A missing CUDA library does not stop the model from
        loading; it fails here, before a recording is at stake."""
        import numpy as np

        silence = np.zeros(16_000, dtype=np.float32)
        segments, _ = self._model.transcribe(silence, language="en", beam_size=1)
        list(segments)  # lazy generator: this is what runs the model
```

### Step 3 — `child.py`: the model in a second process
**Model:** opus — process lifetime and pipe failure handling; mistakes are silent
New file `worker/transcriber/src/evertold_transcriber/child.py`. It imports `Transcription`,
`WhisperEngine`, `EngineInterrupted`, `EngineUnavailable` from `evertold_transcriber.engine` and
`WorkerConfig` from `evertold_transcriber.config`. It never logs transcript text or the token.

Facts measured on Windows, which the code must respect:
- After the child dies, `conn.poll()` returns `True` and `conn.recv()` raises `EOFError`. Either call
  can also raise `OSError`. Handle both around both calls.
- Killing the parent does **not** kill the child. The watchdog thread below does.
- The parent must close its copy of the child's pipe end after `start()`, or it never sees EOF.

```python
Message = tuple[str, Any]  # ("ready", name) | ("unavailable", why) | ("done", Transcription) | ("error", why)

_POLL_SECONDS = 1.0
_RETRY_START_SECONDS = 900.0
_JOB_LIMIT_SECONDS = 3600.0  # the server's default lease; a later answer would be refused anyway


def _exit_with_parent() -> None:
    parent = multiprocessing.parent_process()
    if parent is not None:
        parent.join()
        os._exit(1)


def host(conn: Connection, cfg: WorkerConfig) -> None:
    """Child process: load the model, say so, then transcribe each path sent until the pipe closes."""
    threading.Thread(target=_exit_with_parent, daemon=True).start()
    # The same card NVML calls number 0; CUDA's default order is "fastest first".
    os.environ["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
    try:
        engine = WhisperEngine(cfg)
        engine.warm_up()
    except (Exception, SystemExit) as exc:  # SystemExit: the engine extra is not installed
        conn.send(("unavailable", f"{type(exc).__name__}: {exc}"))
        return
    conn.send(("ready", engine.name))
    while True:
        try:
            path = conn.recv()
        except (EOFError, OSError):
            return
        try:
            message: Message = ("done", engine.transcribe(Path(path)))
        except Exception as exc:
            message = ("error", f"{type(exc).__name__}: {exc}")
        conn.send(message)


@dataclass(frozen=True)
class HostProcess:
    process: BaseProcess
    conn: Connection

    def kill(self) -> None:
        self.process.terminate()
        self.process.join(5)
        self.conn.close()


def start_host(
    cfg: WorkerConfig, target: Callable[[Connection, WorkerConfig], None] = host
) -> HostProcess:
    ctx = multiprocessing.get_context("spawn")
    ours, theirs = ctx.Pipe()
    # The child never talks to the app, so it never gets the token.
    process = ctx.Process(target=target, args=(theirs, replace(cfg, token="", base_url="")), daemon=True)
    process.start()
    theirs.close()
    return HostProcess(process, ours)
```
`class ChildEngine` (satisfies `Engine`):
- `__init__(self, cfg, *, must_yield: Callable[[], str | None], start: Callable[[WorkerConfig], HostProcess] = start_host, clock: Callable[[], float] = time.monotonic)`.
  `self.name = f"faster-whisper/{cfg.model}/{cfg.compute_type}"`, the same label `WhisperEngine` uses.
  State: `_host: HostProcess | None`, `_unavailable: str | None`, `_retry_at: float`.
- `loaded` (property): `_host is not None`.
- `release()`: kill the host if there is one, set `_host = None`. Safe to call repeatedly.
- `_receive(host, deadline) -> Message`: loop. `reason = must_yield()`; if set, `release()` and raise
  `EngineInterrupted(reason)`. If `clock() >= deadline`, `release()` and raise `RuntimeError` saying
  the job took too long. Then `if host.conn.poll(_POLL_SECONDS): return host.conn.recv()`. On
  `EOFError`/`OSError`: `release()` and raise the private `_HostDied`.
- `_ensure_started() -> HostProcess`: return the live host, else start one and `_receive` its first
  message. `ready`: clear `_unavailable`, return. `unavailable` or `_HostDied`: `release()`, store
  the text in `_unavailable`, set `_retry_at = clock() + _RETRY_START_SECONDS`, log one error,
  raise `EngineUnavailable`. `EngineInterrupted` passes through and does not mark the engine
  unavailable.
- `transcribe(path) -> Transcription`: `_ensure_started()`, send `str(path)`, `_receive`. `done`
  returns the payload; `error` raises `RuntimeError(payload)`; `_HostDied` (also from the send, which
  can raise `OSError`) becomes `RuntimeError("the transcription process stopped unexpectedly")`.
- `hold_reason() -> str | None`: `None` when `_unavailable is None`. Before `_retry_at`: return a
  **constant** text, `"the speech model does not start"` (the loop logs a reason only when it
  changes). At or after it: `_ensure_started()`; success returns `None`; `EngineUnavailable` returns
  the constant; `EngineInterrupted` returns `str(exc)`. This way a broken driver costs one Recording
  one attempt, not every Recording all three.

### Step 4 — `loop.py`: hooks
**Model:** sonnet — full spec below, existing tests as backstop
```python
@dataclass(frozen=True)
class Hooks:
    """What a home PC adds to the loop. The defaults are the server worker's behaviour."""

    #: Asked before every claim. A reason means "do not claim now": a claim spends one of the
    #: recording's attempts, so the PC must be ready first. Keep the texts constant: a change is logged.
    hold: Callable[[], str | None] = lambda: None
    #: Called when there is nothing to do now (empty queue, held, off, refused, unreachable).
    on_empty: Callable[[], None] = lambda: None
    #: None: a refused call ends the program. A number: stay and ask again after this long.
    refused_retry_seconds: float | None = None
```
`run(...)` gains keyword arguments `hooks: Hooks | None = None` (use `Hooks()` when `None`) and
`workdir: Path | None = None`.
- `workdir` given: `shutil.rmtree(workdir, ignore_errors=True)`, then `mkdir(parents=True)`. A worker
  killed mid-job leaves a family recording there; the next start removes it. `None`: `mkdtemp` as now.
- At the top of each pass, before `process_one`: `reason = hooks.hold()`. Log at INFO only when it
  differs from the previous one: `"Not asking for recordings: %s"`, and
  `"Asking for recordings again"` when it clears. With a reason: `hooks.on_empty()`,
  `pause(cfg.idle_seconds)`, `continue`.
- Call `hooks.on_empty()` before the pause in the `TranscriptionOff`, transient-error and
  nothing-waiting branches.
- Non-transient `HTTPStatusError`: re-raise when `refused_retry_seconds is None`. Otherwise
  `log.error(refused_message(exc))`, `on_empty()`, `pause(refused_retry_seconds)`, `continue`.
- New `refused_message(exc: httpx.HTTPStatusError) -> str`: move the two texts from
  `__main__.py::main` here (401, any other status) and use the function in `main`.

`_work`: before `except Exception`, add
```python
    except EngineInterrupted as exc:
        # The claim already spent the attempt. `fail` frees the lease now; dropping the job would
        # keep the recording out of reach until the lease runs out.
        log.info("Stopped %s (%s); it will be offered again", job.attachment_id, exc)
        client.fail(job, f"interrupted: {exc}"[:_REASON_MAX_CHARS])
        return
```
`EngineUnavailable` needs no branch: the general one already reports `fail`. Update the module
docstring's lease paragraph to name the interruption case.

### Step 5 — Tests
**Model:** sonnet — see the table

## Tests
Fixtures: `worker/transcriber/tests/conftest.py`. New: `test_child.py`, `test_lockfile.py`; extend
`test_engine.py`, `test_loop.py`. For `ChildEngine`, inject `start` returning a fake host whose
`conn` plays a script; no sleeping.

| Test | Setup | Expected |
|---|---|---|
| `test_locked_cuda_packages_have_windows_wheels` | `uv.lock` | both have a `win_amd64` wheel |
| `test_cuda_path_is_prepended_once` | call twice with one folder | the folder appears once, first |
| `test_child_transcribes_and_reuses_the_process` | script: ready, done, done | two results, one start |
| `test_child_yields_during_a_job` | `must_yield` returns a reason after ready | `EngineInterrupted`, host killed, `loaded` false |
| `test_child_crash_mid_job_is_a_job_error` | `recv` raises `EOFError` (also `OSError` from `poll`) | `RuntimeError`; the next call starts a new host |
| `test_child_load_failure_holds_claims_then_retries` | unavailable, then ready after 900 s | reason before, `None` after; the start is not retried early |
| `test_child_never_receives_the_token` | capture the args given to the process | `token == ""` |
| `test_real_child_process_round_trip` | `start_host(cfg, target=<module-level fake host>)` | one real spawn answers and is killed |
| `test_run_hold_claims_nothing` | hold: reason, reason, `None` | no request while held; logged once; `on_empty` called |
| `test_run_refused_keeps_running_when_asked` | 401, then 204 with `refused_retry_seconds=3600` | slept 3600, still running |
| `test_run_empties_a_given_workdir` | a leftover file in it | gone before the first claim |
| `test_interrupted_job_reports_fail` | engine raises `EngineInterrupted` | one `/fail`, no `/result`, audio deleted |

All existing tests in `test_loop.py` must pass unchanged: they prove the sidecar's behaviour.

## Verification
- `just check-fast`
- `just smoke-worker` (needs Docker): the sidecar image still builds and transcribes.
- On a PC with an NVIDIA card, install the `engine` and `cuda` extras into a throwaway environment
  outside the checkout and drive `ChildEngine` with `worker/transcriber/smoke/speech.webm`. Expect
  the word "garden", and graphics memory back to its earlier value after `release()`. **Remove every
  `CUDA*` variable and any CUDA toolkit folder from `PATH` for this run**: an installed toolkit hides
  a broken library path.
