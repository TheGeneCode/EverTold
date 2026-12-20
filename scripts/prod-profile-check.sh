#!/usr/bin/env bash
# Prod-profile create check: prove the Docker host will actually ACCEPT the container settings
# docker-compose.prod.yml asks for — not merely that the YAML parses.
#
# `docker compose config -q` (just compose-check) validates the file against the Compose schema
# and stops there. It cannot see host-capability failures, because those come from the daemon at
# container-create time: a setting the schema loves is rejected outright if the kernel lacks the
# cgroup feature behind it. That is how `deploy.resources.limits.cpus` shipped and then broke
# every deploy on the NAS — Compose applies it as NanoCPUs, and Synology DSM's kernel has no CFS
# bandwidth control, so "NanoCPUs can not be set" came back from `up -d`, not from any check.
#
# So this creates the real prod containers (created, never started) and tears them down, once per
# ingress overlay (scripts/prod-compose-args.sh --list). The images are stubbed to busybox: what
# is under test is the HostConfig the compose files produce — resources, logging, restart, mounts
# — which comes from the YAML, not from the image. Whether the app itself works is
# scripts/compose-smoke.sh's job.
#
# Requires Docker. Runs in its own compose projects against a scratch directory; it never starts
# a container and never touches the running stack.
set -euo pipefail
cd "$(dirname "$0")/.."

STUB_IMAGE="busybox:1.37"
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/evertold-prodcheck.XXXXXX")"

# Every project this run created, so cleanup can tear each one down.
PROJECTS=()

cleanup() {
    for project in "${PROJECTS[@]+"${PROJECTS[@]}"}"; do
        docker compose -p "$project" -f docker-compose.yml --env-file "$SCRATCH/env" \
            down --remove-orphans >/dev/null 2>&1 || true
    done
    rm -rf "$SCRATCH"
}
trap cleanup EXIT

# The prod profile's required variables, satisfied with throwaway values. Real ones live in .env;
# this check must never depend on a configured host or read the family's tunnel token. Every
# ingress overlay's required secret gets a throwaway value here.
mkdir -p "$SCRATCH/replica"
: > "$SCRATCH/pw"
cat >"$SCRATCH/env" <<ENV
CLOUDFLARE_TUNNEL_TOKEN=prod-profile-check
TAILSCALE_AUTHKEY=prod-profile-check
LITESTREAM_REPLICA_PATH=$SCRATCH/replica
RESTIC_REPOSITORY=$SCRATCH/restic
RESTIC_PASSWORD_FILE=$SCRATCH/pw
ENV

# The app service's `env_file: - .env` is resolved relative to the repo, independently of
# --env-file, so the file has to exist even though nothing here reads its values.
cp -n .env.example .env 2>/dev/null || true

check_ingress() {
    local ingress="$1"
    local project="evertold-prodcheck-$ingress"
    local files=(-f docker-compose.yml -f docker-compose.prod.yml -f "docker-compose.$ingress.yml")

    # Stub every resolved service (the profile-gated transcriber is absent from --services because
    # no profile is active). `!reset null` drops the `build:` sections of the two services that
    # have one, so nothing is compiled for a container that is never started; without it Compose
    # would build the real app and backup images first.
    {
        echo "services:"
        while IFS= read -r svc; do
            [ -n "$svc" ] || continue
            echo "  $svc:"
            echo "    image: $STUB_IMAGE"
            if [ "$svc" = "app" ] || [ "$svc" = "backup" ]; then
                echo "    build: !reset null"
            fi
        done < <(docker compose "${files[@]}" --env-file "$SCRATCH/env" config --services)
    } >"$SCRATCH/stub-$ingress.yml"

    # Host-independent half: a CPU quota must not come back. A dev box whose kernel *does* have
    # CFS would happily create these containers, so the create below cannot catch a reintroduction
    # on its own — see the cpu_shares note in docker-compose.prod.yml.
    local rendered
    rendered=$(docker compose "${files[@]}" --env-file "$SCRATCH/env" config)
    if echo "$rendered" | grep -qE '^\s+cpus:'; then
        echo "PROD-PROFILE FAIL ($ingress overlay): the prod compose files set a CPU quota (cpus:), which Compose applies" >&2
        echo "as NanoCPUs and Synology DSM's kernel rejects. Use cpu_shares weights instead." >&2
        exit 1
    fi

    if ! docker info >/dev/null 2>&1; then
        echo "PROD-PROFILE SKIPPED ($ingress overlay): no reachable Docker daemon. The guard above passed, but only a" >&2
        echo "host with Docker running can prove the daemon accepts these settings — run this on the NAS." >&2
        exit 1
    fi

    docker image inspect "$STUB_IMAGE" >/dev/null 2>&1 || docker pull "$STUB_IMAGE"

    # Host-acceptance half: the daemon either accepts this HostConfig or fails right here, on a
    # throwaway project, instead of half-way through a real deploy.
    PROJECTS+=("$project")
    if ! docker compose -p "$project" "${files[@]}" -f "$SCRATCH/stub-$ingress.yml" \
        --env-file "$SCRATCH/env" create --no-build 2>&1; then
        echo "PROD-PROFILE FAIL ($ingress overlay): this Docker host refused to create the prod containers (see above)." >&2
        echo "A setting in the prod compose files is not supported by this kernel/daemon." >&2
        exit 1
    fi
    echo "prod-profile: $ingress overlay accepted"
}

for ingress in $(bash scripts/prod-compose-args.sh --list); do
    check_ingress "$ingress"
done

echo "PROD-PROFILE OK"
