<#
.SYNOPSIS
    Install, update, inspect or remove the Evertold Transcriber on a Windows PC with an
    NVIDIA graphics card.
.DESCRIPTION
    Run it without a switch to install. The same command, after a `git pull`, is the update: it
    keeps your saved address, token and settings.

    It works for the signed-in user only and needs no administrator rights. It needs `uv` and
    `git`. Everything it installs is in %LOCALAPPDATA%\evertold-transcriber, apart from the
    Python that uv keeps for itself. A Task Scheduler task named EvertoldTranscriber starts the
    program at every sign-in.

    See docs/ops/TRANSCRIPTION.md.
.PARAMETER Setup
    Install or update, and ask for the address and the token again, even when they are saved.
.PARAMETER Status
    Say whether the Transcriber is installed and running, test its settings, and show the end of
    its log. The exit code is 0 only when it is running and the test passed.
.PARAMETER Uninstall
    Stop the Transcriber and remove its task, program, saved token, model and log. Recordings on
    the server are not touched.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/transcriber-pc.ps1
        Install, or update.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts/transcriber-pc.ps1 -Status
#>
# ASCII only: Windows PowerShell 5.1 misreads UTF-8 without a byte order mark.
[CmdletBinding()]
param([switch]$Setup, [switch]$Status, [switch]$Uninstall)

$ErrorActionPreference = 'Stop'
$Task = 'EvertoldTranscriber'
$StateDir = Join-Path $env:LOCALAPPDATA 'evertold-transcriber'
$EnvDir = Join-Path $StateDir 'env'
$ScriptsDir = Join-Path $EnvDir 'Scripts'
# No extension: PowerShell finds the .exe, and the tests can put a .cmd there.
$Console = Join-Path $ScriptsDir 'evertold-transcriber'
$Windowless = Join-Path $ScriptsDir 'evertold-transcriberw.exe'
$LogFile = Join-Path $StateDir 'logs\worker.log'
$Project = Join-Path (Split-Path -Parent $PSScriptRoot) 'worker\transcriber'

# For commands that may fail. Under 'Stop', 5.1 turns their first stderr line into an exception.
function Invoke-Quiet([scriptblock]$Command) {
    $ErrorActionPreference = 'Continue'
    & $Command *> $null
    return $LASTEXITCODE
}

function Assert-NvidiaDriver {
    # The file the worker itself loads. `setup` judges the card's age and memory later.
    if (Test-Path -LiteralPath (Join-Path $env:SystemRoot 'System32\nvml.dll')) { return }
    throw ('This PC has no NVIDIA graphics card, or its driver is missing or very old. ' +
        'Nothing was downloaded. "Choose where it runs" in docs/ops/TRANSCRIPTION.md lists the ' +
        'other ways.')
}

function Assert-Tool([string]$Name, [string]$WingetId) {
    if (Get-Command $Name -ErrorAction SilentlyContinue) { return }
    throw ("This needs '$Name', which is not on this PC. Install it with: winget install $WingetId " +
        '- then open a new PowerShell window and run this script again.')
}

function Test-Task {
    return (Invoke-Quiet { schtasks.exe /Query /TN $Task }) -eq 0
}

function Get-WorkerProcess {
    Get-Process -ErrorAction SilentlyContinue | Where-Object {
        $_.Path -and $_.Path.StartsWith("$EnvDir\", [StringComparison]::OrdinalIgnoreCase)
    }
}

function Stop-Worker {
    $wasRunning = @(Get-WorkerProcess).Count -gt 0
    if (Test-Task) { $null = Invoke-Quiet { schtasks.exe /End /TN $Task } }
    if (-not $wasRunning) { return }

    for ($i = 0; $i -lt 10 -and @(Get-WorkerProcess).Count -gt 0; $i++) { Start-Sleep -Seconds 1 }
    foreach ($process in @(Get-WorkerProcess)) {
        # It may end by itself between the two lines.
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
    }
    # The model process notices that its parent is gone and ends itself. It runs from uv's Python
    # folder, so its path does not show that it is ours.
    Start-Sleep -Seconds 2
}

function Start-Worker {
    $code = Invoke-Quiet { schtasks.exe /Run /TN $Task }
    if ($code -ne 0) { throw "Task Scheduler could not start the task $Task (exit $code)." }
    for ($i = 0; $i -lt 10; $i++) {
        if (@(Get-WorkerProcess).Count -gt 0) { return }
        Start-Sleep -Seconds 1
    }
    if (@(Get-WorkerProcess).Count -gt 0) { return }
    throw "The Transcriber did not start, or stopped at once. Its log may say why: $LogFile"
}

function Install-Package {
    $oldProjectEnv = $env:UV_PROJECT_ENVIRONMENT
    $oldVirtualEnv = $env:VIRTUAL_ENV
    $ErrorActionPreference = 'Continue'  # uv reports its progress on stderr
    try {
        $env:UV_PROJECT_ENVIRONMENT = $EnvDir
        $env:VIRTUAL_ENV = $null
        # --reinstall-package: without it uv keeps the old code while the version is unchanged.
        # --python: without it uv can pick a version that onnxruntime has no wheel for.
        uv sync --locked --no-dev --no-editable --extra engine --extra cuda `
            --reinstall-package evertold-transcriber --managed-python --python 3.13 `
            --project $Project
        if ($LASTEXITCODE -ne 0) { throw "uv could not install the program (exit $LASTEXITCODE)." }
    }
    finally {
        $env:UV_PROJECT_ENVIRONMENT = $oldProjectEnv
        $env:VIRTUAL_ENV = $oldVirtualEnv
    }
}

function Register-Worker {
    $user = "$env:USERDOMAIN\$env:USERNAME"
    $action = New-ScheduledTaskAction -Execute $Windowless -WorkingDirectory $StateDir
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    # A zero time limit means no limit. Batteries: the task may start on them, because the worker
    # itself waits for mains power; Task Scheduler would not start it again when the plug returns.
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    # -ErrorAction: this command lives in a module, which does not see this script's preference.
    Register-ScheduledTask -TaskName $Task -Action $action -Trigger $trigger -Principal $principal `
        -Settings $settings -Description 'Evertold: writes down voice recordings' -Force `
        -ErrorAction Stop | Out-Null
}

if (@($Setup, $Status, $Uninstall | Where-Object { $_ }).Count -gt 1) {
    throw 'Use only one of -Setup, -Status and -Uninstall.'
}

if ($Uninstall) {
    Stop-Worker
    if (Test-Task) {
        $code = Invoke-Quiet { schtasks.exe /Delete /TN $Task /F }
        if ($code -ne 0) { throw "Task Scheduler could not delete the task $Task (exit $code)." }
    }
    if (Test-Path -LiteralPath $StateDir) { Remove-Item -LiteralPath $StateDir -Recurse -Force }
    Write-Host 'The Transcriber is removed: the program, the saved token, the model and the log are gone.'
    Write-Host 'Recordings on the server are untouched.'
    exit 0
}

if ($Status) {
    $hasTask = Test-Task
    $isRunning = @(Get-WorkerProcess).Count -gt 0
    $checkCode = 1
    Write-Host "Starts at sign-in: $(if ($hasTask) { 'yes' } else { 'no' })"
    Write-Host "Running now: $(if ($isRunning) { 'yes' } else { 'no' })"
    if (Get-Command $Console -ErrorAction SilentlyContinue) {
        $ErrorActionPreference = 'Continue'  # it may warn on stderr
        & $Console check
        $checkCode = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        if (Test-Path -LiteralPath $LogFile) {
            Write-Host "The end of ${LogFile}:"
            Get-Content -LiteralPath $LogFile -Tail 5 -Encoding UTF8 | ForEach-Object { Write-Host "  $_" }
        }
    }
    else { Write-Host 'The program is not installed. Run this script without a switch to install it.' }
    if ($isRunning -and $checkCode -eq 0) { exit 0 }
    exit 1
}

# First, before the tools: nobody should install them for a PC that cannot do this.
Assert-NvidiaDriver
Assert-Tool 'uv' 'astral-sh.uv'
Assert-Tool 'git' 'Git.Git'  # one locked dependency comes from git

$hadTask = Test-Task
$isReady = $false
try {
    Stop-Worker
    Install-Package
    # A missing program does not end the script below, and uv's exit code 0 would still be read.
    if (-not (Get-Command $Console -ErrorAction SilentlyContinue)) {
        throw "uv finished, but the program is not at $Console."
    }
    $setupArgs = @('setup')
    if (-not $Setup) { $setupArgs += '--if-needed' }
    # Not in a function: its questions must reach the console.
    $ErrorActionPreference = 'Continue'  # it may warn on stderr
    & $Console @setupArgs
    $setupCode = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($setupCode -ne 0) { throw "Setup did not finish (exit $setupCode). The reason is above." }
    # Last: a PC that failed its setup gets no background task.
    Register-Worker
    $isReady = $true
}
catch {
    if ($hadTask) { Write-Host 'The update failed. Trying to start the Transcriber again.' }
    else {
        Write-Host ('Nothing was set to run in the background. To remove what was downloaded, run ' +
            'this script with -Uninstall.')
    }
    throw
}
finally {
    # In `finally`, because Ctrl+C skips `catch`: a stopped update must not leave the PC without
    # its worker either.
    if ($hadTask -and -not $isReady) {
        if ((Invoke-Quiet { schtasks.exe /Run /TN $Task }) -ne 0) {
            Write-Host 'It could not be started. Run this script again, or -Status to see more.'
        }
    }
}
Start-Worker

$ErrorActionPreference = 'Continue'
& $Console --version
Write-Host 'The Transcriber is running, and starts by itself every time you sign in.'
Write-Host "Its log: $LogFile"
exit 0
