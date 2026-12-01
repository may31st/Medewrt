# BC53 weekly cut-off: run on Monday 06:00 for the 09:30 report.
# Collects once more, then freezes the snapshot of the previous week (Monday 00:00 – Sunday 23:59:59, Vietnam time).
#
# By hand:   powershell -NoProfile -ExecutionPolicy Bypass -File D:\MediNewsReport\run_weekly.ps1
# Re-run an older week:   ... run_weekly.ps1 -WeekStart 2026-11-09   (a Monday; collection is skipped with -NoCollect)
param([string]$WeekStart = "", [switch]$NoCollect)
$ErrorActionPreference = "Stop"
$root = (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent)
Set-Location $root
$today = (Get-Date).Date
if ($WeekStart) {
    $monday = [datetime]::ParseExact($WeekStart, "yyyy-MM-dd", $null)
    if ($monday.DayOfWeek -ne "Monday") { throw "WeekStart must be a Monday" }
} else {
    # Monday of the previous week; the machine clock is Vietnam time (UTC+7).
    $monday = $today.AddDays(-((([int]$today.DayOfWeek) + 6) % 7) - 7)
}
$sunday = $monday.AddDays(6)
$from = $monday.ToString("yyyy-MM-dd")
$through = $sunday.ToString("yyyy-MM-dd")

$logDir = Join-Path $root "data\logs"
$weekDir = Join-Path $root "data\weekly"
$backupDir = Join-Path $root "data\backup\weekly"
New-Item -ItemType Directory -Force $logDir, $weekDir, $backupDir | Out-Null
$log = Join-Path $logDir "weekly-$($today.ToString('yyyy-MM-dd')).log"
Add-Content -Path $log -Value "START window=$from..$through $(Get-Date -Format o)" -Encoding utf8
# Langfuse (src/telemetry.py, 26/11/2026): one trace per week from collection to the 09:30 send. Each step below runs through
# `src/telemetry.py step`, which times it and passes the trace to the command; the command's output still goes to $log.
# Without Langfuse keys the step just runs the command. Tracing never changes an exit code.
function Invoke-Step([string]$Name, [string[]]$Command, [switch]$Collect, [string]$Metric = "") {
    $extra = @()
    if ($Collect) { $extra = @("--collect") }
    if ($Metric) { $extra += @("--metric", $Metric) }
    & python -X utf8 -B src/telemetry.py step --week $from --name $Name --log $log @extra @Command
    return $LASTEXITCODE
}
python -X utf8 -B src/telemetry.py open --week $from --name "06:00 · Thu thập & dựng báo cáo" --new

Copy-Item (Join-Path $root "data\collection.sqlite3") (Join-Path $backupDir "collection-$from.sqlite3") -Force
# 4 weekly copies (28 days): no backup outlives the 30-day YouTube API storage limit (src/youtube_retention.py).
Get-ChildItem $backupDir -Filter "collection-*.sqlite3" | Sort-Object Name -Descending | Select-Object -Skip 4 |
    Remove-Item -Force -Confirm:$false

if (-not $NoCollect) {
    # Look back 9 days (previous Monday 00:00 to now, plus margin); each route also catches up from its last
    # successful run. Higher limit than the daily run because this is the last pass before the cut-off.
    $collectExit = Invoke-Step "Thu thập" @("python", "-X", "utf8", "-B", "src/collect.py", "run", "--days", "9", "--limit", "100") -Collect -Metric "collect"
    Add-Content -Path $log -Value "COLLECT exit=$collectExit" -Encoding utf8
}

# YouTube API data: refresh records older than 21 days or delete them; strip it from snapshots older than 30 days.
$null = Invoke-Step "Dọn dữ liệu YouTube" @("python", "-X", "utf8", "-B", "src/youtube_retention.py")

# Snapshot time of last week's report, so items that arrived late are carried into this week's snapshot once.
$prevMonday = $monday.AddDays(-7).ToString("yyyy-MM-dd")
$prevSunday = $monday.AddDays(-1).ToString("yyyy-MM-dd")
$prevManifest = Join-Path $weekDir "items-${prevMonday}_${prevSunday}.manifest.json"
$cutoffArg = @()
if (Test-Path $prevManifest) {
    $prev = Get-Content $prevManifest -Raw -Encoding utf8 | ConvertFrom-Json
    $cutoffArg = @("--previous-cutoff", "$($prev.snapshot_at)")
}

$snapshot = Join-Path $weekDir "items-${from}_${through}.jsonl"
$null = Invoke-Step "Xuất kho tin" @("python", "-X", "utf8", "-B", "src/collect.py", "export")
$exportExit = Invoke-Step "Cắt tuần (snapshot)" (@("python", "-X", "utf8", "-B", "src/collect.py", "export", "--window-from", $from,
    "--window-through", $through) + $cutoffArg + @("--exclude-reported", "--output", $snapshot)) -Metric "snapshot"
$null = Invoke-Step "Sức khỏe tuyến" @("python", "-X", "utf8", "-B", "src/route_health.py")
# Source portfolio: topic gate for noisy general feeds, retire dead routes after 28 days (logged, reversible).
$null = Invoke-Step "Danh mục nguồn" @("python", "-X", "utf8", "-B", "src/portfolio.py", "--apply")
# Automatic quality audit: distribution drift vs the previous 4 weeks, plus a Jev sample when calibrated
# (data/audit_calibration.json, agreement >= 0.8, current rubric). No labels needed each week.
$null = Invoke-Step "Tự kiểm phân phối" @("python", "-X", "utf8", "-B", "src/auto_audit.py", "weekly", $snapshot)
# The report itself (src/weekly_report.py): screening, ranking, Vietnamese summaries, Excel + e-mail in reports\weekly\<Monday>.
# Sending happens at 09:30 in run_report.ps1; if this step fails, that task builds the report again before sending.
if ($exportExit -eq 0) {
    $reportExit = Invoke-Step "Dựng báo cáo" @("python", "-X", "utf8", "-B", "src/weekly_report.py", "build", "--week", $from)
    Add-Content -Path $log -Value "REPORT exit=$reportExit" -Encoding utf8
}
python -X utf8 -B src/telemetry.py close --week $from --exit $exportExit
Add-Content -Path $log -Value "DONE snapshot=$snapshot export_exit=$exportExit $(Get-Date -Format o)" -Encoding utf8
exit $exportExit
