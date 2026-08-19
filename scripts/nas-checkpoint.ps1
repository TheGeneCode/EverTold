<#
.SYNOPSIS
    Save, restore, list, push and pull Evertold test-state checkpoints on the NAS.
.DESCRIPTION
    Checkpoint operations run inside the app container (that is where the package lives);
    checkpoint files are copied from the NAS host's bind-mounted <repo>/data/checkpoints.
    See docs/ops/CHECKPOINTS.md.

    Remote docker commands run under `sudo -n` against an absolute docker path, the same
    as scripts/nas-deploy.ps1 -- DSM's /var/run/docker.sock is root-only and a non-login
    ssh shell has no Container Manager bin dir on PATH, and both constraints apply to every
    remote docker call this script makes, not only a deploy. -NoSudo is the same escape
    hatch nas-deploy.ps1 offers for a host whose ssh account reaches the socket directly.
.EXAMPLE
    .\scripts\nas-checkpoint.ps1 -Action list
.EXAMPLE
    .\scripts\nas-checkpoint.ps1 -Action save -Name beta-2 -Note "after the invite bug repro"
.EXAMPLE
    .\scripts\nas-checkpoint.ps1 -Action pull -Name beta-2
.EXAMPLE
    .\scripts\nas-checkpoint.ps1 -Action restore -Name baseline -Force
        Skip the confirmation prompt (for scripted/unattended use).
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet("list", "save", "restore", "delete", "push", "pull", "enable")]
    [string]$Action,
    [string]$Name,
    [string]$Note,
    [switch]$Overwrite,
    [switch]$Force,
    [switch]$All,
    # The same five connection params as scripts/nas-deploy.ps1, with the same
    # EVERTOLD_NAS_* environment-variable defaults.
    [string]$NasHost = $(if ($env:EVERTOLD_NAS_HOST) { $env:EVERTOLD_NAS_HOST } else { "NAS IP" }),
    [int]$Port       = $(if ($env:EVERTOLD_NAS_PORT) { [int]$env:EVERTOLD_NAS_PORT } else { 221 }),
    [string]$User    = $(if ($env:EVERTOLD_NAS_USER) { $env:EVERTOLD_NAS_USER } else { "Gene" }),
    [string]$KeyPath = $(if ($env:EVERTOLD_NAS_KEY)  { $env:EVERTOLD_NAS_KEY }  else { "$HOME\.ssh\nas_ed25519" }),
    [string]$RepoDir = $(if ($env:EVERTOLD_NAS_REPO) { $env:EVERTOLD_NAS_REPO } else { "/volume1/docker/evertold/repo" }),
    # Not part of the "five connection params" above -- these are the docker-privilege
    # params nas-deploy.ps1 also carries, needed here for the same reason (see .DESCRIPTION).
    [string]$DockerBin = $(if ($env:EVERTOLD_NAS_DOCKER) { $env:EVERTOLD_NAS_DOCKER } else { "/usr/local/bin/docker" }),
    [switch]$NoSudo
)
$ErrorActionPreference = "Stop"

if ($Action -ne "enable" -and $Action -ne "list" -and [string]::IsNullOrWhiteSpace($Name)) {
    throw "-Name is required for action '$Action'."
}

# repo root = parent of the scripts/ dir this file lives in
$RepoRoot = Split-Path -Parent $PSScriptRoot

$authOpts = @()
if (Test-Path $KeyPath) {
    $authOpts += @("-i", $KeyPath, "-o", "IdentitiesOnly=yes")
} else {
    Write-Warning "SSH key not found at $KeyPath. ssh will fall back to password auth."
}
# ssh uses -p (lowercase) for the port; scp uses -P (uppercase). -O forces the legacy SCP
# protocol -- the Synology sshd has the SFTP subsystem (scp's modern default) disabled.
$sshOpts = $authOpts + @("-p", "$Port")
$scpOpts = $authOpts + @("-O", "-P", "$Port")

$useSudo = -not $NoSudo
if ($env:EVERTOLD_NAS_SUDO -eq "0") { $useSudo = $false }
$sudo = if ($useSudo) { "sudo -n " } else { "" }

$RemoteCheckpoints = "$RepoDir/data/checkpoints"

# Local checkpoint dir defaults to backend\data\checkpoints (matching evertold.config's
# data_dir default of "data" relative to the backend cwd), but is overridden by
# EVERTOLD_CHECKPOINT_DIR / EVERTOLD_DATA_DIR when either is set -- in the real environment
# first, falling back to the repo-root .env, matching sync-env-to-nas.ps1's own parser
# (`^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$`, comment lines skipped separately).
function Get-LocalDataOverride([string]$Key, [string]$DotenvPath) {
    $value = (Get-Item -Path "Env:$Key" -ErrorAction SilentlyContinue).Value
    if (-not $value -and (Test-Path $DotenvPath)) {
        foreach ($line in Get-Content $DotenvPath) {
            if ($line -match '^\s*#') { continue }
            if ($line -match '^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$' -and $Matches[1] -eq $Key) {
                $value = $Matches[2].Trim()
            }
        }
    }
    if ($value -and $value.StartsWith('/')) {
        # The repo-root .env carries the CONTAINER's path (EVERTOLD_DATA_DIR=/data, for the
        # NAS deploy) -- meaningless as a Windows dev-box path, so a bare POSIX-absolute
        # value here is treated as "not a local override" rather than producing an unusable
        # local path out of the same file sync-env-to-nas.ps1 ships to the NAS.
        return $null
    }
    return $value
}

$dotenvPath = Join-Path $RepoRoot ".env"
$checkpointDirOverride = Get-LocalDataOverride "EVERTOLD_CHECKPOINT_DIR" $dotenvPath
$dataDirOverride = Get-LocalDataOverride "EVERTOLD_DATA_DIR" $dotenvPath
if ($checkpointDirOverride) {
    $LocalCheckpoints = $checkpointDirOverride
} elseif ($dataDirOverride) {
    $LocalCheckpoints = Join-Path $dataDirOverride "checkpoints"
} else {
    $LocalCheckpoints = Join-Path $RepoRoot "backend\data\checkpoints"
}

function Invoke-Nas([string]$Cmd) {
    & ssh @sshOpts "${User}@${NasHost}" $Cmd
    if ($LASTEXITCODE -ne 0) {
        throw "Remote command failed (ssh exit $LASTEXITCODE): $Cmd"
    }
}

function Invoke-Ckpt([string]$CkptArgs) {
    # `uv run --no-sync` is required: the image installs the project into /app/.venv, so the
    # container's bare /usr/local/bin/python cannot import evertold at all. Same reason
    # scripts/entrypoint.sh starts uvicorn through uv.
    try {
        Invoke-Nas "cd $RepoDir && ${sudo}${DockerBin} compose -f docker-compose.yml -f docker-compose.prod.yml exec -T app uv run --no-sync python -m evertold.checkpoint $CkptArgs"
    } catch {
        # A 'No module named evertold.checkpoint' above this line means the running image was
        # built before the checkpoint feature landed -- a stale deployment, not a broken script.
        throw "$_`n`nIf the error above says 'No module named evertold.checkpoint', the NAS is running an image built before the checkpoint feature. Run 'just nas-deploy' and retry."
    }
}

function Format-RemoteNote([string]$Text) {
    $escaped = $Text -replace "'", "'\''"
    return "'$escaped'"
}

switch ($Action) {
    "list" {
        $listArgs = "list"
        if ($All) { $listArgs += " --all" }
        Invoke-Ckpt $listArgs
    }

    "enable" {
        Write-Host "WARNING: this marks the NAS instance as disposable -- a later restore can overwrite it without --force." -ForegroundColor Red
        Write-Host "Only do this during alpha/beta testing. NEVER once a real family's data is on this instance." -ForegroundColor Red
        if (-not $Force) {
            throw "Re-run with -Force to confirm: .\scripts\nas-checkpoint.ps1 -Action enable -Force"
        }
        Invoke-Ckpt "enable"
    }

    "save" {
        $saveArgs = "save $Name"
        if ($Note) { $saveArgs += " --note $(Format-RemoteNote $Note)" }
        if ($Overwrite) { $saveArgs += " --overwrite" }
        Invoke-Ckpt $saveArgs
    }

    "delete" {
        Invoke-Ckpt "delete $Name"
    }

    "restore" {
        try {
            Invoke-Ckpt "show $Name" | Out-Null
        } catch {
            throw "No checkpoint named '$Name' on the NAS -- refusing to stop the app for a typo. ($_)"
        }

        if (-not $Force) {
            Write-Host "This will STOP the app container on ${NasHost}, restore '$Name', and restart it." -ForegroundColor Yellow
            Write-Host "Anyone using the app during the restore sees an error; an in-flight offline draft can become a conflict copy afterward." -ForegroundColor Yellow
            $confirm = Read-Host "Type the checkpoint name '$Name' to confirm"
            if ($confirm -ne $Name) {
                throw "Confirmation did not match '$Name' -- aborting before touching the NAS."
            }
        }

        Invoke-Nas "cd $RepoDir && ${sudo}${DockerBin} compose -f docker-compose.yml -f docker-compose.prod.yml stop app" | Out-Null

        try {
            # --entrypoint '' bypasses scripts/entrypoint.sh (the migration gate + uvicorn):
            # this throwaway container exists only to run one command. --force is correct
            # here -- the confirmation above is the guard, the lock probe is meaningless in a
            # throwaway container, and the pre-restore auto-checkpoint still happens regardless.
            Invoke-Nas "cd $RepoDir && ${sudo}${DockerBin} compose -f docker-compose.yml -f docker-compose.prod.yml run --rm --entrypoint '' app uv run --no-sync python -m evertold.checkpoint restore $Name --force"
        } finally {
            # Restart in the finally so a failed restore never leaves the family's instance
            # down -- this is the actual fix, not belt-and-braces on top of the lock probe.
            Invoke-Nas "cd $RepoDir && ${sudo}${DockerBin} compose -f docker-compose.yml -f docker-compose.prod.yml start app" | Out-Null

            Write-Host "Checking health..." -ForegroundColor Cyan
            try {
                $healthProbe = "python -c 'import sys, urllib.request; sys.stdout.write(urllib.request.urlopen(sys.argv[1], timeout=5).read().decode())' http://localhost:8000/api/health"
                $healthRaw = Invoke-Nas "cd $RepoDir && ${sudo}${DockerBin} compose -f docker-compose.yml -f docker-compose.prod.yml exec -T app $healthProbe"
                $health = ($healthRaw -join "") | ConvertFrom-Json
                if ($health.database) {
                    Write-Host "  journal_mode:    $($health.database.journal_mode)" -ForegroundColor Green
                    Write-Host "  schema_revision: $($health.database.schema_revision)" -ForegroundColor Green
                } else {
                    Write-Warning "Health check returned no database section: $healthRaw"
                }
            } catch {
                Write-Warning "The app restarted but the health check failed: $_"
            }
        }
    }

    "push" {
        $localDir = Join-Path $LocalCheckpoints $Name
        $localDb = Join-Path $localDir "db.sqlite"
        $localMeta = Join-Path $localDir "meta.json"
        if (-not (Test-Path $localDb) -or -not (Test-Path $localMeta)) {
            throw "No local checkpoint '$Name' at $localDir -- see 'just ckpt-list'."
        }

        $remoteExists = $true
        try {
            Invoke-Nas "test -d '$RemoteCheckpoints/$Name'" | Out-Null
        } catch {
            $remoteExists = $false
        }
        if ($remoteExists -and -not $Overwrite) {
            throw "A checkpoint named '$Name' already exists on the NAS -- pass -Overwrite to replace it."
        }

        Invoke-Nas "mkdir -p '$RemoteCheckpoints/$Name'" | Out-Null

        & scp @scpOpts $localDb $localMeta "${User}@${NasHost}:$RemoteCheckpoints/$Name/"
        if ($LASTEXITCODE -ne 0) {
            throw "scp failed (exit $LASTEXITCODE) while pushing '$Name' to the NAS."
        }

        try {
            Invoke-Ckpt "show $Name" | Out-Null
        } catch {
            throw "Pushed '$Name' but the NAS could not read it back -- the metadata may be corrupt. ($_)"
        }

        $remoteHashLine = Invoke-Nas "sha256sum '$RemoteCheckpoints/$Name/db.sqlite'"
        $remoteHash = (($remoteHashLine -join " ") -split '\s+')[0]
        $localHash = (Get-FileHash -Algorithm SHA256 $localDb).Hash
        if ($remoteHash.ToLowerInvariant() -ne $localHash.ToLowerInvariant()) {
            throw "Digest mismatch after push: local $localHash vs remote $remoteHash -- the transfer may have been truncated."
        }

        $sizeBytes = (Get-Item $localDb).Length
        Write-Host "[ok] push ${Name}: $sizeBytes bytes, digest verified." -ForegroundColor Green
        Write-Host "Next: just ckpt-nas-restore $Name" -ForegroundColor Cyan
    }

    "pull" {
        try {
            Invoke-Ckpt "show $Name" | Out-Null
        } catch {
            throw "No checkpoint named '$Name' on the NAS. ($_)"
        }

        $localDir = Join-Path $LocalCheckpoints $Name
        $existingDb = Join-Path $localDir "db.sqlite"
        if ((Test-Path $localDir) -and (Test-Path $existingDb)) {
            if (-not $Overwrite) {
                throw "Local checkpoint '$Name' already exists at $localDir -- pass -Overwrite to replace it."
            }
            $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
            $replaced = Join-Path $LocalCheckpoints "_replaced-$Name-$stamp"
            Move-Item $localDir $replaced
            Write-Host "Existing local checkpoint moved aside to $replaced" -ForegroundColor Yellow
        }
        # -Force here is directory creation and is safe; never use New-Item -Force on a
        # file (it truncates) -- this only ever targets a directory path.
        New-Item -ItemType Directory -Force $localDir | Out-Null

        & scp @scpOpts "${User}@${NasHost}:$RemoteCheckpoints/$Name/db.sqlite" "${User}@${NasHost}:$RemoteCheckpoints/$Name/meta.json" "$localDir\"
        if ($LASTEXITCODE -ne 0) {
            throw "scp failed (exit $LASTEXITCODE) while pulling '$Name' from the NAS."
        }

        # $LocalCheckpoints may have come from the repo-root .env fallback rather than a real
        # environment variable (Get-LocalDataOverride above) -- that fallback is invisible to
        # a child process unless exported here, so the verification subprocess is pointed at
        # the exact same directory this script just resolved, regardless of its source.
        $env:EVERTOLD_CHECKPOINT_DIR = $LocalCheckpoints
        & uv --directory (Join-Path $RepoRoot "backend") run python -m evertold.checkpoint show $Name
        if ($LASTEXITCODE -ne 0) {
            throw "Local 'checkpoint show $Name' failed after pull -- the metadata may be corrupt."
        }

        $metaJson = Get-Content (Join-Path $localDir "meta.json") -Raw | ConvertFrom-Json
        $localHash = (Get-FileHash -Algorithm SHA256 (Join-Path $localDir "db.sqlite")).Hash
        if ($localHash.ToLowerInvariant() -ne $metaJson.sha256.ToLowerInvariant()) {
            throw "Digest mismatch after pull: downloaded db.sqlite hash $localHash does not match meta.json's recorded sha256 $($metaJson.sha256) -- the transfer may have been truncated."
        }

        $sizeBytes = (Get-Item (Join-Path $localDir "db.sqlite")).Length
        Write-Host "[ok] pull ${Name}: $sizeBytes bytes, digest verified." -ForegroundColor Green
        Write-Host "Next: just ckpt-restore $Name" -ForegroundColor Cyan
    }
}
