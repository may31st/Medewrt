"""Run the existing weekly pipeline from the Lightsail systemd timers."""
import argparse
import json
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from weekly_window import VN, previous_week

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)


def backup_collection(week):
    target = ROOT / "data" / "backup" / "weekly" / f"collection-{week}.sqlite3"
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = target.with_suffix(".tmp")
    source = ROOT / "data" / "collection.sqlite3"
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        with closing(sqlite3.connect(staged)) as backup:
            db.backup(backup)
    staged.replace(target)
    for old in sorted(target.parent.glob("collection-????-??-??.sqlite3"), reverse=True)[4:]:
        old.unlink()


def midweek(today):
    """Thursday 06:00 (01/12/2026): the Apify routes marked "midweek" run again, so a week holds two samples of the
    newest posts instead of one day. Nothing is exported or built: Monday's cut-off reads these rows from the store.
    Each route keeps the estimated cost of the cycle's remaining Monday runs (apify_sources.check_budget)."""
    log = ROOT / "data" / "logs" / f"midweek-{today}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as handle:
        handle.write(f"START midweek {datetime.now(VN).isoformat()}\n")
        handle.flush()
        code = subprocess.run([sys.executable, "-X", "utf8", "-B", "src/collect.py", "run", "--midweek",
                               "--days", "5", "--limit", "100"], cwd=ROOT, stdout=handle, stderr=subprocess.STDOUT,
                              check=False).returncode
        handle.write(f"DONE midweek exit={code} {datetime.now(VN).isoformat()}\n")
    return code


def run(action, now=None):
    today = (now or datetime.now(VN)).astimezone(VN).date()
    monday, sunday = previous_week(today)
    week = monday.isoformat()
    data = ROOT / "data"
    snapshot = data / "weekly" / f"items-{monday}_{sunday}.jsonl"
    manifest = snapshot.with_suffix(".manifest.json")
    if action == "midweek":
        return midweek(today)
    if action == "send" and not (snapshot.is_file() and manifest.is_file()):
        raise RuntimeError(f"Chưa chốt dữ liệu tuần {week}. Báo cáo chưa được gửi.")
    report = ROOT / "reports" / "weekly" / week
    if action == "send" and not all((report / name).is_file() for name in ("manifest.json", "decisions.json", "BC53.eml")):
        # 01/12/2026: the cut-off build failed or is missing; say so instead of a traceback from weekly_report send.
        raise RuntimeError(f"Báo cáo tuần {week} chưa dựng xong (thiếu manifest, decisions hoặc BC53.eml). Chưa gửi.")
    log = data / "logs" / f"{'weekly' if action == 'cutoff' else 'report'}-{today}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    python = [sys.executable, "-X", "utf8", "-B"]

    def trace(*args):
        return subprocess.run([*python, "src/telemetry.py", *args], cwd=ROOT, check=False).returncode

    def step(label, *command, flags=()):
        return trace("step", "--week", week, "--name", label, "--log", str(log), *flags, "--", *python, *command)

    def write(message):
        with log.open("a", encoding="utf-8") as handle:
            handle.write(f"{message} {datetime.now(VN).isoformat()}\n")

    code = 1
    export_code = 1
    write(f"START window={monday}..{sunday}" if action == "cutoff" else f"START report week={week}")
    try:
        if action == "send":
            trace("open", "--week", week, "--name", "09:30 · Gửi email & đánh giá")
            code = step("Gửi email", "src/weekly_report.py", "send", "--week", week)
            if (ROOT / "reports" / "weekly" / week / "manifest.json").exists():
                step("Đánh giá tuần (SLI)", "src/eval_week.py", "--week", week)
            return code

        trace("open", "--week", week, "--name", "06:00 · Thu thập & dựng báo cáo", "--new")
        backup_collection(week)
        collect = step("Thu thập", "src/collect.py", "run", "--days", "9", "--limit", "100",
                       flags=("--collect", "--metric", "collect"))
        write(f"COLLECT exit={collect}")
        step("Dọn dữ liệu YouTube", "src/youtube_retention.py")
        previous = snapshot.parent / f"items-{monday - timedelta(days=7)}_{monday - timedelta(days=1)}.manifest.json"
        cutoff = ("--previous-cutoff", json.loads(previous.read_text(encoding="utf-8-sig"))["snapshot_at"]) if previous.is_file() else ()
        step("Xuất kho tin", "src/collect.py", "export")
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=snapshot.parent) as temporary:
            staged = Path(temporary) / snapshot.name
            export_code = step("Cắt tuần (snapshot)", "src/collect.py", "export", "--window-from", week,
                               "--window-through", str(sunday), *cutoff, "--exclude-reported", "--output", str(staged),
                               flags=("--metric", "snapshot"))
            if export_code == 0:
                manifest.unlink(missing_ok=True)
                for suffix in (".jsonl", ".research-extra.jsonl", ".manifest.json"):
                    staged.with_suffix(suffix).replace(snapshot.with_suffix(suffix))
        code = export_code
        step("Sức khỏe tuyến", "src/route_health.py")
        step("Danh mục nguồn", "src/portfolio.py", "--apply")
        if code == 0:
            step("Tự kiểm phân phối", "src/auto_audit.py", "weekly", str(snapshot))
            code = step("Dựng báo cáo", "src/weekly_report.py", "build", "--week", week, flags=("--metric", "build"))
            write(f"REPORT exit={code}")
        return code
    finally:
        trace("close", "--week", week, "--exit", str(code))
        write(f"DONE snapshot={snapshot} export_exit={export_code}" if action == "cutoff" else f"DONE exit={code}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("cutoff", "send", "midweek"))
    sys.exit(run(parser.parse_args().action))
