$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path $PSScriptRoot).Path
$pidFile = Join-Path $repo 'data\dashboard.pid.json'
if (-not (Test-Path -LiteralPath $pidFile)) {
    Write-Host 'No dashboard PID file was found.'
    exit 0
}
$state = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
$process = Get-CimInstance Win32_Process -Filter "ProcessId = $($state.process_id)" -ErrorAction SilentlyContinue
if (-not $process) {
    Remove-Item -LiteralPath $pidFile -Force
    Write-Host 'Dashboard process was already stopped.'
    exit 0
}
$expectedPython = [IO.Path]::GetFullPath([string]$state.python)
$actualPython = [IO.Path]::GetFullPath([string]$process.ExecutablePath)
if ($actualPython -ne $expectedPython -or $process.CommandLine -notmatch 'run\.py.*dashboard') {
    throw "PID $($state.process_id) no longer identifies the dashboard started by this repository. Refusing to stop it."
}
Stop-Process -Id ([int]$state.process_id) -Force
Remove-Item -LiteralPath $pidFile -Force
Write-Host 'Dashboard stopped.'
