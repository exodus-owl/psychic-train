# Start the research worker: heavy calculations in a process of their own, at low priority, so that the site stays fast.
# Run by the mysite-research-worker task (deploy\register-research-worker-task.ps1).
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy\start-research-worker.ps1 [-DryRun]
#
# Exports the same data/cache roots as start-api.ps1 and runs the worker with --frozen. It loads no key and needs none: the
# worker asks nothing from the internet. It takes no job until mysite_research_worker is on in system_toggles.json.
param([switch]$DryRun)

. "$PSScriptRoot\_common.ps1"

$config = Import-MySiteConfig -LogName 'research-worker'

# Same data/cache root precedence as start-api.ps1.
$configuredDataRoot = if ($config.ContainsKey('DataRoot')) { [string]$config['DataRoot'] } else { '' }
if (-not [string]::IsNullOrWhiteSpace($configuredDataRoot)) {
    $effectiveDataRoot = $configuredDataRoot
    $env:SCREENER_DATA_ROOT = $effectiveDataRoot
} elseif (-not [string]::IsNullOrWhiteSpace([string]$env:SCREENER_DATA_ROOT)) {
    $effectiveDataRoot = [string]$env:SCREENER_DATA_ROOT
} else {
    $effectiveDataRoot = ''
}
if (-not [string]::IsNullOrWhiteSpace([string]$config.CacheRoot)) {
    $effectiveCacheRoot = [string]$config.CacheRoot
} elseif (-not [string]::IsNullOrWhiteSpace($effectiveDataRoot)) {
    $effectiveCacheRoot = Join-Path $effectiveDataRoot 'cache'
} elseif (-not [string]::IsNullOrWhiteSpace([string]$env:SCREENER_CACHE_ROOT)) {
    $effectiveCacheRoot = [string]$env:SCREENER_CACHE_ROOT
} else {
    $effectiveCacheRoot = Join-Path $config.RepoRoot 'api\data\cache'
}
$env:SCREENER_CACHE_ROOT = $effectiveCacheRoot

$workerArgs = @('run', '--project', 'api', '--frozen', 'python', '-m', 'api.scripts.research_worker', 'run')

if ($DryRun) {
    Write-Host "DRY RUN (nothing started)"
    Write-Host "SCREENER_DATA_ROOT  = $(if ($effectiveDataRoot) { $effectiveDataRoot } else { '(default: user-local data root)' })"
    Write-Host "SCREENER_CACHE_ROOT = $effectiveCacheRoot"
    Write-Host "priority            = BelowNormal"
    Write-Host "command             = $($config.UvPath) $($workerArgs -join ' ')"
    exit 0
}

# A child process takes over this priority, and so does everything it starts.
[System.Diagnostics.Process]::GetCurrentProcess().PriorityClass = 'BelowNormal'

Set-Location $config.RepoRoot
Write-MySiteLog 'research worker: start'
& $config.UvPath @workerArgs
$code = $LASTEXITCODE
Write-MySiteLog "research worker: exit $code"
exit $code
