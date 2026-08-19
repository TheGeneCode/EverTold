<#
.SYNOPSIS
    Push-button deploy: sync .env, run the NAS updater over ssh, report the real outcome.

.DESCRIPTION
    Composes scripts/sync-env-to-nas.ps1 with an ssh invocation of scripts/nas-update.sh,
    then reads back deploy-status.json and the deployed commit so the terminal shows a
    real outcome rather than a silent exit code. Trusts the status file over the ssh exit
    code: a zero exit with result "failed" still exits 1 here.

    Connection settings (-NasHost, -Port, -User, -KeyPath, -RepoDir) default from
    EVERTOLD_NAS_* environment variables, or from the same hardcoded fallbacks as
    sync-env-to-nas.ps1, so the NAS host/port/key never has to be typed or committed.

.EXAMPLE
    .\scripts\nas-deploy.ps1
        Sync .env, deploy origin/main, wait for health, report the outcome.

.EXAMPLE
    .\scripts\nas-deploy.ps1 -Force -Logs
        Clear the deploy stamp so the updater always rebuilds, then tail the stack's logs
        after a successful deploy (Ctrl-C to stop).

.EXAMPLE
    .\scripts\nas-deploy.ps1 -SkipEnv -LogsOnly
        Skip everything except tailing the stack's logs (what `just nas-logs` runs).
#>
[CmdletBinding()]
param(
    [string]$NasHost = $(if ($env:EVERTOLD_NAS_HOST) { $env:EVERTOLD_NAS_HOST } else { "NAS IP" }),
    [int]$Port       = $(if ($env:EVERTOLD_NAS_PORT) { [int]$env:EVERTOLD_NAS_PORT } else { 221 }),
    [string]$User    = $(if ($env:EVERTOLD_NAS_USER) { $env:EVERTOLD_NAS_USER } else { "Gene" }),
    [string]$KeyPath = $(if ($env:EVERTOLD_NAS_KEY)  { $env:EVERTOLD_NAS_KEY }  else { "$HOME\.ssh\nas_ed25519" }),
    [string]$RepoDir = $(if ($env:EVERTOLD_NAS_REPO) { $env:EVERTOLD_NAS_REPO } else { "/volume1/docker/evertold/repo" }),
    [switch]$SkipEnv,      # do not sync .env first
    [switch]$Force,        # clear the deploy stamp so the updater always rebuilds
    [switch]$Logs,         # tail the stack's logs after a successful deploy
    [switch]$SkipDeploy,   # sync .env and stop (what `just nas-env` runs)
    [switch]$LogsOnly,     # skip sync and update, go straight to the log tail
    [switch]$DryRun,       # forwarded to sync-env-to-nas.ps1; only meaningful with -SkipDeploy
    [string]$Branch = "main"
)

if ($SkipDeploy -and $LogsOnly) {
    throw "-SkipDeploy and -LogsOnly are mutually exclusive: one syncs and stops, the other skips straight to the log tail."
}

$ErrorActionPreference = "Stop"

$authOpts = @()
if (Test-Path $KeyPath) {
    $authOpts += @("-i", $KeyPath, "-o", "IdentitiesOnly=yes")
} else {
    Write-Warning "SSH key not found at $KeyPath. ssh will fall back to password auth."
}
$sshOpts = $authOpts + @("-p", "$Port")

function Invoke-Nas([string]$Cmd) {
    & ssh @sshOpts "${User}@${NasHost}" $Cmd
}

$composeCmd = "docker compose -f $RepoDir/docker-compose.yml -f $RepoDir/docker-compose.prod.yml"
# nas-update.sh's status/stamp/log files live one directory up from the repo checkout
# (e.g. /volume1/docker/evertold/deploy-status.json next to .../evertold/repo). String
# split, not Split-Path -- RepoDir is a NAS Unix path and Split-Path's separator handling
# is unreliable for '/'-only paths on Windows PowerShell.
$NasAppDir = $RepoDir.Substring(0, $RepoDir.LastIndexOf('/'))

if ($LogsOnly) {
    if ($Force) {
        Write-Warning "-Force has no effect with -LogsOnly -- it only clears the deploy stamp, and -LogsOnly never runs the updater."
    }
    Write-Host "Tailing $NasHost logs (Ctrl-C to stop)..." -ForegroundColor Cyan
    Invoke-Nas "cd $RepoDir && $composeCmd logs -f --tail 100"
    return
}

# The NAS deploys origin/$Branch, never the working tree -- deploying a commit that was
# never pushed is the second most common mistake after a stale PUBLIC_BASE_URL. Warn only;
# never block, since a deliberate dirty-tree test is a valid reason to run this anyway.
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

if ($Force) {
    Write-Host "Clearing deploy stamp -- next run always rebuilds." -ForegroundColor Yellow
    Invoke-Nas "rm -f $NasAppDir/.deployed_commit" | Out-Null
}

Write-Host "Running the NAS updater..." -ForegroundColor Cyan
Invoke-Nas "sh $RepoDir/scripts/nas-update.sh 2>&1"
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
$healthRaw = Invoke-Nas "$composeCmd exec -T app curl -fsS --max-time 5 http://localhost:8000/api/health"
try {
    $health = $healthRaw | ConvertFrom-Json
    Write-Host "  journal_mode:    $($health.journal_mode)" -ForegroundColor Green
    Write-Host "  schema_revision: $($health.schema_revision)" -ForegroundColor Green
} catch {
    Write-Host "[ERR] Health check did not return parseable JSON: $healthRaw" -ForegroundColor Red
    exit 1
}

if ($Logs) {
    Write-Host "Tailing logs (Ctrl-C to stop)..." -ForegroundColor Cyan
    Invoke-Nas "cd $RepoDir && $composeCmd logs -f --tail 100"
}
