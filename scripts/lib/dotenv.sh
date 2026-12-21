# shellcheck shell=bash
# Sourced, never executed. One reader for .env values in the deploy scripts, so they all
# agree on what a line means. .env is read with sed and never sourced: it is not guaranteed
# to be valid shell, and sourcing would run whatever it contains.
#
#   dotenv_value <file> <NAME>
# Prints the value of the last NAME=... line (the last one wins, as in Compose), with
# quotes, CR and whitespace stripped. Prints nothing when the file or the key is absent.
dotenv_value() {
    [ -f "$1" ] || return 0
    sed -n "s/^$2=//p" "$1" | tail -n 1 | tr -d "[:space:]\"'"
}
