param(
    [string]$DatabaseUrl
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path $PSScriptRoot).Path
$python = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "Project environment not found at $python. Follow RUN.md to install the environment first."
}
$dataDir = Join-Path $repo 'data'
New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
$pidFile = Join-Path $dataDir 'dashboard.pid.json'
$stdout = Join-Path $dataDir 'dashboard.stdout.log'
$stderr = Join-Path $dataDir 'dashboard.stderr.log'

if (Test-Path -LiteralPath $pidFile) {
    $state = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
    $existing = Get-CimInstance Win32_Process -Filter "ProcessId = $($state.process_id)" -ErrorAction SilentlyContinue
    if ($existing -and $existing.CommandLine -match 'run\.py.*dashboard') {
        throw "Dashboard process $($state.process_id) is already running. Open http://127.0.0.1:8766/ or run .\stop.ps1 first."
    }
    Remove-Item -LiteralPath $pidFile -Force
}

$oldDatabaseUrl = $env:DATABASE_URL
try {
    if ($DatabaseUrl) { $env:DATABASE_URL = $DatabaseUrl }
    $server = Start-Process -FilePath $python -ArgumentList @('run.py', 'dashboard') -WorkingDirectory $repo -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
} finally {
    if ($null -eq $oldDatabaseUrl) { Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue }
    else { $env:DATABASE_URL = $oldDatabaseUrl }
}
@{ process_id = $server.Id; python = $python; started_at = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content -LiteralPath $pidFile -Encoding UTF8

$healthy = $false
for ($i = 0; $i -lt 20; $i++) {
    if ($server.HasExited) { break }
    try {
        $response = Invoke-WebRequest -Uri 'http://127.0.0.1:8766/healthz' -TimeoutSec 2 -UseBasicParsing
        if ($response.StatusCode -eq 200) { $healthy = $true; break }
    } catch { Start-Sleep -Milliseconds 500 }
}
if (-not $healthy) {
    if (-not $server.HasExited) { Stop-Process -Id $server.Id -Force }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
    $out = if (Test-Path -LiteralPath $stderr) { Get-Content -LiteralPath $stderr -Raw } else { '' }
    throw "Dashboard did not become healthy. Check $stderr and $stdout. $out"
}
Start-Process 'http://127.0.0.1:8766/'
Write-Host "Dashboard ready at http://127.0.0.1:8766/ (PID $($server.Id)). Stop it with .\stop.ps1."
