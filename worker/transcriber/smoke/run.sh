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
