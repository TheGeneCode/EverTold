#!/usr/bin/env bash
# Release phase 6: rewrite the git history into a scratch clone and verify it.
#
#   scripts/publish_rewrite.sh [SCRATCH_DIR]      # run from inside the repo; or `just publish-rewrite`
#
# Inputs:  the untracked .publish-denylist and .publish-mailmap at the repo root
#          (.gitignore covers `.publish-*`).
# Output:  a rewritten clone at <scratch>/evertold (default scratch: ../evertold-publish, a
#          sibling of the repo, so OS temp cleaners leave it alone).
#
# It NEVER pushes and NEVER modifies the source repo: it clones committed HEAD of `main`
# (--no-local, single branch), runs one `git filter-repo` pass inside the clone (mailmap,
# replace-text on blobs and messages, dropped paths), then runs seven checks:
#   no-remote, refs, idents, tree, dropped-paths, privacy-scan, gitleaks.
# The `tree` check (rewritten HEAD^{tree} == source HEAD^{tree}) is the strongest: HEAD already
# scans clean, so no replacement may touch it, and `just check-fast` on the source commit is
# then proof for the rewritten HEAD too.
#
# Output never contains a denylist value or a non-noreply email address: the scanner masks
# values, gitleaks runs with --redact, and the idents check prints a count only.
#
# Exit codes: 0 all checks pass, 1 a check failed, 2 precondition/tool error.
# Next step: plans/complete/public-release/GO-PUBLIC-CHECKLIST.md.
set -euo pipefail

die() { echo "publish-rewrite: ERROR - $*" >&2; exit 2; }
warn() { echo "publish-rewrite: WARNING - $*" >&2; }
# Any unguarded failure (set -e) is a tool error, not a failed check: keep exit 1 for checks.
trap 'echo "publish-rewrite: ERROR - unexpected failure (line $LINENO)" >&2; exit 2' ERR

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SOURCE=$(git rev-parse --show-toplevel 2>/dev/null) || die "run this from inside the evertold repo"
SCRATCH=${1:-"$(dirname "$SOURCE")/evertold-publish"}   # sibling of the repo, survives temp cleaners
MARKER=".evertold-publish-scratch"
# Phase 1 § Dropped from HEAD + F5 cookie jars + the maintainer's private tracking docs
# (gitignored 2026-12-18; FUTURE-IDEAS.md lived at the root early on). A change here is a tree
# change: commit, then re-run.
DROP_PATHS=(ops/nas-canonical/ backend/tests/test_nas_canonical_drift.py backend/cookies.txt jar
  docs/BACKLOG.md docs/ENGINEERING-IMPROVEMENTS.md docs/FUTURE-IDEAS.md FUTURE-IDEAS.md
  docs/archive/)
# (backend/tests/test_docs_structure.py allowlists this file for naming the private docs.)
NOREPLY_RE='^([0-9]+\+)?[A-Za-z0-9._-]+(\[bot\])?@users\.noreply\.github\.com$|^noreply@github\.com$'
scan() { uv run --no-project --python 3.13 python "$SCRIPT_DIR/privacy_scan.py" "$@"; }

# --- Preconditions (nothing is created before these pass) ---------------------------------

git filter-repo --version >/dev/null 2>&1 \
  || die "git filter-repo not found (install: uv tool install git-filter-repo)"
command -v gitleaks >/dev/null 2>&1 \
  || die "gitleaks not found (install: winget install Gitleaks.Gitleaks / brew install gitleaks)"
command -v uv >/dev/null 2>&1 || die "uv not found (https://docs.astral.sh/uv/)"
[ -s "$SOURCE/.publish-denylist" ] \
  || die "missing or empty $SOURCE/.publish-denylist (see GO-PUBLIC-CHECKLIST.md Gate 0 step 4)"
[ -s "$SOURCE/.publish-mailmap" ] \
  || die "missing or empty $SOURCE/.publish-mailmap (see GO-PUBLIC-CHECKLIST.md Gate 0 step 3)"
[ "$(git -C "$SOURCE" rev-parse --abbrev-ref HEAD)" = main ] \
  || die "the source repo must be on main (git switch main)"
if [ -n "$(git -C "$SOURCE" status --porcelain --untracked-files=no)" ]; then
  warn "uncommitted changes are NOT part of the rewrite - it clones committed HEAD"
fi

# --- Scratch directory --------------------------------------------------------------------

# Absolute path first, so a relative SCRATCH_DIR cannot change meaning after a `cd`.
SCRATCH_PARENT=$(dirname "$SCRATCH")
[ -d "$SCRATCH_PARENT" ] || die "scratch parent $SCRATCH_PARENT does not exist"
SCRATCH="$(cd "$SCRATCH_PARENT" && pwd)/$(basename "$SCRATCH")"
# Windows git/python/gitleaks need C:/... paths, not MSYS /c/... ones.
if command -v cygpath >/dev/null 2>&1; then
  SCRATCH=$(cygpath -m "$SCRATCH")
fi
CLONE="$SCRATCH/evertold"

# Containment, checked BEFORE anything is deleted or created, in both directions: a scratch
# inside the source would dirty its working tree; a scratch that contains the source would
# be rm -rf'd with the source in it. Lower-cased, so a case-only difference cannot slip past
# on Windows (on a case-sensitive filesystem that can only cause a false refusal).
lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }
if [ -d "$SCRATCH" ]; then
  scratch_real=$(cd "$SCRATCH" && pwd -P)
else
  scratch_real="$(cd "$SCRATCH_PARENT" && pwd -P)/$(basename "$SCRATCH")"
fi
source_real=$(cd "$SOURCE" && pwd -P)
scratch_key=$(lower "${scratch_real%/}/")
source_key=$(lower "${source_real%/}/")
case "$scratch_key" in
  "$source_key"*) die "scratch $SCRATCH is the source repo or inside it; pick a directory outside" ;;
esac
case "$source_key" in
  "$scratch_key"*) die "scratch $SCRATCH contains the source repo; pick a directory outside" ;;
esac

if [ -e "$SCRATCH" ]; then
  [ -f "$SCRATCH/$MARKER" ] || die "refusing to delete $SCRATCH: not created by publish_rewrite.sh"
  rm -rf "$SCRATCH"
fi
mkdir -p "$SCRATCH"
touch "$SCRATCH/$MARKER"

# --- Pipeline -----------------------------------------------------------------------------

# 1. Record what is being rewritten.
PRE_HEAD=$(git -C "$SOURCE" rev-parse HEAD)
PRE_TREE=$(git -C "$SOURCE" rev-parse 'HEAD^{tree}')
PRE_COUNT=$(git -C "$SOURCE" rev-list --count HEAD)
echo "$PRE_HEAD" > "$SCRATCH/source-head"

# 2. Inputs, from the same parser the scanner uses. The scanner refuses an empty file, and the
#    -s test backs that up: an empty replace file would make the rewrite a silent no-op.
scan --denylist "$SOURCE/.publish-denylist" --emit-replace-text "$SCRATCH/replace.txt" \
  || die "could not build the replace-text file"
[ -s "$SCRATCH/replace.txt" ] || die "replace-text file is empty"
cp "$SOURCE/.publish-mailmap" "$SCRATCH/mailmap"

# 3. Fresh clone. Single-branch drops refs/heads/ci/*, the Dependabot remote-tracking refs and
#    refs/agents/* checkpoint refs.
git clone --quiet --no-local --single-branch --branch main --no-tags "$SOURCE" "$CLONE" \
  || die "git clone of $SOURCE failed"

# 4. Rewrite, with relative paths so no MSYS path conversion is involved. No --force: the fresh
#    --no-local clone passes filter-repo's freshness check, and a failure there means something
#    is wrong. filter-repo removes the `origin` remote itself.
( cd "$CLONE" && git filter-repo --mailmap ../mailmap \
    --replace-text ../replace.txt --replace-message ../replace.txt \
    --invert-paths "${DROP_PATHS[@]/#/--path=}" ) \
  || die "git filter-repo failed"

# 5. Drop the pre-rewrite objects for real.
git -C "$CLONE" reflog expire --expire=now --all || die "reflog expire failed"
git -C "$CLONE" gc --quiet --prune=now || die "git gc failed"

# --- Checks: run all, then decide ---------------------------------------------------------
# Check functions run as `if` conditions, where set -e is OFF: each one must turn every
# failing step into its return status explicitly (`|| return 1`), never rely on errexit.

fail=0
check() { local name=$1; shift; if "$@"; then echo "PASS $name"; else echo "FAIL $name"; fail=1; fi; }

check_no_remote() {
  local remotes
  remotes=$(git -C "$CLONE" remote) || return 1
  [ -z "$remotes" ]
}

check_refs() {
  local refs
  refs=$(git -C "$CLONE" for-each-ref --format='%(refname)') || return 1
  [ "$refs" = refs/heads/main ]
}

check_idents() {
  local ids n
  ids=$(git -C "$CLONE" log --all --format='%ae%n%ce') || return 1
  [ -n "$ids" ] || return 1   # an empty log must not read as "0 non-noreply"
  # grep -c exits 1 on a zero count; `|| true` keeps its "0" output.
  n=$(printf '%s\n' "$ids" | sort -u | grep -Evc "$NOREPLY_RE" || true)
  echo "$n non-noreply identities"   # the count only, never the addresses
  [ "$n" = 0 ]
}

check_tree() {
  local tree
  tree=$(git -C "$CLONE" rev-parse 'HEAD^{tree}') || return 1
  [ "$tree" = "$PRE_TREE" ]
}

check_dropped_paths() {
  local hits
  hits=$(git -C "$CLONE" log --all --format= --name-only -- "${DROP_PATHS[@]}") || return 1
  [ -z "$hits" ]
}

check_privacy_scan() {
  scan --repo "$CLONE" --denylist "$SOURCE/.publish-denylist" --history   # values masked
}

check_gitleaks() {
  local gl_args=()
  if [ -f "$CLONE/.gitleaks.toml" ]; then gl_args=(--config .gitleaks.toml); fi
  ( cd "$CLONE" && gitleaks git ${gl_args[@]+"${gl_args[@]}"} --redact --no-banner . )
}

check no-remote check_no_remote
check refs check_refs
check idents check_idents
check tree check_tree
check dropped-paths check_dropped_paths
check privacy-scan check_privacy_scan
check gitleaks check_gitleaks

# --- Result -------------------------------------------------------------------------------

POST_COUNT=$(git -C "$CLONE" rev-list --count HEAD 2>/dev/null || echo "?")
echo "commits: $PRE_COUNT -> $POST_COUNT (filter-repo prunes commits emptied by dropped paths)"

if [ "$fail" -ne 0 ]; then
  echo "publish-rewrite: FAILED - adjust .publish-denylist / .publish-mailmap and re-run" \
    "(each run starts from a fresh clone); see GO-PUBLIC-CHECKLIST.md Gate 0"
  exit 1
fi

echo "rewritten clone: $CLONE"
echo "source HEAD $PRE_HEAD"
echo "rewritten HEAD $(git -C "$CLONE" rev-parse HEAD)"
echo "Nothing was pushed. Next: plans/complete/public-release/GO-PUBLIC-CHECKLIST.md Gate 1."
exit 0
