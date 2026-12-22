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
    # The same five connection params as scripts/nas-deploy.ps1, resolved the same way
    # (parameter / EVERTOLD_NAS_* env -> repo-root .env -> default; host and user required).
    [string]$NasHost = $env:EVERTOLD_NAS_HOST,
    [string]$Port    = $env:EVERTOLD_NAS_PORT,
    [string]$User    = $env:EVERTOLD_NAS_USER,
    [string]$KeyPath = $(if ($env:EVERTOLD_NAS_KEY)  { $env:EVERTOLD_NAS_KEY }  else { "$HOME\.ssh\nas_ed25519" }),
    [string]$RepoDir = $(if ($env:EVERTOLD_NAS_REPO) { $env:EVERTOLD_NAS_REPO } else { "/volume1/docker/evertold/repo" }),
    # Not part of the "five connection params" above -- these are the docker-privilege
    # params nas-deploy.ps1 also carries, needed here for the same reason (see .DESCRIPTION).
    [string]$DockerBin = $(if ($env:EVERTOLD_NAS_DOCKER) { $env:EVERTOLD_NAS_DOCKER } else { "/usr/local/bin/docker" }),
    [switch]$NoSudo,
    # How long restore waits for the restarted app to answer /api/health. The default budget
    # (24 x 5s = 2 minutes) matches the gate in scripts/nas-update.sh; the env vars exist so a
    # test harness -- or an operator who would rather see the failure now -- can shorten it.
    [int]$HealthAttempts = $(if ($env:EVERTOLD_NAS_HEALTH_ATTEMPTS) { [int]$env:EVERTOLD_NAS_HEALTH_ATTEMPTS } else { 24 }),
    [int]$HealthDelaySeconds = $(if ($env:EVERTOLD_NAS_HEALTH_DELAY) { [int]$env:EVERTOLD_NAS_HEALTH_DELAY } else { 5 })
)
$ErrorActionPreference = "Stop"

if ($Action -ne "enable" -and $Action -ne "list" -and [string]::IsNullOrWhiteSpace($Name)) {
    throw "-Name is required for action '$Action'."
}

# repo root = parent of the scripts/ dir this file lives in
$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "lib\NasConfig.ps1")
$dotenv  = Read-DotenvFile (Join-Path $RepoRoot ".env")
$NasHost = Resolve-NasSetting -Current $NasHost -Key "EVERTOLD_NAS_HOST" -Dotenv $dotenv -Required
$User    = Resolve-NasSetting -Current $User    -Key "EVERTOLD_NAS_USER" -Dotenv $dotenv -Required
$Port    = [int](Resolve-NasSetting -Current $Port -Key "EVERTOLD_NAS_PORT" -Dotenv $dotenv -Default "22")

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
# first, falling back to the repo-root .env (parsed once by lib/NasConfig.ps1).
function Get-LocalDataOverride([string]$Key, [hashtable]$Dotenv) {
    $value = (Get-Item -Path "Env:$Key" -ErrorAction SilentlyContinue).Value
    if (-not $value -and $Dotenv.ContainsKey($Key)) { $value = $Dotenv[$Key] }
    if ($value -and $value.StartsWith('/')) {
        # The repo-root .env carries the CONTAINER's path (EVERTOLD_DATA_DIR=/data, for the
        # NAS deploy) -- meaningless as a Windows dev-box path, so a bare POSIX-absolute
        # value here is treated as "not a local override" rather than producing an unusable
        # local path out of the same file sync-env-to-nas.ps1 ships to the NAS.
        return $null
    }
    return $value
}

$checkpointDirOverride = Get-LocalDataOverride "EVERTOLD_CHECKPOINT_DIR" $dotenv
$dataDirOverride = Get-LocalDataOverride "EVERTOLD_DATA_DIR" $dotenv
if ($checkpointDirOverride) {
    $LocalCheckpoints = $checkpointDirOverride
} elseif ($dataDirOverride) {
    $LocalCheckpoints = Join-Path $dataDirOverride "checkpoints"
} else {
    $LocalCheckpoints = Join-Path $RepoRoot "backend\data\checkpoints"
}

function Invoke-Nas([string]$Cmd) {
    Invoke-NasNative ssh ($sshOpts + @("${User}@${NasHost}", $Cmd))
    if ($LASTEXITCODE -ne 0) {
        throw "Remote command failed (ssh exit $LASTEXITCODE): $Cmd"
    }
}

function Invoke-Ckpt([string]$CkptArgs) {
    # `-u evertold` is required: the app runs as uid 10001 and a root exec would leave
    # root-owned files in /data. Bare `python` is the venv's (the image prepends it to PATH).
    # Every compose command in this file acts on `app` only (exec/stop/start/run), so they
    # deliberately use the ingress-free base + prod pair rather than scripts/prod-compose-args.sh.
    # A one-off `run` gets docker-compose.prod.yml's fail-safe EVERTOLD_TRUSTED_PROXY=off, which
    # is correct for a restore: nothing reaches that container through any ingress.
    try {
        Invoke-Nas "cd $RepoDir && ${sudo}${DockerBin} compose -f docker-compose.yml -f docker-compose.prod.yml exec -T -u evertold app python -m evertold.checkpoint $CkptArgs"
    } catch {
        # A 'No module named evertold.checkpoint' above this line means the running image was
        # built before the checkpoint feature landed -- a stale deployment, not a broken script.
        throw "$_`n`nIf the error above says 'No module named evertold.checkpoint', the NAS is running an image built before the checkpoint feature. Run 'just nas-deploy' and retry."
    }
}

function ConvertTo-ScpPath([string]$Path) {
    # scp derives the remote filename from the source argument's basename, and which
    # OpenSSH build `scp` resolves to decides how that basename is found. Windows OpenSSH
    # (C:\Windows\System32\OpenSSH) splits on '\' as well as '/', but Git for Windows'
    # MSYS build (C:\Program Files\Git\usr\bin) splits on '/' only -- so a backslashed
    # source arrives on the NAS as one file literally named 'C:\Users\...\db.sqlite',
    # with scp still reporting a clean 100% transfer. `just` runs its recipes through Git
    # Bash's sh, which puts Git's usr\bin ahead of System32\OpenSSH on the PATH PowerShell
    # inherits, so the build in play depends on how this script was launched. Handing scp
    # forward slashes makes both builds agree; both accept the drive letter unchanged.
    return $Path.Replace('\', '/')
}

function Invoke-NasCapture([string]$Cmd) {
    # Invoke-Nas's quieter sibling: the caller decides what a non-zero exit means, and
    # nothing is echoed on the way past. The '2>&1' runs in the NAS's own shell, not
    # PowerShell's -- Windows PowerShell 5.1 turns a native command's redirected stderr into
    # NativeCommandError records, which would make a merely-not-ready-yet probe look fatal.
    $out = Invoke-NasNative ssh ($sshOpts + @("${User}@${NasHost}", "$Cmd 2>&1"))
    return [pscustomobject]@{ ExitCode = $LASTEXITCODE; Output = ($out -join "`n") }
}

function Wait-AppHealth([int]$Attempts = $HealthAttempts, [int]$DelaySeconds = $HealthDelaySeconds) {
    # Poll, never probe once. `compose start app` returns when the container process exists,
    # not when uvicorn is listening, and scripts/entrypoint.sh still runs the migration gate
    # before binding the port -- docker-compose.yml allows the app a 30s start_period for
    # exactly that reason, and scripts/nas-update.sh polls this same probe 24 times. A single
    # shot fired the moment `start` returns loses that race every time.
    #
    # 127.0.0.1, not localhost: 'localhost' resolves ::1 first, and when the container has no
    # IPv6 address urllib's create_connection re-raises the *first* address's failure -- so a
    # plain "not listening yet" surfaces as a baffling 'OSError: [Errno 99] Cannot assign
    # requested address' for an address the app was never going to answer on. The compose
    # healthcheck already probes the loopback address literally.
    $probe = "python -c 'import sys, urllib.request; sys.stdout.write(urllib.request.urlopen(sys.argv[1], timeout=5).read().decode())' http://127.0.0.1:8000/api/health"
    $probeCmd = "cd $RepoDir && ${sudo}${DockerBin} compose -f docker-compose.yml -f docker-compose.prod.yml exec -T app $probe"
    $last = "no probe output"
    for ($attempt = 1; $attempt -le $Attempts; $attempt++) {
        $result = Invoke-NasCapture $probeCmd
        if ($result.ExitCode -eq 0) {
            $health = $null
            try {
                $health = $result.Output | ConvertFrom-Json
            } catch {
                $last = "probe replied with unparseable JSON: $($result.Output)"
            }
            # journal_mode/schema_revision live under `database` (HealthReport ->
            # DatabaseHealth in backend/src/evertold/api/health.py). `$null | ConvertFrom-Json`
            # yields $null without throwing, so an empty reply must not read as healthy.
            if ($health -and $health.database) {
                return $health
            }
            if ($health) { $last = "health check returned no database section: $($result.Output)" }
        } else {
            $last = $result.Output
        }
        if ($attempt -lt $Attempts) { Start-Sleep -Seconds $DelaySeconds }
    }
    throw "the app did not answer /api/health within $($Attempts * $DelaySeconds)s. Last probe output:`n$last"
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

        $healthVerified = $false
        try {
            # Runs as root on purpose (no -u): the entrypoint's chown repair is bypassed too, so /data may
            # hold root-owned files an unprivileged restore could not replace; the app's next start
            # re-chowns whatever this writes.
            # --entrypoint '' bypasses scripts/entrypoint.sh (the migration gate + uvicorn):
            # this throwaway container exists only to run one command. --force is correct
            # here -- the confirmation above is the guard, the lock probe is meaningless in a
            # throwaway container, and the pre-restore auto-checkpoint still happens regardless.
            Invoke-Nas "cd $RepoDir && ${sudo}${DockerBin} compose -f docker-compose.yml -f docker-compose.prod.yml run --rm --entrypoint '' app python -m evertold.checkpoint restore $Name --force"
        } finally {
            # Restart in the finally so a failed restore never leaves the family's instance
            # down -- this is the actual fix, not belt-and-braces on top of the lock probe.
            Invoke-Nas "cd $RepoDir && ${sudo}${DockerBin} compose -f docker-compose.yml -f docker-compose.prod.yml start app" | Out-Null

            Write-Host "Waiting for the app to answer /api/health (up to $($HealthAttempts * $HealthDelaySeconds)s)..." -ForegroundColor Cyan
            try {
                $health = Wait-AppHealth
                Write-Host "  journal_mode:    $($health.database.journal_mode)" -ForegroundColor Green
                Write-Host "  schema_revision: $($health.database.schema_revision)" -ForegroundColor Green
                $healthVerified = $true
            } catch {
                Write-Host "[ERR] The app container was restarted but never became healthy: $_" -ForegroundColor Red
            }
        }

        # Outside the finally on purpose: this line is only reached when the restore itself
        # succeeded, because a failed restore has already propagated its own error out of the
        # try/finally. An unverified health check is a failure, not a warning -- the restored
        # state has not been shown to serve, and a restore whose outcome is unconfirmed must
        # not exit 0 (the same fail-closed rule nas-deploy.ps1 applies to deploy-status.json).
        if (-not $healthVerified) {
            Write-Host "[ERR] Restore of '$Name' could not be verified. The container is running; read its log with:" -ForegroundColor Red
            Write-Host "      ssh -p $Port ${User}@${NasHost} 'cd $RepoDir && ${sudo}${DockerBin} compose -f docker-compose.yml -f docker-compose.prod.yml logs --tail 50 app'" -ForegroundColor Red
            exit 1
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

        Invoke-NasNative scp ($scpOpts + @((ConvertTo-ScpPath $localDb), (ConvertTo-ScpPath $localMeta), "${User}@${NasHost}:$RemoteCheckpoints/$Name/"))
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

        Invoke-NasNative scp ($scpOpts + @("${User}@${NasHost}:$RemoteCheckpoints/$Name/db.sqlite", "${User}@${NasHost}:$RemoteCheckpoints/$Name/meta.json", "$(ConvertTo-ScpPath $localDir)/"))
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
