# Shared by scripts/nas-deploy.ps1, nas-checkpoint.ps1 and sync-env-to-nas.ps1 (dot-sourced).
# One .env parser and one precedence rule for the EVERTOLD_NAS_* connection settings:
#   explicit -Parameter / process env  ->  repo-root .env  ->  -Default  ->  error if -Required.
# The param blocks default each parameter from $env:..., so "explicit or env" arrives as $Current.
# Windows PowerShell 5.1 compatible on purpose: the justfile runs `powershell`, not `pwsh`.

function Read-DotenvFile([string]$Path) {
    $values = @{}
    if (-not (Test-Path -LiteralPath $Path)) { return $values }
    foreach ($line in Get-Content -LiteralPath $Path) {
        if ($line -match '^\s*#') { continue }
        if ($line -match '^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$') {
            $values[$Matches[1]] = $Matches[2].Trim()
        }
    }
    return $values
}

function Resolve-NasSetting {
    param(
        [string]$Current,
        [Parameter(Mandatory)][string]$Key,
        [Parameter(Mandatory)][hashtable]$Dotenv,
        [string]$Default = "",
        [switch]$Required
    )
    if (-not [string]::IsNullOrWhiteSpace($Current)) { return $Current }
    if ($Dotenv.ContainsKey($Key) -and -not [string]::IsNullOrWhiteSpace($Dotenv[$Key])) {
        return $Dotenv[$Key]
    }
    if ($Default) { return $Default }
    if ($Required) {
        throw "$Key is not set. Add it to the repo-root .env (see .env.example) or pass the matching parameter."
    }
    return ""
}

# Runs ssh/scp (or any native tool) without letting its stderr end the script. Windows
# PowerShell 5.1 wraps each stderr line of a native command as an ErrorRecord whenever stderr
# is redirected -- by `2>&1` / `2>$null`, or because whoever started powershell.exe (just,
# pytest) redirected it -- and under the callers' `$ErrorActionPreference = "Stop"` the first
# one is a terminating NativeCommandError. ssh writes routine notices there (OpenSSH 10.1+
# warns about a non-post-quantum key exchange on every connection), so a healthy call died
# before its exit code was read. Callers judge success by $LASTEXITCODE, which this preserves;
# stderr lines are re-emitted as warnings, so `*> $null` still silences them.
# Not an ssh -o option: WarnWeakCrypto is unknown to pre-10.1 clients (fatal "Bad
# configuration option"), and LogLevel=ERROR would hide notices worth seeing.
function Invoke-NasNative {
    param(
        [Parameter(Mandatory)][string]$FilePath,
        [string[]]$ArgumentList = @()
    )
    $ErrorActionPreference = "Continue"
    & $FilePath @ArgumentList 2>&1 | ForEach-Object {
        if ($_ -is [System.Management.Automation.ErrorRecord]) { Write-Warning $_.ToString() }
        else { $_ }
    }
}
