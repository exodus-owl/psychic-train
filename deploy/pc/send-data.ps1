# Copies all data of this PC to the home server (plan S5, P8). Nothing on the PC changes.
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy\pc\send-data.ps1 -Server <you>@<name of the server>
# Broken off? The same command again with -Set <the folder it named>: only what is not there yet goes over.
param(
    [Parameter(Mandatory = $true)][string]$Server,
    [string]$Data = (Join-Path $env:LOCALAPPDATA "my_site\data"),
    [string]$Folder = "D:\mysite-sets",
    [string]$Set = ""
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$python = Join-Path $repo "api\.venv\Scripts\python.exe"
function Step([string]$What, [string[]]$Arguments) {
    Write-Host "`n== $What" -ForegroundColor Cyan
    & $python @Arguments
    if ($LASTEXITCODE -ne 0) { Write-Host "Stopped at: $What" -ForegroundColor Red; exit 1 }
}
if (-not $Set) {
    $Set = Join-Path $Folder ("set-" + (Get-Date -Format "yyyyMMdd-HHmm"))
    # The site reads a list in the data folder when it stands there; only the others are named here
    $lists = foreach ($n in "watchlist", "equities", "layout", "chart_markers") {
        if (-not (Test-Path (Join-Path $Data "$n.json"))) { "--list"; "$n.json=" + (Join-Path $repo "api\data\$n.json") }
    }
    Step "Copying the data to $Set" (@("$repo\api\scripts\data_set.py", "make", $Set, "--source", $Data) + $lists)
    Step "The CoinGecko files get the lock of the server" @("$repo\api\scripts\pair_trading_store_convert.py", $Set)
}
Step "Sending $Set to $Server" @("$repo\api\scripts\data_send.py", "send", $Set, $Server)
