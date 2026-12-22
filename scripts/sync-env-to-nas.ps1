<#
.SYNOPSIS
    Copy the local .env to the Evertold checkout on the NAS, and lock it down.

.DESCRIPTION
    Evertold is a single app, so there is no apps/*/.env discovery loop -- just the
    repo-root .env. Warns
    (does not throw) when required NAS-breaking keys are missing or empty, and warns
    loudly if EVERTOLD_PUBLIC_BASE_URL still points at localhost or a LAN address.

    Auth uses the ed25519 key set up for the NAS account, so scp normally runs without
    prompting at all. If the key is missing, ssh falls back to a password prompt.

.EXAMPLE
    .\scripts\sync-env-to-nas.ps1
        Copy .env to the NAS and chmod 600 it.

.EXAMPLE
    .\scripts\sync-env-to-nas.ps1 -DryRun
        Show what would be copied and chmod'd without touching the NAS.
#>
[CmdletBinding()]
param(
    [string]$NasHost = $env:EVERTOLD_NAS_HOST,
    [string]$Port    = $env:EVERTOLD_NAS_PORT,
    [string]$User    = $env:EVERTOLD_NAS_USER,
    [string]$KeyPath = $(if ($env:EVERTOLD_NAS_KEY)  { $env:EVERTOLD_NAS_KEY }  else { "$HOME\.ssh\nas_ed25519" }),
    [string]$RepoDir = $(if ($env:EVERTOLD_NAS_REPO) { $env:EVERTOLD_NAS_REPO } else { "/volume1/docker/evertold/repo" }),
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

# repo root = parent of the scripts/ dir this file lives in
$RepoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot "lib\NasConfig.ps1")
$dotenv  = Read-DotenvFile (Join-Path $RepoRoot ".env")
$NasHost = Resolve-NasSetting -Current $NasHost -Key "EVERTOLD_NAS_HOST" -Dotenv $dotenv -Required
$User    = Resolve-NasSetting -Current $User    -Key "EVERTOLD_NAS_USER" -Dotenv $dotenv -Required
$Port    = [int](Resolve-NasSetting -Current $Port -Key "EVERTOLD_NAS_PORT" -Dotenv $dotenv -Default "22")

if (-not (Get-Command scp -ErrorAction SilentlyContinue)) {
    throw "scp not found on PATH. Install the OpenSSH client (Windows optional feature)."
}
if (-not (Test-Path $KeyPath)) {
    Write-Warning "SSH key not found at $KeyPath. scp will fall back to password auth."
}

$rootEnv = Join-Path $RepoRoot ".env"
if (-not (Test-Path $rootEnv)) {
    throw "No .env found at $rootEnv. Copy .env.example to .env and fill it in first."
}

# Keys whose absence breaks the NAS stack outright, rather than merely degrading a
# feature (e.g. SMTP-less just disables email; a missing tunnel token refuses to start
# cloudflared, and a stale PUBLIC_BASE_URL ships dead claim links to the family).
$requiredKeys = @("CLOUDFLARE_TUNNEL_TOKEN", "EVERTOLD_PUBLIC_BASE_URL", "EVERTOLD_SMTP_HOST")
$values = Read-DotenvFile $rootEnv

# Never print a value below this point -- this file is secrets end to end.
foreach ($key in $requiredKeys) {
    if (-not $values.ContainsKey($key) -or [string]::IsNullOrWhiteSpace($values[$key])) {
        Write-Warning "$key is missing or empty in .env -- the NAS stack will not run correctly without it."
    }
}

# The single most likely deploy mistake, and it fails silently: a claim link built from
# localhost or a LAN address resolves on this machine and nowhere else.
$baseUrl = $values["EVERTOLD_PUBLIC_BASE_URL"]
if ($baseUrl -and ($baseUrl -match "localhost" -or $baseUrl -match "192\.168\.")) {
    Write-Warning "EVERTOLD_PUBLIC_BASE_URL is '$baseUrl' -- on the NAS this must be the tunnel hostname, or every claim link the family receives is dead."
}

$dest = "${User}@${NasHost}:$RepoDir/.env"
if ($DryRun) {
    Write-Host "[dry-run] .env -> $dest" -ForegroundColor Yellow
    Write-Host "[dry-run] would chmod 600 $RepoDir/.env" -ForegroundColor Yellow
    return
}

Write-Host "Syncing .env to $dest" -ForegroundColor Cyan

$authOpts = @()
if (Test-Path $KeyPath) {
    $authOpts += @("-i", $KeyPath, "-o", "IdentitiesOnly=yes")
}
# scp: -O forces the legacy SCP protocol; the Synology sshd has the SFTP subsystem
# (scp's modern default) disabled, which otherwise fails with "subsystem request
# failed on channel 0". Note scp uses -P (uppercase) for the port.
$scpOpts = $authOpts + @("-O", "-P", "$Port")

Invoke-NasNative scp ($scpOpts + @($rootEnv, $dest))
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERR] scp failed (exit $LASTEXITCODE)" -ForegroundColor Red
    exit 1
}
Write-Host "[ok] .env copied" -ForegroundColor Green

# Always tightened: /volume1/docker is world-readable on DSM, and this file holds the
# Cloudflare tunnel token, which is the entire ingress (docs/ops/DEPLOY.md section 4). ssh uses
# -p (lowercase) for the port and does not take -O.
$sshOpts = $authOpts + @("-p", "$Port")
Invoke-NasNative ssh ($sshOpts + @("${User}@${NasHost}", "chmod 600 '$RepoDir/.env'"))
if ($LASTEXITCODE -ne 0) {
    Write-Host "[ERR] chmod 600 failed (ssh exit $LASTEXITCODE)" -ForegroundColor Red
    exit 1
}
Write-Host "[ok] chmod 600 $RepoDir/.env" -ForegroundColor Green
