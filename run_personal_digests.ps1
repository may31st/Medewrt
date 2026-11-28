# Dispatcher for all personal schedules. Register one Windows task after approval.
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$logDir = Join-Path $PSScriptRoot "data\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir "personal-digests-$(Get-Date -Format 'yyyy-MM-dd').log"
Add-Content -LiteralPath $log -Encoding utf8 -Value "START $(Get-Date -Format o)"
& python -X utf8 -B subscriptions.py dispatch | Add-Content -LiteralPath $log -Encoding utf8
$exitCode = $LASTEXITCODE
Add-Content -LiteralPath $log -Encoding utf8 -Value "DONE exit=$exitCode $(Get-Date -Format o)"
exit $exitCode

