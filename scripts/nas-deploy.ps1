<#
.SYNOPSIS
    Push-button deploy: sync .env, run the NAS updater over ssh, report the real outcome.

.DESCRIPTION
    Composes scripts/sync-env-to-nas.ps1 with an ssh invocation of scripts/nas-update.sh,
    then reads back deploy-status.json and the deployed commit so the terminal shows a
    real outcome rather than a silent exit code. Trusts the status file over the ssh exit
    code: a zero exit with result "failed" still exits 1 here.

    Remote docker commands run under `sudo -n`, and nas-update.sh elevates its own docker
    calls the same way: DSM's /var/run/docker.sock is root-only. See docs/ops/UPDATE.md for
    the one-time sudoers rule, or pass -NoSudo where the ssh account reaches the socket
    directly.

    Connection settings (-NasHost, -Port, -User, -KeyPath, -RepoDir, -DockerBin) resolve
    from the parameter, then EVERTOLD_NAS_* environment variables, then the repo-root .env
    (see scripts/lib/NasConfig.ps1). Host and user are required; the port defaults to 22.
    The NAS host/user/port are never typed or committed.

    Provenance: these scripts began as an adaptation of a sibling project's NAS toolkit. A
    vendored snapshot + drift test (ops/nas-canonical/) was retired in the public-release
    scrub because it only ever produced snapshot refreshes, never a change worth porting,
    and it embedded a private repo's name. If deploy scripts are ever shared across repos
    again, promote them to a shared library rather than vendoring a snapshot.

.EXAMPLE
    .\scripts\nas-deploy.ps1
        Sync .env, deploy the branch the NAS clone has checked out, wait for health,
        report the outcome.

.EXAMPLE
    .\scripts\nas-deploy.ps1 -Force -Logs
        Rebuild even when the deployed commit is unchanged, then tail the stack's logs
        after a successful deploy (Ctrl-C to stop).

.EXAMPLE
    .\scripts\nas-deploy.ps1 -SkipEnv -LogsOnly
        Skip everything except tailing the stack's logs (what `just nas-logs` runs).
#>
[CmdletBinding()]
param(
    [string]$NasHost = $env:EVERTOLD_NAS_HOST,
    [string]$Port    = $env:EVERTOLD_NAS_PORT,
    [string]$User    = $env:EVERTOLD_NAS_USER,
    [string]$KeyPath = $(if ($env:EVERTOLD_NAS_KEY)  { $env:EVERTOLD_NAS_KEY }  else { "$HOME\.ssh\nas_ed25519" }),
    [string]$RepoDir = $(if ($env:EVERTOLD_NAS_REPO) { $env:EVERTOLD_NAS_REPO } else { "/volume1/docker/evertold/repo" }),
    # Absolute path on purpose: `ssh host "cmd"` runs a non-login shell, and DSM does not
    # put Container Manager's bin directory on that PATH -- a bare `docker` is not found.
    # It is also what a sudoers rule can match exactly.
    [string]$DockerBin = $(if ($env:EVERTOLD_NAS_DOCKER) { $env:EVERTOLD_NAS_DOCKER } else { "/usr/local/bin/docker" }),
    [switch]$SkipEnv,      # do not sync .env first
    [switch]$Force,        # rebuild even when the deploy branch is already the deployed commit
    [switch]$Logs,         # tail the stack's logs after a successful deploy
    [switch]$SkipDeploy,   # sync .env and stop (what `just nas-env` runs)
    [switch]$LogsOnly,     # skip sync and update, go straight to the log tail
    [switch]$DryRun,       # forwarded to sync-env-to-nas.ps1; only meaningful with -SkipDeploy
    [switch]$NoSudo,       # run the remote docker/updater commands directly, without `sudo -n`
    # Only the comparison target for the local "HEAD differs" warning. What the NAS deploys
    # is whichever branch its own clone has checked out (scripts/nas-update.sh).
    [string]$Branch = $env:EVERTOLD_NAS_BRANCH
)

if ($SkipDeploy -and $LogsOnly) {
    throw "-SkipDeploy and -LogsOnly are mutually exclusive: one syncs and stops, the other skips straight to the log tail."
}

$ErrorActionPreference = "Stop"

# repo root = parent of the scripts/ dir this file lives in
$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "lib\NasConfig.ps1")
$dotenv  = Read-DotenvFile (Join-Path $RepoRoot ".env")
$NasHost = Resolve-NasSetting -Current $NasHost -Key "EVERTOLD_NAS_HOST" -Dotenv $dotenv -Required
$User    = Resolve-NasSetting -Current $User    -Key "EVERTOLD_NAS_USER" -Dotenv $dotenv -Required
$Port    = [int](Resolve-NasSetting -Current $Port -Key "EVERTOLD_NAS_PORT" -Dotenv $dotenv -Default "22")
$Branch  = Resolve-NasSetting -Current $Branch -Key "EVERTOLD_NAS_BRANCH" -Dotenv $dotenv -Default "main"

$authOpts = @()
if (Test-Path $KeyPath) {
    $authOpts += @("-i", $KeyPath, "-o", "IdentitiesOnly=yes")
} else {
    Write-Warning "SSH key not found at $KeyPath. ssh will fall back to password auth."
}
$sshOpts = $authOpts + @("-p", "$Port")

function Invoke-Nas([string]$Cmd) {
    Invoke-NasNative ssh ($sshOpts + @("${User}@${NasHost}", $Cmd))
}

# DSM's /var/run/docker.sock is `srw-rw---- root root` and DSM ships no `docker` group an
# account could join, so only root can talk to the daemon: without this prefix every
# compose call below dies with "permission denied ... /var/run/docker.sock". nas-update.sh
# elevates its own docker calls the same way, so a single sudoers rule naming the docker
# binary covers both. -NoSudo (or EVERTOLD_NAS_SUDO=0) is the escape hatch for a host whose
# ssh account reaches the socket directly, e.g. a Linux VPS with the user in docker group.
$useSudo = -not $NoSudo
if ($env:EVERTOLD_NAS_SUDO -eq "0") { $useSudo = $false }
$sudo = if ($useSudo) { "sudo -n " } else { "" }

# The -f files come from scripts/prod-compose-args.sh on the server, run by the remote shell as
# the ssh user inside $(...): only the docker binary is under sudo (see the sudoers grant below).
# The backtick keeps `$(` literal for the remote shell; without it PowerShell would evaluate a
# subexpression here, on the Windows side.
$composeCmd = "$sudo$DockerBin compose `$(bash $RepoDir/scripts/prod-compose-args.sh $RepoDir)"
# nas-update.sh's status/stamp/log files live one directory up from the repo checkout
# (e.g. /volume1/docker/evertold/deploy-status.json next to .../evertold/repo). String
# split, not Split-Path -- RepoDir is a NAS Unix path and Split-Path's separator handling
# is unreliable for '/'-only paths on Windows PowerShell.
$NasAppDir = $RepoDir.Substring(0, $RepoDir.LastIndexOf('/'))

# Paste-ready NAS shell block that grants $User `NOPASSWD: <commands>` in
# /etc/sudoers.d/evertold, used by the preflight below and copied verbatim into
# docs/ops/UPDATE.md (a test keeps the two identical).
# - No heredoc: a pasted one whose terminator picked up indentation never closes, and closing
#   it by hand appends the following commands to the sudoers file.
# - No visudo: DSM's sudo build does not ship it. sudo itself re-parses every sudoers file on
#   each run, so `sudo -l -U` is the check -- stronger, too, since it proves the grant is live.
# - One root shell does the backup, append, check and rollback, so a file sudo rejects is
#   restored by a process that is already root, never left for a sudo that can't start.
# - Every line under 80 columns: PowerShell hard-wraps a thrown message at the host's width,
#   which splits a long shell line into two broken commands mid-paste.
# User and commands arrive as arguments rather than being spliced into the body, so the body
# is one constant and never needs quoting for a particular rule. One command per argument,
# joined into the Cmnd_Spec list here: a rule needing two Cmnd_Specs passes 80 columns as a
# single argument, and concatenating `\`-continued quoted fragments instead would break the
# moment the block is pasted indented (the next line's leading whitespace splits the word).
$SudoersGrantBody = @'
sudo sh -c '
f=/etc/sudoers.d/evertold; u="$1"; shift
cmds=""; for c in "$@"; do cmds="${cmds:+$cmds, }$c"; done
rule="$u ALL=(root) NOPASSWD: $cmds"
listed() {
  out=$(sudo -l -U "$u" 2>&1) &&
    ! printf "%s\n" "$out" | grep -qiE "parse error|syntax error" &&
    printf "%s\n" "$out" | grep -qF "NOPASSWD: $cmds"
}
if listed; then echo "[ok] already granted: $rule"; exit 0; fi
bak=$(mktemp) || exit 1
if [ -f "$f" ]; then cp -p "$f" "$bak" || exit 1; fi
printf "%s\n" "$rule" >> "$f"; chmod 440 "$f"
if listed; then echo "[ok] granted: $rule"; rm -f "$bak"; exit 0; fi
printf "%s\n" "$out"; rm -f "$f"
if [ -s "$bak" ] && ! cp -p "$bak" "$f"; then
  echo "[ERR] restore failed; previous file kept at $bak"; exit 1
fi
rm -f "$bak"; echo "[ERR] sudo did not accept the rule; file restored"
exit 1
'@

function Format-SudoersInstall([string[]]$Commands) {
    # One command per continuation line, so no emitted line reaches 80 columns: PowerShell
    # hard-wraps a thrown message at the host's width, and a wrapped shell line pastes as two
    # broken commands.
    $fragments = @(
        for ($i = 0; $i -lt $Commands.Count; $i++) {
            if ($i -lt $Commands.Count - 1) { "'$($Commands[$i])' \" } else { "'$($Commands[$i])'" }
        }
    )
    "$SudoersGrantBody`n' _ \`n'$User' \`n$($fragments -join "`n")"
}

# Checked once, before anything is deployed, because the failure it catches is otherwise
# reported as a compose error deep in update.log -- which reads like a broken build rather
# than a missing permission.
function Assert-NasSudo {
    if (-not $useSudo) { return }
    Invoke-NasNative ssh ($sshOpts + @("${User}@${NasHost}", "sudo -n $DockerBin version --format '{{.Server.Version}}'")) *> $null
    if ($LASTEXITCODE -ne 0) {
        throw @"
Passwordless sudo for docker is not working on $NasHost as '$User' (sudo -n exit $LASTEXITCODE).
DSM's docker socket is root-only, so this deploy path needs one sudoers rule. Paste on the NAS:

$(Format-SudoersInstall @("/usr/local/bin/docker", "/var/packages/ContainerManager/target/usr/bin/docker"))

If this account already has this rule for another project on the same NAS, it already covers
evertold too -- the rule names the docker binary, not a repo. If this account can already
reach /var/run/docker.sock directly, re-run with -NoSudo (or set EVERTOLD_NAS_SUDO=0). See
docs/ops/UPDATE.md, "Optional: helper scripts for a Windows PC".
"@
    }
}

if ($LogsOnly) {
    if ($Force) {
        Write-Warning "-Force has no effect with -LogsOnly -- it only reaches the updater, and -LogsOnly never runs it."
    }
    Assert-NasSudo
    Write-Host "Tailing $NasHost logs (Ctrl-C to stop)..." -ForegroundColor Cyan
    Invoke-Nas "cd $RepoDir && $composeCmd logs -f --tail 100"
    return
}

# The NAS deploys its checked-out branch from origin, never the working tree -- deploying a
# commit that was never pushed (or never promoted) is the second most common mistake after a
# stale PUBLIC_BASE_URL. Warn only; never block, since a deliberate dirty-tree test is a
# valid reason to run this anyway. No origin/$Branch locally skips the comparison.
$localSha = (git rev-parse HEAD).Trim()
$remoteSha = ""
try { $remoteSha = (git rev-parse "origin/$Branch" 2>$null).Trim() } catch { }
if ($remoteSha -and $localSha -ne $remoteSha) {
    Write-Warning "Local HEAD ($($localSha.Substring(0,7))) differs from origin/$Branch ($($remoteSha.Substring(0,7))) -- the NAS deploys origin/$Branch, not your working tree."
}
if (git status --porcelain) {
    Write-Warning "Working tree has uncommitted changes that will NOT be deployed."
}

if (-not $SkipEnv) {
    $envArgs = @{
        NasHost = $NasHost
        Port    = $Port
        User    = $User
        KeyPath = $KeyPath
        RepoDir = $RepoDir
    }
    if ($DryRun) { $envArgs["DryRun"] = $true }
    & (Join-Path $PSScriptRoot "sync-env-to-nas.ps1") @envArgs
    if ($LASTEXITCODE -ne 0) {
        throw "sync-env-to-nas.ps1 failed (exit $LASTEXITCODE) -- aborting before touching the NAS deploy."
    }
}

if ($SkipDeploy) {
    return
}

# -Force is passed through to the updater instead of unlinking the stamp from here: the
# stamp is root-owned whenever the scheduled (root) route wrote it last, so `rm` over ssh
# as this account is not reliably allowed to remove it.
$forceArg = ""
if ($Force) {
    Write-Host "Forcing a rebuild -- the deploy stamp will be ignored." -ForegroundColor Yellow
    $forceArg = " --force"
}

Assert-NasSudo

Write-Host "Running the NAS updater..." -ForegroundColor Cyan
Invoke-Nas "/bin/sh $RepoDir/scripts/nas-update.sh$forceArg 2>&1"
$updateExit = $LASTEXITCODE

# Trust the status file over the exit code: a zero exit with result "failed" must still
# exit 1 here -- never report a green deploy off the exit code alone.
$statusPath = "$NasAppDir/deploy-status.json"
$statusRaw = Invoke-Nas "cat $statusPath 2>/dev/null"
$status = $null
try {
    if ($statusRaw) { $status = $statusRaw | ConvertFrom-Json }
} catch {
    Write-Warning "Could not parse deploy-status.json -- falling back to the ssh exit code ($updateExit)."
}

if ($null -eq $status) {
    # Fail closed even on a zero ssh exit: a healthy-but-stale container answers the
    # health check below just as happily as a freshly-deployed one, so an unreadable
    # status is treated the same as an unconfirmed deploy, not a quiet success.
    Write-Host "[ERR] Deploy status could not be confirmed (ssh exit $updateExit, deploy-status.json unreadable) -- verify manually on the NAS." -ForegroundColor Red
    exit 1
} else {
    # nas-update.sh writes deployed_commit from the PRE-run stamp (the commit that was
    # running before this update) -- it never reassigns that bash var after a successful
    # deploy, only the stamp *file*. target_commit is the commit this run actually
    # fetched and (on "ok"/"noop") is now running, so that is the sha worth showing.
    $shaField = if ($status.target_commit) { $status.target_commit } else { $status.deployed_commit }
    $shortSha = if ($shaField) { $shaField.Substring(0, [Math]::Min(7, $shaField.Length)) } else { "unknown" }
    switch ($status.result) {
        "ok" {
            Write-Host "[ok] Deployed $shortSha" -ForegroundColor Green
        }
        "noop" {
            Write-Host "[=] Already up to date at $shortSha -- nothing rebuilt" -ForegroundColor Cyan
        }
        "failed" {
            Write-Host "[ERR] Deploy failed: $($status.detail)" -ForegroundColor Red
            Write-Host "--- last 40 lines of update.log ---" -ForegroundColor Red
            Invoke-Nas "tail -40 $NasAppDir/update.log"
            exit 1
        }
        default {
            # nas-update.sh only ever writes "ok"/"noop"/"failed" -- an unrecognized value
            # means the contract itself is broken, which is exactly the case the health
            # check below cannot catch (it only proves the container is *alive*). Fail
            # closed rather than let a broken status contract read as a quiet success.
            Write-Host "[ERR] Unrecognized deploy-status.json result '$($status.result)' -- verify manually on the NAS." -ForegroundColor Red
            exit 1
        }
    }
}

Write-Host "Checking health..." -ForegroundColor Cyan
# python, not curl: the app image is Debian slim + uv with nothing apt-installed and has no
# curl, so a curl probe exits 127 "not found" against a perfectly healthy container. urllib is
# what docker-compose.yml's own healthcheck uses, and what nas-update.sh's health gate uses.
# The single quotes are for the *remote* shell -- ssh hands this whole string to bash on the
# NAS -- so the snippet itself must contain none of its own.
# 127.0.0.1, not localhost: 'localhost' resolves ::1 first, and when the container has no
# IPv6 address urllib's create_connection re-raises the *first* address's failure -- turning
# any probe failure into a misleading 'Errno 99 Cannot assign requested address' for an
# address the app never binds. docker-compose.yml's own healthcheck probes the literal
# loopback address for the same reason.
$healthProbe = "python -c 'import sys, urllib.request; sys.stdout.write(urllib.request.urlopen(sys.argv[1], timeout=5).read().decode())' http://127.0.0.1:8000/api/health"
$healthRaw = Invoke-Nas "$composeCmd exec -T app $healthProbe"
try {
    $health = $healthRaw | ConvertFrom-Json
} catch {
    Write-Host "[ERR] Health check did not return parseable JSON: $healthRaw" -ForegroundColor Red
    exit 1
}
# journal_mode/schema_revision live under `database` (HealthReport -> DatabaseHealth in
# backend/src/evertold/api/health.py), not at the top level. Checked rather than interpolated
# blindly: `$null | ConvertFrom-Json` yields $null without throwing, so an empty reply would
# otherwise print two blank lines and exit 0 -- a silent pass for a health check that never ran.
if (-not $health.database) {
    Write-Host "[ERR] Health check returned no database section: $healthRaw" -ForegroundColor Red
    exit 1
}
Write-Host "  journal_mode:    $($health.database.journal_mode)" -ForegroundColor Green
Write-Host "  schema_revision: $($health.database.schema_revision)" -ForegroundColor Green

if ($Logs) {
    Write-Host "Tailing logs (Ctrl-C to stop)..." -ForegroundColor Cyan
    Invoke-Nas "cd $RepoDir && $composeCmd logs -f --tail 100"
}
