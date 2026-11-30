"""Report for a period the owner picks (26/11/2026): "chọn từ ngày nào đến ngày nào để thu thập".

    python -X utf8 -B range_report.py --from 2026-11-01 --through 2026-11-20 [--collect]

Steps (each one's output goes to stdout, which the dashboard keeps as the job log):
  1. --collect: collect every route once, looking back from today to the first day of the period (max 90 days).
     Sources mostly return recent items, so an old period relies on what the store already holds.
  2. Cut the store to the period: data/custom/items-<from>_<through>.jsonl (+ manifest), like the weekly snapshot.
  3. Build the report: reports/custom/<from>_<through>/ (Excel + e-mail). Sending is a separate dashboard step.
The weekly snapshots, reports and the "already sent" list of weekly reports are not touched.
"""
import argparse
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import telemetry

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
SNAPSHOTS = ROOT / "data" / "custom"
MAX_DAYS = 31
VN = ZoneInfo("Asia/Ho_Chi_Minh")


def check(start, end, today=None):
    today = today or datetime.now(VN).date()
    if end < start:
        raise ValueError("Ngày kết thúc phải sau hoặc bằng ngày bắt đầu.")
    if end > today:
        raise ValueError("Ngày kết thúc không được ở tương lai.")
    if (end - start).days + 1 > MAX_DAYS:
        raise ValueError(f"Mỗi lần chọn tối đa {MAX_DAYS} ngày (chi phí mô hình tăng theo số tin).")


def lookback(start, today=None):
    today = today or datetime.now(VN).date()
    return min(90, max(1, (today - start).days + 2))


def step(name, command):
    print(f"\n=== {name} ===", flush=True)
    telemetry.stage(name)
    code = subprocess.run(command, cwd=ROOT, env=telemetry.child_env()).returncode
    print(f"=== {name}: exit {code} ===", flush=True)
    return code


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    parser.add_argument("--through", dest="end", type=date.fromisoformat, required=True)
    parser.add_argument("--collect", action="store_true", help="collect from every route before cutting the period")
    args = parser.parse_args()
    try:
        check(args.start, args.end)
    except ValueError as exc:
        parser.error(str(exc))
    py = [sys.executable, "-X", "utf8", "-B"]
    if args.collect:
        # A failed route does not stop the rest (exit 1 = some routes failed), as in run_weekly.ps1.
        step("Thu thập", py + ["src/collect.py", "run", "--days", str(lookback(args.start)), "--limit", "100"])
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    snapshot = SNAPSHOTS / f"items-{args.start}_{args.end}.jsonl"
    if step("Cắt dữ liệu theo kỳ", py + ["src/collect.py", "export", "--window-from", str(args.start), "--window-through",
                                         str(args.end), "--output", str(snapshot)]):
        return 2
    return step("Dựng báo cáo", py + ["src/weekly_report.py", "build", "--from", str(args.start), "--through", str(args.end)])


if __name__ == "__main__":
    telemetry.configure()
    with telemetry.run("medireport-range-report") as trace:
        code = main()
        if code:
            trace.error = f"exit {code}"
    raise SystemExit(code)
