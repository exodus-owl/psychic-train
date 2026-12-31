# Fetches the newest backup of the home server to this PC and checks it (plan S3, P15).
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy\pc\fetch-backup.ps1 -Server <name of the server>
#   ... -Register     makes the task that does it every day at 12:30, or as soon as the PC is on after that
param([Parameter(Mandatory = $true)][string]$Server, [string]$Folder = "D:\mysite-backups", [switch]$Register)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if ($Register) {
    $arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Server $Server -Folder `"$Folder`""
    Register-ScheduledTask -TaskName "mysite-fetch-backup" -Force `
        -Action (New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arguments -WorkingDirectory $repo) `
        -Trigger (New-ScheduledTaskTrigger -Daily -At "12:30") `
        -Settings (New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3)) | Out-Null
    Write-Host "The task mysite-fetch-backup runs every day at 12:30."
    exit 0
}
New-Item -ItemType Directory -Force $Folder | Out-Null
$log = Join-Path $Folder "fetch.log"
"$(Get-Date -Format s) start" | Out-File $log -Append -Encoding utf8
$ErrorActionPreference = "Continue"                                  # what a program says on its error line is no fault of this script
& (Join-Path $repo "api\.venv\Scripts\python.exe") (Join-Path $repo "api\scripts\backup_fetch.py") $Folder "mysite-fetch@$Server" 2>&1 |
    ForEach-Object { "$_" } | Tee-Object -Variable said | Out-File $log -Append -Encoding utf8
$code = $LASTEXITCODE
$said
exit $code
