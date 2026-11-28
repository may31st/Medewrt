# BC53 weekly report e-mail: run on Monday 10:00, after run_weekly.ps1 (09:00) has frozen last week's snapshot.
# Builds the report if the 09:00 run did not, then sends it to every enabled recipient once (BRD FR-07):
# a week with no news still sends an e-mail. A re-run never sends twice to the same address (send_attempts).
#
# By hand:   powershell -NoProfile -ExecutionPolicy Bypass -File D:\MediNewsReport\run_report.ps1 [-WeekStart 2026-11-09]
param([string]$WeekStart = "")
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root
$today = (Get-Date).Date
if ($WeekStart) {
    $monday = [datetime]::ParseExact($WeekStart, "yyyy-MM-dd", $null)
    if ($monday.DayOfWeek -ne "Monday") { throw "WeekStart must be a Monday" }
} else {
    $monday = $today.AddDays(-((([int]$today.DayOfWeek) + 6) % 7) - 7)
}
$from = $monday.ToString("yyyy-MM-dd")
$logDir = Join-Path $root "data\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "report-$($today.ToString('yyyy-MM-dd')).log"
Add-Content -Path $log -Value "START report week=$from $(Get-Date -Format o)" -Encoding utf8
# Langfuse (telemetry.py): joins the trace run_weekly.ps1 opened for this week (within 20 hours), else starts its own.
function Invoke-Step([string]$Name, [string[]]$Command) {
    & python -X utf8 -B telemetry.py step --week $from --name $Name --log $log @Command
    return $LASTEXITCODE
}
python -X utf8 -B telemetry.py open --week $from --name "10:00 · Gửi email & đánh giá"
$exitCode = Invoke-Step "Gửi email" @("python", "-X", "utf8", "-B", "weekly_report.py", "send", "--week", $from)
# Weekly eval (docs/Eval Plan v2 2026-11-25.md): SLIs + golden labelling sheet. Reads only; never blocks or changes the send.
if (Test-Path (Join-Path $root "reports\weekly\$from\manifest.json")) {
    $evalExit = Invoke-Step "Đánh giá tuần (SLI)" @("python", "-X", "utf8", "-B", "eval_week.py", "--week", $from)
    Add-Content -Path $log -Value "EVAL exit=$evalExit" -Encoding utf8
}
python -X utf8 -B telemetry.py close --week $from --exit $exitCode
Add-Content -Path $log -Value "DONE exit=$exitCode $(Get-Date -Format o)" -Encoding utf8
exit $exitCode
