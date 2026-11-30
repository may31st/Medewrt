"""Rebuild past weeks from free routes that can search by date (25/11/2026).

Each Monday–Sunday week is collected into a separate store. The dashboard reads the exported counts separately
from the weekly reports. Excludes Apify, disabled TikHub and recent-only
routes (Bing News, RSS, Mastodon, web pages). Brave uses the project's free allowance.

    python -X utf8 -B history_backfill.py collect --from 2025-12-29 --through 2026-11-02   # resumable
    python -X utf8 -B history_backfill.py export  --from 2025-12-29 --through 2026-11-02
    python -X utf8 -B history_backfill.py status
"""
import argparse
import json
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
sys.path.insert(0, str(ROOT))
from collect import HISTORY_MODES  # noqa: E402

STORE = ROOT / "data" / "history-2026"
OUT = ROOT / "data" / "weekly-history-2026"
PROGRESS = OUT / "progress.json"
EXCLUDED_MODES = {"tikhub_tiktok"}
LIMIT = 50


def free_routes(registry_path=ROOT / "sources.json"):
    registry = json.loads(registry_path.read_text(encoding="utf-8-sig"))
    return sorted(key for key, entry in registry.items()
                  if entry.get("mode") in HISTORY_MODES - EXCLUDED_MODES and not entry.get("token_env"))


def mondays(first, last):
    if first.weekday() or last.weekday():
        raise ValueError("--from and --through must be Mondays")
    day = first
    while day <= last:
        yield day
        day += timedelta(days=7)


def stem(monday):
    return f"items-{monday}_{monday + timedelta(days=6)}"


def load_progress():
    return json.loads(PROGRESS.read_text(encoding="utf-8")) if PROGRESS.exists() else {}


def save_progress(progress):
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = PROGRESS.with_suffix(".tmp")
    tmp.write_text(json.dumps(progress, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(PROGRESS)


def python(*arguments, log):
    command = [sys.executable, "-X", "utf8", "-B", str(ROOT / "src/collect.py"), *arguments]
    with log.open("a", encoding="utf-8") as handle:
        handle.write(f"$ collect.py {' '.join(a for a in arguments if a != '--source')[:300]}\n")
        handle.flush()
        return subprocess.run(command, cwd=ROOT, stdout=handle, stderr=subprocess.STDOUT, check=False).returncode


def collect_weeks(first, last, routes, log):
    progress = load_progress()
    for monday in mondays(first, last):
        key = str(monday)
        if progress.get(key, {}).get("collected_at"):
            continue
        started = time.monotonic()
        with log.open("a", encoding="utf-8") as handle:
            handle.write(f"WEEK {key} start {datetime.now().isoformat(timespec='seconds')} routes={len(routes)}\n")
        sources = [part for route in routes for part in ("--source", route)]
        code = python("run", "--data-dir", str(STORE), "--historical-from", key,
                      "--historical-through", str(monday + timedelta(days=6)), "--limit", str(LIMIT), *sources, log=log)
        # collect.py exits 1 when some routes failed; the week is still usable (failures are in the log).
        progress[key] = dict(collected_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), exit=code,
                             seconds=round(time.monotonic() - started), routes=len(routes))
        save_progress(progress)
        print(key, progress[key], flush=True)


def export_weeks(first, last, log):
    progress = load_progress()
    OUT.mkdir(parents=True, exist_ok=True)
    for monday in mondays(first, last):
        key = str(monday)
        if not progress.get(key, {}).get("collected_at"):
            print(key, "not collected, skipped", flush=True)
            continue
        path = OUT / f"{stem(monday)}.jsonl"
        code = python("export", "--data-dir", str(STORE), "--window-from", key,
                      "--window-through", str(monday + timedelta(days=6)), "--output", str(path), log=log)
        if code != 0:
            print(key, "export failed", code, flush=True)
            continue
        # A record with no publication date is matched by the day it was first seen. In a rebuilt week that day is
        # the backfill day, not a day in the week, so it would land in every week: drop it here.
        dropped = 0
        for name in (path, OUT / f"{stem(monday)}.research-extra.jsonl"):
            if not name.exists():
                continue
            lines = [line for line in name.read_text(encoding="utf-8").split("\n") if line.strip()]
            keep = [line for line in lines if json.loads(line).get("window_basis") != "first_seen"]
            dropped += len(lines) - len(keep)
            name.write_text("".join(line + "\n" for line in keep), encoding="utf-8")
        manifest_path = OUT / f"{stem(monday)}.manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest.update(origin="history_backfill", store=str(STORE.relative_to(ROOT)), routes="free, date-searchable",
                        dropped_undated=dropped, collected_at=progress[key]["collected_at"],
                        records=sum(1 for _ in path.open(encoding="utf-8")))
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        progress[key].update(exported_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                             records=manifest["records"], dropped_undated=dropped)
        save_progress(progress)
        print(key, "records", manifest["records"], "dropped_undated", dropped, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["collect", "export", "status", "routes"])
    parser.add_argument("--from", dest="first", type=date.fromisoformat, default=date(2025, 12, 29))
    parser.add_argument("--through", dest="last", type=date.fromisoformat, default=date(2026, 11, 2))
    args = parser.parse_args()
    log = ROOT / "data" / "logs" / f"history-backfill-{date.today()}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    if args.action == "routes":
        print("\n".join(free_routes()))
    elif args.action == "collect":
        collect_weeks(args.first, args.last, free_routes(), log)
    elif args.action == "export":
        export_weeks(args.first, args.last, log)
    else:
        progress = load_progress()
        for monday in mondays(args.first, args.last):
            print(monday, progress.get(str(monday), "—"))


if __name__ == "__main__":
    main()
