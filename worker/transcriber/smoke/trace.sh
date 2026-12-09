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
