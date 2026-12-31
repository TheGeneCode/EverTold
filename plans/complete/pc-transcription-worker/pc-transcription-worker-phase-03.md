# Plan: PC transcription, phase 3: `setup` and `check`

## Notes for future plans (from phase 2)
- `load_config` now refuses a token that is not printable ASCII (the HTTP library would quote the
  character into the log). `setup`'s control-character hint must be checked before it.
- `background.main` lets environment variables override saved settings; `check` should do the same,
  or it reports settings the program does not use.
- A 6 GB GTX 10-series card gets `medium`: `large-v3`, `int8_float32` needs 4500 MiB (measured).

- Full-screen detection saw a program on the primary screen but not on a second one (hand test,
  2026-12-30). Accepted; the user docs (phase 5) should not promise more than the primary screen.

## Phase Context
Phase 3 of 5. Strategy: `plans/pc-transcription-worker/strategy-pc-transcription-worker.md`.
Phase 1 added `ChildEngine` and `WhisperEngine.warm_up()`. Phase 2 added `saved.py` (`home_dir`,
`load_saved`, `save`, `TOKEN_KEY`), `models.py` (`choose_model`, `needed_mib`, `Unfit`), `gate.py`
(`Gate.busy_reason()`), `windows.py` (`read_card`), the `busy_percent` setting and the windowless
program. This phase adds the two console commands a person uses.
Run after `pc-transcription-worker-phase-02.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>`: it resumes from its
checkpoint.

## Context
The background program can only write to a log. A wrong address or token must therefore be caught
while a person is looking. `setup` asks, checks against the server, saves, fetches the model and
proves that the card works. `check` repeats the checks later.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| `AppClient`, `_API` | `worker/transcriber/src/evertold_transcriber/client.py` |
| `load_config`, `_parser`, `_MIN_TOKEN_CHARS` | `worker/transcriber/src/evertold_transcriber/config.py` |
| Settings files | `worker/transcriber/src/evertold_transcriber/saved.py` |
| Status codes and their order (404 off, 429, 401, then 409 for an unknown lease) | `backend/src/evertold/api/transcriber.py::require_transcriber`, `get_job_blob` |
| `GET /api/health` returns `{status, version, database}` | `backend/src/evertold/api/health.py` |
| `FakeApp` | `worker/transcriber/tests/conftest.py` |

## Approach
The connection check asks for the audio of a job that does not exist. The server checks the token
first and then answers 409, so 409 means "token accepted". Nothing is claimed and the protocol does
not change. Rejected: calling `claim` as a test, which would take a real Recording and spend one of
its attempts. The command word is optional, so `evertold-transcriber` alone still runs the worker,
as the container expects.

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — `client.py::AppClient.probe`
**Model:** sonnet — one request, clear mapping
```python
class Probe(enum.Enum):
    ACCEPTED = "accepted"
    OFF = "off"
    REJECTED = "rejected"
    THROTTLED = "throttled"
    NOT_EVERTOLD = "not_evertold"
    UNREACHABLE = "unreachable"
```
`probe(self) -> Probe`: `GET {_API}/jobs/connection-check/blob?lease_id=` + `"0" * 36` (the server
requires 36 characters). 409: `ACCEPTED`. 401: `REJECTED`. 429: `THROTTLED`. 500 and above:
`UNREACHABLE`. 404: `OFF` when `GET /api/health` answers 200 with a JSON object that has a
`database` key, else `NOT_EVERTOLD`. Anything else, redirects included: `NOT_EVERTOLD`.
`httpx.TransportError` anywhere: `UNREACHABLE`. A body that is not JSON must not raise.
Docstring: say why it does not use `claim`.

Module function `probe_server(base_url: str, token: str) -> Probe`: open an `AppClient`, probe, close.
`httpx.InvalidURL` (raised by the constructor) is `UNREACHABLE`.

### Step 2 — `config.py`: the command word
**Model:** sonnet — additive parser change
In `_parser()`:
```python
    p.add_argument(
        "command", nargs="?", choices=("run", "setup", "check"), default="run",
        help="run (default): transcribe; setup: save this PC's settings; check: test them",
    )
    p.add_argument("--if-needed", action="store_true", help="setup: ask only if nothing is saved")
    p.add_argument("--version", action="version", version=version("evertold-transcriber"))
```
Add `parse_args(argv: Sequence[str]) -> argparse.Namespace`; `load_config` uses it and ignores the
new fields. Change the parser epilog to: `The token is never a flag: setup asks for it, or set
EVERTOLD_TRANSCRIBER_TOKEN.`

### Step 3 — `pc_setup.py`: `setup`
**Model:** sonnet — linear flow with injected edges
All user-visible texts are constants at the top of the file: plain, kind, no jargon, each one saying
what to do next.
```python
@dataclass(frozen=True)
class Edges:
    """Everything that touches the outside, so tests can replace it."""
    ask: Callable[[str], str] = input
    ask_secret: Callable[[str], str] = getpass.getpass
    say: Callable[[str], None] = print
    probe: Callable[[str, str], Probe] = probe_server
    detect: Callable[[], tuple[int, set[str]] | None] = detect_card
    fetch_model: Callable[[WorkerConfig], None] = fetch_model
    try_engine: Callable[[WorkerConfig], None] = try_engine
```
- `detect_card()`: `None` when `windows.read_card()` is `None`, `ctranslate2` cannot be imported or
  `ctranslate2.get_cuda_device_count() == 0`. Otherwise total MiB and
  `ctranslate2.get_supported_compute_types("cuda")`.
- `fetch_model(cfg)`: set `HF_HUB_DISABLE_TELEMETRY=1` before the import, then
  `faster_whisper.utils.download_model(cfg.model, cache_dir=cfg.model_dir)`. It resumes and is quick
  when the files are there. It shows no progress, so `setup` says first: about 3 GB, may take a long
  time, nothing will move on the screen.
- `try_engine(cfg)`: `WhisperEngine(cfg).warm_up()` in this process. It ends with the command.

`setup(args, home, edges=Edges()) -> int` (exit code):
1. `home is None`: say that saved settings are for Windows and name the variables to set; return 1.
2. `saved = load_saved(home)`. Damaged settings count as nothing saved here: this command repairs them.
3. If `args.if_needed` and address and token are both saved: go to 6.
4. `detect()` **before** any question, then `choose_model(...)`; `--model` and `--compute-type` win
   over it. A PC that does not fit gets one of three texts, then the shared `ALTERNATIVES` text, and
   the command returns 1:
   - `detect()` is `None`: this needs an NVIDIA graphics card with a current driver.
   - `Unfit.TOO_OLD`: this card is too old for it (GTX 9-series and older). Do not mention memory.
   - `Unfit.TOO_SMALL`: this card has N GB of memory; it takes 4 GB, or 6 GB on a GTX 10-series card.

   `ALTERNATIVES`: your server can do it instead if it has 2 processor cores and 1.5 GB of memory to
   spare. If not, leave it off: people can still record their answers. "Choose where it runs" in
   `docs/ops/TRANSCRIPTION.md` compares the ways.
5. Up to three rounds: ask for the address (Enter keeps the saved or `--url` value), then for the
   token with `ask_secret` (Enter keeps the saved one).
   - A token with a character below 32: some windows turn Ctrl+V into a control character here. Say to
     paste with a right click, and ask again without contacting the server.
   - Validate through `load_config([], values)`; show the `SystemExit` text and ask again.
   - `probe`; `ACCEPTED`: save and go on. Otherwise say the text for that result and ask again.
     `THROTTLED`: stop at once and say to wait an hour.
   - After the third round: return 1. **Nothing is saved unless the server accepted it.**

   Saved values: the previous settings, with `EVERTOLD_TRANSCRIBER_URL`, `WHISPER_MODEL`,
   `WHISPER_DEVICE="cuda"`, `WHISPER_COMPUTE_TYPE` and `WHISPER_MODEL_DIR=str(home / "models")`
   replaced. The model folder makes the engine load with `local_files_only`, so the installed worker
   never contacts the model host.
6. Build `cfg` from the saved settings, `fetch_model`, `try_engine`. A failure in either: say what
   failed with the exception's type and text, suggest `--model medium` for a memory error; return 1.
   Settings stay saved, so running it again continues here.
7. Say that everything works; return 0.

`KeyboardInterrupt` and `EOFError` at a question: say that nothing was changed; return 1.

### Step 4 — `pc_setup.py`: `check`
**Model:** sonnet — reads and reports
`check(home, env, edges=Edges(), card_text: Callable[[WorkerConfig], str] = card_text) -> int`.
Build `cfg` from saved settings plus environment. Print one line each: address; the server's answer
(same texts as `setup`); model, and whether its files are present; the card now. It does not load the
model, so it is safe during a game. Return 0 only when the server accepted the token and the model
files are present. A busy card is not an error.

`card_text(cfg) -> str`: `Gate(needed_mib(...), busy_percent=cfg.busy_percent).busy_reason()`, or
"ready", followed by the numbers behind it from one `read_card()`: the load now and the limit, the
free memory and what a job needs. No numbers when the card cannot be read. These numbers are how a
Steward finds out that the limit does not suit their PC, so for `BUSY` add: if it says this while
nobody uses the PC and no recording is being written down, raise `TRANSCRIBER_BUSY_PERCENT` in
`settings.json` (show the path), then run the install command again.

### Step 5 — `__main__.py`
**Model:** sonnet — dispatch, then the Tests table
`main()`: parse the arguments; `setup` and `check` end with `raise SystemExit(code)`. For `run`, pass
`{**load_saved(home_dir(os.environ)), **os.environ}` to `load_config`, so `evertold-transcriber --once`
works on a PC that is set up. In the container `LOCALAPPDATA` is unset and nothing changes.

## Tests
Fixtures: `worker/transcriber/tests/conftest.py`; give `FakeApp` a `/api/health` answer. New:
`test_probe.py`, `test_pc_setup.py`; extend `test_config.py`.

| Test | Setup | Expected |
|---|---|---|
| `test_probe_maps_every_answer` (parametrized) | 409, 401, 429, 503, 302, 200 HTML, `ConnectError` | the matching `Probe` |
| `test_probe_404_tells_off_from_another_site` | health JSON with `database`; health 404; health HTML | `OFF`, `NOT_EVERTOLD`, `NOT_EVERTOLD` |
| `test_probe_never_claims` | any | no request path ends in `/claim` |
| `test_probe_server_bad_address` | `https://[bad` | `UNREACHABLE` |
| `test_setup_saves_only_after_acceptance` | rejected, then accepted | nothing on disk after round 1; saved after round 2 |
| `test_setup_gives_up_after_three_rounds` | rejected x3 | exit 1, nothing saved, three probes |
| `test_setup_stops_when_throttled` | throttled | one probe, exit 1 |
| `test_setup_control_character_is_not_sent` | token `"\x16"` | right-click hint, no probe |
| `test_setup_unfit_pc_asks_nothing` (parametrized) | `detect` returns `None`; only `float32` with 12 GB; 2 GB | exit 1; `ask` never called; its own text plus `ALTERNATIVES`; the `float32` case does not mention memory |
| `test_setup_if_needed_skips_questions` | saved settings | no questions; model fetched and tried |
| `test_setup_engine_failure_keeps_settings` | `try_engine` raises | exit 1; settings on disk |
| `test_setup_keeps_other_saved_settings` | saved `WHISPER_LANGUAGE`, `TRANSCRIBER_BUSY_PERCENT` | still there |
| `test_token_never_shown` | full run with a rejected round | token in no `say` text |
| `test_check_exit_code` (parametrized) | accepted / rejected / model missing / card busy | 0 / 1 / 1 / 0 |
| `test_card_text_shows_load_and_limit` | load 22, limit 15; then an unreadable card | both numbers and the setting's name; no numbers, no error |
| `test_no_command_still_runs_the_worker` | `parse_args([])`, `parse_args(["--once"])` | `command == "run"` |

## Verification
- `just check-fast`
- `just smoke-worker` (needs Docker): the bare command still starts the worker in the container.
- On a PC with an NVIDIA card, with the worker in a throwaway environment and a local dev server
  that has a token: run `setup` with a wrong address, a wrong token and then the right pair. Each
  wrong one gets its own clear message. Paste the token with a right click and with Ctrl+V. Then
  switch transcription off in the admin screen: `check` says it is off, not that the token is wrong.
