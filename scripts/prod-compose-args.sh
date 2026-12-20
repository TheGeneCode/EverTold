#!/usr/bin/env bash
# Prints the `-f` arguments for the production stack: the base file, the shared production
# overlay, and the one ingress overlay EVERTOLD_INGRESS names (default: cloudflare).
#
#   docker compose $(bash scripts/prod-compose-args.sh) up -d
#   bash scripts/prod-compose-args.sh /path/to/repo   # absolute -f paths, .env read from there
#   bash scripts/prod-compose-args.sh --list          # every ingress name, one per line
#
# It only prints. Always run it unprivileged, inside the substitution and outside `sudo`: the
# NAS sudoers grant elevates the docker binary alone (docs/ops/UPDATE.md), never a script from
# a git clone.
#
# Precedence mirrors Compose's own: an exported EVERTOLD_INGRESS beats .env, which beats the
# default. .env is read with sed, never sourced — it is not guaranteed to be valid shell.
set -euo pipefail

INGRESSES="cloudflare tailscale proxy"

if [ "${1-}" = "--list" ]; then
    printf '%s\n' $INGRESSES
    exit 0
fi

dir="${1-}"
prefix="${dir:+${dir%/}/}"

ingress="${EVERTOLD_INGRESS-}"
if [ -z "$ingress" ] && [ -f "${prefix}.env" ]; then
    ingress=$(sed -n 's/^EVERTOLD_INGRESS=//p' "${prefix}.env" | tail -n 1 | tr -d "[:space:]\"'")
fi
ingress="${ingress:-cloudflare}"

case " $INGRESSES " in
    *" $ingress "*) ;;
    *)
        echo "prod-compose-args: EVERTOLD_INGRESS=$ingress is not one of: $INGRESSES" >&2
        exit 2
        ;;
esac

printf -- '-f %sdocker-compose.yml -f %sdocker-compose.prod.yml -f %sdocker-compose.%s.yml\n' \
    "$prefix" "$prefix" "$prefix" "$ingress"
