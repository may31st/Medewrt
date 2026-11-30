# BC53 daily collection: back up the store, collect, export, write the route health report.
# Run by hand:      powershell -NoProfile -ExecutionPolicy Bypass -File D:\MediNewsReport\run_daily.ps1
# Daily via Task Scheduler (registration command in docs/Collection Phase 0 2026-11-17.md).
$ErrorActionPreference = "Stop"
$root = (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent)
Set-Location $root
$day = Get-Date -Format "yyyy-MM-dd"
$logDir = Join-Path $root "data\logs"
$backupDir = Join-Path $root "data\backup\daily"
New-Item -ItemType Directory -Force $logDir, $backupDir | Out-Null
$log = Join-Path $logDir "collect-$day.log"

# Keep the last 7 daily copies of the store.
Copy-Item (Join-Path $root "data\collection.sqlite3") (Join-Path $backupDir "collection-$day.sqlite3") -Force
Get-ChildItem $backupDir -Filter "collection-*.sqlite3" | Sort-Object Name -Descending | Select-Object -Skip 7 |
    Remove-Item -Force -Confirm:$false

# cmd /c keeps Python's stderr as plain text in the log (PowerShell 5.1 would wrap it as errors).
# src/collect.py exits 1 when any route failed; export and the health report still run.
cmd /c "python -X utf8 -B src/collect.py run --days 3 >> `"$log`" 2>&1"
$collectExit = $LASTEXITCODE
cmd /c "python -X utf8 -B src/collect.py export >> `"$log`" 2>&1"
cmd /c "python -X utf8 -B src/route_health.py >> `"$log`" 2>&1"
Add-Content -Path $log -Value "DONE collect_exit=$collectExit $(Get-Date -Format o)" -Encoding utf8
