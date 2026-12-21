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
# It also refuses a Tailscale first run (no tailscale-state/ login) with no TAILSCALE_AUTHKEY.
set -euo pipefail

INGRESSES="cloudflare tailscale proxy"

if [ "${1-}" = "--list" ]; then
    printf '%s\n' $INGRESSES
    exit 0
fi

dir="${1-}"
prefix="${dir:+${dir%/}/}"

# The last NAME=value line in .env, quotes/CR/whitespace stripped; empty if absent.
env_file_value() {
    [ -f "${prefix}.env" ] || return 0
    sed -n "s/^$1=//p" "${prefix}.env" | tail -n 1 | tr -d "[:space:]\"'"
}

ingress="${EVERTOLD_INGRESS-}"
if [ -z "$ingress" ]; then
    ingress=$(env_file_value EVERTOLD_INGRESS)
fi
ingress="${ingress:-cloudflare}"

case " $INGRESSES " in
    *" $ingress "*) ;;
    *)
        echo "prod-compose-args: EVERTOLD_INGRESS=$ingress is not one of: $INGRESSES" >&2
        exit 2
        ;;
esac

# A Tailscale first run needs an auth key; later runs reuse the login kept in tailscale-state/.
# Unreadable counts as logged in: tailscaled creates the directory as root, and refusing a
# working stack is worse than letting a keyless first run wait for an interactive login.
if [ "$ingress" = tailscale ]; then
    key="${TAILSCALE_AUTHKEY-}"
    [ -n "$key" ] || key=$(env_file_value TAILSCALE_AUTHKEY)
    state="${prefix}tailscale-state"
    if [ -z "$key" ] && { [ ! -d "$state" ] || { [ -r "$state" ] && [ -z "$(ls -A "$state")" ]; }; }; then
        echo "prod-compose-args: set TAILSCALE_AUTHKEY in .env for the first Tailscale login (docs/ops/DEPLOY.md, step 5)" >&2
        exit 2
    fi
fi

printf -- '-f %sdocker-compose.yml -f %sdocker-compose.prod.yml -f %sdocker-compose.%s.yml\n' \
    "$prefix" "$prefix" "$prefix" "$ingress"
