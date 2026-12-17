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
