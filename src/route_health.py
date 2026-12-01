"""Route health: one state per route from the run log and the stored records, plus a one-page run report.

States
  healthy   last attempt found records
  quiet     the latest attempts found nothing, but not for long
  dormant   at least 4 attempts in a row found nothing, spread over at least 7 days
  erroring  the last attempt (or two) raised an error
  failing   the last 3 attempts raised errors
  never_run enabled but no attempt yet
  disabled  access level or missing key keeps it from running

A full `collect.py run` skips dormant and failing routes (status "resting"), but probes each one again once its
last real attempt is 14 days old, so a route that comes back is picked up within two weeks. (7 days until 01/12/2026:
with one full run a week every resting route was probed on every run, so resting saved nothing.) Naming a route with
--source always runs it. Nothing in sources.json is changed: the decision to retire a route stays with a person.

Usage: python -X utf8 -B route_health.py   (writes data/route_health.json and data/reports/health-<date>.md)
"""
import argparse
import json
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
PROBE_AFTER = timedelta(days=14)
DORMANT_RUNS, DORMANT_SPAN = 4, timedelta(days=7)
FAILING_RUNS = 3
RESTING = {"dormant", "failing"}


def _time(value):
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def load_states(data_dir):
    path = Path(data_dir) / "route_health.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))["routes"]
    except (OSError, ValueError, KeyError):
        return {}


def should_rest(state, now=None):
    if state.get("state") not in RESTING or not state.get("last_attempt_at"):
        return False
    now = now or datetime.now(timezone.utc)
    return now - _time(state["last_attempt_at"]) < PROBE_AFTER


def catch_up_days(state, days, now=None):
    """Look-back for the next attempt: at least `days`, and back to the last successful attempt (max 90)."""
    last_ok = state.get("last_ok_at")
    if not last_ok:
        return days
    now = now or datetime.now(timezone.utc)
    return max(days, min(90, (now - _time(last_ok)).days + 2))


def route_state(attempts, enabled):
    """attempts: [(observed_at, status, found)] oldest first, without skipped/resting rows."""
    if not enabled:
        return "disabled", 0, 0
    if not attempts:
        return "never_run", 0, 0
    zeros = errors = 0
    for _, status, found in reversed(attempts):
        if status == "ok" and not found:
            zeros += 1
        else:
            break
    for _, status, _ in reversed(attempts):
        if status == "error":
            errors += 1
        else:
            break
    if errors >= FAILING_RUNS:
        return "failing", zeros, errors
    if errors:
        return "erroring", zeros, errors
    if zeros >= DORMANT_RUNS and _time(attempts[-1][0]) - _time(attempts[-zeros][0]) >= DORMANT_SPAN:
        return "dormant", zeros, errors
    if zeros:
        return "quiet", zeros, errors
    return "healthy", zeros, errors


def compute(db, registry, enabled, today=None):
    from relevance import assess
    today = today or datetime.now(timezone.utc)
    runs = defaultdict(list)
    durations = defaultdict(list)
    for key, observed, status, found, duration in db.execute(
            "SELECT source_id, observed_at, status, found, duration_ms FROM runs ORDER BY id"):
        if status in {"ok", "error"}:
            runs[key].append((observed, status, found))
            if duration is not None:
                durations[key].append(duration)
    owners = defaultdict(set)
    for key, url in db.execute("SELECT source_id, url FROM sightings"):
        owners[url].add(key)
    latest = {url: json.loads(payload) for url, payload in db.execute(
        "SELECT r.url, r.payload FROM revisions r WHERE r.id=(SELECT max(id) FROM revisions WHERE url=r.url)")}
    per_route = defaultdict(lambda: dict(items=0, unique=0, high=0, medium=0, low=0, ages=[]))
    for url, keys in owners.items():
        record = latest.get(url, {})
        hint = assess(record)["relevance_hint"]
        age = None
        if record.get("published_at"):
            try:
                age = (today - _time(record["published_at"])).days
            except (TypeError, ValueError):
                pass
        for key in keys:
            stats = per_route[key]
            stats["items"] += 1
            stats["unique"] += len(keys) == 1
            stats[hint] += 1
            if age is not None:
                stats["ages"].append(age)
    routes = {}
    for key, entry in registry.items():
        attempts = runs.get(key, [])
        state, zeros, errors = route_state(attempts, key in enabled)
        stats = per_route.get(key, dict(items=0, unique=0, high=0, medium=0, low=0, ages=[]))
        items = stats["items"]
        routes[key] = dict(
            state=state, mode=entry.get("mode"), group=entry.get("source_group"), access=entry.get("access"),
            market=entry.get("market") or entry.get("target_country"),
            attempts=len(attempts), trailing_zero=zeros, trailing_errors=errors,
            last_attempt_at=attempts[-1][0] if attempts else None,
            last_status=attempts[-1][1] if attempts else None,
            last_found_at=next((o for o, s, f in reversed(attempts) if s == "ok" and f), None),
            last_ok_at=next((o for o, s, _ in reversed(attempts) if s == "ok"), None),
            items=items, unique_items=stats["unique"], relevant_items=stats["high"] + stats["medium"],
            high_items=stats["high"], relevance_rate=round((stats["high"] + stats["medium"]) / items, 2) if items else None,
            median_age_days=statistics.median(stats["ages"]) if stats["ages"] else None,
            median_duration_s=round(statistics.median(durations[key][-5:]) / 1000, 1) if durations.get(key) else None,
            low_yield=bool(items >= 10 and (stats["high"] + stats["medium"]) / items < 0.3),
        )
    return routes


def latest_batch(db, registry):
    """Last run of each current route on the most recent day in the log: what the last scheduled run did."""
    day = db.execute("SELECT max(substr(observed_at,1,10)) FROM runs").fetchone()[0]
    if not day:
        return None
    rows = [row for row in db.execute(
        "SELECT source_id, status, found, added, changed, detail, duration_ms FROM runs r "
        "WHERE id=(SELECT max(id) FROM runs WHERE source_id=r.source_id AND substr(observed_at,1,10)=?)", (day,))
        if row[0] in registry]
    issues = Counter()
    for *_, detail, _ in rows:
        if detail and " contract " in f" {detail}":
            for part in detail.split(" contract ", 1)[-1].split():
                name, _, count = part.partition("=")
                if count.isdigit():
                    issues[name] += int(count)
    return dict(day=day, status=Counter(r[1] for r in rows), found=sum(r[2] or 0 for r in rows),
                added=sum(r[3] or 0 for r in rows), changed=sum(r[4] or 0 for r in rows),
                minutes=round(sum(r[6] or 0 for r in rows) / 60000, 1), timed=sum(r[6] is not None for r in rows),
                issues=issues,
                errors=[(r[0], (r[5] or "")[:120]) for r in rows if r[1] == "error"])


def report(routes, batch, generated):
    states = Counter(r["state"] for r in routes.values())
    lines = [f"# Sức khỏe tuyến thu thập · {generated[:10]}", "",
             f"Tạo lúc {generated}. Trạng thái tính từ bảng `runs` và các bản ghi đang lưu.", "",
             "| Trạng thái | Số tuyến |", "|---|---:|"]
    lines += [f"| {name} | {states.get(name, 0)} |" for name in
              ("healthy", "quiet", "erroring", "dormant", "failing", "never_run", "disabled")]
    if batch:
        lines += ["", f"## Lần chạy gần nhất ({batch['day']})", "",
                  f"- Lượt tuyến: {dict(batch['status'])}",
                  f"- Bản ghi tìm thấy {batch['found']}, mới {batch['added']}, đổi {batch['changed']}",
                  f"- Thời gian chạy: {batch['minutes']} phút trên {batch['timed']} lượt có ghi thời lượng",
                  f"- Lỗi hợp đồng bản ghi: {dict(batch['issues']) or 'không có'}"]
        errors = [(key, detail) for key, detail in batch["errors"] if routes.get(key, {}).get("state") != "disabled"]
        if errors:
            lines += ["", "| Tuyến lỗi (đang bật) | Chi tiết |", "|---|---|"]
            lines += [f"| {key} | {detail.replace('|', '/')} |" for key, detail in errors[:40]]
    resting = sorted((k, r) for k, r in routes.items() if r["state"] in RESTING)
    if resting:
        lines += ["", "## Tuyến đang nghỉ (bỏ qua khi chạy toàn bộ, thử lại sau 7 ngày)", "",
                  "| Tuyến | Trạng thái | Lần thử liền | Lần có bài gần nhất |", "|---|---|---:|---|"]
        lines += [f"| {k} | {r['state']} | {max(r['trailing_zero'], r['trailing_errors'])} | {r['last_found_at'] or 'chưa có'} |"
                  for k, r in resting]
    noisy = sorted(((k, r) for k, r in routes.items() if r["low_yield"]), key=lambda x: x[1]["relevance_rate"])
    if noisy:
        lines += ["", "## Tuyến nhiều nhiễu (≥10 bản ghi, dưới 30% có từ khóa chủ đề)", "",
                  "| Tuyến | Kiểu | Bản ghi | Tỉ lệ liên quan |", "|---|---|---:|---:|"]
        lines += [f"| {k} | {r['mode']} | {r['items']} | {r['relevance_rate']:.0%} |" for k, r in noisy]
    top = sorted(routes.items(), key=lambda x: (-x[1]["high_items"], -x[1]["unique_items"]))[:15]
    lines += ["", "## Tuyến đóng góp nhiều nhất (theo bản ghi có từ khóa đặc thù)", "",
              "| Tuyến | Kiểu | Bản ghi | Đặc thù | Chỉ tuyến này có | Tuổi trung vị (ngày) |", "|---|---|---:|---:|---:|---:|"]
    lines += [f"| {k} | {r['mode']} | {r['items']} | {r['high_items']} | {r['unique_items']} | {'' if r['median_age_days'] is None else round(r['median_age_days'])} |"
              for k, r in top]
    return "\n".join(lines) + "\n"


def main():
    from contextlib import closing
    from collect import connect, source_enabled
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", type=Path, default=ROOT / "sources.json")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    registry = json.loads(args.registry.read_text(encoding="utf-8-sig"))
    enabled = {key for key, entry in registry.items() if source_enabled(entry)}
    generated = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(connect(args.data_dir / "collection.sqlite3")) as db:
        routes = compute(db, registry, enabled)
        batch = latest_batch(db, registry)
    (args.data_dir / "route_health.json").write_text(
        json.dumps(dict(generated_at=generated, routes=routes), ensure_ascii=False, indent=1), encoding="utf-8")
    out = args.data_dir / "reports" / f"health-{generated[:10]}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report(routes, batch, generated), encoding="utf-8")
    print(dict(Counter(r["state"] for r in routes.values())), "->", out)


if __name__ == "__main__":
    main()
