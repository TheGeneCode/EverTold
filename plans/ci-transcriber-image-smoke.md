# Plan: CI builds the transcriber image and runs the real engine

Closes #23 in `docs/ENGINEERING-IMPROVEMENTS.md`.

## Context

CI only lints and tests `worker/transcriber` against a fake engine, so three defects that made
transcription impossible on every host reached `main` green: PyAV 19 broke decoding, the image
did not build (no git), and the container exited at start (`uv run` had no cache dir). A fourth,
onnxruntime sending Microsoft telemetry, broke the privacy promise unseen. This adds one
Docker-based check, runnable locally and in CI, that builds the image, transcribes real audio
offline, and fails on any outbound network attempt.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Image under test (`ARG WHISPER_MODEL`, `ENV WHISPER_MODEL_DIR=/models`, `CMD ["evertold-transcriber"]`) | `worker/transcriber/Dockerfile` |
| Config from env | `evertold_transcriber.config.load_config(argv, env) -> WorkerConfig` |
| Real engine | `evertold_transcriber.engine.WhisperEngine(cfg).transcribe(Path) -> Transcription(text, duration_ms)` |
| Pinned action SHAs, concurrency and permissions shape | `.github/workflows/ci.yml` |
| Docker recipe on Git Bash (`MSYS_NO_PATHCONV=1`) | `justfile` recipe `ci-api` |
| "Every workflow step is a `just` recipe" guard | `backend/tests/test_ci_workflow.py` (helpers `_justfile_recipes`, `_invoked_recipes`, `_transitive_deps`, `_recipe_deps`, `WORKFLOW_DIR`) |
| Merge gate that listens only for `CI` today | `.github/workflows/dependabot-auto-merge.yml` |

## Approach

A bash script in `worker/transcriber/smoke/` does the whole check (build with `tiny`, transcribe
two committed clips under `--network none` while tracing network system calls, run the default CMD
with no config). It is exposed as `just smoke-worker`, so CI and the dev box run the identical
thing. A separate workflow gives
native `paths:` filtering; adding a job to `ci.yml` would need a change-detection action.

The separate workflow has one trap: `dependabot-auto-merge.yml` triggers only when `CI`
completes and gives up if any check is still pending. A github-actions bump touching the new
workflow would then stay open forever, so the auto-merge must also trigger on `Worker image`.

No Docker layer cache in CI: the job runs rarely, GitHub evicts caches after 7 idle days, and
caching would move the build out of the `just` recipe.

**Telemetry detection** (spiked 2026-12-09 on onnxruntime 1.32.0, Docker Desktop). A throwaway
image layer adds `strace`; the run uses `--network none --dns 192.0.2.1` (a reserved,
unroutable address), so every lookup attempt is a visible `connect()` and nothing can leave.
With telemetry on: repeated connects to `192.0.2.1:53`. With the kill switch: no network calls
at all. The image's non-root user can run `strace` with no extra capability. The first attempt
comes **12.05 s after process start** (three runs), so a short run passes falsely: the probe
lingers 30 s, and a **positive control** (switch bypassed) must show attempts on every run. If a
future onnxruntime delays or drops its telemetry, the control fails loudly instead of the check
passing silently. Packet capture was rejected (needs a third-party sidecar image), and patching
Python sockets cannot see the native client.

## Implementation Steps

**Model profile:** 0 opus · 6 sonnet · 0 haiku

### Step 1 — Generate and commit the speech fixtures
**Model:** sonnet — one-off command plus a size check

Create `c:\Users\localuser\dev\evertold\worker\transcriber\smoke\` and run in the PowerShell tool
(ffmpeg with `libopus` and `aac` is on this box):

```powershell
Add-Type -AssemblyName System.Speech
$wav = Join-Path $env:TEMP 'evertold-smoke.wav'
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SelectVoice('Microsoft Zira Desktop')
$s.SetOutputToWaveFile($wav)
$s.Speak('My grandmother planted a garden full of yellow roses beside the kitchen window.')
$s.Dispose()
$out = 'c:\Users\localuser\dev\evertold\worker\transcriber\smoke'
ffmpeg -y -i $wav -map_metadata -1 -ac 1 -c:a libopus -b:a 24k "$out\speech.webm"
ffmpeg -y -i $wav -map_metadata -1 -ac 1 -c:a aac -b:a 48k -movflags empty_moov+default_base_moof -frag_duration 1000000 "$out\speech.m4a"
Remove-Item $wav
```

`speech.m4a` is fragmented on purpose, like a browser `MediaRecorder` recording on an iPhone.
Each file should be well under 100 KB.

### Step 2 — In-container smoke script
**Model:** sonnet — small new file, fully specified

New `worker/transcriber/smoke/transcribe_smoke.py` (linted by `just lint-worker`; not collected
by pytest, whose `testpaths` is `tests`):

```python
"""Run inside the built image: transcribe each clip with the real engine (see run.sh).

Prints the transcript, which the worker itself never does: these are committed fixtures.
`--telemetry-control` bypasses the telemetry kill switch, to prove trace.sh can see it.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from evertold_transcriber import engine as engine_module
from evertold_transcriber.config import load_config

_EXPECTED_WORD = "garden"
# onnxruntime 1.32 first tries to phone home ~12 s after process start (measured 2026-12-09).
_LINGER_SECONDS = 30


def main(args: list[str]) -> None:
    clips = [a for a in args if a != "--telemetry-control"]
    if not clips:
        raise SystemExit("usage: transcribe_smoke.py [--telemetry-control] CLIP...")
    if len(clips) != len(args):
        # Only safe with no network (run.sh uses --network none).
        engine_module.disable_vendor_telemetry = lambda: None
        os.environ.pop("ORT_DISABLE_TELEMETRY", None)
    # load_config requires app settings; nothing here contacts the app. The model name and
    # directory come from the image's own ENV, as in production.
    cfg = load_config(
        [],
        {
            **os.environ,
            "EVERTOLD_TRANSCRIBER_URL": "http://localhost:8000",
            "EVERTOLD_TRANSCRIBER_TOKEN": "x" * 32,
        },
    )
    if cfg.model_dir is None:
        raise SystemExit("The image no longer sets WHISPER_MODEL_DIR (baked-in model).")
    engine = engine_module.WhisperEngine(cfg)
    for clip in clips:
        result = engine.transcribe(Path(clip))
        print(f"{clip}: {result.duration_ms} ms: {result.text!r}")
        if not result.duration_ms or _EXPECTED_WORD not in result.text.lower():
            raise SystemExit(f"{clip}: expected a duration and the word {_EXPECTED_WORD!r}.")
    # The real worker is long-running; stay alive past the first telemetry upload.
    time.sleep(_LINGER_SECONDS)


if __name__ == "__main__":
    main(sys.argv[1:])
```

### Step 3 — Trace script, host script, recipe, build-context ignore
**Model:** sonnet — shell with Windows/Linux path handling already specified

New `worker/transcriber/smoke/trace.sh` (runs inside the container; LF endings):

```sh
#!/bin/sh
# usage: trace.sh clean|control CLIP...
# Transcribes under strace. `clean` must make no network attempt; `control` runs with telemetry
# on and must make one, which proves that `clean` is able to fail.
set -eu
mode="$1"
shift
flag=""
[ "$mode" = control ] && flag="--telemetry-control"

# $flag is unquoted so that an empty value adds no argument.
strace -f -qq -e trace=connect,sendto,sendmsg,sendmmsg -e signal=none -o /tmp/net.trace \
    python /smoke/transcribe_smoke.py $flag "$@"

# IP traffic only (not unix or netlink sockets), loopback excluded.
outbound="$(grep -E 'sa_family=AF_INET6?,' /tmp/net.trace |
    grep -vE 'inet_addr\("127\.|"::1"' || true)"

if [ "$mode" = control ]; then
    if [ -z "$outbound" ]; then
        echo "smoke: telemetry on, yet no network attempt seen: the check can no longer fail." >&2
        echo "smoke: see whether onnxruntime changed or dropped its telemetry." >&2
        exit 1
    fi
    echo "smoke: control saw telemetry attempts, as expected"
elif [ -n "$outbound" ]; then
    echo "smoke: the worker tried to reach the network:" >&2
    printf '%s\n' "$outbound" >&2
    exit 1
fi
```

New `worker/transcriber/smoke/run.sh` (LF endings; `.gitattributes` already forces them for
`*.sh`):

```bash
#!/usr/bin/env bash
# Build the transcriber image and prove it works with no network. Needs Docker.
# CI: .github/workflows/worker-image.yml. Local: `just smoke-worker`.
set -euo pipefail

# `pwd -W` gives Docker Desktop a C:/ path under Git Bash; Linux bash rejects the flag.
here="$(cd "$(dirname "$0")" && { pwd -W 2>/dev/null || pwd; })"
export MSYS_NO_PATHCONV=1
image="evertold-transcriber:smoke"

# `tiny` (~75 MB) instead of the shipped `small`: same code path, a fraction of the download.
docker build --build-arg WHISPER_MODEL=tiny -t "$image" "$here/.."

# The shipped image plus strace, for the network trace. Never deployed.
printf 'FROM %s\nUSER root\nRUN apt-get update && apt-get install -y --no-install-recommends strace\nUSER evertold\n' \
    "$image" | docker build -t "$image-trace" -

# 192.0.2.1 is reserved and unroutable: a lookup shows in the trace and nothing can leave.
offline=(--rm --network none --dns 192.0.2.1 -v "$here:/smoke:ro")

# webm/opus is what Chrome and Android record, mp4/aac what iPhones record.
# ORT_DISABLE_TELEMETRY=0: the worker's own code must override a stray setting.
docker run "${offline[@]}" -e ORT_DISABLE_TELEMETRY=0 "$image-trace" \
    sh /smoke/trace.sh clean /smoke/speech.webm /smoke/speech.m4a
docker run "${offline[@]}" "$image-trace" sh /smoke/trace.sh control /smoke/speech.webm

# The default CMD must get as far as reading config, and fail only because there is none.
rc=0
out="$(timeout 60 docker run --rm --network none "$image" 2>&1)" || rc=$?
printf '%s\n' "$out"
if [ "$rc" -ne 1 ] || [[ "$out" != *"Set EVERTOLD_TRANSCRIBER_URL"* ]]; then
    echo "smoke: default CMD exited $rc without the missing-config message" >&2
    exit 1
fi
echo "smoke: transcriber image OK"
```

`justfile`: directly after the `lint-worker` recipe add

```
# The real image and engine: builds with the `tiny` model, transcribes the committed clips with
# no network, fails on any outbound attempt (telemetry), checks the default CMD. Needs Docker, so it is in no `check*` tier; CI runs it when
# worker/transcriber changes (.github/workflows/worker-image.yml).
smoke-worker:
    bash worker/transcriber/smoke/run.sh
```

`worker/transcriber/.dockerignore`: add `smoke` (the image never needs the fixtures).

### Step 4 — Workflow and auto-merge trigger
**Model:** sonnet — copies the shape of `ci.yml`

New `.github/workflows/worker-image.yml`:

```yaml
name: Worker image

# The only job that builds worker/transcriber and runs the real engine; ci.yml tests it with a
# fake one, which stayed green through three bugs that stopped transcription working anywhere
# and one that sent telemetry to Microsoft.
# Path-filtered, so Dependabot PRs touching the worker are covered and nothing else pays for it.
#
# This name is listed in dependabot-auto-merge.yml `workflows:`; rename both together.
on:
  push:
    branches: [main]
    paths:
      - 'worker/transcriber/**'
      - '.github/workflows/worker-image.yml'
  pull_request:
    paths:
      - 'worker/transcriber/**'
      - '.github/workflows/worker-image.yml'
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true

jobs:
  smoke:
    name: Worker image (build + transcribe)
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1

      - uses: extractions/setup-just@53165ef7e734c5c07cb06b3c8e7b647c5aa16db3 # v4

      - name: Build the image and transcribe offline
        run: just smoke-worker
```

`.github/workflows/dependabot-auto-merge.yml`:
- `workflows: [CI]` becomes `workflows: [CI, Worker image]`.
- Replace the comment line "`workflows:` must match the CI workflow's `name:`." with:
  "`workflows:` must name every workflow that runs on pull_request: the merge gives up while any
  check is pending, so the last one to finish has to trigger it again."

No other change there: the job already requires every check on the head to be green, and a
second trigger after the merge finds no open PR.

### Step 5 — Guard tests
**Model:** sonnet — follows the existing text-parsing tests

Add the three tests in the table below to `backend/tests/test_ci_workflow.py`, next to
`test_ci_workflow_runs_the_local_gate`. Same style: `re` only, no YAML parser.

### Step 6 — Docs and backlog
**Model:** sonnet — short prose edits

- `README.md`: in the command table add a `just smoke-worker` row (builds the transcriber image
  and transcribes real audio offline; needs Docker). Under "### Continuous integration" add a
  `worker-image.yml` row (push to `main` / PR touching `worker/transcriber/**` or the workflow;
  manual dispatch; `just smoke-worker`) and change "Two workflows, both in" to "The main
  workflows, in".
- `docs/ops/TRANSCRIPTION.md`: add `## Checking the image` before `## The worker protocol`: run
  `just smoke-worker` after changing the worker, its Dockerfile or its lockfile; what it proves
  (including no outbound network attempt, backing the Privacy stance section); CI does the same.
- `docs/archive/ENGINEERING-IMPROVEMENTS-2026.md`: move section 23 to the top of the list, add
  ` — DONE (<today>)` to the heading and a `Shipped:` line naming `just smoke-worker` and
  `worker-image.yml`.
- `docs/ENGINEERING-IMPROVEMENTS.md`: remove section 23 (this file has uncommitted edits: touch
  only what is listed here), set "Next item number: 26", and add under Open:

  ```
  ### 25. Dependabot does not version-update the transcriber worker

  Found: <today>

  - Why it matters: worker dependencies and its base image only move by hand (or by a security
    update, if enabled), so they drift from the app's, and #23's image check rarely fires.
  - Evidence: `.github/dependabot.yml` has `uv` for `/backend` only and `docker` for `/` and
    `/ops` only. `worker/transcriber/Dockerfile` says "Same pinned base" as the app's.
  - Fix: add a `uv` entry (lockfile-only, same cooldown and grouping as `/backend`) and add
    `/worker/transcriber` to the `docker` directories.
  - Effort: S.
  ```

## Tests

All in `backend/tests/test_ci_workflow.py` (no fixtures; they read the repo files).

| Test name | Setup | Expected |
|---|---|---|
| `test_worker_image_workflow_runs_the_smoke_recipe_on_worker_changes` | read `worker-image.yml` | `_invoked_recipes` equals `{"smoke-worker"}`; `- 'worker/transcriber/**'` and `- '.github/workflows/worker-image.yml'` each appear exactly twice (push and pull_request) |
| `test_dependabot_auto_merge_waits_on_every_pull_request_workflow` | for each workflow matching `^  pull_request:` (MULTILINE), take its top-level `^name:` | the set is a subset of the names in auto-merge's `workflows: [...]`, and includes both `CI` and `Worker image` (so an empty scan cannot pass) |
| `test_no_check_tier_requires_docker_for_the_worker` | `_recipe_deps()` | `smoke-worker` is a recipe and is not in `_transitive_deps` of `check-fast` or `check-full` |

## Verification

- `just check-fast`
- `just smoke-worker` (Docker Desktop must be running; the first build downloads the engine
  wheels, so run it in the background if it nears 600 s). Expect two transcript lines containing
  "garden", the control's line and its "saw telemetry attempts" message, the missing-config
  message, then `smoke: transcriber image OK`, exit 0.
- Prove the telemetry check catches the original bug: temporarily remove the
  `disable_vendor_telemetry()` call in `WhisperEngine.__init__`, rerun, expect "the worker tried
  to reach the network" with connects to `192.0.2.1`; restore.
- Prove it can fail: temporarily set `_EXPECTED_WORD` to a word not in the sentence, rerun,
  expect a non-zero exit, restore.
- Prove it catches the original PyAV bug if cheap: temporarily change the `av` cap in
  `worker/transcriber/pyproject.toml` to `av>=19`, re-lock, rerun, expect the `metadata_errors`
  TypeError; restore `pyproject.toml` and `uv.lock` with git. Skip, and say so, if the 7-day
  cooldown or the resolver refuses.
- `test-api-ops` is not needed: nothing under `scripts/`, `ops/`, compose or deploy config changes.
- After the push (human): the `Worker image` run on GitHub is green; note its duration.
