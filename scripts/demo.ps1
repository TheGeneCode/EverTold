<#
.SYNOPSIS
  Stand up a complete local Evertold demo: fresh database, seeded family, both servers,
  browser signed in.
#>
[CmdletBinding()]
param(
    [string]$Persona = "marjorie",
    [int]$Bulk = 0,
    [switch]$NoBrowser,
    [switch]$Force,
    [switch]$Stop
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$DemoDir  = Join-Path $RepoRoot ".demo"
$Manifest = Join-Path $DemoDir "personas.json"
$PidFile  = Join-Path $DemoDir "pids.json"
$ApiUrl   = "http://localhost:8000"
$WebUrl   = "http://localhost:5173"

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

if ($Stop) {
    Stop-DemoServers
    return
}

New-Item -ItemType Directory -Force $DemoDir | Out-Null

# Replace any previous run rather than fighting it for port 8000.
Stop-DemoServers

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

$apiCmd = "cd '$RepoRoot\backend'; " +
          "`$env:EVERTOLD_PUBLIC_BASE_URL='$WebUrl'; " +
          "uv run uvicorn evertold.main:app --reload --port 8000"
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

if (-not $NoBrowser) {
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
