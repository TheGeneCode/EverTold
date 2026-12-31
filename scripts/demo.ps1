<#
.SYNOPSIS
  Stand up a complete local Evertold demo: fresh database, seeded family, both servers,
  browser signed in.

.DESCRIPTION
  `-NoSeed` starts the servers against whatever is already in the database instead of
  wiping and re-seeding it. That is the way back in after `just ckpt-restore` (or any
  hand-built state you want to keep): a plain run would re-seed over the restored data.
#>
[CmdletBinding()]
param(
    [string]$Persona = "marjorie",
    [int]$Bulk = 0,
    [switch]$NoBrowser,
    [switch]$NoSeed,
    [switch]$Force,
    [switch]$Stop
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$DemoDir  = Join-Path $RepoRoot ".demo"
$Manifest = Join-Path $DemoDir "personas.json"
$PidFile  = Join-Path $DemoDir "pids.json"
# Same value as dev_api_port in the justfile, which says why it is not 8000.
$ApiPort  = 8010
$WebPort  = 5173
$ApiUrl   = "http://localhost:$ApiPort"
$WebUrl   = "http://localhost:$WebPort"

function Stop-DemoServers {
    if (-not (Test-Path $PidFile)) {
        Write-Host "Nothing to stop."
        return
    }
    $pids = Get-Content $PidFile -Raw | ConvertFrom-Json
    foreach ($procId in @($pids.api, $pids.web)) {
        if ($null -eq $procId) { continue }
        try { taskkill /PID $procId /T /F 2>$null } catch { }
    }
    Remove-Item $PidFile -Force
    Write-Host "Demo servers stopped."
}

function Wait-ForUrl([string]$Url, [int]$TimeoutSeconds = 90) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3
            if ($r.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

# A server that cannot get its port fails in its own window (the API) or quietly moves to another
# one (Vite), and either way the browser opens on a demo that does not work. The short wait is for
# sockets of the run we just stopped; anything still there belongs to another program.
function Assert-PortFree([int]$Port, [string]$Server) {
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
        if ($listeners.Count -eq 0) { return }
        Start-Sleep -Milliseconds 250
    }
    $ownerId = $listeners[0].OwningProcess
    $owner = Get-Process -Id $ownerId -ErrorAction SilentlyContinue
    $name = if ($owner) { $owner.ProcessName } else { "another program" }
    Write-Host "Port $Port, which the $Server needs, is in use by $name (process $ownerId)."
    Write-Host "Nothing was started and the database was not touched."
    exit 1
}

if ($Stop) {
    Stop-DemoServers
    return
}

New-Item -ItemType Directory -Force $DemoDir | Out-Null

# Replace any previous run rather than fighting it for its ports.
Stop-DemoServers

# Before seeding: the seed replaces the database, so a run that cannot start must not reach it.
Assert-PortFree $ApiPort "API"
Assert-PortFree $WebPort "web server"

if ($NoSeed) {
    # Resume mode: the database on disk *is* the fixture, so refuse rather than boot the API
    # against a schema-less file — an unmigrated database only shows up later as degraded
    # health, which is a confusing way to learn the state you meant to keep isn't there.
    # The seeder does the check because the file existing proves nothing: the API creates an
    # empty one whenever it starts before a migration.
    Push-Location (Join-Path $RepoRoot "backend")
    try {
        & uv run python -m evertold.demo_seed --check-resumable
        $resumable = $LASTEXITCODE -eq 0
    }
    finally {
        Pop-Location
    }
    if (-not $resumable) { exit 1 }
    if (-not (Test-Path $Manifest)) {
        Write-Host "No persona manifest at $Manifest - run 'just demo' once to create it."
        exit 1
    }
    Write-Host "Resuming with the existing database (no re-seed)."
}
else {
    $seedArgs = @("run", "python", "-m", "evertold.demo_seed", "--json", $Manifest, "--base-url", $WebUrl)
    if ($Force) { $seedArgs += "--force" }
    if ($Bulk -gt 0) { $seedArgs += @("--bulk", "$Bulk") }
    Push-Location (Join-Path $RepoRoot "backend")
    try {
        & uv @seedArgs
        if ($LASTEXITCODE -ne 0) { throw "Seeding failed (exit $LASTEXITCODE)." }
    }
    finally {
        Pop-Location
    }
}

$apiCmd = "cd '$RepoRoot\backend'; " +
          "`$env:EVERTOLD_PUBLIC_BASE_URL='$WebUrl'; " +
          "uv run uvicorn evertold.main:app --reload --port $ApiPort"
$api = Start-Process powershell -PassThru -ArgumentList "-NoExit", "-NoProfile", "-Command", $apiCmd

$webCmd = "cd '$RepoRoot\frontend'; npm run dev"
$web = Start-Process powershell -PassThru -ArgumentList "-NoExit", "-NoProfile", "-Command", $webCmd

@{ api = $api.Id; web = $web.Id } | ConvertTo-Json | Set-Content $PidFile -Encoding utf8

$apiReady = Wait-ForUrl "$ApiUrl/api/health"
if (-not $apiReady) {
    Write-Host "API did not become healthy within the timeout - check its window."
    exit 1
}
$webReady = Wait-ForUrl $WebUrl
if (-not $webReady) {
    Write-Host "Web server did not become healthy within the timeout - check its window."
    exit 1
}

$data = Get-Content $Manifest -Raw | ConvertFrom-Json

if (-not $NoBrowser -and $NoSeed) {
    # Claim links are single-use and the first run already burned them. A resumed database
    # still carries its device sessions, so the browser lands signed in on the app root.
    Start-Process $WebUrl
}
elseif (-not $NoBrowser) {
    if ($Persona -eq "steward") {
        $target = $data.steward.login_url
    } else {
        $match = $data.personas | Where-Object { $_.key -eq $Persona }
        if ($null -eq $match) {
            Write-Warning "No persona '$Persona'. Known: $(($data.personas.key) -join ', ')"
            $target = $WebUrl
        } else {
            $target = $match.claim_url
        }
    }
    Start-Process $target
}

Write-Host ""
Write-Host "Demo environment ready."
Write-Host ""

if ($NoSeed) {
    # Everything below the seeder's report describes the *seeded* fixture, which a resumed
    # database has since moved on from - print only what still holds.
    Write-Host "  Resumed the existing database. Counts and claim links below are from the"
    Write-Host "  last seed and no longer describe this state."
    Write-Host ""
    Write-Host "  Steward login   $($data.steward.login_url)"
    Write-Host "                  `"$($data.steward.display_name)`" / $($data.steward.password)"
    Write-Host ""
    Write-Host "  Signed-in devices survive, so open $WebUrl and you are already in."
    Write-Host ""
    Write-Host "Stop both servers with: just demo-stop"
    return
}

if ($data.counts) {
    $bulkNote = ""
    if ($data.counts.bulk_entries) { $bulkNote = " + $($data.counts.bulk_entries) bulk entries" }
    Write-Host "  Seeded  $($data.counts.entries) entries ($($data.counts.trashed_entries) in the trash, $($data.counts.conflict_copies) conflict copy), $($data.counts.prompts) questions, $($data.counts.life_facts) life facts$bulkNote"
    Write-Host ""
}
Write-Host "  Steward login   $($data.steward.login_url)"
Write-Host "                  `"$($data.steward.display_name)`" / $($data.steward.password)"
Write-Host ""
Write-Host "  Persona          Role       Claim URL"
Write-Host ("  " + ("-" * 72))
foreach ($persona in $data.personas) {
    Write-Host ("  {0,-16} {1,-10} {2}" -f $persona.display_name, $persona.role, $persona.claim_url)
}
Write-Host ""
Write-Host "  Each claim link is single-use; re-run `"just demo`" for fresh ones."
Write-Host "  Open a second persona in a private window - one browser holds one session."
Write-Host ""
Write-Host "Stop both servers with: just demo-stop"
