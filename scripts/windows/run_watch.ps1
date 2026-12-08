# Watch schedule (Quan tam / Lich theo doi): read competitor websites and social accounts, record changes.
# Runs at the weekly collection times (Mon and Thu 06:00). Register the "BC53 watch" task only after owner approval.
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent)
$logDir = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) "data\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir "watch-task-$(Get-Date -Format 'yyyy-MM-dd').log"
Add-Content -LiteralPath $log -Encoding utf8 -Value "START $(Get-Date -Format o)"
& python -X utf8 -B src/watchlist.py run --build-report | Add-Content -LiteralPath $log -Encoding utf8
$exitCode = $LASTEXITCODE
Add-Content -LiteralPath $log -Encoding utf8 -Value "DONE exit=$exitCode $(Get-Date -Format o)"
exit $exitCode
